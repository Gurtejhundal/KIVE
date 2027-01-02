# KIVE architecture and design goals

Source remains authoritative. M1 and M2 implement the initial flat static subset described in [the reader guide](m1.md) and [the persistence guide](m2.md). M5.5 expands this conservatively to `python-flat-v4` (`FactValue`, hex/bin/oct literals, docstrings, constant expressions, nested `src/` package layouts, static relative imports, undecorated `def` coexistence) with context-aware `KI-21` restrictions ([design](m5.5-capability-expansion.md) · [security policy](security-policy.md)). M5.6 advances policy to `python-flat-v5/ts-0.27.3/python-0.25.0/selective-v1` (closing three `v4` soundness holes, adding conservative selective admission for provably pure siblings with `selective_static_*` labels, transitive unused-import purity validation, and hardened `sensitive.rs`; [M5.6 design](m5.6-selective-verification.md)). The sections below also describe longer-term design goals.

## Read Engine
Resolve a task into relevant symbols, claims and evidence. Rank candidates using lexical, structural and optionally semantic retrieval. Prefer compact valid evidence when sufficient; expand to source excerpts or full files when uncertainty warrants it.

## Knowledge Engine
Store claims with stable identifiers, source locations and content fingerprints, dependency IDs, verification method, status and revision. Suggested statuses: verified, stale, unknown, contradicted. Model-generated summaries are not automatically verified.

## Revalidation Engine
Observe filesystem or Git changes. Map edits to changed symbols and evidence, propagate invalidation along dependency edges, then run deterministic checks, tests or model-assisted review as appropriate. If impact cannot be established safely, invalidate conservatively. Never silently serve stale claims as verified.

## Information layers
Original source; structural symbols; relationships; semantic claims; verified findings; change history.

## Example lifecycle
1. Index an authentication module.
2. Extract and verify a session-expiry claim.
3. Retrieve that claim in a later session.
4. Detect an expiry constant change.
5. Invalidate dependent claims and reverify them.
6. Return updated evidence or unknown status.

## Integration
Expose retrieval and verification operations through a CLI or MCP interface. Treat repository content as untrusted data, isolate workspaces, and avoid indexing secrets. Agent compatibility requires an explicit integration.

## Rust interfaces

The [contracts crate](../crates/contracts/src/lib.rs) defines the first static integer experiment. A query identifies the workspace, revision and symbol. KnowledgeStore returns an untrusted candidate. Reader locates current source evidence. Revalidator checks the expression and dependencies, then returns Verified with evidence or Unknown with a reason. Save only current verified claims. Reject a changed snapshot before committing.

| Component | Proposed technology |
|---|---|
| Reader | Tree-sitter |
| Storage and graph | SQLite and Petgraph |
| File events and fingerprints | Notify and BLAKE3 |
| Serialization and runtime | Serde and Tokio |
| Agent tools | Clap CLI and MCP |

Petgraph and Notify remain conditional. `kive-mcp` provides read-only MCP stdio access via `rmcp` and Tokio in a separate crate above `kive-core`. The initial contracts crate has no third-party dependencies. File events are hints. Recheck digests even if no event arrived. See the [edit walkthrough](timeout-walkthrough.md) and [M3 MCP guide](m3.md).

## Implemented observation policies

Both front ends use `kive_core::run_with_options`. Full observation is the default. M4 can opt into current binding discovery followed by a second observation of all attempted modules for static facts. A partial index never proves that untouched files were deleted. SQLite recursive traversal handles invalidation. No background watcher is required. Windows persistence uses the process token SID. For details see the [M3 audit](m3-audit.md), [M4 design](m4-architecture.md) and [consistency boundary](m4-consistency-model.md).

## M4.1 execution selection, M4.2 stabilization, M4.3 tiers, and M5.3 context compaction

The core `Session` binds workspace, cache, query options, bounded cost history (branch-prefixed when `--db` is set), bounded L1 `MemoryCache` (`Arc<Analysis>`, `256` entries / `8 MiB`, keyed by `(root, VERSION, module, full_blake3_digest)`), and a `FileId`-verified reusable SQLite `Connection`. M4.2 locks strategy via `Session::plan` / `execute_plan` and acquires the single writer permit only for planned `persistent` calls. M4.3 adds opt-in `Strategy::Memory` / `Strategy::Tiered` (lazy RO L2 + one-time L2 promotion) and the opt-in `--minimal` single-tool MCP profile (`kive`, `op=f|s|e|p|a`, optional inline `e: true`, text-only JSON, live-revalidated `EvidenceRefs`).

M5.3 separates engine-internal cryptographic verification metadata from compact model-facing payloads via opt-in `--evidence-mode compact` (`[path, line]`) and `--evidence-mode compact-source` (`[path, line, source]`), requiring `--minimal` while keeping `--evidence-mode full` as the unchanged default. Compact handles use `<22 base62>-<seq>` (128-bit OS CSPRNG prefix + monotonic counter, session/workspace-bound, FIFO `256`, fail-closed). Handles are never trusted as proof: `op="e"` and `op="a"` (full BLAKE3 audit recovery) always revalidate live source bytes and digests. [M4.2 results](benchmarks/m4.2-results.md) · [M4.3 results](benchmarks/m4.3-results.md) · [M4.3 decisions](decisions/m4.3-communication-and-tiers.md) · [M5.3 architecture](m5.3-architecture.md)

## M5.3.1 proof and storage boundaries

The public query interface accepts ASCII identifiers. The reader now applies the same restriction to assignment targets, local aliases, imported modules and names, and identifier nodes within admitted expressions. An unsupported spelling prevents fact verification for that participating module. Comments and string contents are unaffected. Raw source lookup remains a hint. The proof path checks module admission before resolution, including discovered dependencies. Policy `python-flat-v3` isolates L1 analysis keys and L2 workspace scopes. No schema rewrite is required.

On Windows, a lazy per-inventory index maps ASCII-folded potential shadows to all exact entry indices. Neither observation is shared across queries or with the other observation. Case, link and conflict checks remain live. A caller with exclusive access may use `Session::release_connection()` before database maintenance. It drops the idle connection and leaves in-memory analyses subject to the usual checks. Other processes and active handles must be coordinated separately. See the [corrective report](benchmarks/m5.3.1/README.md).
