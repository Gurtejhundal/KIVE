//! Optional execution policy. History is bounded, local to one operator
//! session and never passed to the verifier as proof or as a source index.
use crate::{execute, QueryMeta, QueryOptions, Request, Response, Stats};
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
}

impl FromStr for Strategy {
    type Err = &'static str;
    fn from_str(s: &str) -> Result<Self, Self::Err> {
        match s {
            "auto" => Ok(Self::Auto),
            "fresh" => Ok(Self::Fresh),
            "persistent" => Ok(Self::Persistent),
            _ => Err("expected auto, fresh or persistent"),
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
        } else if !persistent {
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

#[derive(Debug)]
pub struct Session {
    root: PathBuf,
    db: Option<PathBuf>,
    policy: QueryOptions,
    requested: Strategy,
    explicit: bool,
    history: Mutex<VecDeque<(String, History)>>,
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
            db: db.filter(|_| requested != Strategy::Fresh),
            policy,
            requested,
            explicit: strategy.is_some(),
            history: Mutex::default(),
        })
    }
    pub fn db(&self) -> Option<&Path> {
        self.db.as_deref()
    }
    pub fn requested(&self) -> Strategy {
        self.requested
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
        let learn = self.requested == Strategy::Auto && self.db.is_some();
        let key = if learn {
            match request {
                Request::FindSource { query, depth } if query.len() <= 256 => {
                    Some(format!("source:{depth}:{query}"))
                }
                Request::InspectFact { symbol } if symbol.len() <= 256 => {
                    Some(format!("fact:{symbol}"))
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
        let mut decision = decide(self.requested, self.db.is_some(), history, scoped);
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
            return crate::run_with_options(&self.root, request, self.db(), self.policy);
        }
        let Plan {
            key,
            mut decision,
            learn,
            ..
        } = plan;
        let persistent = decision.selected == Strategy::Persistent;
        let db = self.db().filter(|_| persistent);
        let engine = Instant::now();
        let (response, mut stats, meta) = execute(&self.root, request, db, self.policy, learn);
        decision.engine_ns = engine.elapsed().as_nanos() as u64;
        let update = Instant::now();
        if stats.retries == 0
            && matches!(
                response,
                Response::Verified { .. } | Response::Source { .. }
            )
        {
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
            .push_back(("fact:m.X".into(), h));
        let (resp, exec_stats, meta) = session.execute_plan(req, plan);
        assert!(matches!(resp, Response::Verified { value: 7, .. }));
        assert_eq!(meta.mode, "fresh");
        assert_eq!(exec_stats.execution.unwrap().selected, Strategy::Fresh);
    }
}
