use crate::reader::{Catalog, Kind};
use crate::Response;
use std::collections::{BTreeMap, BTreeSet, VecDeque};

fn rank(module: &str, name: &str, query: &str) -> Option<u8> {
    if query == format!("{module}.{name}") {
        Some(0)
    } else if query == name {
        Some(1)
    } else if !query.contains('.')
        && name
            .to_ascii_lowercase()
            .contains(&query.to_ascii_lowercase())
    {
        Some(2)
    } else {
        None
    }
}

pub fn find(
    catalog: &Catalog,
    restricted: &BTreeMap<String, &'static str>,
    query: &str,
    depth: u8,
) -> Result<Response, String> {
    if depth > 8 {
        return Err("source depth limit exceeded".into());
    }
    let mut matches = Vec::new();
    for (&module, symbols) in catalog {
        for (name, bindings) in &symbols.analysis.bindings {
            let name = name.as_str();
            if let Some(score) = rank(module, name, query) {
                for binding in bindings {
                    // An imported alias is a reference. Prefer the definition for simple queries.
                    if score == 0 || !matches!(binding.kind, Kind::Import(..)) {
                        matches.push((score, module, name, binding.line));
                    }
                }
            }
        }
    }
    matches.sort_unstable();
    let Some(&(best, module, name, _)) = matches.first() else {
        // Never silently omit restricted files: surface paths and reason codes
        // only (never secret contents or hidden symbol names).
        if let Some((mod_part, _)) = query.rsplit_once('.') {
            for (rel, &reason) in restricted {
                if let Some((k, _)) = crate::workspace::module_key_from_rel(rel) {
                    if k == mod_part {
                        return Ok(Response::Restricted {
                            path: rel.clone(),
                            reason: reason.to_owned(),
                        });
                    }
                }
            }
        }
        if !restricted.is_empty() {
            let paths: Vec<String> = restricted.keys().take(5).cloned().collect();
            return Err(format!(
                "no matching symbol (restricted files omitted: {})",
                paths.join(", ")
            ));
        }
        return Err("no matching symbol".into());
    };
    if matches.get(1).is_some_and(|m| m.0 == best) {
        let candidates = matches
            .iter()
            .take_while(|m| m.0 == best)
            .map(|(_, m, n, line)| format!("{m}.{n} (line {line})"))
            .collect();
        return Ok(Response::Ambiguous { candidates });
    }
    let mut queue = VecDeque::from([(module.to_owned(), name.to_owned(), 0)]);
    let mut seen = BTreeSet::new();
    let mut excerpts = Vec::new();
    let mut omitted = BTreeSet::new();
    for (rel, reason) in restricted {
        omitted.insert(format!("{rel}: restricted ({reason})"));
    }
    let mut remaining: usize = 50_000;
    while let Some((module, name, level)) = queue.pop_front() {
        let key = format!("{module}.{name}");
        if !seen.insert(key.clone()) {
            continue;
        }
        let Some(symbols) = catalog.get(module.as_str()) else {
            omitted.insert(format!("{key}: missing or excluded module"));
            continue;
        };
        let Ok(binding) = symbols.unique(&name) else {
            omitted.insert(format!("{key}: missing or ambiguous binding"));
            continue;
        };
        let role = if level == 0 { "target" } else { "call_hint" };
        excerpts.push(symbols.excerpt(&module, &name, binding, role)?);
        remaining = remaining
            .checked_sub(binding.visits)
            .ok_or("source traversal limit exceeded")?;
        for callee in &binding.calls {
            let (other, target) = match symbols.unique(callee).map(|b| &b.kind) {
                Ok(Kind::Import(other, target)) => (other.to_owned(), target.to_owned()),
                Ok(Kind::Definition) => (module.clone(), callee.clone()),
                _ => {
                    omitted.insert(format!("{callee}: unresolved call"));
                    continue;
                }
            };
            if level < depth {
                queue.push_back((other, target, level + 1));
            } else {
                omitted.insert(format!("{other}.{target}: depth limit"));
            }
        }
    }
    Ok(Response::Source {
        excerpts,
        omitted: omitted.into_iter().collect(),
    })
}
