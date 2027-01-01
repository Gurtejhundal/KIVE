//! Read-only Python source queries with optional persistent revalidation.
mod reader;
mod search;
mod store;
mod strategy;
pub use strategy::{Execution, Plan, Session, Strategy};
mod verifier;
mod workspace;

use kive_contracts::Evidence;
use serde::Serialize;
use std::collections::{BTreeMap, BTreeSet};
use std::path::{Path, PathBuf};
use store::Store;

pub const PROVENANCE_NOTE: &str =
    "Use inspect_fact to verify current value and live source evidence.";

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
    #[serde(skip_serializing_if = "Option::is_none")]
    pub execution: Option<Execution>,
    #[serde(skip_serializing_if = "Metrics::disabled")]
    pub io: Metrics,
    pub files_read: usize,
    pub parses: usize,
    pub reused_facts: usize,
    pub evaluated_facts: usize,
    pub arithmetic: usize,
    pub retries: usize,
    pub changed_modules: Vec<String>,
}

#[derive(Default, Clone, Copy, Debug)]
pub struct QueryOptions {
    pub scoped: bool,
    pub large_workspace: bool,
    pub metrics: bool,
}

#[derive(Default, Serialize, Debug)]
pub struct Metrics {
    #[serde(skip)]
    enabled: bool,
    #[serde(skip)]
    learn: bool,
    #[serde(skip)]
    hint: u64,
    #[serde(skip)]
    parse_ns: u64,
    pub scoped: bool,
    pub opens: usize,
    pub source_bytes: usize,
    pub control_reads: usize,
    pub control_bytes: usize,
    pub metadata: usize,
    pub scans: usize,
    pub entries: usize,
    pub hashes: usize,
    pub hashed_bytes: usize,
    pub validation_reads: usize,
    pub validation_bytes: usize,
    pub lookups: usize,
    pub hits: usize,
    pub misses: usize,
    pub sql_selects: usize,
    pub sql_row_changes: u64,
    pub invalidated: usize,
    pub revalidated: usize,
    pub binding_visits: usize,
    pub discovery_visits: usize,
}

impl Metrics {
    fn disabled(&self) -> bool {
        !self.enabled
    }
    fn lookup(&mut self, hit: bool) {
        self.sql_selects += 1;
        self.lookups += 1;
        self.hits += usize::from(hit);
        self.misses += usize::from(!hit);
    }
    fn fingerprint(&mut self, source: &str) -> String {
        self.hashes += 1;
        self.hashed_bytes += source.len();
        let digest = blake3::hash(source.as_bytes());
        if self.learn {
            // Performance hint only. Every path and full digest is still verified.
            let mut prefix = [0; 8];
            prefix.copy_from_slice(&digest.as_bytes()[..8]);
            self.hint = self.hint.rotate_left(7) ^ u64::from_le_bytes(prefix);
        }
        digest.to_hex().to_string()
    }
}

#[derive(Serialize, Clone, Debug)]
pub struct QueryMeta {
    pub mode: &'static str,
    pub verifier_version: &'static str,
    pub branch: Option<String>,
}

#[derive(Serialize, Debug)]
pub struct SymbolProvenance {
    pub symbol: String,
    pub candidate_state: &'static str,
    pub unverified_candidate_only: bool,
    pub signature: Option<String>,
    pub module_digest_status: &'static str,
    pub affected_by_changes: Option<bool>,
    pub direct_inputs: Vec<String>,
    pub direct_dependents: Vec<String>,
    pub transitive_dependents: Vec<String>,
    pub note: &'static str,
}

#[derive(Serialize, Debug)]
pub struct ProvenanceReport {
    pub mode: &'static str,
    pub verifier_version: &'static str,
    pub branch: Option<String>,
    pub cache_state: &'static str,
    pub cache_error: Option<String>,
    pub workspace_modules: Vec<String>,
    pub conflicting_modules: Vec<String>,
    pub stored_modules: Vec<String>,
    pub added_modules: Vec<String>,
    pub modified_modules: Vec<String>,
    pub deleted_modules: Vec<String>,
    pub changed_modules: Vec<String>,
    pub stored_fact_count: u64,
    pub dirty_fact_count: u64,
    pub edge_count: u64,
    pub symbol_provenance: Option<SymbolProvenance>,
    pub files_read: usize,
}

#[derive(Serialize, Debug)]
#[serde(tag = "status", rename_all = "snake_case")]
pub enum ProvenanceResponse {
    Provenance(Box<ProvenanceReport>),
    Unknown { reason: String },
}

pub fn verifier_version() -> &'static str {
    store::VERSION
}

pub fn validate_cache_path(root: &Path, path: &Path) -> Result<PathBuf, String> {
    let root = root.canonicalize().map_err(|_| "cannot open workspace")?;
    store::validate_cache_path(&root, path)
}

pub fn query(root: &Path, request: Request) -> Response {
    run_query(root, request, None).0
}

pub fn run_query(root: &Path, request: Request, db: Option<&Path>) -> (Response, Stats) {
    let (response, stats, _) = run_query_with_meta(root, request, db);
    (response, stats)
}

pub fn run_query_with_meta(
    root: &Path,
    request: Request,
    db: Option<&Path>,
) -> (Response, Stats, QueryMeta) {
    run_with_options(root, request, db, QueryOptions::default())
}

pub fn run_with_options(
    root: &Path,
    request: Request,
    db: Option<&Path>,
    options: QueryOptions,
) -> (Response, Stats, QueryMeta) {
    execute(root, request, db, options, false)
}

fn execute(
    root: &Path,
    request: Request,
    db: Option<&Path>,
    options: QueryOptions,
    learn: bool,
) -> (Response, Stats, QueryMeta) {
    let mut stats = Stats::default();
    stats.io.learn = learn;
    stats.io.enabled = options.metrics || options.scoped;
    stats.io.scoped = options.scoped && matches!(request, Request::InspectFact { .. });
    let mut meta = QueryMeta {
        mode: if db.is_some() { "persistent" } else { "fresh" },
        verifier_version: store::VERSION,
        branch: None,
    };
    let result = run(
        root,
        request,
        db,
        options.large_workspace,
        &mut stats,
        &mut meta,
    )
    .unwrap_or_else(|reason| Response::Unknown { reason });
    (result, stats, meta)
}

pub fn inspect_provenance(
    root: &Path,
    db: Option<&Path>,
    symbol: Option<&str>,
) -> ProvenanceResponse {
    provenance_with_limit(root, db, symbol, false)
}

pub fn provenance_with_limit(
    root: &Path,
    db: Option<&Path>,
    symbol: Option<&str>,
    large: bool,
) -> ProvenanceResponse {
    inspect_provenance_inner(root, db, symbol, large)
        .unwrap_or_else(|reason| ProvenanceResponse::Unknown { reason })
}

fn inspect_provenance_inner(
    root: &Path,
    db: Option<&Path>,
    symbol: Option<&str>,
    large: bool,
) -> Result<ProvenanceResponse, String> {
    if let Some(sym) = symbol {
        if sym.len() > 256 || !sym.contains('.') || !sym.split('.').all(workspace::identifier) {
            return Err("invalid query".into());
        }
        if sym.split('.').count() != 2 {
            return Err("expected module.name".into());
        }
    }
    let root = root.canonicalize().map_err(|_| "cannot open workspace")?;
    let mut stats = Stats::default();
    let snapshot = workspace::observe(&root, large, &mut stats)?;
    let live_digests: BTreeMap<String, String> = snapshot
        .files
        .iter()
        .map(|(name, source)| {
            (
                name.clone(),
                blake3::hash(source.as_bytes()).to_hex().to_string(),
            )
        })
        .collect();
    let workspace_modules: Vec<String> = live_digests.keys().cloned().collect();

    let (mode, branch, cache) = match db {
        None => (
            "fresh",
            None,
            store::CacheProvenance::empty("fresh_mode", None, &workspace_modules, false, symbol),
        ),
        Some(path) => {
            store::validate_cache_path(&root, path)?;
            let branch = workspace::branch(&root, &mut stats.io)?;
            let cache = match store::open_readonly(&root, path) {
                Ok(None) => store::CacheProvenance::empty(
                    "not_initialized",
                    None,
                    &workspace_modules,
                    true,
                    symbol,
                ),
                Ok(Some(conn)) => {
                    store::read_provenance(&conn, &root, &branch, &live_digests, symbol)
                }
                Err(reason) => store::CacheProvenance::empty(
                    "corrupt",
                    Some(reason),
                    &workspace_modules,
                    false,
                    symbol,
                ),
            };
            ("persistent", Some(branch), cache)
        }
    };

    let mut conflict_names: BTreeSet<String> = BTreeSet::new();
    for name in workspace_modules.iter().chain(cache.stored_modules.iter()) {
        if snapshot.conflicts.contains(name) {
            conflict_names.insert(name.clone());
        }
    }

    if snapshot != workspace::observe(&root, large, &mut stats)?
        || branch
            != db
                .map(|_| workspace::branch(&root, &mut stats.io))
                .transpose()?
    {
        return Err("workspace changed during provenance inspection".into());
    }
    let mut symbol_provenance = cache.symbol_provenance;
    if !conflict_names.is_empty() {
        if let Some(info) = symbol_provenance.as_mut() {
            info.affected_by_changes = Some(true);
        }
    }
    Ok(ProvenanceResponse::Provenance(Box::new(ProvenanceReport {
        mode,
        verifier_version: store::VERSION,
        branch,
        cache_state: cache.cache_state,
        cache_error: cache.cache_error,
        workspace_modules,
        conflicting_modules: conflict_names.into_iter().collect(),
        stored_modules: cache.stored_modules,
        added_modules: cache.added_modules,
        modified_modules: cache.modified_modules,
        deleted_modules: cache.deleted_modules,
        changed_modules: cache.changed_modules,
        stored_fact_count: cache.stored_fact_count,
        dirty_fact_count: cache.dirty_fact_count,
        edge_count: cache.edge_count,
        symbol_provenance,
        files_read: stats.files_read,
    })))
}

pub fn reset_cache(root: &Path, path: &Path) -> Result<(), String> {
    let root = root.canonicalize().map_err(|_| "cannot open workspace")?;
    let mut conn = store::open(&root, path)?;
    let store = Store::begin(
        &mut conn,
        &root,
        &workspace::branch(&root, &mut Metrics::default())?,
    )?;
    store.reset()
}

fn run(
    root: &Path,
    request: Request,
    db: Option<&Path>,
    large: bool,
    stats: &mut Stats,
    meta: &mut QueryMeta,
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
        let branch = db
            .map(|_| workspace::branch(&root, &mut stats.io))
            .transpose()?;
        meta.branch.clone_from(&branch);
        let cache = match (&mut conn, &branch) {
            (Some(conn), Some(branch)) => Some(Store::begin(conn, &root, branch)?),
            _ => None,
        };
        let changes = cache.as_ref().map_or(0, |s| s.tx.total_changes());
        let mut touched = BTreeSet::new();
        let mut snapshot = workspace::Snapshot::default();
        let catalog = if stats.io.scoped {
            let view = workspace::Inventory::open(&root, large, &mut stats.io)?;
            scoped::index(
                target,
                view,
                &mut snapshot,
                &mut touched,
                cache.as_ref(),
                stats,
            )?
        } else {
            snapshot = workspace::observe(&root, large, stats)?;
            index(&snapshot, cache.as_ref(), stats)?
        };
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
        drop(catalog);
        if let Some(s) = &cache {
            stats.io.sql_row_changes += s.tx.total_changes() - changes;
        }
        let before = (stats.files_read, stats.io.source_bytes);
        let check = if stats.io.scoped {
            scoped::validate(&root, large, &snapshot, &touched, stats)
        } else {
            workspace::observe(&root, large, stats).map(|next| snapshot == next)
        };
        stats.io.validation_reads += stats.files_read - before.0;
        stats.io.validation_bytes += stats.io.source_bytes - before.1;
        if !check?
            || branch
                != db
                    .map(|_| workspace::branch(&root, &mut stats.io))
                    .transpose()?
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

mod scoped;

fn parser() -> Result<tree_sitter::Parser, String> {
    let mut parser = tree_sitter::Parser::new();
    parser
        .set_language(&tree_sitter_python::LANGUAGE.into())
        .map_err(|_| "incompatible Python grammar")?;

    Ok(parser)
}

fn analyze(
    parser: &mut tree_sitter::Parser,
    cache: Option<&Store>,
    stats: &mut Stats,
    name: &str,
    digest: &str,
    source: &str,
) -> Result<reader::Analysis, String> {
    let saved = match cache {
        Some(store) => {
            let saved = store.analysis(name, digest)?;
            stats.io.lookup(saved.is_some());
            saved
        }
        None => None,
    };
    let analysis = if let Some(analysis) = saved {
        analysis
    } else {
        stats.parses += 1;
        let start = stats.io.learn.then(std::time::Instant::now);
        let analysis = reader::Analysis::parse(parser, name, source)?;
        if let Some(t) = start {
            stats.io.parse_ns += t.elapsed().as_nanos() as u64;
        }
        if let Some(store) = cache {
            store
                .save_analysis(name, digest, &analysis)
                .map_err(store::error)?;
        }
        analysis
    };

    Ok(analysis)
}

fn index<'a>(
    snapshot: &'a workspace::Snapshot,
    cache: Option<&Store>,
    stats: &mut Stats,
) -> Result<reader::Catalog<'a>, String> {
    let digests: BTreeMap<_, _> = snapshot
        .files
        .iter()
        .map(|(name, source)| (name.clone(), stats.io.fingerprint(source)))
        .collect();
    stats.io.sql_selects += usize::from(cache.is_some());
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
        stats.io.invalidated += store
            .invalidate(&stats.changed_modules)
            .map_err(store::error)?;
    }
    let mut catalog = reader::Catalog::new();
    let mut parser = parser()?;
    for (name, source) in &snapshot.files {
        if snapshot.conflicts.contains(name) {
            return Err(format!("ambiguous module: {name}"));
        }
        let digest = digests[name].clone();
        let analysis = analyze(&mut parser, cache, stats, name, &digest, source)?;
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
