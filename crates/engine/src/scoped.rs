//! Discover inputs from current analyses, never from the previous edge set.
use crate::reader::{Catalog, Kind, Symbols};
use crate::workspace::{module_key_from_rel, Inventory, SelectedFile, Snapshot};
use crate::{store, verifier::MAX_VISITS, Stats, Store};
use std::collections::{BTreeMap, BTreeSet};
use std::path::Path;
use std::sync::Arc;

#[allow(clippy::too_many_arguments)]
pub(super) fn index<'a>(
    target: &str,
    mut view: Inventory,
    snapshot: &'a mut Snapshot,
    restricted_out: &mut BTreeMap<String, &'static str>,
    touched: &mut BTreeSet<String>,
    cache: Option<&Store>,
    ro: &mut crate::LazyRo,
    memory: Option<&crate::memory::MemoryCache>,
    root: &Path,
    stats: &mut Stats,
) -> Result<Catalog<'a>, String> {
    let (module, name) = target.rsplit_once('.').ok_or("expected module.name")?;
    snapshot.restricted.extend(view.restricted.clone());
    restricted_out.extend(view.restricted.clone());
    let mut pending = vec![(module.to_owned(), Some(name.to_owned()))];
    let mut queued = BTreeSet::from([(module.to_owned(), Some(name.to_owned()))]);
    let mut analyses = BTreeMap::new();
    let mut parser = crate::parser()?;
    stats.changed_modules.clear();
    let mut remaining = MAX_VISITS;
    while let Some((module, opt_name)) = pending.pop() {
        remaining = remaining
            .checked_sub(1)
            .ok_or("dependency traversal limit exceeded")?;
        stats.io.discovery_visits += 1;
        if touched.insert(module.clone()) {
            let selected = view.selected(&module, stats)?;
            let bytes = match &selected {
                SelectedFile::Source { text, .. } => Some(text.as_str()),
                SelectedFile::Restricted { rel_path, reason } => {
                    snapshot.restricted.insert(rel_path.clone(), reason);
                    restricted_out.insert(rel_path.clone(), reason);
                    None
                }
                SelectedFile::Missing => None,
            };
            let digest = bytes.map(|s| stats.io.fingerprint(s));
            let previous = if let Some(store) = cache {
                stats.io.sql_selects += 1;
                store.digest(&module).map_err(store::error)?
            } else {
                None
            };
            if previous != digest {
                stats.changed_modules.push(module.clone());
                if let Some(store) = cache {
                    stats.io.invalidated += store
                        .invalidate(std::slice::from_ref(&module))
                        .map_err(store::error)?;
                }
            }
            if let (SelectedFile::Source { rel_path, text }, Some(digest)) = (selected, digest) {
                let is_pkg = module_key_from_rel(&rel_path).is_some_and(|(_, pkg)| pkg);
                let known_absent = cache.is_some() && previous.is_none();
                let analysis: Arc<crate::reader::Analysis> = crate::analyze(
                    &mut parser,
                    cache,
                    ro,
                    memory,
                    root,
                    stats,
                    &module,
                    is_pkg,
                    &digest,
                    &text,
                    known_absent,
                )?;
                snapshot.files.insert(module.clone(), (rel_path, text));
                analyses.insert(module.clone(), (digest, analysis));
            }
        }
        let Some((_, analysis)) = analyses.get(&module) else {
            continue;
        };
        if !analysis.static_module && !analysis.selective_eligible {
            continue;
        }
        // Pull every top-level imported module into `touched` so import-side-effect
        // checks and independent final validation cover them even when unused by `name`.
        for imp in &analysis.imports_modules {
            let imp_key = (imp.clone(), None);
            if queued.insert(imp_key.clone()) {
                if pending.len() >= remaining {
                    return Err("dependency traversal limit exceeded".into());
                }
                pending.push(imp_key);
            }
        }
        let Some(name) = opt_name else {
            continue;
        };
        let Some([binding]) = analysis.bindings.get(&name).map(Vec::as_slice) else {
            continue;
        };
        match &binding.kind {
            Kind::Import(other, target) => {
                let key = (other.clone(), Some(target.clone()));
                if queued.insert(key.clone()) {
                    if pending.len() >= remaining {
                        return Err("dependency traversal limit exceeded".into());
                    }
                    pending.push(key);
                }
            }
            Kind::Assignment(Ok(expr)) => {
                for (dep, _) in &expr.names {
                    let key = (module.clone(), Some(dep.clone()));
                    if queued.insert(key.clone()) {
                        if pending.len() >= remaining {
                            return Err("dependency traversal limit exceeded".into());
                        }
                        pending.push(key);
                    }
                }
            }
            _ => {}
        }
    }
    stats.changed_modules.sort();
    let mut catalog = Catalog::new();
    for (name, (rel_path, source)) in &snapshot.files {
        let (digest, analysis) = analyses.remove(name).ok_or("missing analysis")?;
        catalog.insert(
            name.as_str(),
            Symbols {
                rel_path: rel_path.as_str(),
                source,
                digest,
                analysis,
            },
        );
    }
    Ok(catalog)
}

pub(super) fn validate(
    root: &Path,
    large: bool,
    snapshot: &Snapshot,
    touched: &BTreeSet<String>,
    stats: &mut Stats,
) -> Result<bool, String> {
    let mut view = Inventory::open(root, large, &mut stats.io)?;
    for module in touched {
        let live = match view.selected(module, stats)? {
            SelectedFile::Source { rel_path, text } => Some((rel_path, text)),
            SelectedFile::Restricted { .. } | SelectedFile::Missing => None,
        };
        if live.as_ref() != snapshot.files.get(module) {
            return Ok(false);
        }
    }
    Ok(true)
}
