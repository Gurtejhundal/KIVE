# KIVE M4 architecture

## Choice and scope

M4 adds an operator-selected read plan for flat Python static integer facts. Full observation stays the default for CLI and MCP. Enable `--scoped` on the executable, with or without `--db`. Source search and provenance always inspect the full eligible inventory because they promise workspace results. No MCP input can opt into broader limits or supply a path. The [consistency model](m4-consistency-model.md) explains when the modes may disagree.

```sh
cargo build --release --workspace --locked
target/release/kive --root fixtures/m1 --db target/demo.sqlite --scoped --stats inspect-fact session.TTL_SECONDS
target/release/kive-mcp --root fixtures/m1 --db target/demo.sqlite --scoped --metrics
```

## Why 980 reads?

Before M4 every attempt enumerated the root, applied exclusions, opened and read each eligible candidate, fingerprinted it and looked up or parsed its analysis. SQLite avoided parses and arithmetic without proving the working files unchanged. The verifier resolved bindings and sliced evidence from memory with zero additional source opens. Before publishing, another observation compared actual bytes, membership and conflicts. On the 100 edits those passes cost 490 + 490 source reads in each original mode. For the normalized release fixture each pass accounted for 30,950 bytes. The CLI process started anew on every query. MCP kept its runtime alive but still opened a connection and executed both observations per query. Branch labels and ignore files are separate control reads.

## Data flow

1. `kive_core::run_with_options` validates the target, canonicalizes the root and opens an optional external SQLite database. Old public entry points select full observation. A persistent attempt reads the branch label and holds an IMMEDIATE transaction.
2. `workspace::Inventory` builds a bounded sorted set of exact root names and compiles ignore rules. A case-insensitive path probe alone could resolve a different spelling or short alias. The scoped plan starts from the requested module and binding. For a first visit it checks an eligible exact filename and same-name conflicting directories or links. Exclusions, regular file checks, no-follow opens, link counts, bounded reads and sensitivity screening are shared. A set records attempted modules including absent candidates.
3. `scoped::index` uses a stack of binding pairs and visited sets. For each observed module compare its digest to that module's stored digest only. Invalidate changed or missing rows and their old consumers through the existing recursive SQL. Never mark an unvisited row deleted. Load checksummed analysis on an exact digest hit or parse once. Walk expression names and local import targets from current unique bindings. Cycles terminate in planning. Unsupported or missing bindings go to the ordinary verifier. Discovery can over-read a failing expression but cannot certify it.
4. A catalog borrows the request-local source strings and owns analyses. One common verifier enforces static module policy, uniqueness, depth, visit limits, binding order, checked i64 arithmetic and cycles. Resolve every ordered input before comparing memo signatures. Reconstruct evidence from current spans even after arithmetic reuse. Stage completed facts and positional edges. Diagnostic changes cover **observed** modules only. Stored analyses outside the closure remain candidates.
5. Rebuild the exact name inventory and rules, re-read every attempted eligible module and compare bytes, exclusions, ambiguity and negative lookups. Any detected drift invalidates the attempt. A comparison mismatch rolls back and retries once. Unsafe I/O or conflicting resolution can fail immediately. Commit only after checking the branch label too. Valid indexing and dirty state can be retained on semantic Unknown. No failed proof is published as verified.

`--large-workspace` separately raises the flat directory limit from 4,096 to 20,000 entries and the indexed module cap from 128 to 10,000. The 256 KiB file and 4 MiB aggregate source limits still apply per observation. The latter count screened bytes. Scoped module limits apply to the visited set of admitted files. Large mode is intended for controlled experiments. The verifier retains a 48 depth and 4,096 visit bound. Discovery also caps work at 4,096 visits. Output budgets apply after work.

## Alternatives considered

| Approach | Decision and rationale |
|---|---|
| Dependency-directed reads | Selected. Explicit imports and local names define a finite closure. Re-resolve from current analysis, including newly introduced targets. Old edges alone omit new paths. |
| Persistent workspace manifest | Reuse the existing scoped files table as an analysis index. No new generation or durable negative index. A mutable directory can acquire candidates offline. Enumerating names twice avoids trusting historical completeness. |
| [Notify](https://docs.rs/notify/latest/notify/) | Deferred. A watcher could prioritize refreshes for long-lived clients. Create, delete, directory, rename and modify events can coalesce or be missed. Overflow, restart or offline edits would require rediscovery. No event stream is required and no real overflow experiment is claimed. |
| Immutable snapshots and Git | An actually pinned content tree could support a reusable complete manifest and avoid the second pass. It changes how untracked, ignored, unsaved and modified files are treated. HEAD alone identifies neither those bytes nor an immutable checkout. No immutable backend implemented or measured. |
| Metadata shortcuts | Size, timestamps and IDs can suggest change. Equality cannot certify content, even with nanosecond timestamps. Every relevant source is read again. |
| Directory hashes or Merkle trees | Recomputing trusted leaves on a mutable directory still costs a content scan. Incremental hashes require trustworthy invalidation. The measurable costs here favor exact names and scoped file fingerprints. |
| Request-local deduplication | One buffer, one fingerprint and at most one analysis per reached file per attempt. A second content read is purposeful validation. Binding memoization preserves ordered duplicate operands. Reads are sequential within one job. |
| Resident MCP state | Reuse the runtime and bounded workers. Use SQLite across processes. No process-local freshness cache, permanent file buffers or background index. Database growth and async queue growth remain operational limits. |

## Costs

For N names, K reached modules, B reached bytes and P planned binding references, two inventories cost O(N log N) comparisons and O(N) names, plus ignore matching. Source work is O(B) for bounded reads, comparison and hashing, with O(K log N) name probes. Discovery uses O(P log P + P log K) ordered-map work plus binding lookups. Parsing, analysis deserialization, expression evaluation, evidence rendering, SQLite index lookups and old reverse-reachability are additional. Invalidation can revisit an affected subgraph for each changed module. Full observation pays source costs on the entire eligible set. Extra scoped point lookups and discovery can lose when K approaches the eligible count. Both modes retain analysis, evidence and buffers proportional to the working set. A full second snapshot may hold another copy. Scoped validation streams the second pass a file at a time.

See [measurements](benchmarks/m4-results.md) and [M3 audit](m3-audit.md).
