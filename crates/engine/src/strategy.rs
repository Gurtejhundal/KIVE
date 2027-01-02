//! Optional execution policy. History is bounded, local to one operator
//! session and never passed to the verifier as proof or as a source index.
use crate::memory::{MemoryCache, MemoryStats};
use crate::store::CachedConn;
use crate::{execute_with_tiers, QueryMeta, QueryOptions, Request, Response, Stats};
use serde::Serialize;
use std::collections::VecDeque;
use std::path::{Path, PathBuf};
use std::str::FromStr;
use std::sync::Mutex;
use std::time::Instant;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "lowercase")]
pub enum Strategy {
    Fresh,
    Persistent,
    Auto,
    Memory,
    Tiered,
}

impl FromStr for Strategy {
    type Err = &'static str;
    fn from_str(s: &str) -> Result<Self, Self::Err> {
        match s {
            "auto" => Ok(Self::Auto),
            "fresh" => Ok(Self::Fresh),
            "persistent" => Ok(Self::Persistent),
            "memory" => Ok(Self::Memory),
            "tiered" => Ok(Self::Tiered),
            _ => Err("expected auto, fresh, persistent, memory or tiered"),
        }
    }
}

#[derive(Debug, Serialize)]
pub struct Execution {
    pub requested: Strategy,
    pub selected: Strategy,
    pub scope: &'static str,
    pub reason: &'static str,
    pub fallback: Option<&'static str>,
    pub observations: u32,
    pub selection_ns: u64,
    pub update_ns: u64,
    pub estimated_variable_ns: Option<u64>,
    pub engine_ns: u64,
}

const CAPACITY: usize = 64;
const MAX_SAMPLE_NS: u64 = 60_000_000_000;

#[derive(Debug, Clone, Copy, Default)]
struct History {
    samples: u32,
    same: u32,
    signature: u64,
    parse_ns: u64,
    files: usize,
    bindings: usize,
    persistent: bool,
    l2_persisted: bool,
}

impl History {
    fn valid(self) -> bool {
        self.samples > 0
            && self.same < self.samples
            && self.parse_ns <= MAX_SAMPLE_NS
            && self.files <= 10_000
            && self.bindings <= crate::verifier::MAX_VISITS
    }

    fn observe(&mut self, stats: &Stats, persistent: bool) {
        // Never train on partial parses from a warm cache. Once the input
        // fingerprint changes, require fresh observations before re-entry.
        let same = self.samples != 0 && self.parse_ns != 0 && self.signature == stats.io.hint;
        self.same = if same { self.same.saturating_add(1) } else { 0 };
        if persistent && !same {
            self.parse_ns = 0;
        } else if !persistent && stats.io.parse_ns > 0 {
            let cost = stats.io.parse_ns.min(MAX_SAMPLE_NS);
            self.parse_ns = if same {
                (3 * self.parse_ns + cost) / 4
            } else {
                cost
            };
        }
        self.samples = self.samples.saturating_add(1);
        self.signature = stats.io.hint;
        self.files = stats.io.hashes;
        self.bindings = stats.io.revalidated;
        self.persistent = persistent && same;
        self.l2_persisted = same && (self.l2_persisted || persistent);
    }
}

fn decide(requested: Strategy, has_db: bool, history: Option<History>, scoped: bool) -> Execution {
    use Strategy::*;
    let mut d = Execution {
        requested,
        selected: requested,
        scope: if scoped { "scoped" } else { "full" },
        reason: "fixed",
        fallback: None,
        observations: 0,
        selection_ns: 0,
        update_ns: 0,
        estimated_variable_ns: None,
        engine_ns: 0,
    };
    if requested != Auto {
        return d;
    }
    d.selected = Fresh;
    if !has_db {
        d.reason = "no_cache";
        d.fallback = Some("no_database");
        return d;
    }
    let Some(h) = history else {
        d.reason = "cold_start";
        return d;
    };
    if !h.valid() {
        d.reason = "discarded_history";
        d.fallback = Some("invalid_sample");
        return d;
    }
    d.observations = h.samples;
    d.estimated_variable_ns = Some(h.parse_ns);
    if h.same == 0 {
        d.reason = "unstable_or_unseen_content";
        return d;
    }
    // Nanoseconds. Common source reads and verification cancel. Estimate
    // connection + transaction, candidate decoding and per-row overhead.
    // Pay an entry premium to avoid repeatedly warming on marginal gains.
    let sqlite = 1_400_000
        + h.parse_ns / 4
        + 12_000 * h.files as u64
        + 10_000 * h.bindings as u64
        + if h.persistent { 0 } else { 1_500_000 };
    if sqlite < h.parse_ns {
        d.selected = Persistent;
        d.reason = "stable_parse_savings";
        d.estimated_variable_ns = Some(sqlite);
    } else {
        d.reason = "compute_cheaper";
    }
    d
}

#[derive(Debug, Clone, Copy)]
struct TierCost {
    ewma_l2_write_ns: u64,
    l2_samples: u32,
}

impl Default for TierCost {
    fn default() -> Self {
        Self {
            // Conservative cold-start seed (8 ms, threshold 10 ms) grounded in
            // measured NVMe SQLite DELETE+FULL cold-open/write/fsync cost (~10-14 ms);
            // replaced immediately by online EWMA once real L2 writes are observed.
            ewma_l2_write_ns: 8_000_000,
            l2_samples: 0,
        }
    }
}

fn decide_tiered(
    has_db: bool,
    history: Option<History>,
    tier: TierCost,
    scoped: bool,
) -> Execution {
    let mut d = Execution {
        requested: Strategy::Tiered,
        selected: Strategy::Memory,
        scope: if scoped { "scoped" } else { "full" },
        reason: "l1_cold_or_cheap",
        fallback: None,
        observations: 0,
        selection_ns: 0,
        update_ns: 0,
        estimated_variable_ns: None,
        engine_ns: 0,
    };
    if !has_db {
        d.reason = "l1_no_database";
        d.fallback = Some("no_database");
        return d;
    }
    let Some(h) = history else {
        d.reason = "tiered_cold_l1";
        return d;
    };
    if !h.valid() {
        d.reason = "discarded_history";
        d.fallback = Some("invalid_sample");
        return d;
    }
    d.observations = h.samples;
    d.estimated_variable_ns = Some(h.parse_ns);
    if h.same == 0 {
        d.reason = "tiered_unstable_l1";
        return d;
    }
    // Once persisted to L2 for the current source signature, serve repeated
    // in-process calls directly from L1 instead of paying SQLite per call.
    if h.l2_persisted {
        d.reason = "tiered_l1_hit_l2_warm";
        return d;
    }
    // Selective L2 persistence: only persist when the query has repeated on
    // stable bytes AND measured fresh parse cost exceeds EWMA L2 overhead by
    // 25% hysteresis margin. Cheap one-time queries stay purely in L0+L1.
    let threshold = tier.ewma_l2_write_ns.saturating_mul(5) / 4;
    if h.parse_ns > threshold {
        d.selected = Strategy::Persistent;
        d.reason = "tiered_persist_l2";
        d.estimated_variable_ns = Some(threshold);
    } else {
        d.reason = "tiered_l1_sufficient";
    }
    d
}

#[derive(Debug)]
pub struct Session {
    root: PathBuf,
    db: Option<PathBuf>,
    policy: QueryOptions,
    requested: Strategy,
    explicit: bool,
    history: Mutex<VecDeque<(String, History)>>,
    memory: MemoryCache,
    conn_slot: Mutex<Option<CachedConn>>,
    tier_cost: Mutex<TierCost>,
}

pub struct Plan {
    key: Option<String>,
    decision: Execution,
    learn: bool,
    explicit: bool,
}

impl Plan {
    pub fn selected(&self) -> Strategy {
        self.decision.selected
    }
}

impl Session {
    pub fn new(
        root: PathBuf,
        db: Option<PathBuf>,
        policy: QueryOptions,
        fresh: bool,
        strategy: Option<Strategy>,
    ) -> Result<Self, &'static str> {
        if fresh && strategy.is_some() {
            return Err("--fresh cannot be combined with --strategy");
        }
        let requested = strategy.unwrap_or(if fresh || db.is_none() {
            Strategy::Fresh
        } else {
            Strategy::Persistent
        });
        if requested == Strategy::Persistent && db.is_none() {
            return Err("persistent strategy requires --db");
        }
        Ok(Self {
            root,
            db: db.filter(|_| !matches!(requested, Strategy::Fresh | Strategy::Memory)),
            policy,
            requested,
            explicit: strategy.is_some(),
            history: Mutex::default(),
            memory: MemoryCache::default(),
            conn_slot: Mutex::default(),
            tier_cost: Mutex::default(),
        })
    }
    pub fn db(&self) -> Option<&Path> {
        self.db.as_deref()
    }
    pub fn requested(&self) -> Strategy {
        self.requested
    }
    /// Release the idle SQLite handle before moving or replacing a private
    /// database. Exclusive access prevents a query from re-stashing it.
    /// Other sessions must be quiesced separately.
    pub fn release_connection(&mut self) {
        self.conn_slot
            .get_mut()
            .unwrap_or_else(|e| e.into_inner())
            .take();
    }

    pub fn memory_stats(&self) -> MemoryStats {
        self.memory.stats()
    }

    pub fn query(&self, request: Request) -> (Response, Stats, QueryMeta) {
        let plan = self.plan(&request);
        self.execute_plan(request, plan)
    }

    /// Select the execution strategy once from bounded session history.
    /// Pass the returned `Plan` directly to `execute_plan` so planning and
    /// execution always use the same decision.
    pub fn plan(&self, request: &Request) -> Plan {
        let scoped = self.policy.scoped && matches!(request, Request::InspectFact { .. });
        if !self.explicit {
            return Plan {
                key: None,
                decision: decide(self.requested, self.db.is_some(), None, scoped),
                learn: false,
                explicit: false,
            };
        }
        let start = Instant::now();
        let learn = matches!(self.requested, Strategy::Auto | Strategy::Tiered)
            && (self.db.is_some() || self.requested == Strategy::Tiered);
        let key = if learn {
            let branch = if self.db.is_some() {
                crate::workspace::branch(&self.root, &mut crate::Metrics::default())
                    .unwrap_or_else(|_| "unknown".into())
            } else {
                "none".into()
            };
            match request {
                Request::FindSource { query, depth } if query.len() <= 256 => {
                    Some(format!("{branch}:source:{depth}:{query}"))
                }
                Request::InspectFact { symbol } if symbol.len() <= 256 => {
                    Some(format!("{branch}:fact:{symbol}"))
                }
                _ => None,
            }
        } else {
            None
        };
        let history = key.as_ref().and_then(|key| {
            let history = self.history.lock().ok()?;
            history.iter().find(|(k, _)| k == key).map(|(_, h)| *h)
        });
        let mut decision = if self.requested == Strategy::Tiered {
            let tier = self.tier_cost.lock().map(|g| *g).unwrap_or_default();
            decide_tiered(self.db.is_some(), history, tier, scoped)
        } else {
            decide(self.requested, self.db.is_some(), history, scoped)
        };
        if learn && self.history.is_poisoned() {
            decision.fallback = Some("history_unavailable");
        }
        decision.selection_ns = start.elapsed().as_nanos() as u64;
        Plan {
            key,
            decision,
            learn,
            explicit: true,
        }
    }

    pub fn execute_plan(&self, request: Request, plan: Plan) -> (Response, Stats, QueryMeta) {
        if !plan.explicit {
            return execute_with_tiers(
                &self.root,
                request,
                self.db(),
                self.policy,
                false,
                None,
                Some(&self.conn_slot),
                true,
            );
        }
        let Plan {
            key,
            mut decision,
            learn,
            ..
        } = plan;
        let persistent = decision.selected == Strategy::Persistent;
        let use_memory = matches!(
            decision.selected,
            Strategy::Memory | Strategy::Persistent | Strategy::Tiered
        ) || self.requested == Strategy::Tiered;
        let mem = use_memory.then_some(&self.memory);
        let db = self
            .db()
            .filter(|_| persistent || (self.requested == Strategy::Tiered && self.db().is_some()));
        let engine = Instant::now();
        let (response, mut stats, meta) = execute_with_tiers(
            &self.root,
            request,
            db,
            self.policy,
            learn,
            mem,
            Some(&self.conn_slot),
            persistent,
        );
        let engine_ns = engine.elapsed().as_nanos() as u64;
        decision.engine_ns = engine_ns;
        let update = Instant::now();
        if stats.retries == 0
            && matches!(
                response,
                Response::Verified { .. } | Response::Source { .. }
            )
        {
            if self.requested == Strategy::Tiered && persistent && stats.io.sql_row_changes > 0 {
                if let Ok(mut tc) = self.tier_cost.lock() {
                    let sample = engine_ns.min(MAX_SAMPLE_NS);
                    tc.ewma_l2_write_ns = if tc.l2_samples == 0 {
                        sample
                    } else {
                        (3 * tc.ewma_l2_write_ns + sample) / 4
                    };
                    tc.l2_samples = tc.l2_samples.saturating_add(1);
                }
            }
            if let Some(key) = key {
                if let Ok(mut entries) = self.history.lock() {
                    let mut entry = entries
                        .iter()
                        .position(|(k, _)| *k == key)
                        .and_then(|pos| entries.remove(pos))
                        .map(|(_, h)| h)
                        .filter(|h| h.valid())
                        .unwrap_or_default();
                    entry.observe(&stats, persistent);
                    if entries.len() == CAPACITY {
                        entries.pop_front();
                    }
                    entries.push_back((key, entry));
                }
            }
        }
        decision.update_ns = update.elapsed().as_nanos() as u64;
        if self.policy.metrics {
            stats.execution = Some(decision);
        }
        (response, stats, meta)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn corrupt_and_missing_history_never_select_sqlite() {
        let missing = decide(Strategy::Auto, true, None, true);
        assert_eq!(missing.reason, "cold_start");
        assert_eq!(missing.selected, Strategy::Fresh);
        let bad = History {
            samples: 1,
            same: 10,
            parse_ns: u64::MAX,
            ..History::default()
        };
        let safe = decide(Strategy::Auto, true, Some(bad), false);
        assert_eq!(safe.selected, Strategy::Fresh);
        assert_eq!(safe.fallback, Some("invalid_sample"));
        assert_eq!(safe.scope, "full");
    }
    #[test]
    fn stable_expensive_queries_enter_and_changes_reset() {
        let mut h = History::default();
        let mut stats = Stats::default();
        stats.io.parse_ns = 8_000_000;
        h.observe(&stats, false);
        h.observe(&stats, false);
        assert_eq!(
            decide(Strategy::Auto, true, Some(h), true).selected,
            Strategy::Persistent
        );
        assert_eq!(
            decide(Strategy::Auto, false, Some(h), true).selected,
            Strategy::Fresh
        );
        stats.io.hint = 1;
        h.observe(&stats, true);
        assert_eq!(
            decide(Strategy::Auto, true, Some(h), true).selected,
            Strategy::Fresh
        );
        stats.io.parse_ns = 100_000;
        h.observe(&stats, false);
        assert_eq!(h.parse_ns, 100_000);
        assert_eq!(h.same, 0);
        assert_eq!(
            decide(Strategy::Auto, true, Some(h), true).selected,
            Strategy::Fresh
        );
    }

    #[test]
    fn execute_plan_honors_planned_strategy_after_history_changes() {
        let tmp = tempfile::tempdir().unwrap();
        let root = tmp.path().join("src");
        std::fs::create_dir(&root).unwrap();
        std::fs::write(root.join("m.py"), "X = 7\n").unwrap();
        let session = Session::new(
            root,
            Some(tmp.path().join("cache.sqlite")),
            QueryOptions {
                scoped: true,
                metrics: true,
                ..Default::default()
            },
            false,
            Some(Strategy::Auto),
        )
        .unwrap();
        let req = Request::InspectFact { symbol: "m.X" };
        let plan = session.plan(&req);
        assert_eq!(plan.selected(), Strategy::Fresh);
        // Simulate concurrent completion advancing history to favor persistence.
        let mut h = History::default();
        let mut stats = Stats::default();
        stats.io.parse_ns = 8_000_000;
        h.observe(&stats, false);
        h.observe(&stats, false);
        session
            .history
            .lock()
            .unwrap()
            .push_back(("unversioned:fact:m.X".into(), h));
        let (resp, exec_stats, meta) = session.execute_plan(req, plan);
        assert!(matches!(
            resp,
            Response::Verified {
                value: crate::FactValue::Int(7),
                ..
            }
        ));
        assert_eq!(meta.mode, "fresh");
        assert_eq!(exec_stats.execution.unwrap().selected, Strategy::Fresh);
    }

    #[test]
    fn tiered_skips_db_for_cheap_queries_and_persists_expensive_once() {
        let tmp = tempfile::tempdir().unwrap();
        let root = tmp.path().join("src");
        std::fs::create_dir(&root).unwrap();
        std::fs::write(root.join("m.py"), "X = 11\n").unwrap();
        let db = tmp.path().join("tiered.sqlite");
        let opts = QueryOptions {
            scoped: true,
            metrics: true,
            ..Default::default()
        };
        let session = Session::new(
            root.clone(),
            Some(db.clone()),
            opts,
            false,
            Some(Strategy::Tiered),
        )
        .unwrap();
        for _ in 0..3 {
            let (r, _, _) = session.query(Request::InspectFact { symbol: "m.X" });
            assert!(matches!(
                r,
                Response::Verified {
                    value: crate::FactValue::Int(11),
                    ..
                }
            ));
        }
        assert!(!db.exists(), "cheap repeated query must not create SQLite");
        assert!(session.memory_stats().hits >= 2);

        // Simulate expensive parse history and confirm L2 persists once then returns to L1.
        let mut h = History::default();
        let mut s = Stats {
            parses: 1,
            ..Default::default()
        };
        s.io.parse_ns = 12_000_000;
        h.observe(&s, false);
        h.observe(&s, false);
        assert_eq!(
            decide_tiered(true, Some(h), TierCost::default(), true).selected,
            Strategy::Persistent
        );
        h.observe(&s, true);
        let after = decide_tiered(true, Some(h), TierCost::default(), true);
        assert_eq!(after.selected, Strategy::Memory);
        assert_eq!(after.reason, "tiered_l1_hit_l2_warm");
        // Verify full scope is never downgraded to scoped.
        assert_eq!(
            decide_tiered(true, Some(h), TierCost::default(), false).scope,
            "full"
        );
        // Changing file content invalidates l2_persisted and returns to L1/cold.
        s.io.hint = 99;
        h.observe(&s, false);
        assert!(!h.l2_persisted);
        assert_eq!(
            decide_tiered(true, Some(h), TierCost::default(), true).selected,
            Strategy::Memory
        );

        // Verify L2 promotion from an L1 hit persists files.analysis so a
        // restarted Session reuses L2 with zero parses.
        let mut plan = session.plan(&Request::InspectFact { symbol: "m.X" });
        plan.decision.selected = Strategy::Persistent;
        let (r, _, _) = session.execute_plan(Request::InspectFact { symbol: "m.X" }, plan);
        assert!(matches!(
            r,
            Response::Verified {
                value: crate::FactValue::Int(11),
                ..
            }
        ));
        assert!(db.exists());
        let restarted = Session::new(root, Some(db), opts, false, Some(Strategy::Tiered)).unwrap();
        let (r2, stats2, _) = restarted.query(Request::InspectFact { symbol: "m.X" });
        assert!(matches!(
            r2,
            Response::Verified {
                value: crate::FactValue::Int(11),
                ..
            }
        ));
        assert_eq!(
            stats2.parses, 0,
            "restarted tiered session must reuse L2 analysis"
        );
    }

    #[test]
    fn branch_switch_isolates_history_and_db_replacement_drops_cached_conn() {
        let tmp = tempfile::tempdir().unwrap();
        let root = tmp.path().join("src");
        let git = root.join(".git");
        std::fs::create_dir_all(&git).unwrap();
        std::fs::write(git.join("HEAD"), "ref: refs/heads/main\n").unwrap();
        std::fs::write(root.join("m.py"), "X = 5\n").unwrap();
        let db = tmp.path().join("cache.sqlite");
        let opts = QueryOptions {
            scoped: true,
            metrics: true,
            ..Default::default()
        };
        let session = Session::new(
            root.clone(),
            Some(db.clone()),
            opts,
            false,
            Some(Strategy::Tiered),
        )
        .unwrap();
        let p1 = session.plan(&Request::InspectFact { symbol: "m.X" });
        let k1 = p1.key.clone().unwrap();
        std::fs::write(git.join("HEAD"), "ref: refs/heads/alt\n").unwrap();
        let p2 = session.plan(&Request::InspectFact { symbol: "m.X" });
        let k2 = p2.key.clone().unwrap();
        assert_ne!(k1, k2, "history keys must differ across Git branches");

        // Persistent session: verify DB replacement in-place invalidates cached conn.
        let pers = Session::new(
            root.clone(),
            Some(db.clone()),
            opts,
            false,
            Some(Strategy::Persistent),
        )
        .unwrap();
        assert!(matches!(
            pers.query(Request::InspectFact { symbol: "m.X" }).0,
            Response::Verified {
                value: crate::FactValue::Int(5),
                ..
            }
        ));
        // Replace cache.sqlite with an incompatible SQLite file at a new inode/FileId.
        // On Windows, SQLite holds the open handle without FILE_SHARE_DELETE, so
        // external deletion requires releasing the idle connection first;
        // Unix permits unlinking while the handle stays open.
        let replacement = tmp.path().join("bad.sqlite");
        let c = rusqlite::Connection::open(&replacement).unwrap();
        c.execute_batch("CREATE TABLE foreign_tbl(id INTEGER);")
            .unwrap();
        drop(c);
        #[cfg(unix)]
        {
            std::fs::remove_file(&db).unwrap();
            std::fs::rename(&replacement, &db).unwrap();
            assert!(matches!(
                pers.query(Request::InspectFact { symbol: "m.X" }).0,
                Response::Unknown { .. }
            ));
        }
        #[cfg(windows)]
        {
            // Verify in-place corruption is detected even with CachedConn open.
            std::fs::write(&db, b"not a sqlite database at all").unwrap();
            assert!(matches!(
                pers.query(Request::InspectFact { symbol: "m.X" }).0,
                Response::Unknown { .. }
            ));
            // Verify incompatible DB after releasing Session handle fails conservatively.
            drop(pers);
            std::fs::remove_file(&db).unwrap();
            std::fs::rename(&replacement, &db).unwrap();
            let pers2 = Session::new(
                root.clone(),
                Some(db.clone()),
                opts,
                false,
                Some(Strategy::Persistent),
            )
            .unwrap();
            assert!(matches!(
                pers2.query(Request::InspectFact { symbol: "m.X" }).0,
                Response::Unknown { .. }
            ));
        }
    }

    #[test]
    fn persistent_l1_hit_still_rejects_corrupt_sqlite_analysis() {
        let tmp = tempfile::tempdir().unwrap();
        let root = tmp.path().join("src");
        std::fs::create_dir(&root).unwrap();
        std::fs::write(root.join("m.py"), "X = 7\n").unwrap();
        let db = tmp.path().join("cache.sqlite");
        let opts = QueryOptions {
            scoped: true,
            metrics: true,
            ..Default::default()
        };
        let session = Session::new(
            root,
            Some(db.clone()),
            opts,
            false,
            Some(Strategy::Persistent),
        )
        .unwrap();
        let req = || Request::InspectFact { symbol: "m.X" };
        assert!(matches!(
            session.query(req()).0,
            Response::Verified {
                value: crate::FactValue::Int(7),
                ..
            }
        ));
        // Second in-process query hits L1 after validating SQLite checksum.
        let (r2, s2, _) = session.query(req());
        assert!(matches!(
            r2,
            Response::Verified {
                value: crate::FactValue::Int(7),
                ..
            }
        ));
        assert_eq!(s2.parses, 0);
        assert!(session.memory_stats().hits >= 1);

        // Tamper with SQLite files.analysis while L1 MemoryCache is warm.
        let conn = rusqlite::Connection::open(&db).unwrap();
        conn.execute("UPDATE files SET analysis = X'626164'", [])
            .unwrap();
        drop(conn);
        let (r3, _, _) = session.query(req());
        assert!(
            matches!(r3, Response::Unknown { reason } if reason.contains("corrupt cached analysis")),
            "warm L1 cache must never mask corrupt SQLite analysis"
        );
    }

    #[test]
    fn explicit_release_allows_rename_and_reopen() {
        let tmp = tempfile::tempdir().unwrap();
        let root = tmp.path().join("src");
        std::fs::create_dir(&root).unwrap();
        std::fs::write(root.join("m.py"), "X = 5\n").unwrap();
        let db = tmp.path().join("cache.sqlite");
        let mut s = Session::new(
            root,
            Some(db.clone()),
            QueryOptions::default(),
            false,
            Some(Strategy::Persistent),
        )
        .unwrap();
        let req = || Request::InspectFact { symbol: "m.X" };
        assert!(matches!(
            s.query(req()).0,
            Response::Verified {
                value: crate::FactValue::Int(5),
                ..
            }
        ));
        s.release_connection();
        s.release_connection();
        std::fs::rename(&db, tmp.path().join("saved.sqlite")).unwrap();
        let (r, stats, _) = s.query(req());
        assert!(matches!(
            r,
            Response::Verified {
                value: crate::FactValue::Int(5),
                ..
            }
        ));
        assert!(db.is_file(), "reopened session must recreate cache.sqlite");
        assert_eq!(
            stats.reused_facts, 0,
            "must not reuse facts from renamed saved.sqlite"
        );
        assert_eq!(stats.changed_modules, vec!["m"]);
        // L1 reused pure Analysis for the identical live digest while writing the new DB.
        assert_eq!(stats.parses, 0);
        // Confirm a fresh restarted Session reads both analysis and fact from the new DB.
        let restarted = Session::new(
            s.root.clone(),
            Some(db),
            QueryOptions::default(),
            false,
            Some(Strategy::Persistent),
        )
        .unwrap();
        let (r2, stats2, _) = restarted.query(req());
        assert!(matches!(
            r2,
            Response::Verified {
                value: crate::FactValue::Int(5),
                ..
            }
        ));
        assert_eq!(stats2.parses, 0);
        assert_eq!(stats2.reused_facts, 1);
    }

    #[cfg(windows)]
    #[test]
    fn windows_case_insensitive_dir_conflict_detected_in_scoped_mode() {
        let tmp = tempfile::tempdir().unwrap();
        let root = tmp.path().join("src");
        std::fs::create_dir(&root).unwrap();
        std::fs::write(root.join("settings.py"), "MINUTES = 30\n").unwrap();
        std::fs::create_dir(root.join("SETTINGS")).unwrap();
        let (resp, _, _) = crate::run_with_options(
            &root,
            Request::InspectFact {
                symbol: "settings.MINUTES",
            },
            None,
            QueryOptions {
                scoped: true,
                ..Default::default()
            },
        );
        assert!(
            matches!(resp, Response::Unknown { .. }),
            "expected Unknown when SETTINGS dir shadows settings.py"
        );
    }

    #[test]
    fn memory_strategy_detects_edits_deletions_and_ignores_db() {
        let tmp = tempfile::tempdir().unwrap();
        let root = tmp.path().join("src");
        std::fs::create_dir(&root).unwrap();
        std::fs::write(root.join("settings.py"), "MINUTES = 30\n").unwrap();
        std::fs::write(
            root.join("session.py"),
            "from settings import MINUTES\nTTL_SECONDS = MINUTES * 60\n",
        )
        .unwrap();
        let db = tmp.path().join("never.sqlite");
        let session = Session::new(
            root.clone(),
            Some(db.clone()),
            QueryOptions {
                scoped: true,
                ..Default::default()
            },
            false,
            Some(Strategy::Memory),
        )
        .unwrap();
        assert!(matches!(
            session
                .query(Request::InspectFact {
                    symbol: "session.TTL_SECONDS"
                })
                .0,
            Response::Verified {
                value: crate::FactValue::Int(1800),
                ..
            }
        ));
        assert!(matches!(
            session
                .query(Request::InspectFact {
                    symbol: "session.TTL_SECONDS"
                })
                .0,
            Response::Verified {
                value: crate::FactValue::Int(1800),
                ..
            }
        ));
        assert!(!db.exists());
        assert!(session.memory_stats().hits >= 2);
        // Edit with comment-only shift keeps value 1800 but updates evidence line.
        std::fs::write(root.join("settings.py"), "# shift\nMINUTES = 30\n").unwrap();
        let (r, _, _) = session.query(Request::InspectFact {
            symbol: "session.TTL_SECONDS",
        });
        match r {
            Response::Verified {
                value, evidence, ..
            } => {
                assert_eq!(value, crate::FactValue::Int(1800));
                assert_eq!(evidence[0].location.line, 2);
            }
            _ => panic!("expected verified response"),
        }
        // Delete dependency -> Unknown immediately.
        std::fs::remove_file(root.join("settings.py")).unwrap();
        assert!(matches!(
            session
                .query(Request::InspectFact {
                    symbol: "session.TTL_SECONDS"
                })
                .0,
            Response::Unknown { .. }
        ));
    }
}
