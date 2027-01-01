//! Read-only Python source queries with optional persistent revalidation.
mod reader;
mod search;
mod store;
mod verifier;
mod workspace;

use kive_contracts::Evidence;
use serde::Serialize;
use std::collections::BTreeMap;
use std::path::Path;
use store::Store;

pub enum Request<'a> {
    FindSource { query: &'a str, depth: u8 },
    InspectFact { symbol: &'a str },
}

// Keep serialization outside the dependency-free contracts crate.
#[derive(Serialize)]
#[serde(remote = "Evidence")]
struct Location {
    relative_path: String,
    line: usize,
    digest: String,
}

#[derive(Serialize)]
pub struct Excerpt {
    pub symbol: String,
    pub role: &'static str,
    #[serde(flatten, with = "Location")]
    pub location: Evidence,
    pub end_line: usize,
    pub start_byte: usize,
    pub end_byte: usize,
    pub source: String,
}

#[derive(Serialize)]
#[serde(tag = "status", rename_all = "snake_case")]
pub enum Response {
    Source {
        excerpts: Vec<Excerpt>,
        omitted: Vec<String>,
    },
    Ambiguous {
        candidates: Vec<String>,
    },
    Verified {
        symbol: String,
        scope: &'static str,
        value: i64,
        evidence: Vec<Excerpt>,
    },
    Unknown {
        reason: String,
    },
}

#[derive(Default, Serialize, Debug)]
pub struct Stats {
    pub files_read: usize,
    pub parses: usize,
    pub reused_facts: usize,
    pub evaluated_facts: usize,
    pub arithmetic: usize,
    pub retries: usize,
    pub changed_modules: Vec<String>,
}

pub fn query(root: &Path, request: Request) -> Response {
    run_query(root, request, None).0
}

pub fn run_query(root: &Path, request: Request, db: Option<&Path>) -> (Response, Stats) {
    let mut stats = Stats::default();
    let result =
        run(root, request, db, &mut stats).unwrap_or_else(|reason| Response::Unknown { reason });
    (result, stats)
}

pub fn reset_cache(root: &Path, path: &Path) -> Result<(), String> {
    let root = root.canonicalize().map_err(|_| "cannot open workspace")?;
    let mut conn = store::open(&root, path)?;
    let store = Store::begin(&mut conn, &root, &workspace::branch(&root)?)?;
    store.reset()
}

fn run(
    root: &Path,
    request: Request,
    db: Option<&Path>,
    stats: &mut Stats,
) -> Result<Response, String> {
    let target = match request {
        Request::FindSource { query, .. } => query,
        Request::InspectFact { symbol } => symbol,
    };
    if target.len() > 256 || !target.split('.').all(workspace::identifier) {
        return Err("invalid query".into());
    }
    let root = root.canonicalize().map_err(|_| "cannot open workspace")?;
    let mut conn = db.map(|path| store::open(&root, path)).transpose()?;
    for attempt in 0..2 {
        stats.retries = attempt;
        let branch = db.map(|_| workspace::branch(&root)).transpose()?;
        let cache = match (&mut conn, &branch) {
            (Some(conn), Some(branch)) => Some(Store::begin(conn, &root, branch)?),
            _ => None,
        };
        let snapshot = workspace::observe(&root, stats)?;
        let catalog = index(&snapshot, cache.as_ref(), stats)?;
        let mut facts = BTreeMap::new();
        let result = match request {
            Request::FindSource { query, depth } => search::find(&catalog, query, depth),
            Request::InspectFact { symbol } => {
                verifier::inspect(&catalog, symbol, cache.as_ref(), &mut facts, stats)
            }
        };
        if let Some(store) = &cache {
            if result.is_ok() {
                store.publish(&facts).map_err(store::error)?;
            }
        }
        if snapshot != workspace::observe(&root, stats)?
            || branch != db.map(|_| workspace::branch(&root)).transpose()?
        {
            continue; // Dropping the transaction rolls back all pending changes.
        }
        if let Some(store) = cache {
            store.tx.commit().map_err(store::error)?;
        }
        return result;
    }
    Err("workspace changed during query".into())
}

fn index<'a>(
    snapshot: &'a workspace::Snapshot,
    cache: Option<&Store>,
    stats: &mut Stats,
) -> Result<reader::Catalog<'a>, String> {
    let digests: BTreeMap<_, _> = snapshot
        .files
        .iter()
        .map(|(name, source)| {
            (
                name.clone(),
                blake3::hash(source.as_bytes()).to_hex().to_string(),
            )
        })
        .collect();
    let old = cache
        .map(Store::digests)
        .transpose()
        .map_err(store::error)?
        .unwrap_or_default();
    stats.changed_modules = digests
        .keys()
        .filter(|name| old.get(*name) != digests.get(*name))
        .chain(old.keys().filter(|name| !digests.contains_key(*name)))
        .cloned()
        .collect();
    if let Some(store) = cache {
        store
            .invalidate(&stats.changed_modules)
            .map_err(store::error)?;
    }
    let mut catalog = reader::Catalog::new();
    let mut parser = tree_sitter::Parser::new();
    parser
        .set_language(&tree_sitter_python::LANGUAGE.into())
        .map_err(|_| "incompatible Python grammar")?;
    for (name, source) in &snapshot.files {
        if snapshot.conflicts.contains(name) {
            return Err(format!("ambiguous module: {name}"));
        }
        let digest = digests[name].clone();
        let saved = match cache {
            Some(store) => store.analysis(name, &digest)?,
            None => None,
        };
        let analysis = if let Some(analysis) = saved {
            analysis
        } else {
            stats.parses += 1;
            let analysis = reader::Analysis::parse(&mut parser, name, source)?;
            if let Some(store) = cache {
                store
                    .save_analysis(name, &digest, &analysis)
                    .map_err(store::error)?;
            }
            analysis
        };
        catalog.insert(
            name.as_str(),
            reader::Symbols {
                source,
                digest,
                analysis,
            },
        );
    }
    Ok(catalog)
}
