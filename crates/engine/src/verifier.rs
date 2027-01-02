use crate::reader::{field, parse_python_int, parse_python_str, text, Catalog, Kind};
use crate::store::{Fact, Memo, Store};
use crate::value::FactValue;
use crate::{Excerpt, Response, Stats};
use serde::{Deserialize, Serialize};
use std::collections::{BTreeMap, BTreeSet};
use tree_sitter::Node;

const MAX_DEPTH: usize = 48;
pub(crate) const MAX_VISITS: usize = 4096;
const MAX_TUPLE_ITEMS: usize = 64;
const MAX_STR_BYTES: usize = 4096;

#[derive(Serialize, Deserialize)]
pub struct Expression {
    program: Vec<Op>,
    pub(crate) names: Vec<(String, usize)>,
    visits: usize,
    depth: usize,
}

#[derive(Serialize, Deserialize)]
enum Op {
    Value(FactValue),
    Input,
    Add,
    Sub,
    Mul,
    FloorDiv,
    FloorMod,
    BitOr,
    BitAnd,
    BitXor,
    LShift,
    RShift,
    UnaryPos,
    UnaryNeg,
    UnaryInvert,
    MakeTuple(usize),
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
            "integer" => Op::Value(FactValue::Int(parse_python_int(text(source, node))?)),
            "true" => Op::Value(FactValue::Bool(true)),
            "false" => Op::Value(FactValue::Bool(false)),
            "string" => Op::Value(FactValue::Str(parse_python_str(text(source, node))?)),
            "identifier" => {
                self.names.push((text(source, node).into(), depth));
                Op::Input
            }
            "parenthesized_expression" if node.named_child_count() == 1 => {
                return self.emit(source, node.named_child(0).unwrap(), depth + 1);
            }
            "tuple" => {
                let n = node.named_child_count();
                if n > MAX_TUPLE_ITEMS {
                    return Err("tuple exceeds item limit".into());
                }
                for child in node.named_children(&mut node.walk()) {
                    if child.is_extra() {
                        continue;
                    }
                    self.emit(source, child, depth + 1)?;
                }
                Op::MakeTuple(n)
            }
            "unary_operator" => {
                let op_node = field(node, "operator")?;
                let arg = field(node, "argument")?;
                self.emit(source, arg, depth + 1)?;
                match text(source, op_node) {
                    "+" => Op::UnaryPos,
                    "-" => Op::UnaryNeg,
                    "~" => Op::UnaryInvert,
                    _ => return Err("unsupported unary operator".into()),
                }
            }
            "binary_operator" => {
                let op_text = text(source, field(node, "operator")?);
                self.emit(source, field(node, "left")?, depth + 1)?;
                let right = field(node, "right")?;
                self.emit(source, right, depth + 1)?;
                if matches!(op_text, "//" | "%")
                    && right.kind() == "integer"
                    && parse_python_int(text(source, right)).ok() == Some(0)
                {
                    return Err("division by zero".into());
                }
                match op_text {
                    "+" => Op::Add,
                    "-" => Op::Sub,
                    "*" => Op::Mul,
                    "//" => Op::FloorDiv,
                    "%" => Op::FloorMod,
                    "|" => Op::BitOr,
                    "&" => Op::BitAnd,
                    "^" => Op::BitXor,
                    "<<" => Op::LShift,
                    ">>" => Op::RShift,
                    _ => return Err("unsupported operator".into()),
                }
            }
            _ => return Err("unsupported constant expression".into()),
        };
        self.program.push(op);
        Ok(())
    }
}

fn py_floor_div(a: i64, b: i64) -> Result<i64, String> {
    if b == 0 {
        return Err("division by zero".into());
    }
    if a == i64::MIN && b == -1 {
        return Err("integer overflow".into());
    }
    let q = a / b;
    let r = a % b;
    if r != 0 && (r < 0) != (b < 0) {
        Ok(q - 1)
    } else {
        Ok(q)
    }
}

fn py_floor_mod(a: i64, b: i64) -> Result<i64, String> {
    if b == 0 {
        return Err("modulo by zero".into());
    }
    if a == i64::MIN && b == -1 {
        return Ok(0);
    }
    let r = a % b;
    if r != 0 && (r < 0) != (b < 0) {
        Ok(r + b)
    } else {
        Ok(r)
    }
}

fn evaluate(program: &[Op], inputs: &[FactValue], stats: &mut Stats) -> Result<FactValue, String> {
    let mut stack = Vec::<FactValue>::new();
    let mut values = inputs.iter();
    for op in program {
        let value = match op {
            Op::Value(v) => v.clone(),
            Op::Input => values.next().ok_or("missing operand")?.clone(),
            Op::UnaryPos | Op::UnaryNeg | Op::UnaryInvert => {
                let FactValue::Int(x) = stack.pop().ok_or("missing operand")? else {
                    return Err(
                        "unary arithmetic requires an integer (booleans do not coerce)".into(),
                    );
                };
                stats.arithmetic += 1;
                match op {
                    Op::UnaryPos => FactValue::Int(x),
                    Op::UnaryNeg => FactValue::Int(x.checked_neg().ok_or("integer overflow")?),
                    Op::UnaryInvert => FactValue::Int(!x),
                    _ => unreachable!(),
                }
            }
            Op::MakeTuple(n) => {
                if stack.len() < *n {
                    return Err("missing tuple element".into());
                }
                let start = stack.len() - n;
                let items = stack.split_off(start);
                FactValue::Tuple(items)
            }
            Op::Add => {
                let right = stack.pop().ok_or("missing right operand")?;
                let left = stack.pop().ok_or("missing left operand")?;
                stats.arithmetic += 1;
                match (left, right) {
                    (FactValue::Int(l), FactValue::Int(r)) => {
                        FactValue::Int(l.checked_add(r).ok_or("integer overflow")?)
                    }
                    (FactValue::Str(mut l), FactValue::Str(r)) => {
                        if l.len().saturating_add(r.len()) > MAX_STR_BYTES {
                            return Err("string exceeds size limit".into());
                        }
                        l.push_str(&r);
                        FactValue::Str(l)
                    }
                    _ => return Err("incompatible operand types for '+'".into()),
                }
            }
            Op::Sub
            | Op::Mul
            | Op::FloorDiv
            | Op::FloorMod
            | Op::BitOr
            | Op::BitAnd
            | Op::BitXor
            | Op::LShift
            | Op::RShift => {
                let (FactValue::Int(right), FactValue::Int(left)) = (
                    stack.pop().ok_or("missing right operand")?,
                    stack.pop().ok_or("missing left operand")?,
                ) else {
                    return Err(
                        "binary arithmetic requires integers (booleans do not coerce)".into(),
                    );
                };
                stats.arithmetic += 1;
                let out = match op {
                    Op::Sub => left.checked_sub(right).ok_or("integer overflow")?,
                    Op::Mul => left.checked_mul(right).ok_or("integer overflow")?,
                    Op::FloorDiv => py_floor_div(left, right)?,
                    Op::FloorMod => py_floor_mod(left, right)?,
                    Op::BitOr => left | right,
                    Op::BitAnd => left & right,
                    Op::BitXor => left ^ right,
                    Op::LShift => {
                        let sh = u32::try_from(right)
                            .ok()
                            .filter(|&n| n <= 62)
                            .ok_or("shift count out of range")?;
                        left.checked_shl(sh).ok_or("integer overflow")?
                    }
                    Op::RShift => {
                        let sh = u32::try_from(right)
                            .ok()
                            .filter(|&n| n <= 62)
                            .ok_or("shift count out of range")?;
                        left >> sh
                    }
                    _ => unreachable!(),
                };
                FactValue::Int(out)
            }
        };
        stack.push(value);
    }
    match stack.len() {
        1 if values.next().is_none() => Ok(stack.pop().unwrap()),
        _ => Err("invalid expression".into()),
    }
}

struct Verifier<'a> {
    catalog: &'a Catalog<'a>,
    restricted: &'a BTreeMap<String, &'static str>,
    visiting: BTreeSet<String>,
    checked_imports: BTreeSet<String>,
    used_selective: bool,
    facts: &'a mut BTreeMap<String, Fact>,
    cache: Option<&'a Store<'a>>,
    evidence: Vec<Excerpt>,
    remaining: usize,
    stats: &'a mut Stats,
}

pub fn inspect(
    catalog: &Catalog,
    restricted: &BTreeMap<String, &'static str>,
    symbol: &str,
    cache: Option<&Store>,
    facts: &mut BTreeMap<String, Fact>,
    stats: &mut Stats,
) -> Result<Response, String> {
    let (module, name) = symbol.rsplit_once('.').ok_or("expected module.name")?;
    let mut verifier = Verifier {
        catalog,
        restricted,
        visiting: BTreeSet::new(),
        checked_imports: BTreeSet::new(),
        used_selective: false,
        facts,
        cache,
        evidence: vec![],
        remaining: MAX_VISITS,
        stats,
    };
    match verifier.binding(module, name, usize::MAX, 0) {
        Ok(value) => Ok(Response::Verified {
            scope: if verifier.used_selective {
                value.selective_scope_label()
            } else {
                value.scope_label()
            },
            symbol: symbol.into(),
            value,
            evidence: verifier.evidence,
        }),
        Err(msg) if msg.starts_with("RESTRICTED:") => {
            let rest = &msg["RESTRICTED:".len()..];
            let (path, reason) = rest.split_once('|').unwrap_or((rest, "restricted_content"));
            Ok(Response::Restricted {
                path: path.to_owned(),
                reason: reason.to_owned(),
            })
        }
        Err(reason) => Err(reason),
    }
}

impl Verifier<'_> {
    fn visit(&mut self, depth: usize, count: usize) -> Result<(), String> {
        if depth > MAX_DEPTH || self.remaining < count {
            return Err("expression depth or traversal limit exceeded".into());
        }
        self.remaining -= count;
        Ok(())
    }

    fn restricted_for_module(&self, module: &str) -> Option<(&str, &'static str)> {
        for (rel, &reason) in self.restricted {
            if let Some((k, _)) = crate::workspace::module_key_from_rel(rel) {
                if k == module {
                    return Some((rel.as_str(), reason));
                }
            }
        }
        None
    }

    /// Verify every top-level module imported by `module` is present in the
    /// workspace, unrestricted, and proven free of import-time side effects.
    fn check_imports_pure(
        &mut self,
        module: &str,
        depth: usize,
        already_checked: Option<&str>,
    ) -> Result<(), String> {
        let Some(symbols) = self.catalog.get(module) else {
            return Err(format!("missing or excluded module: {module}"));
        };
        let imported: Vec<String> = symbols
            .analysis
            .imports_modules
            .iter()
            .filter(|imp| already_checked != Some(imp.as_str()))
            .cloned()
            .collect();
        for imp in imported {
            if !self.checked_imports.insert(imp.clone()) {
                continue;
            }
            self.visit(depth + 1, 1)?;
            if let Some((path, reason)) = self.restricted_for_module(&imp) {
                return Err(format!("RESTRICTED:{path}|{reason}"));
            }
            let imp_syms = self.catalog.get(imp.as_str()).ok_or_else(|| {
                format!("import side effect risk: missing or external module {imp}")
            })?;
            if !imp_syms.analysis.static_module && !imp_syms.analysis.selective_eligible {
                let why = imp_syms
                    .analysis
                    .abstain_reason
                    .as_deref()
                    .unwrap_or("non-static module");
                return Err(format!(
                    "import side effect risk in {} ({why})",
                    imp_syms.rel_path
                ));
            }
            if !imp_syms.analysis.static_module {
                self.used_selective = true;
            }
            self.check_imports_pure(&imp, depth + 1, None)?;
        }
        Ok(())
    }

    fn binding(
        &mut self,
        module: &str,
        name: &str,
        before: usize,
        depth: usize,
    ) -> Result<FactValue, String> {
        self.stats.io.binding_visits += 1;
        self.visit(depth, 1)?;
        let key = format!("{module}.{name}");
        if let Some((path, reason)) = self.restricted_for_module(module) {
            return Err(format!("RESTRICTED:{path}|{reason}"));
        }
        let symbols = self
            .catalog
            .get(module)
            .ok_or_else(|| format!("missing or excluded module: {module}"))?;
        if !symbols.analysis.static_module && !symbols.analysis.selective_eligible {
            let why = symbols
                .analysis
                .abstain_reason
                .as_deref()
                .unwrap_or("non-static module");
            if why == "expression depth or traversal limit exceeded" {
                return Err(why.to_owned());
            }
            return Err(format!(
                "unsupported or dynamic statement in {} ({why})",
                symbols.rel_path
            ));
        }
        if !symbols.analysis.static_module {
            self.used_selective = true;
        }
        if symbols.analysis.global_mutated.contains(name) {
            return Err(format!(
                "symbol may be mutated via global declaration: {key}"
            ));
        }
        let binding = symbols.unique(name)?;
        if self.visiting.contains(&key) {
            return Err(format!("dependency cycle at {key}"));
        }
        if binding.start >= before {
            return Err(format!("forward binding: {key}"));
        }
        if let Some(fact) = self.facts.get(&key) {
            return Ok(fact.memo.value.clone());
        }
        self.visiting.insert(key.clone());
        let mut inputs = vec![];
        let mut edges = vec![];
        let (role, program): (&str, &[Op]) = match &binding.kind {
            Kind::Import(other, target) => {
                inputs.push(self.binding(other, target, usize::MAX, depth + 1)?);
                self.checked_imports.insert(other.clone());
                self.check_imports_pure(module, depth, Some(other))?;
                if self.cache.is_some() {
                    edges.push(format!("{other}.{target}"));
                }
                ("import", &[Op::Input])
            }
            Kind::UnresolvedImport(reason) => return Err(reason.clone()),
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
                self.check_imports_pure(module, depth, None)?;
                ("assignment", &expr.program)
            }
            Kind::Definition => return Err("expected a static constant binding".into()),
        };

        let signature = if self.cache.is_some() {
            let input_tags: Vec<String> = inputs.iter().map(FactValue::to_storage_json).collect();
            blake3::hash(&serde_json::to_vec(&(role, program, &input_tags)).unwrap())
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
                memo: Memo {
                    signature,
                    value: value.clone(),
                },
                edges,
                needs_publish,
                module: module.into(),
            },
        );
        Ok(value)
    }
}
