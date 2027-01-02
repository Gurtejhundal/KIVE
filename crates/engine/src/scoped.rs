//! Discover inputs from current analyses, never from the previous edge set.
use crate::reader::{Catalog, Kind, Symbols};
use crate::workspace::{Inventory, Snapshot};
use crate::{store, verifier::MAX_VISITS, Stats, Store};
use std::collections::{BTreeMap, BTreeSet};
use std::path::Path;
use std::sync::Arc;

#[allow(clippy::too_many_arguments)]
pub(super) fn index<'a>(
    target: &str,
    mut view: Inventory,
    snapshot: &'a mut Snapshot,
    touched: &mut BTreeSet<String>,
    cache: Option<&Store>,
    ro: &mut crate::LazyRo,
    memory: Option<&crate::memory::MemoryCache>,
    root: &Path,
    stats: &mut Stats,
) -> Result<Catalog<'a>, String> {
    let (module, name) = target.split_once('.').ok_or("expected module.name")?;
    let mut pending = vec![(module.to_owned(), name.to_owned())];
    let mut queued = BTreeSet::from([(module.to_owned(), name.to_owned())]);
    let mut analyses = BTreeMap::new();
    let mut parser = crate::parser()?;
    stats.changed_modules.clear();
    let mut remaining = MAX_VISITS;
    while let Some((module, name)) = pending.pop() {
        remaining = remaining
            .checked_sub(1)
            .ok_or("dependency traversal limit exceeded")?;
        stats.io.discovery_visits += 1;
        if touched.insert(module.clone()) {
            let bytes = view.selected(&module, stats)?;
            let digest = bytes.as_deref().map(|s| stats.io.fingerprint(s));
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
            if let (Some(source), Some(digest)) = (bytes, digest) {
                let known_absent = cache.is_some() && previous.is_none();
                let analysis: Arc<crate::reader::Analysis> = crate::analyze(
                    &mut parser,
                    cache,
                    ro,
                    memory,
                    root,
                    stats,
                    &module,
                    &digest,
                    &source,
                    known_absent,
                )?;
                snapshot.files.insert(module.clone(), source);
                analyses.insert(module.clone(), (digest, analysis));
            }
        }
        let Some((_, analysis)) = analyses.get(&module) else {
            continue;
        };
        if !analysis.static_module {
            continue;
        }
        let Some([binding]) = analysis.bindings.get(&name).map(Vec::as_slice) else {
            continue;
        };
        // Only plan access here. Ordering, uniqueness, cycles and arithmetic
        // are decided by the same verifier as a complete workspace query.
        // Deduplicate queued (module, name) pairs so repeated references do
        // not exhaust discovery visits before the shared verifier runs.
        match &binding.kind {
            Kind::Import(other, target) => {
                let key = (other.clone(), target.clone());
                if queued.insert(key.clone()) {
                    if pending.len() >= remaining {
                        return Err("dependency traversal limit exceeded".into());
                    }
                    pending.push(key);
                }
            }
            Kind::Assignment(Ok(expr)) => {
                for (dep, _) in &expr.names {
                    let key = (module.clone(), dep.clone());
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
    for (name, source) in &snapshot.files {
        let (digest, analysis) = analyses.remove(name).ok_or("missing analysis")?;
        catalog.insert(
            name.as_str(),
            Symbols {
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
        // Includes missing or excluded dependencies, even for Unknown.
        if view.selected(module, stats)?.as_ref() != snapshot.files.get(module) {
            return Ok(false);
        }
    }
    Ok(true)
}
