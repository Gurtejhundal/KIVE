# KIVE engineering decisions

- **One core library.** The reader, verifier and SQLite adapter have separate modules. Keeping the existing crate boundaries avoids splitting tightly coupled evidence types prematurely. The storage adapter owns SQL and the verifier owns evaluation.
- **Fresh by default.** Explicit database selection preserves the original CLI workflow and gives experiments a reproducible baseline. The migration changes package and executable names while retaining the database schema and verifier identifier.
- **Demand-driven evaluation.** SQLite recursive queries already traverse the old reverse edges. Re-resolve requested inputs before arithmetic reuse. Petgraph would duplicate graph storage at this scale. Consider it if measurements establish a need.
- **Current bytes and current paths.** A missing event cannot certify freshness. Full scans detect new competing directories, deleted files and edits with unchanged timestamps. M4 deferred Notify because event gaps still require independent observation. Preserve a conservative fallback.
- **Separate proof from value.** A moved declaration or equal-valued import changes what the user should see. Reuse pure computation only when the operation and ordered values match. Publish evidence and edges together.
- **Dependencies by milestone.** Consider Tokio for MCP and Criterion for isolated benchmarks when justified. The current regression replay uses real CLI processes.
- **Official MCP SDK in a separate crate.** M3 uses `rmcp 3.17.1` (`modelcontextprotocol/rust-sdk`, Apache-2.0 with MIT transition preamble) with `default-features = false` (`server`, `transport-io`) in a dedicated `crates/mcp` (`kive-mcp`) crate rather than adding async runtime dependencies to `kive-cli`. Tool handlers use direct `ServerHandler` implementation without proc macros so input/output schemas, `readOnlyHint` annotations, context budgets and structured errors stay explicit.
- **Read-only provenance without cached value exposure.** `kive-core::inspect_provenance` opens SQLite read-only (`SQLITE_OPEN_READ_ONLY | SQLITE_OPEN_NOFOLLOW`), never creates or writes a database file, never exposes unverified cached integer values, and keeps the M2 SQLite schema and verifier policy unchanged. `cache-reset` remains CLI-only.
- **Windows identity after audit.** A sanitized client reproduced a four-parse scope split. Use the OS process token SID with a domain separator. Never merge legacy environment-derived scopes. Keep schema and expression policy identifiers unchanged because row formats and computation semantics remain compatible.
- **Payload-scoped MCP budgets and bounded concurrency.** `kive-mcp`'s `max_bytes` measures the single compact JSON payload (`structuredContent` / `content[0].text`), not the outer JSON-RPC envelope (which duplicates the payload across `content` and `structuredContent` for client compatibility). A `tokio::sync::Semaphore` caps concurrent blocking `kive-core` queries at 8 to bound memory and thread growth under pipelined request bursts.
- **Constrain the data boundary.** Reject hard-linked inputs and cache aliases, preflight SQLite sidecars, and recheck the canonical MCP root. A private, stable parent remains required. Retain permits during canceled blocking jobs.
- **Separate admission from computation.** Scoped fact admission is explicit because unrelated syntax errors and conflicts may go unseen. Reuse the exact verifier and expression policy. Retain full search and provenance. Validate discovered names, exclusions and bytes again. Compare live bindings before consulting value signatures.
- **Measure inventory costs.** Keep exact name enumeration for portability, including on case-insensitive volumes. Raise module and directory limits only by explicit operator flag. Preserve byte, depth and traversal bounds. See the [alternatives](m4-architecture.md).
- **M4.1 candidate set.** Preserve full versus scoped admission. Keep fixed persistence mandatory when selected. Allow optional participation only under explicit auto. Never recover a failed mandatory proof by silently changing strategy.
- **Bounded session estimates.** Use recent observed parsing work and stable content as cost hints. Avoid persistent statistics, directory scans for features and oracle feedback. Reset stale costs after a changed observation. Keep the selector experimental after [negative held-out results](benchmarks/m4.1-results.md).
- **Improve fixed paths first.** Queue configured writers, cache prepared statements per connection, skip clean matching upserts, avoid fresh-only signature work and preserve both inventories. Keep per-request SQLite opens for path and replacement checks.
- **M4.2 plan-bound writer permits, visit dedup and opt-in compact MCP.** Acquire the single SQLite writer permit only for planned `persistent` calls via `Session::plan` + `Session::execute_plan`, so `auto` calls selecting `fresh` run concurrently up to the 8-query worker gate and bypass external DB locks. Deduplicate queued `(module, name)` pairs in `scoped.rs` before consuming `discovery_visits`. Tighten `outputSchema` with explicit `required` arrays and `additionalProperties: false`. Offer opt-in `--compact` (omits `diagnostics.stats` unless `--metrics` is set and shortens tool descriptions) without dropping evidence or changing default behavior. Leave M4.1 `auto` untuned on held-out seeds. [M4.2 record](decisions/m4.2-stabilization.md) · [M4.2 results](benchmarks/m4.2-results.md)

## Session references and experiment integrity

Use a random 128-bit opaque ID for each minimal evidence reference.
A sequential counter restarted at k1 and could resolve an old reference
to an unrelated new fact. Live revalidation and bounded eviction still apply.
The ID is a lookup key, not an authorization mechanism. The getrandom
package was already locked and attributed. This change increases payload
bytes and requires fresh measurements. It does not alter persisted facts.

Keep tool protocol failures distinct from valid Unknown results. Record
provenance success only when the requested graph or change information
is present. Measure native file payloads before the mock derives evidence.

## Historical M5.3 model-facing context compaction and audit recovery

Separate engine-internal cryptographic verification metadata from compact
model-facing MCP responses via opt-in `--evidence-mode compact` (`[path, line]`)
and `--evidence-mode compact-source` (`[path, line, source]`), requiring
`--minimal` and leaving `--evidence-mode full` as the unchanged default. An
archived 14-variant ablation associated the digest-free variant with a `47.0%` drop in
`A_full_inline`'s token overhead, while readable keys (`status`, `value`, `ref`,
`evidence`) cost only 1 token more than single-letter keys. The original compact handles used
a 48-bit OS-random per-session base62 prefix plus monotonic intra-session
sequence (`<8b62>-<seq>`), bound to the originating server session and
workspace with FIFO eviction at 256 entries, failing closed if randomness fails.
Handles are never trusted as proof: `op="e"` and the new `op="a"` audit
recovery operation always revalidate live source bytes and full BLAKE3 digests.
Zero new Cargo dependencies were added. [Architecture](m5.3-architecture.md) ·
[Results](benchmarks/m5.3-results.md).

## M5.3.1 corrective decisions

Admit ASCII identifier tokens throughout participating modules. A faithful Python implementation of NFKC would also need compatible identifier classes, Unicode tables, normalized resolution and original byte spans. Partial normalization risks new collisions. Rejecting unsupported identifiers aligns with the public subset and needs no new dependencies. Isolate earlier results with policy v3 and preserve prior SQLite scopes.

Use 22 base62 digits to preserve all 128 random prefix bits. Maintain the checked sequence, FIFO and live audit checks. Make Windows connection release explicit and index potential case shadows within each independent observation. Keep storage strategy independent of rendering. The [local comparison](benchmarks/m5.3.1/README.md) provides no basis for changing defaults.
