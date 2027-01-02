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
    #[serde(default)]
    pub selective_eligible: bool,
    #[serde(default)]
    pub abstain_reason: Option<String>,
    #[serde(default)]
    pub global_mutated: BTreeSet<String>,
    #[serde(default)]
    pub imports_modules: BTreeSet<String>,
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

// Check full RHS subtree for non-ASCII identifiers, disallowed dynamic nodes,
// and disallowed operators (so `1 / 0` or `2 ** 8` cannot pass static_module).
fn static_rhs(source: &str, node: Node) -> bool {
    let mut cursor = node.walk();
    loop {
        let current = cursor.node();
        if current.kind() == "identifier" && !identifier(text(source, current)) {
            return false;
        }
        if current.kind() == "binary_operator" {
            let Some(op) = current.child_by_field_name("operator") else {
                return false;
            };
            if !matches!(
                text(source, op),
                "+" | "-" | "*" | "//" | "%" | "|" | "&" | "^" | "<<" | ">>"
            ) {
                return false;
            }
        }
        if current.kind() == "unary_operator" {
            let Some(op) = current.child_by_field_name("operator") else {
                return false;
            };
            if !matches!(text(source, op), "+" | "-" | "~") {
                return false;
            }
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

const MAX_AST_SCAN_VISITS: usize = 200_000;
const MAX_CLASS_NESTING: usize = 4;

fn is_dynamic_hazard_ident(name: &str) -> bool {
    matches!(
        name,
        "exec"
            | "eval"
            | "globals"
            | "locals"
            | "vars"
            | "setattr"
            | "delattr"
            | "__import__"
            | "breakpoint"
    )
}

fn is_bare_ident_use(node: Node) -> bool {
    let Some(parent) = node.parent() else {
        return true;
    };
    if parent.kind() == "attribute" && parent.child_by_field_name("attribute") == Some(node) {
        return false;
    }
    if parent.kind() == "keyword_argument" && parent.child_by_field_name("name") == Some(node) {
        return false;
    }
    if matches!(parent.kind(), "function_definition" | "class_definition")
        && parent.child_by_field_name("name") == Some(node)
    {
        return false;
    }
    true
}

/// Whole-module conservative scan for dynamic namespace hazards, non-ASCII
/// identifiers, wildcard imports, and `global` targets.
fn scan_module_hazards(source: &str, root: Node) -> (Option<String>, BTreeSet<String>) {
    let mut global_mutated = BTreeSet::new();
    let mut visits = 0usize;
    let mut cursor = root.walk();
    loop {
        visits += 1;
        if visits > MAX_AST_SCAN_VISITS {
            return (Some("ast_visit_limit_exceeded".into()), global_mutated);
        }
        let node = cursor.node();
        match node.kind() {
            "wildcard_import" => {
                return (Some("wildcard_import".into()), global_mutated);
            }
            "global_statement" => {
                for child in node.named_children(&mut node.walk()) {
                    if child.kind() == "identifier" {
                        global_mutated.insert(text(source, child).to_owned());
                    }
                }
            }
            "identifier" => {
                let name = text(source, node);
                if !identifier(name) {
                    return (Some("non_ascii_identifier".into()), global_mutated);
                }
                if is_bare_ident_use(node) && is_dynamic_hazard_ident(name) {
                    return (
                        Some(format!("dynamic_namespace_hazard:{name}")),
                        global_mutated,
                    );
                }
            }
            "call" => {
                if let Some(func) = node.child_by_field_name("function") {
                    if func.kind() == "identifier" && text(source, func) == "compile" {
                        return (
                            Some("dynamic_namespace_hazard:compile".into()),
                            global_mutated,
                        );
                    }
                }
            }
            "attribute" => {
                let attr_text = text(source, node);
                if attr_text == "sys.modules" {
                    return (
                        Some("dynamic_namespace_hazard:sys.modules".into()),
                        global_mutated,
                    );
                }
            }
            _ => {}
        }
        if cursor.goto_first_child() {
            continue;
        }
        while !cursor.goto_next_sibling() {
            if !cursor.goto_parent() {
                return (None, global_mutated);
            }
        }
    }
}

/// True when an expression contains only total, side-effect-free literals and
/// immutable/mutable literal containers (no calls, division, comprehensions,
/// attribute lookups, walrus, or f-string interpolations).
fn pure_const_sibling(source: &str, node: Node) -> bool {
    let mut stack = vec![(node, 0usize)];
    let mut visits = 0usize;
    while let Some((cur, depth)) = stack.pop() {
        visits += 1;
        if depth > 32 || visits > 4096 {
            return false;
        }
        match cur.kind() {
            "integer" | "float" | "true" | "false" | "none" | "comment" | "string_start"
            | "string_content" | "string_end" | "escape_sequence" => {}
            "string" => {
                let raw = text(source, cur);
                let prefix = raw
                    .bytes()
                    .take_while(|b| b.is_ascii_alphabetic())
                    .map(|b| b.to_ascii_lowercase())
                    .collect::<Vec<_>>();
                if prefix.contains(&b'f') {
                    return false;
                }
                for child in cur.named_children(&mut cur.walk()) {
                    if child.kind() == "interpolation" {
                        return false;
                    }
                }
            }
            "unary_operator" => {
                let Some(op) = cur.child_by_field_name("operator") else {
                    return false;
                };
                if !matches!(text(source, op), "+" | "-" | "~") {
                    return false;
                }
                let Some(arg) = cur.child_by_field_name("argument") else {
                    return false;
                };
                if !matches!(arg.kind(), "integer" | "float") {
                    return false;
                }
            }
            "parenthesized_expression" | "tuple" | "list" | "set" => {
                for child in cur.named_children(&mut cur.walk()) {
                    if !child.is_extra() {
                        stack.push((child, depth + 1));
                    }
                }
            }
            "dictionary" => {
                for child in cur.named_children(&mut cur.walk()) {
                    if child.is_extra() {
                        continue;
                    }
                    if child.kind() != "pair" {
                        return false;
                    }
                    let (Some(k), Some(v)) = (
                        child.child_by_field_name("key"),
                        child.child_by_field_name("value"),
                    ) else {
                        return false;
                    };
                    if !matches!(
                        k.kind(),
                        "integer" | "float" | "true" | "false" | "none" | "string"
                    ) {
                        return false;
                    }
                    stack.push((k, depth + 1));
                    stack.push((v, depth + 1));
                }
            }
            _ => return false,
        }
    }
    true
}

/// Check that a function's import-time signature (defaults & annotations) does
/// not execute calls, walrus expressions, lambdas, or dynamic lookups.
fn pure_def_signature(source: &str, def_node: Node) -> bool {
    let mut parts = Vec::new();
    if let Some(params) = def_node.child_by_field_name("parameters") {
        parts.push(params);
    }
    if let Some(ret) = def_node.child_by_field_name("return_type") {
        parts.push(ret);
    }
    for root in parts {
        let mut cursor = root.walk();
        let mut visits = 0usize;
        loop {
            visits += 1;
            if visits > 4096 {
                return false;
            }
            let cur = cursor.node();
            if matches!(
                cur.kind(),
                "call"
                    | "named_expression"
                    | "lambda"
                    | "await"
                    | "yield"
                    | "list_comprehension"
                    | "dictionary_comprehension"
                    | "set_comprehension"
                    | "generator_expression"
                    | "interpolation"
                    | "subscript"
            ) {
                return false;
            }
            if cur.kind() == "default_parameter" || cur.kind() == "typed_default_parameter" {
                if let Some(val) = cur.child_by_field_name("value") {
                    if !pure_const_sibling(source, val) && !matches!(val.kind(), "identifier") {
                        // Also allow simple module-level names and pure constant expressions.
                        if val.kind() != "binary_operator" || !static_rhs(source, val) {
                            return false;
                        }
                    }
                }
            }
            if cursor.goto_first_child() {
                continue;
            }
            while !cursor.goto_next_sibling() {
                if !cursor.goto_parent() {
                    break;
                }
            }
            if cursor.node() == root {
                break;
            }
        }
    }
    true
}

/// Check that a `class` executes zero side effects at import time:
/// no decorators, no metaclasses/keywords, zero bases or bare `object` base,
/// and body statements restricted to docstrings, `pass`, pure literal/const
/// attributes, pure undecorated methods, and bounded nested pure classes.
/// Returns `Ok(uses_object_base)` or `Err(reason)`.
fn pure_class_body(source: &str, cls_node: Node, depth: usize) -> Result<bool, &'static str> {
    if depth > MAX_CLASS_NESTING {
        return Err("class_nesting_limit");
    }
    let mut uses_object_base = false;
    if let Some(bases) = cls_node.child_by_field_name("superclasses") {
        let named: Vec<Node> = bases
            .named_children(&mut bases.walk())
            .filter(|n| !n.is_extra())
            .collect();
        match named.as_slice() {
            [] => {}
            [single] if single.kind() == "identifier" && text(source, *single) == "object" => {
                uses_object_base = true;
            }
            _ => return Err("class_base_or_metaclass"),
        }
    }
    let Some(body) = cls_node.child_by_field_name("body") else {
        return Err("class_body_missing");
    };
    for stmt in body.named_children(&mut body.walk()) {
        if stmt.is_extra() {
            continue;
        }
        match stmt.kind() {
            "pass_statement" => {}
            "expression_statement" if is_bare_string_stmt(stmt) => {}
            "expression_statement"
                if stmt
                    .named_child(0)
                    .is_some_and(|n| n.kind() == "assignment") =>
            {
                let assign = stmt.named_child(0).unwrap();
                let Ok(left) = field(assign, "left") else {
                    return Err("class_body_side_effect");
                };
                if left.kind() != "identifier" || !identifier(text(source, left)) {
                    return Err("class_body_side_effect");
                }
                if let Some(rhs) = assign.child_by_field_name("right") {
                    if !pure_const_sibling(source, rhs) && !static_rhs(source, rhs) {
                        return Err("class_body_side_effect");
                    }
                }
            }
            "function_definition" => {
                if !pure_def_signature(source, stmt) {
                    return Err("def_signature_side_effect");
                }
            }
            "class_definition" => {
                if pure_class_body(source, stmt, depth + 1)? {
                    uses_object_base = true;
                }
            }
            _ => return Err("class_body_side_effect"),
        }
    }
    Ok(uses_object_base)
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
        let (hazard, global_mutated) = scan_module_hazards(source, root);
        let mut analysis = Self {
            bindings: BTreeMap::new(),
            static_module: hazard.is_none() && global_mutated.is_empty(),
            selective_eligible: false,
            abstain_reason: hazard,
            global_mutated,
            imports_modules: BTreeSet::new(),
        };
        let mut seen_code = false;
        let mut uses_object_base = false;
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
            uses_object_base |= analysis.record(module_key, is_package, source, node)?;
        }
        if uses_object_base && analysis.bindings.contains_key("object") {
            analysis.disqualify("shadowed_object_base");
        }
        if analysis.abstain_reason.is_some() {
            analysis.static_module = false;
            analysis.selective_eligible = false;
        } else if !analysis.static_module {
            analysis.selective_eligible = true;
        }
        Ok(analysis)
    }

    fn disqualify(&mut self, reason: impl Into<String>) {
        self.static_module = false;
        if self.abstain_reason.is_none() {
            self.abstain_reason = Some(reason.into());
        }
    }

    fn record(
        &mut self,
        module_key: &str,
        is_package: bool,
        source: &str,
        node: Node,
    ) -> Result<bool, String> {
        let mut uses_object_base = false;
        let (name, kind) = match node.kind() {
            "function_definition" => {
                if !pure_def_signature(source, node) {
                    self.disqualify("def_signature_side_effect");
                }
                (text(source, field(node, "name")?), Kind::Definition)
            }
            "class_definition" => {
                self.static_module = false;
                match pure_class_body(source, node, 0) {
                    Ok(used_obj) => uses_object_base = used_obj,
                    Err(reason) => self.disqualify(reason),
                }
                (text(source, field(node, "name")?), Kind::Definition)
            }
            "decorated_definition" => {
                self.disqualify("decorated_definition");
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
                    self.disqualify("complex_assignment_target");
                    return Ok(false);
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
                    self.disqualify("complex_type_annotation");
                }
                let Some(rhs) = assignment.child_by_field_name("right") else {
                    // Pure type annotation declaration (`X: int`), no runtime binding value.
                    return Ok(false);
                };
                let left_name = text(source, left);
                let compiled = Expression::compile(source, rhs);
                if !binding_name(left_name) {
                    self.disqualify("invalid_binding_name");
                } else if !static_rhs(source, rhs) {
                    if pure_const_sibling(source, rhs) {
                        self.static_module = false;
                    } else {
                        self.disqualify("non_static_assignment");
                    }
                } else if let Err(err) = &compiled {
                    if pure_const_sibling(source, rhs) {
                        // Provably side-effect-free unsupported literal/container sibling
                        // (e.g. `b'hi'` or valid Python int > i64).
                        self.static_module = false;
                    } else {
                        self.disqualify(err.clone());
                    }
                }
                (left_name, Kind::Assignment(compiled))
            }
            "import_from_statement" => {
                let raw_module = text(source, field(node, "module_name")?);
                let items: Vec<Node> = node
                    .children_by_field_name("name", &mut node.walk())
                    .collect();
                if items.is_empty() {
                    self.disqualify("wildcard_or_empty_import");
                    return Ok(false);
                }
                let resolved = resolve_import_module(module_key, is_package, raw_module);
                match &resolved {
                    Ok(target_mod) => {
                        self.imports_modules.insert(target_mod.clone());
                    }
                    Err(_) => {
                        self.disqualify("unresolved_import");
                    }
                }
                if items.len() > 1 {
                    // Multi-name import: selectively permitted only if target module is proven side-effect-free.
                    self.static_module = false;
                }
                let (calls, visits) = calls(source, node);
                for item in items {
                    let (target, local) = if item.kind() == "aliased_import" {
                        (
                            text(source, field(item, "name")?),
                            text(source, field(item, "alias")?),
                        )
                    } else if matches!(item.kind(), "identifier" | "dotted_name") {
                        (text(source, item), text(source, item))
                    } else {
                        self.disqualify("wildcard_or_invalid_import");
                        continue;
                    };
                    if !identifier(target) || !binding_name(local) {
                        self.disqualify("invalid_import_name");
                    }
                    let kind = match &resolved {
                        Ok(target_mod) => Kind::Import(target_mod.clone(), target.into()),
                        Err(reason) => Kind::UnresolvedImport(reason.clone()),
                    };
                    self.bindings
                        .entry(local.into())
                        .or_default()
                        .push(Binding {
                            kind,
                            calls: calls.clone(),
                            visits,
                            start: node.start_byte(),
                            end: node.end_byte(),
                            line: node.start_position().row + 1,
                            end_line: node.end_position().row + 1,
                        });
                }
                return Ok(false);
            }
            "import_statement" => {
                // `import mod` may have import-time side effects; admit selectively only
                // if every imported module is present in-workspace and side-effect-free.
                self.static_module = false;
                let items: Vec<Node> = node
                    .children_by_field_name("name", &mut node.walk())
                    .collect();
                if items.is_empty() {
                    self.disqualify("empty_import_statement");
                    return Ok(false);
                }
                for item in items {
                    let mod_node = if item.kind() == "aliased_import" {
                        let Ok(n) = field(item, "name") else {
                            self.disqualify("invalid_import_name");
                            continue;
                        };
                        n
                    } else {
                        item
                    };
                    let mod_name = text(source, mod_node);
                    if mod_name.is_empty() || !mod_name.split('.').all(identifier) {
                        self.disqualify("invalid_import_name");
                    } else {
                        self.imports_modules.insert(mod_name.to_owned());
                    }
                }
                return Ok(false);
            }
            other => {
                self.disqualify(format!("top_level_{other}"));
                return Ok(false);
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
        Ok(uses_object_base)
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
