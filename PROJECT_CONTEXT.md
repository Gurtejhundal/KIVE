# KIVE project context

KIVE means Knowledge Indexing and Verification Engine. The Rust executable is `kive`. Our working principle is to minimize unnecessary computation while making every verified answer traceable to authoritative source.

[Gurtejhundal/KIVE](https://github.com/Gurtejhundal/KIVE) owns engineering work. The [informational repository](https://github.com/Gurtejhundal/we-will-name-it) owns the public site, presentation and recruitment. Keep their histories, remotes and workflows independent.

## Current implementation

M1 introduced Tree-sitter Python parsing, bounded retrieval and deterministic static integer verification. M2 added bundled SQLite through rusqlite, transactional updates, BLAKE3 fingerprints, reverse dependency traversal and selective evaluation. Both were developed together before migration. The three engine modules share kive-core. kive-contracts retains the original evidence and answer interfaces. kive-cli uses Clap and Serde. M3 adds `kive-mcp` (unpublished local work) as a read-only stdio MCP server built on the official `rmcp` 3.17.1 SDK, Tokio and Schemars, reusing `kive-core` with bounded query concurrency (8 permits), payload-scoped context budgets, and read-only provenance diagnostics (`busy` distinguished from `corrupt`) without changing the SQLite schema or verification policy. [Engineering decisions](docs/decisions.md)

Treat the database as a source of candidates. Recheck positive and missing input paths from the flat inventory, resolve bindings, compare operations and ordered input values, and refresh spans independently of value reuse. Unsupported proofs abstain. The current inventory scan substitutes for a durable negative lookup index. New module layouts will require explicit tracking of all admissible alternatives.

M3 audit repairs include process-token SID partitioning on Windows. Old environment-derived partitions remain isolated. Inputs and caches reject multiple hard links. [Audit](docs/m3-audit.md)

M4 adds operator-only `--scoped` for facts and `--large-workspace` for controlled scaling. Full scans remain the default. Scoped mode discovers current imports and validates attempted candidates twice. A clean database row alone never establishes freshness. Unrelated invalid modules may be outside the scoped claim. See [architecture](docs/m4-architecture.md), [consistency](docs/m4-consistency-model.md) and [measurements](docs/benchmarks/m4-results.md).

M4.1 introduces the shared Session for explicit fixed or adaptive storage strategy. The default, verification scope and second observation remain independent of selection. History lives only in the process. A CLI restart has no training samples. Auto permits a cold fresh decision even with a database. See [cost model](docs/m4.1-cost-model.md), [scope](docs/m4.1-consistency-model.md) and [report](docs/benchmarks/m4.1-results.md). Keep all M4 measurements as historical results.

M4.2 stabilizes `Session::plan` / `execute_plan` so `kive-mcp` acquires its SQLite writer permit only for planned `persistent` calls, deduplicates queued `(module, name)` pairs in `scoped.rs` before `MAX_VISITS`, tightens `outputSchema` definitions, adds opt-in `--compact` MCP output (preserving full evidence while omitting `diagnostics.stats` unless `--metrics` is set), adds `--bin-dir` across MCP scripts, and passed GitHub Actions on Ubuntu, Windows, and macOS (PR #1). M4.3 adds the experimental `--minimal` single-tool MCP interface (`kive`, `op=f|s|e|p`, live-revalidated refs), safe L2 SQLite optimizations (`OnceLock` SID, `SELECT`-before-`INSERT`, skip empty commits, `FileId`-verified connection reuse), bounded L1 `MemoryCache`, and `Strategy::Memory`/`Tiered`. [M4.3 results](docs/benchmarks/m4.3-results.md) · [M4.3 decisions](docs/decisions/m4.3-communication-and-tiers.md). An offline mock-adapter M5 harness lives in [benchmarks/m5/](benchmarks/m5/README.md) with zero paid API calls. For full takeover onboarding and proposed next steps see [docs/handover.md](docs/handover.md) and [docs/m5-plan.md](docs/m5-plan.md).

Use the [review rerun](docs/benchmarks/review-699b6b1.md) for current communication and provenance measurements. Old native byte totals include proof material generated inside the mock. Minimal evidence references expire on restart, even when facts persist in SQLite.

## Research and boundaries

The working paper is *KIVE: Separating Value Reuse from Evidence Validation in Coding Agents*. A January 2027 IEEE-style working draft exists separately. The finite Python model examined 144 transitions under four policies. Its experiment source was unavailable during migration. Theory, that finite model, the Rust synthetic replay, future held-out repositories and future agent trials are distinct evidence sources.

The original and migrated 100-edit Rust replays each yielded 60 correct values and 40 expected abstentions. Both modes read 980 files counting repeated reads. The [reproduction report](docs/benchmarks/migration.md) records counters separately. Static verification covers flat Python modules. Linked worktrees require fresh mode. A live source scan cannot guarantee an immutable snapshot. Real-world costs, latency and token usage remain open.

Aim for 100% correctness within scope, zero stale reuse and no regression against fresh evaluation. Report coverage and abstentions. Experimental reduction targets are 40% uncached input tokens, 25% execution cost and 25% repeated-task latency.

## Scope

Phase 1 is KIVE. Later products may include an AI-native filesystem that uses KIVE and a separate file manager built above that filesystem. They may have independent names, repositories and release cycles. Keep storage modular and limit current development to KIVE. See [M1–M7](ROADMAP.md) and [current status](STATUS.md).
