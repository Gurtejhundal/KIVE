use crate::verifier::Expression;
use crate::workspace::identifier;
use crate::Excerpt;
use kive_contracts::Evidence;
use serde::{Deserialize, Serialize};
use std::collections::{BTreeMap, BTreeSet};
use std::sync::Arc;
use tree_sitter::{Node, Parser};

#[derive(Serialize, Deserialize)]
pub enum Kind {
    Assignment(Result<Expression, String>),
    Import(String, String),
    Definition,
}

#[derive(Serialize, Deserialize)]
pub struct Binding {
    pub start: usize,
    pub end: usize,
    pub line: usize,
    pub end_line: usize,
    pub kind: Kind,
    pub calls: BTreeSet<String>,
    pub visits: usize,
}

#[derive(Serialize, Deserialize)]
pub struct Analysis {
    pub bindings: BTreeMap<String, Vec<Binding>>,
    pub static_module: bool,
}

pub struct Symbols<'a> {
    pub source: &'a str,
    pub digest: String,
    pub analysis: Arc<Analysis>,
}
pub type Catalog<'a> = BTreeMap<&'a str, Symbols<'a>>;

pub fn text<'a>(source: &'a str, node: Node) -> &'a str {
    &source[node.byte_range()]
}

pub fn field<'a>(node: Node<'a>, name: &str) -> Result<Node<'a>, String> {
    node.child_by_field_name(name)
        .ok_or_else(|| "unsupported syntax".into())
}

// Check the full subtree, including unrelated assignments. For example,
// OTHER = (MINUTES := 45) can change a binding used by the requested fact.
// Python normalizes identifiers before binding them. Comparing raw non-ASCII
// spellings could hide a rebind of an ASCII name. Keep the whole participating
// module inside the flat policy, without filtering comment or string bytes.
fn binding_name(name: &str) -> bool {
    identifier(name) && name != "__debug__"
}

fn static_rhs(source: &str, node: Node) -> bool {
    let mut cursor = node.walk();
    loop {
        let current = cursor.node();
        if current.kind() == "identifier" && !identifier(text(source, current)) {
            return false;
        }
        if current.is_named()
            && !matches!(
                current.kind(),
                "integer"
                    | "identifier"
                    | "binary_operator"
                    | "parenthesized_expression"
                    | "string"
                    | "string_start"
                    | "string_content"
                    | "string_end"
                    | "escape_sequence"
                    | "comment"
            )
        {
            return false;
        }
        if cursor.goto_first_child() {
            continue;
        }
        while !cursor.goto_next_sibling() {
            if !cursor.goto_parent() {
                return true;
            }
        }
    }
}

// Only direct calls by name are candidates. Dynamic dispatch and local shadowing
// are why every expanded excerpt is explicitly labelled as a hint.
fn calls(source: &str, node: Node) -> (BTreeSet<String>, usize) {
    let mut visits = 0;
    let mut names = BTreeSet::new();
    let mut cursor = node.walk();
    loop {
        visits += 1;
        if visits > 50_000 {
            return (names, visits);
        }
        if let Some(callee) = cursor.node().child_by_field_name("function") {
            if callee.kind() == "identifier" {
                names.insert(text(source, callee).to_owned());
            } else {
                names.insert("<dynamic>".to_owned());
            }
        }
        if cursor.goto_first_child() {
            continue;
        }
        while !cursor.goto_next_sibling() {
            if !cursor.goto_parent() {
                return (names, visits);
            }
        }
    }
}

impl Analysis {
    pub fn parse(parser: &mut Parser, name: &str, source: &str) -> Result<Self, String> {
        let tree = parser.parse(source, None).ok_or("parse cancelled")?;
        if tree.root_node().has_error() || source.contains('\0') {
            return Err(format!("invalid syntax in {name}.py"));
        }
        let root = tree.root_node();
        let mut analysis = Self {
            bindings: BTreeMap::new(),
            static_module: true,
        };
        for node in root.named_children(&mut root.walk()) {
            if node.is_extra() {
                continue;
            }
            if node.start_position().column != 0 {
                return Err(format!(
                    "unsupported indentation or compound line in {name}.py"
                ));
            }
            analysis.record(source, node)?;
        }
        Ok(analysis)
    }

    fn record(&mut self, source: &str, node: Node) -> Result<(), String> {
        let (name, kind) = match node.kind() {
            "function_definition" | "class_definition" | "decorated_definition" => {
                self.static_module = false;
                let definition = node.child_by_field_name("definition").unwrap_or(node);
                (text(source, field(definition, "name")?), Kind::Definition)
            }
            "expression_statement"
                if node
                    .named_child(0)
                    .is_some_and(|n| n.kind() == "assignment") =>
            {
                let assignment = node.named_child(0).unwrap();
                let left = field(assignment, "left")?;
                if left.kind() != "identifier" || assignment.child_by_field_name("type").is_some() {
                    self.static_module = false;
                    return Ok(());
                }
                let rhs = field(assignment, "right")?;
                if !binding_name(text(source, left)) || !static_rhs(source, rhs) {
                    self.static_module = false;
                }
                (
                    text(source, left),
                    Kind::Assignment(Expression::compile(source, rhs)),
                )
            }
            "import_from_statement" => {
                let module = text(source, field(node, "module_name")?);
                let Some(import) = node.child_by_field_name("name") else {
                    self.static_module = false;
                    return Ok(());
                };
                let (target, local) = if import.kind() == "aliased_import" {
                    (
                        text(source, field(import, "name")?),
                        text(source, field(import, "alias")?),
                    )
                } else {
                    (text(source, import), text(source, import))
                };
                if node.named_child_count() != 2
                    || !identifier(module)
                    || !identifier(target)
                    || !binding_name(local)
                {
                    self.static_module = false;
                    return Ok(());
                }
                (local, Kind::Import(module.into(), target.into()))
            }
            _ => {
                self.static_module = false;
                return Ok(());
            }
        };

        let (calls, visits) = calls(source, node);
        self.bindings.entry(name.into()).or_default().push(Binding {
            kind,
            calls,
            visits,
            start: node.start_byte(),
            end: node.end_byte(),
            line: node.start_position().row + 1,
            end_line: node.end_position().row + 1,
        });
        Ok(())
    }
}
impl Symbols<'_> {
    pub fn unique(&self, name: &str) -> Result<&Binding, String> {
        match self.analysis.bindings.get(name).map(Vec::as_slice) {
            Some([binding]) => Ok(binding),
            Some(_) => Err(format!("ambiguous binding: {name}")),
            None => Err(format!("missing binding: {name}")),
        }
    }

    pub fn excerpt(
        &self,
        module: &str,
        name: &str,
        binding: &Binding,
        role: &'static str,
    ) -> Result<Excerpt, String> {
        let source = self
            .source
            .get(binding.start..binding.end)
            .ok_or("invalid evidence range")?;
        Ok(Excerpt {
            symbol: format!("{module}.{name}"),
            role,
            location: Evidence {
                relative_path: format!("{module}.py"),
                line: binding.line,
                digest: self.digest.clone(),
            },
            end_line: binding.end_line,
            start_byte: binding.start,
            end_byte: binding.end,
            source: source.to_owned(),
        })
    }
}
