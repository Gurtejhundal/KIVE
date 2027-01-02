//! Read-only Python source queries with optional persistent revalidation.
mod memory;
mod reader;
mod search;
mod sensitive;
mod store;
mod strategy;
mod value;
pub use memory::{MemoryCache, MemoryStats};
pub use strategy::{Execution, Plan, Session, Strategy};
pub use value::FactValue;
mod verifier;
mod workspace;

use kive_contracts::Evidence;
use serde::Serialize;
use std::collections::{BTreeMap, BTreeSet};
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex};
use store::{CachedConn, Store};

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
        value: FactValue,
        evidence: Vec<Excerpt>,
    },
    Restricted {
        path: String,
        reason: String,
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
    execute_with_tiers(root, request, db, options, learn, None, None, true)
}

#[allow(clippy::too_many_arguments)]
pub(crate) fn execute_with_tiers(
    root: &Path,
    request: Request,
    db: Option<&Path>,
    options: QueryOptions,
    learn: bool,
    memory: Option<&MemoryCache>,
    conn_slot: Option<&Mutex<Option<CachedConn>>>,
    allow_l2_write: bool,
) -> (Response, Stats, QueryMeta) {
    let mut stats = Stats::default();
    stats.io.learn = learn;
    stats.io.enabled = options.metrics || options.scoped;
    stats.io.scoped = options.scoped && matches!(request, Request::InspectFact { .. });
    let mut meta = QueryMeta {
        mode: if db.is_some() && allow_l2_write {
            "persistent"
        } else if memory.is_some() {
            "memory"
        } else {
            "fresh"
        },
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
        memory,
        conn_slot,
        allow_l2_write,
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
    }
    let root = root.canonicalize().map_err(|_| "cannot open workspace")?;
    let mut stats = Stats::default();
    let snapshot = workspace::observe(&root, large, &mut stats)?;
    let live_digests: BTreeMap<String, String> = snapshot
        .files
        .iter()
        .map(|(name, (_rel, source))| {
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
        if workspace::has_conflict(&snapshot.conflicts, name) {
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

struct LazyRo<'a> {
    root: &'a Path,
    db: Option<&'a Path>,
    opened: bool,
    conn: Option<rusqlite::Connection>,
    branch: Option<String>,
}

impl<'a> LazyRo<'a> {
    fn new(root: &'a Path, db: Option<&'a Path>) -> Self {
        Self {
            root,
            db,
            opened: false,
            conn: None,
            branch: None,
        }
    }

    fn lookup(&mut self, module: &str, digest: &str, io: &mut Metrics) -> Option<reader::Analysis> {
        let db = self.db?;
        if !self.opened {
            self.opened = true;
            if let Ok(Some(conn)) = store::open_readonly(self.root, db) {
                if let Ok(branch) = workspace::branch(self.root, io) {
                    self.conn = Some(conn);
                    self.branch = Some(branch);
                }
            }
        }
        let (conn, branch) = (self.conn.as_ref()?, self.branch.as_deref()?);
        Store::analysis_ro(conn, self.root, branch, module, digest)
            .ok()
            .flatten()
    }
}

#[allow(clippy::too_many_arguments)]
fn run(
    root: &Path,
    request: Request,
    db: Option<&Path>,
    large: bool,
    stats: &mut Stats,
    meta: &mut QueryMeta,
    memory: Option<&MemoryCache>,
    conn_slot: Option<&Mutex<Option<CachedConn>>>,
    allow_l2_write: bool,
) -> Result<Response, String> {
    let target = match request {
        Request::FindSource { query, .. } => query,
        Request::InspectFact { symbol } => symbol,
    };
    if target.len() > 256 || !target.split('.').all(workspace::identifier) {
        return Err("invalid query".into());
    }
    let root = root.canonicalize().map_err(|_| "cannot open workspace")?;
    let active_db = db.filter(|_| allow_l2_write);
    let (mut conn, opened_path, opened_id) = match active_db {
        Some(path) => {
            let cached = conn_slot.and_then(|slot| slot.lock().ok().and_then(|mut g| g.take()));
            let (c, p, id) = store::open_or_reuse(&root, path, cached)?;
            (Some(c), Some(p), id)
        }
        None => (None, None, None),
    };
    let mut ro = LazyRo::new(&root, db.filter(|_| !allow_l2_write));
    let mut final_res: Option<Result<Response, String>> = None;
    for attempt in 0..2 {
        stats.retries = attempt;
        let branch = active_db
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
        let mut restricted = BTreeMap::new();
        let catalog = if stats.io.scoped {
            let view = workspace::Inventory::open(&root, large, &mut stats.io)?;
            scoped::index(
                target,
                view,
                &mut snapshot,
                &mut restricted,
                &mut touched,
                cache.as_ref(),
                &mut ro,
                memory,
                &root,
                stats,
            )?
        } else {
            snapshot = workspace::observe(&root, large, stats)?;
            restricted.clone_from(&snapshot.restricted);
            index(&snapshot, cache.as_ref(), &mut ro, memory, &root, stats)?
        };
        let mut facts = BTreeMap::new();
        let result = match request {
            Request::FindSource { query, depth } => {
                search::find(&catalog, &restricted, query, depth)
            }
            Request::InspectFact { symbol } => verifier::inspect(
                &catalog,
                &restricted,
                symbol,
                cache.as_ref(),
                &mut facts,
                stats,
            ),
        };
        if let Some(store) = &cache {
            if result.is_ok() {
                store.publish(&facts).map_err(store::error)?;
            }
        }
        drop(catalog);
        let row_delta = cache.as_ref().map_or(0, |s| s.tx.total_changes() - changes);
        stats.io.sql_row_changes += row_delta;
        let before = (stats.files_read, stats.io.source_bytes);
        let check = if stats.io.scoped {
            scoped::validate(&root, large, &snapshot, &touched, stats)
        } else {
            workspace::observe(&root, large, stats).map(|next| snapshot == next)
        };
        stats.io.validation_reads += stats.files_read - before.0;
        stats.io.validation_bytes += stats.io.source_bytes - before.1;
        let branch_after = active_db
            .map(|_| workspace::branch(&root, &mut stats.io))
            .transpose()?;
        if !check? || branch != branch_after {
            continue; // Dropping the transaction rolls back all pending changes.
        }
        if let Some(store) = cache {
            if row_delta > 0 {
                store.tx.commit().map_err(store::error)?;
            }
        }
        final_res = Some(result);
        break;
    }
    if let (Some(c), Some(p), Some(slot)) = (conn, opened_path, conn_slot) {
        if let Some(ref res) = final_res {
            if res.is_ok() {
                if let Some(stashed) = store::stash_conn(&root, &p, opened_id, c) {
                    if let Ok(mut guard) = slot.lock() {
                        *guard = Some(stashed);
                    }
                }
            }
        }
    }
    final_res.unwrap_or_else(|| Err("workspace changed during query".into()))
}

mod scoped;

#[cfg(test)]
mod profile_m532;

fn parser() -> Result<tree_sitter::Parser, String> {
    let mut parser = tree_sitter::Parser::new();
    parser
        .set_language(&tree_sitter_python::LANGUAGE.into())
        .map_err(|_| "incompatible Python grammar")?;

    Ok(parser)
}

#[allow(clippy::too_many_arguments)]
fn analyze(
    parser: &mut tree_sitter::Parser,
    cache: Option<&Store>,
    ro: &mut LazyRo,
    memory: Option<&MemoryCache>,
    root: &Path,
    stats: &mut Stats,
    name: &str,
    is_package: bool,
    digest: &str,
    source: &str,
    known_absent: bool,
) -> Result<Arc<reader::Analysis>, String> {
    if let Some(mem) = memory {
        if let Some(analysis) = mem.get(root, store::VERSION, name, digest) {
            if let Some(store) = cache {
                let exists = !known_absent && store.verify_analysis_checksum(name, digest)?;
                if exists {
                    stats.io.lookup(true);
                } else {
                    store
                        .save_analysis(name, digest, &analysis)
                        .map_err(store::error)?;
                }
            }
            return Ok(analysis);
        }
    }
    let saved = match cache {
        Some(store) => {
            let saved = if known_absent {
                None
            } else {
                store.analysis(name, digest)?
            };
            stats.io.lookup(saved.is_some());
            saved
        }
        None => {
            let saved = ro.lookup(name, digest, &mut stats.io);
            if saved.is_some() {
                stats.io.lookup(true);
            }
            saved
        }
    };
    let analysis = if let Some(analysis) = saved {
        Arc::new(analysis)
    } else {
        stats.parses += 1;
        let start = stats.io.learn.then(std::time::Instant::now);
        let parsed = Arc::new(reader::Analysis::parse_in_package(
            parser, name, is_package, source,
        )?);
        if let Some(t) = start {
            stats.io.parse_ns += t.elapsed().as_nanos() as u64;
        }
        if let Some(store) = cache {
            store
                .save_analysis(name, digest, &parsed)
                .map_err(store::error)?;
        }
        parsed
    };
    if let Some(mem) = memory {
        mem.insert(root, store::VERSION, name, digest, Arc::clone(&analysis));
    }

    Ok(analysis)
}

fn index<'a>(
    snapshot: &'a workspace::Snapshot,
    cache: Option<&Store>,
    ro: &mut LazyRo,
    memory: Option<&MemoryCache>,
    root: &Path,
    stats: &mut Stats,
) -> Result<reader::Catalog<'a>, String> {
    let digests: BTreeMap<_, _> = snapshot
        .files
        .iter()
        .map(|(name, (_rel, source))| (name.clone(), stats.io.fingerprint(source)))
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
    for (name, (rel_path, source)) in &snapshot.files {
        let stem = rel_path.strip_suffix(".py").unwrap_or(rel_path);
        let is_pkg = workspace::module_key_from_rel(rel_path).is_some_and(|(_, pkg)| pkg);
        if (!is_pkg && workspace::has_conflict(&snapshot.conflicts, stem))
            || (!is_pkg
                && !rel_path.contains('/')
                && workspace::has_conflict(&snapshot.conflicts, name))
            || (!is_pkg && snapshot.conflicts.contains(name))
        {
            return Err(format!("ambiguous module: {name}"));
        }
        let digest = digests[name].clone();
        let known_absent = cache.is_some() && !old.contains_key(name);
        let analysis = analyze(
            &mut parser,
            cache,
            ro,
            memory,
            root,
            stats,
            name,
            is_pkg,
            &digest,
            source,
            known_absent,
        )?;
        catalog.insert(
            name.as_str(),
            reader::Symbols {
                rel_path: rel_path.as_str(),
                source,
                digest,
                analysis,
            },
        );
    }
    Ok(catalog)
}
