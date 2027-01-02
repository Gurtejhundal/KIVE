# KIVE project context

KIVE means Knowledge Indexing and Verification Engine. The Rust CLI executable is `kive` and the read-only stdio MCP server is `kive-mcp`. Our working principle is to minimize unnecessary computation and model-facing context overhead while making every verified answer traceable to authoritative source.

[Gurtejhundal/KIVE](https://github.com/Gurtejhundal/KIVE) owns engineering work. The [informational repository](https://github.com/Gurtejhundal/we-will-name-it) owns the public site, presentation and recruitment. Keep their histories, remotes and workflows independent.

## Primary onboarding

Start with [docs/HANDOVER.md](docs/HANDOVER.md), [docs/RESEARCH_HISTORY.md](docs/RESEARCH_HISTORY.md), [docs/KNOWN_ISSUES.md](docs/KNOWN_ISSUES.md), and [docs/benchmarks/README.md](docs/benchmarks/README.md).

## Current implementation (through local M5.3.1)

- `crates/contracts` (`kive-contracts`): dependency-free shared contracts.
- `crates/engine` (`kive-core`): Tree-sitter Python reader, bounded search, deterministic flat static integer verifier, bundled SQLite store (`APPLICATION_ID = 0x4b453032`, verifier policy `python-flat-v3/ts-0.27.3/python-0.25.0/i64-v1`), BLAKE3 digests, opt-in `--scoped` closure reads (M4), experimental `--strategy auto` (M4.1), bounded L1 `MemoryCache`, safe L2 optimizations, and `Strategy::Memory`/`Tiered` (M4.3).
- `crates/cli` (`kive-cli`): Clap CLI (`find-source`, `inspect-fact`, `cache-reset`).
- `crates/mcp` (`kive-mcp`): read-only stdio MCP server (`rmcp 3.17.1`, Tokio, Schemars) with 8-permit query gate, plan-bound SQLite writer permits (M4.2), payload-scoped `max_bytes`, opt-in `--compact` (M4.2), opt-in `--minimal` (`kive`, `op=f|s|e|p|a`, optional inline `e: true`, M4.3), and opt-in `--evidence-mode compact|compact-source` with `<22 base62>-<seq>` session/workspace-bound handles and live-revalidated `op="a"` full BLAKE3 audit recovery (M5.3). Default full scan, fresh mode, 3-tool MCP, and `--evidence-mode full` are unchanged.

Windows persistence hashes the OS process token SID (`\0windows-token-sid-v1\0`); Unix hashes `geteuid()`. Inputs, caches, and SQLite sidecars reject symlinks, Windows reparse points, and multiple hard links. Value reuse is separated from live evidence validation. Target Python code is never executed or imported.

## Research and boundaries

Working paper: *KIVE: Separating Value Reuse from Evidence Validation in Coding Agents*. A pre-migration finite Python model examined 144 transitions (source absent). Theory, that model, deterministic Rust replays, offline mock harnesses, local `1.5B` Ollama pilots, and future frontier-model / real-repository trials are distinct evidence streams.

M5.3 reported 47.53% lower uncached prompt usage on five forced pairs with empty knowledge storage. Unequal first-turn prefix credit matters. Simple addback yields 27.9% and cannot simulate cold inference. Autonomous success was 0/4 per arm. The [M5.3.1 archive](docs/benchmarks/m5.3.1/README.md) separates the audit, historical reclassification and offline storage experiment. The latter found lower parse counts with SQLite and higher average history time. No live model, financial or general repository conclusions follow.

Use policy v3 throughout the proof closure. Unsupported binding or reference spellings invalidate fact admission in a participating module. Keep comments, literal contents and unrelated modules independent. New SQLite scopes ignore v2 entries without deleting them. A session owner can call `release_connection()` before Windows cache maintenance.

In M5.3.2 (merged in PR #4, `25889cc`), `Strategy::Persistent` reuses `Session`'s bounded L1 `MemoryCache` only after verifying the SQLite `files.analysis` BLAKE3 checksum (`verify_analysis_checksum`), new empty scopes skip redundant `invalidate` CTEs, cold modules skip redundant `SELECT analysis`, and `TierCost::default().ewma_l2_write_ns` is calibrated to `8 ms` (`10 ms` threshold) while keeping `PRAGMA synchronous=FULL`, `schema.sql`, and `python-flat-v3` unchanged. M5.3.2 measurements are **engine-level only** (its `7.9×` in-process `memory` speedup on `2,000L × 25` repeats is not an AI-agent speedup, and in-process L1 memory reuse is distinct from durable cross-process SQLite persistence). [M5.3.2 results](docs/benchmarks/m5.3.2/README.md).

M5.4 live evaluation (merged in PR #5, `076d457`) ran `qwen2.5-coder:3b` Q4_K_M locally (`282/400` calls, `16.0 min`, `\$0` paid APIs) across 8 unmodified pinned Python repos and separate flat-config overlays. [M5.4 report](docs/benchmarks/m5.4/README.md).

M5.5 (merged in PR #6, `3e50d83`, including policy-versioned M5.4 oracle `0e359f3`) fixes `KI-21` with context-aware `sensitive.rs` + explicit `Response::Restricted`, introduces `python-flat-v4`, fixes `KI-22` prompt confounds in `benchmarks/m55/autonomous_harness.py`, and verifies `0 → 8` sampled unmodified facts + `24/24` root `find_source` probes + `0` false positives across the 8 pinned repos. [M5.5 design](docs/m5.5-capability-expansion.md) · [security policy](docs/security-policy.md) · [8-repo eval](docs/benchmarks/m5.5/README.md).

M5.6 (local branch `m5.6-selective-verification`, **unpushed, unmerged**) bumps policy to `python-flat-v5/ts-0.27.3/python-0.25.0/selective-v1`, closes three `v4` soundness holes, adds conservative selective verification (`selective_static_*` labels) with `0/57` additional upstream symbols (`11/57` full-module verified, `0` false+, `0` false drops, `0` stale; `9/9` derived mixed overlay), hardens `sensitive.rs` against adversarial bypasses, and prepares the dry-run unconfounded `qwen2.5-coder:3b` live-eval protocol. [M5.6 design](docs/m5.6-selective-verification.md) · [8-repo eval](docs/benchmarks/m5.6/README.md).

Phase 1 is KIVE. Future Phase 2 (AI-native filesystem) and Phase 3 (file manager) are out of scope. See [ROADMAP.md](ROADMAP.md) and [STATUS.md](STATUS.md).
