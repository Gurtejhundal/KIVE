# KIVE project context

KIVE means Knowledge Indexing and Verification Engine. The Rust executable is `kive`. Our working principle is to minimize unnecessary computation while making every verified answer traceable to authoritative source.

[Gurtejhundal/KIVE](https://github.com/Gurtejhundal/KIVE) owns engineering work. The [informational repository](https://github.com/Gurtejhundal/we-will-name-it) owns the public site, presentation and recruitment. Keep their histories, remotes and workflows independent.

## Current implementation

M1 introduced Tree-sitter Python parsing, bounded retrieval and deterministic static integer verification. M2 added bundled SQLite through rusqlite, transactional updates, BLAKE3 fingerprints, reverse dependency traversal and selective evaluation. Both were developed together before migration. The three engine modules share kive-core. kive-contracts retains the original evidence and answer interfaces. kive-cli uses Clap and Serde. [Engineering decisions](docs/decisions.md)

Treat the database as a source of candidates. Recheck positive and missing input paths from the flat inventory, resolve bindings, compare operations and ordered input values, and refresh spans independently of value reuse. Unsupported proofs abstain. The current inventory scan substitutes for a durable negative lookup index. New module layouts will require explicit tracking of all admissible alternatives.

## Research and boundaries

The working paper is *KIVE: Separating Value Reuse from Evidence Validation in Coding Agents*. A January 2027 IEEE-style working draft exists separately. The finite Python model examined 144 transitions under four policies. Its experiment source was unavailable during migration. Theory, that finite model, the Rust synthetic replay, future held-out repositories and future agent trials are distinct evidence sources.

The original and migrated 100-edit Rust replays each yielded 60 correct values and 40 expected abstentions. Both modes read 980 files counting repeated reads. The [reproduction report](docs/benchmarks/migration.md) records counters separately. Static verification covers flat Python modules. Linked worktrees require fresh mode. A live source scan cannot guarantee an immutable snapshot. Real-world costs, latency and token usage remain open.

Aim for 100% correctness within scope, zero stale reuse and no regression against fresh evaluation. Report coverage and abstentions. Experimental reduction targets are 40% uncached input tokens, 25% execution cost and 25% repeated-task latency.

## Scope

Phase 1 is KIVE. Later products may include an AI-native filesystem that uses KIVE and a separate file manager built above that filesystem. They may have independent names, repositories and release cycles. Keep storage modular and limit current development to KIVE. See [M1–M7](ROADMAP.md) and [current status](STATUS.md).
