//! Bounded, thread-safe L1 in-memory analysis cache.
//!
//! Entries are keyed by `(canonical_root, verifier_version, module, full_blake3_digest)`.
//! Because `Analysis::parse` is a pure function of `(module, exact_utf8_bytes, verifier_version)`,
//! a hit is only possible when freshly observed live bytes hash to the exact 256-bit digest.
//! No timestamps, file sizes, or watcher events are ever used for validity.
use crate::reader::Analysis;
use std::collections::{HashMap, VecDeque};
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex};

pub const DEFAULT_MAX_ENTRIES: usize = 256;
pub const DEFAULT_MAX_BYTES: usize = 8 * 1024 * 1024;

#[derive(Debug, Clone, PartialEq, Eq, Hash)]
struct Key {
    root: PathBuf,
    version: &'static str,
    module: String,
    digest: String,
}

#[derive(Debug, Clone, Copy, Default)]
pub struct MemoryStats {
    pub entries: usize,
    pub used_bytes: usize,
    pub hits: u64,
    pub misses: u64,
    pub evictions: u64,
}

struct Inner {
    entries: HashMap<Key, (Arc<Analysis>, usize)>,
    order: VecDeque<Key>,
    used_bytes: usize,
    hits: u64,
    misses: u64,
    evictions: u64,
}

pub struct MemoryCache {
    max_entries: usize,
    max_bytes: usize,
    inner: Mutex<Inner>,
}

impl std::fmt::Debug for MemoryCache {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        let s = self.stats();
        f.debug_struct("MemoryCache")
            .field("entries", &s.entries)
            .field("used_bytes", &s.used_bytes)
            .field("hits", &s.hits)
            .field("misses", &s.misses)
            .field("evictions", &s.evictions)
            .finish()
    }
}

impl Default for MemoryCache {
    fn default() -> Self {
        Self::new(DEFAULT_MAX_ENTRIES, DEFAULT_MAX_BYTES)
    }
}

fn approx_analysis_bytes(analysis: &Analysis) -> usize {
    let mut bytes = 128usize;
    for (name, bindings) in &analysis.bindings {
        bytes = bytes.saturating_add(name.len() + 32);
        for b in bindings {
            let expr_bytes = match &b.kind {
                crate::reader::Kind::Assignment(Ok(expr)) => expr.approx_bytes(),
                crate::reader::Kind::Assignment(Err(msg)) => msg.len(),
                crate::reader::Kind::Import(m, t) => m.len() + t.len(),
                crate::reader::Kind::UnresolvedImport(msg) => msg.len(),
                crate::reader::Kind::Definition => 0,
            };
            bytes = bytes.saturating_add(
                128 + expr_bytes + b.calls.iter().map(|c| c.len() + 16).sum::<usize>(),
            );
        }
    }
    bytes
}

impl MemoryCache {
    pub fn new(max_entries: usize, max_bytes: usize) -> Self {
        Self {
            max_entries,
            max_bytes,
            inner: Mutex::new(Inner {
                entries: HashMap::new(),
                order: VecDeque::new(),
                used_bytes: 0,
                hits: 0,
                misses: 0,
                evictions: 0,
            }),
        }
    }

    pub fn get(
        &self,
        root: &Path,
        version: &'static str,
        module: &str,
        digest: &str,
    ) -> Option<Arc<Analysis>> {
        let key = Key {
            root: root.to_path_buf(),
            version,
            module: module.to_owned(),
            digest: digest.to_owned(),
        };
        let mut inner = self.inner.lock().ok()?;
        if let Some((analysis, _)) = inner.entries.get(&key) {
            let analysis = Arc::clone(analysis);
            inner.hits += 1;
            if let Some(pos) = inner.order.iter().position(|k| k == &key) {
                inner.order.remove(pos);
                inner.order.push_back(key);
            }
            Some(analysis)
        } else {
            inner.misses += 1;
            None
        }
    }

    pub fn insert(
        &self,
        root: &Path,
        version: &'static str,
        module: &str,
        digest: &str,
        analysis: Arc<Analysis>,
    ) {
        if self.max_entries == 0 || self.max_bytes == 0 {
            return;
        }
        let cost = approx_analysis_bytes(&analysis);
        if cost > self.max_bytes {
            return;
        }
        let key = Key {
            root: root.to_path_buf(),
            version,
            module: module.to_owned(),
            digest: digest.to_owned(),
        };
        let Ok(mut inner) = self.inner.lock() else {
            return;
        };
        if let Some((_, old_cost)) = inner.entries.insert(key.clone(), (analysis, cost)) {
            inner.used_bytes = inner.used_bytes.saturating_sub(old_cost);
            if let Some(pos) = inner.order.iter().position(|k| k == &key) {
                inner.order.remove(pos);
            }
        }
        inner.used_bytes = inner.used_bytes.saturating_add(cost);
        inner.order.push_back(key);
        while inner.entries.len() > self.max_entries || inner.used_bytes > self.max_bytes {
            let Some(oldest) = inner.order.pop_front() else {
                break;
            };
            if let Some((_, old_cost)) = inner.entries.remove(&oldest) {
                inner.used_bytes = inner.used_bytes.saturating_sub(old_cost);
                inner.evictions += 1;
            }
        }
    }

    pub fn clear(&self) {
        if let Ok(mut inner) = self.inner.lock() {
            inner.entries.clear();
            inner.order.clear();
            inner.used_bytes = 0;
        }
    }

    pub fn stats(&self) -> MemoryStats {
        let Ok(inner) = self.inner.lock() else {
            return MemoryStats::default();
        };
        MemoryStats {
            entries: inner.entries.len(),
            used_bytes: inner.used_bytes,
            hits: inner.hits,
            misses: inner.misses,
            evictions: inner.evictions,
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::reader::Analysis;
    use std::path::Path;

    fn parse(name: &str, src: &str) -> Arc<Analysis> {
        let mut p = crate::parser().unwrap();
        Arc::new(Analysis::parse(&mut p, name, src).unwrap())
    }

    #[test]
    fn isolates_workspace_and_digest_and_evicts_lru() {
        let cache = MemoryCache::new(2, 1024 * 1024);
        let r1 = Path::new("/ws1");
        let r2 = Path::new("/ws2");
        let a1 = parse("m", "X = 1\n");
        let a2 = parse("m", "X = 2\n");
        let a3 = parse("m", "X = 3\n");
        cache.insert(r1, "v1", "m", "d1", Arc::clone(&a1));
        assert!(cache.get(r2, "v1", "m", "d1").is_none()); // workspace isolated
        assert!(cache.get(r1, "v2", "m", "d1").is_none()); // version isolated
        assert!(cache.get(r1, "v1", "m", "d2").is_none()); // digest isolated
        cache.insert(r1, "v1", "m", "d2", Arc::clone(&a2));
        // Touch d1 so d2 becomes LRU
        assert!(cache.get(r1, "v1", "m", "d1").is_some());
        cache.insert(r1, "v1", "m", "d3", Arc::clone(&a3));
        assert!(cache.get(r1, "v1", "m", "d2").is_none()); // d2 evicted
        assert!(cache.get(r1, "v1", "m", "d1").is_some());
        assert!(cache.get(r1, "v1", "m", "d3").is_some());
        assert_eq!(cache.stats().evictions, 1);

        // Oversized entry is skipped without disturbing existing entries
        let tiny = MemoryCache::new(4, 16);
        tiny.insert(r1, "v1", "m", "d1", a1);
        assert_eq!(tiny.stats().entries, 0);
    }
}
