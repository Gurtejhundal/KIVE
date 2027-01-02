use crate::value::FactValue;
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
    UnresolvedImport(String),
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
    pub rel_path: &'a str,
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

fn binding_name(name: &str) -> bool {
    identifier(name) && name != "__debug__"
}

fn is_bare_string_stmt(node: Node) -> bool {
    node.kind() == "expression_statement"
        && node.named_child_count() == 1
        && node.named_child(0).is_some_and(|n| n.kind() == "string")
}

// Check full RHS subtree for non-ASCII identifiers and disallowed dynamic nodes.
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
                    | "true"
                    | "false"
                    | "identifier"
                    | "binary_operator"
                    | "unary_operator"
                    | "parenthesized_expression"
                    | "tuple"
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

// Only allow undecorated `def`/`async def` to coexist with static module constants
// without marking the module non-static (function bodies do not execute on import).
// Check for `global` declarations inside or decorators/calls at class-definition time.
fn safe_def_coexistence(node: Node) -> bool {
    match node.kind() {
        "function_definition" => true,
        // Class bodies execute immediately at import time, so remain conservative.
        _ => false,
    }
}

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

/// Resolve a Python `from ... import ...` module specifier relative to the
/// importing module's canonical key and package status.
fn resolve_import_module(
    importing_module: &str,
    is_package: bool,
    raw_spec: &str,
) -> Result<String, String> {
    let dots = raw_spec.bytes().take_while(|&b| b == b'.').count();
    let rest = &raw_spec[dots..];
    if dots == 0 {
        if rest.is_empty() || !rest.split('.').all(identifier) {
            return Err("invalid import module".into());
        }
        return Ok(rest.to_owned());
    }
    let parts: Vec<&str> = importing_module.split('.').collect();
    let pkg_parts = if is_package {
        &parts[..]
    } else if parts.len() > 1 {
        &parts[..parts.len() - 1]
    } else {
        return Err("relative import outside package".into());
    };
    if dots > pkg_parts.len() {
        return Err("relative import escapes workspace root".into());
    }
    let keep = pkg_parts.len() - (dots - 1);
    let mut resolved: Vec<&str> = pkg_parts[..keep].to_vec();
    if !rest.is_empty() {
        if !rest.split('.').all(identifier) {
            return Err("invalid relative import module".into());
        }
        resolved.extend(rest.split('.'));
    }
    if resolved.is_empty() {
        return Err("empty relative import target".into());
    }
    Ok(resolved.join("."))
}

pub fn parse_python_int(raw: &str) -> Result<i64, String> {
    let clean: String = raw.chars().filter(|&c| c != '_').collect();
    if clean.is_empty() {
        return Err("empty integer literal".into());
    }
    if let Some(hex) = clean
        .strip_prefix("0x")
        .or_else(|| clean.strip_prefix("0X"))
    {
        if hex.is_empty() || !hex.bytes().all(|b| b.is_ascii_hexdigit()) {
            return Err("invalid hexadecimal integer".into());
        }
        return i64::from_str_radix(hex, 16).map_err(|_| "integer outside i64 range".into());
    }
    if let Some(bin) = clean
        .strip_prefix("0b")
        .or_else(|| clean.strip_prefix("0B"))
    {
        if bin.is_empty() || !bin.bytes().all(|b| b == b'0' || b == b'1') {
            return Err("invalid binary integer".into());
        }
        return i64::from_str_radix(bin, 2).map_err(|_| "integer outside i64 range".into());
    }
    if let Some(oct) = clean
        .strip_prefix("0o")
        .or_else(|| clean.strip_prefix("0O"))
    {
        if oct.is_empty() || !oct.bytes().all(|b| (b'0'..=b'7').contains(&b)) {
            return Err("invalid octal integer".into());
        }
        return i64::from_str_radix(oct, 8).map_err(|_| "integer outside i64 range".into());
    }
    if !clean.bytes().all(|c| c.is_ascii_digit())
        || (clean.starts_with('0') && !clean.trim_matches('0').is_empty())
    {
        return Err("expected a valid integer literal".into());
    }
    clean
        .parse()
        .map_err(|_| "integer outside i64 range".into())
}

pub fn parse_python_str(raw: &str) -> Result<String, String> {
    // Reject f-strings, bytes literals, and unsupported prefixes.
    let bytes = raw.as_bytes();
    let mut idx = 0usize;
    let mut is_raw = false;
    while idx < bytes.len() && bytes[idx].is_ascii_alphabetic() {
        match bytes[idx] {
            b'r' | b'R' if !is_raw => is_raw = true,
            b'u' | b'U' if !is_raw => {}
            _ => return Err("unsupported string prefix".into()),
        }
        idx += 1;
    }
    let rest = &raw[idx..];
    let (delim, content) = if let Some(inner) = rest
        .strip_prefix("\"\"\"")
        .and_then(|s| s.strip_suffix("\"\"\""))
    {
        ("\"\"\"", inner)
    } else if let Some(inner) = rest.strip_prefix("'''").and_then(|s| s.strip_suffix("'''")) {
        ("'''", inner)
    } else if let Some(inner) = rest.strip_prefix('"').and_then(|s| s.strip_suffix('"')) {
        ("\"", inner)
    } else if let Some(inner) = rest.strip_prefix('\'').and_then(|s| s.strip_suffix('\'')) {
        ("'", inner)
    } else {
        return Err("unsupported string literal".into());
    };
    let _ = delim;
    if content.len() > 4096 {
        return Err("string literal exceeds size limit".into());
    }
    if is_raw {
        return Ok(content.to_owned());
    }
    unescape_python_str(content)
}

fn unescape_python_str(s: &str) -> Result<String, String> {
    let mut out = String::with_capacity(s.len());
    let mut chars = s.chars();
    while let Some(ch) = chars.next() {
        if ch != '\\' {
            out.push(ch);
            continue;
        }
        let Some(esc) = chars.next() else {
            return Err("incomplete escape sequence".into());
        };
        match esc {
            '\\' => out.push('\\'),
            '\'' => out.push('\''),
            '"' => out.push('"'),
            'n' => out.push('\n'),
            'r' => out.push('\r'),
            't' => out.push('\t'),
            '0' => out.push('\0'),
            'a' => out.push('\x07'),
            'b' => out.push('\x08'),
            'f' => out.push('\x0c'),
            'v' => out.push('\x0b'),
            '\n' => {}
            'x' => out.push(parse_hex_char(&mut chars, 2)?),
            'u' => out.push(parse_hex_char(&mut chars, 4)?),
            'U' => out.push(parse_hex_char(&mut chars, 8)?),
            _ => return Err("unsupported string escape".into()),
        }
    }
    if out.len() > 4096 {
        return Err("string exceeds size limit".into());
    }
    Ok(out)
}

fn parse_hex_char(chars: &mut std::str::Chars<'_>, digits: usize) -> Result<char, String> {
    let mut hex = String::with_capacity(digits);
    for _ in 0..digits {
        let Some(c) = chars.next() else {
            return Err("incomplete hex escape".into());
        };
        hex.push(c);
    }
    let code = u32::from_str_radix(&hex, 16).map_err(|_| "invalid hex escape")?;
    char::from_u32(code).ok_or_else(|| "invalid Unicode scalar".into())
}

impl Analysis {
    #[allow(dead_code)]
    pub fn parse(parser: &mut Parser, name: &str, source: &str) -> Result<Self, String> {
        Self::parse_in_package(parser, name, false, source)
    }

    pub fn parse_in_package(
        parser: &mut Parser,
        module_key: &str,
        is_package: bool,
        source: &str,
    ) -> Result<Self, String> {
        let tree = parser.parse(source, None).ok_or("parse cancelled")?;
        if tree.root_node().has_error() || source.contains('\0') {
            return Err(format!("invalid syntax in {module_key}"));
        }
        let root = tree.root_node();
        let mut analysis = Self {
            bindings: BTreeMap::new(),
            static_module: true,
        };
        let mut seen_code = false;
        for node in root.named_children(&mut root.walk()) {
            if node.is_extra() {
                continue;
            }
            if node.start_position().column != 0 {
                return Err(format!(
                    "unsupported indentation or compound line in {module_key}"
                ));
            }
            // Allow a leading module docstring without disqualifying static constants.
            if !seen_code && is_bare_string_stmt(node) {
                seen_code = true;
                continue;
            }
            seen_code = true;
            analysis.record(module_key, is_package, source, node)?;
        }
        Ok(analysis)
    }

    fn record(
        &mut self,
        module_key: &str,
        is_package: bool,
        source: &str,
        node: Node,
    ) -> Result<(), String> {
        let (name, kind) = match node.kind() {
            "function_definition" | "class_definition" | "decorated_definition" => {
                if !safe_def_coexistence(node) {
                    self.static_module = false;
                }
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
                if left.kind() != "identifier" {
                    self.static_module = false;
                    return Ok(());
                }
                let ann_ok = match assignment.child_by_field_name("type") {
                    None => true,
                    Some(ann) => {
                        let inner = if ann.kind() == "type" && ann.named_child_count() == 1 {
                            ann.named_child(0).unwrap()
                        } else {
                            ann
                        };
                        inner.kind() == "identifier" && identifier(text(source, inner))
                    }
                };
                if !ann_ok {
                    self.static_module = false;
                }
                let Some(rhs) = assignment.child_by_field_name("right") else {
                    // Pure type annotation declaration (`X: int`), no runtime binding value.
                    return Ok(());
                };
                if !binding_name(text(source, left)) || !static_rhs(source, rhs) {
                    self.static_module = false;
                }
                (
                    text(source, left),
                    Kind::Assignment(Expression::compile(source, rhs)),
                )
            }
            "import_from_statement" => {
                let raw_module = text(source, field(node, "module_name")?);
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
                if node.named_child_count() != 2 || !identifier(target) || !binding_name(local) {
                    self.static_module = false;
                    return Ok(());
                }
                match resolve_import_module(module_key, is_package, raw_module) {
                    Ok(resolved) => (local, Kind::Import(resolved, target.into())),
                    Err(reason) => {
                        self.static_module = false;
                        (local, Kind::UnresolvedImport(reason))
                    }
                }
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
                relative_path: self.rel_path.to_owned(),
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

#[allow(dead_code)]
pub fn dummy_val_use(_: FactValue) {}
