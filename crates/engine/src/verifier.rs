use crate::reader::{field, text, Catalog, Kind};
use crate::store::{Fact, Memo, Store};
use crate::{Excerpt, Response, Stats};
use serde::{Deserialize, Serialize};
use std::collections::{BTreeMap, BTreeSet};
use tree_sitter::Node;

const MAX_DEPTH: usize = 48;
pub(crate) const MAX_VISITS: usize = 4096;

// A bounded postorder program is independent of Tree-sitter's node lifetimes.
// Store source references separately from the operations that use their values.
#[derive(Serialize, Deserialize)]
pub struct Expression {
    program: Vec<Op>,
    pub(crate) names: Vec<(String, usize)>,
    visits: usize,
    depth: usize,
}

#[derive(Serialize, Deserialize)]
enum Op {
    Integer(i64),
    Input,
    Add,
    Multiply,
}

impl Expression {
    pub(crate) fn approx_bytes(&self) -> usize {
        self.program.len().saturating_mul(std::mem::size_of::<Op>())
            + self
                .names
                .iter()
                .map(|(n, _)| n.len() + std::mem::size_of::<usize>() + 24)
                .sum::<usize>()
    }

    pub fn compile(source: &str, node: Node) -> Result<Self, String> {
        let mut expr = Self {
            program: vec![],
            names: vec![],
            visits: 0,
            depth: 0,
        };
        expr.emit(source, node, 1)?;
        Ok(expr)
    }

    fn emit(&mut self, source: &str, node: Node, depth: usize) -> Result<(), String> {
        self.visits += 1;
        self.depth = self.depth.max(depth);
        if self.depth > MAX_DEPTH || self.visits > MAX_VISITS {
            return Err("expression depth or traversal limit exceeded".into());
        }
        let op = match node.kind() {
            "integer" => {
                let digits = text(source, node);
                if !digits.bytes().all(|c| c.is_ascii_digit())
                    || (digits.starts_with('0') && !digits.trim_matches('0').is_empty())
                {
                    return Err("expected a decimal integer".into());
                }
                Op::Integer(digits.parse().map_err(|_| "integer outside i64 range")?)
            }
            "identifier" => {
                self.names.push((text(source, node).into(), depth));
                Op::Input
            }
            "parenthesized_expression" if node.named_child_count() == 1 => {
                return self.emit(source, node.named_child(0).unwrap(), depth + 1);
            }
            "binary_operator" => {
                self.emit(source, field(node, "left")?, depth + 1)?;
                self.emit(source, field(node, "right")?, depth + 1)?;
                match text(source, field(node, "operator")?) {
                    "+" => Op::Add,
                    "*" => Op::Multiply,
                    _ => return Err("unsupported operator".into()),
                }
            }
            _ => return Err("unsupported integer expression".into()),
        };
        self.program.push(op);
        Ok(())
    }
}

fn evaluate(program: &[Op], inputs: &[i64], stats: &mut Stats) -> Result<i64, String> {
    let mut stack = Vec::<i64>::new();
    let mut values = inputs.iter();
    for op in program {
        let value = match op {
            Op::Integer(value) => *value,
            Op::Input => *values.next().ok_or("missing operand")?,
            Op::Add | Op::Multiply => {
                let right = stack.pop().ok_or("missing right operand")?;
                let left = stack.pop().ok_or("missing left operand")?;
                stats.arithmetic += 1;
                if matches!(op, Op::Add) {
                    left.checked_add(right)
                } else {
                    left.checked_mul(right)
                }
                .ok_or("integer overflow")?
            }
        };
        stack.push(value);
    }
    match stack.as_slice() {
        [value] if values.next().is_none() => Ok(*value),
        _ => Err("invalid expression".into()),
    }
}

struct Verifier<'a> {
    catalog: &'a Catalog<'a>,
    visiting: BTreeSet<String>,
    facts: &'a mut BTreeMap<String, Fact>,
    cache: Option<&'a Store<'a>>,
    evidence: Vec<Excerpt>,
    remaining: usize,
    stats: &'a mut Stats,
}

pub fn inspect(
    catalog: &Catalog,
    symbol: &str,
    cache: Option<&Store>,
    facts: &mut BTreeMap<String, Fact>,
    stats: &mut Stats,
) -> Result<Response, String> {
    let (module, name) = symbol.split_once('.').ok_or("expected module.name")?;
    let mut verifier = Verifier {
        catalog,
        visiting: BTreeSet::new(),
        facts,
        cache,
        evidence: vec![],
        remaining: MAX_VISITS,
        stats,
    };
    let value = verifier.binding(module, name, usize::MAX, 0)?;
    Ok(Response::Verified {
        scope: "static_integer_expression",
        symbol: symbol.into(),
        value,
        evidence: verifier.evidence,
    })
}

impl Verifier<'_> {
    fn visit(&mut self, depth: usize, count: usize) -> Result<(), String> {
        if depth > MAX_DEPTH || self.remaining < count {
            return Err("expression depth or traversal limit exceeded".into());
        }
        self.remaining -= count;
        Ok(())
    }

    fn binding(
        &mut self,
        module: &str,
        name: &str,
        before: usize,
        depth: usize,
    ) -> Result<i64, String> {
        self.stats.io.binding_visits += 1;
        self.visit(depth, 1)?;
        let key = format!("{module}.{name}");
        let symbols = self
            .catalog
            .get(module)
            .ok_or_else(|| format!("missing or excluded module: {module}"))?;
        if !symbols.analysis.static_module {
            return Err(format!("unsupported or dynamic statement in {module}.py"));
        }
        let binding = symbols.unique(name)?;
        if self.visiting.contains(&key) {
            return Err(format!("dependency cycle at {key}"));
        }
        if binding.start >= before {
            return Err(format!("forward binding: {key}"));
        }
        if let Some(fact) = self.facts.get(&key) {
            return Ok(fact.memo.value);
        }
        self.visiting.insert(key.clone());
        let mut inputs = vec![];
        let mut edges = vec![];
        let (role, program): (&str, &[Op]) = match &binding.kind {
            Kind::Import(other, target) => {
                inputs.push(self.binding(other, target, usize::MAX, depth + 1)?);
                if self.cache.is_some() {
                    edges.push(format!("{other}.{target}"));
                }
                ("import", &[Op::Input])
            }
            Kind::Assignment(expr) => {
                let expr = expr.as_ref().map_err(Clone::clone)?;
                self.visit(depth + expr.depth, expr.visits)?;
                for (input, relative_depth) in &expr.names {
                    inputs.push(self.binding(
                        module,
                        input,
                        binding.start,
                        depth + relative_depth + 1,
                    )?);
                    if self.cache.is_some() {
                        edges.push(format!("{module}.{input}"));
                    }
                }
                ("assignment", &expr.program)
            }
            Kind::Definition => return Err("expected an integer binding".into()),
        };

        // Every input binding has just been resolved from the observed files.
        // Equal ordered inputs allow arithmetic reuse even if their paths changed.
        let signature = if self.cache.is_some() {
            blake3::hash(&serde_json::to_vec(&(role, program, &inputs)).unwrap())
                .to_hex()
                .to_string()
        } else {
            String::new()
        };
        let prior = match self.cache {
            Some(store) => {
                let memo = store.candidate(&key)?;
                self.stats.io.lookup(memo.is_some());
                memo
            }
            None => None,
        };
        let matched = prior.filter(|(m, _)| m.signature == signature);
        let needs_publish = !matches!(matched, Some((_, false)));
        let value = if let Some((old, _)) = matched {
            self.stats.reused_facts += 1;
            old.value
        } else {
            self.stats.evaluated_facts += 1;
            evaluate(program, &inputs, self.stats)?
        };
        self.evidence
            .push(symbols.excerpt(module, name, binding, role)?);
        self.stats.io.revalidated += 1;
        self.visiting.remove(&key);
        self.facts.insert(
            key,
            Fact {
                memo: Memo { signature, value },
                edges,
                needs_publish,
                module: module.into(),
            },
        );
        Ok(value)
    }
}
