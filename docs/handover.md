# KIVE handover guide

This document lets a new engineer or AI coding agent resume work on KIVE without prior chat history.

## 1. Project identity and vision

- **Name:** KIVE — Knowledge Indexing and Verification Engine (*Read less. Understand more. Stay accurate.*)
- **Primary language / license:** Stable Rust, `MIT OR Apache-2.0` (`LICENSE-MIT` retains both `Copyright (c) 2026 Gurtejbir Singh` and `Copyright (c) 2026 We Will Name It contributors`; `LICENSE-APACHE` retained; duplicate root `LICENSE` was intentionally removed).
- **Phase 1 (active):** KIVE — experimental indexing, structural retrieval, SQLite persistence, and dependency-aware revalidation for coding agents.
- **Phases 2–3 (future, do NOT implement yet):** AI-native filesystem built on KIVE, and a file manager above it. Keep boundaries modular without speculative features.

## 2. Repository boundaries

- **Engineering repository (work here exclusively):** local checkout of `https://github.com/Gurtejhundal/KIVE.git`
- **Promotional / informational repository (do NOT modify):** `https://github.com/Gurtejhundal/we-will-name-it`
- **Git state at 2027-01-01 takeover:** branch `main` at `HEAD 58774bf` (M1 & M2 committed and pushed). All M3, M3-audit, M4, and M4.1 work exists as uncommitted working-tree changes and untracked files; staging index is empty. Do not reset history, discard local work, change remotes, commit, push, or publish without explicit owner authorization.
- **Ignored local backups:** `.cache/pre-audit-m3/`, `.cache/pre-m41/`, and `.cache/pre-m42/` (`source.tar` SHA-256 `30C74B3FE82A4CB6FEAA39919A6EEEDC5AE8D551AFAE79BC90DF93BE046DF0D9`, plus pre-M4.2 release binaries) preserve pre-repair/pre-M4.1/pre-M4.2 snapshots.

## 3. Current implementation (independently verified 2027-01-01)

Workspace crates (`Cargo.toml`, 128 locked registry packages verified by `.github/check_licenses.py`):
- `crates/contracts` (`kive-contracts`): dependency-free shared types and traits.
- `crates/engine` (`kive-core`): `reader.rs`, `search.rs`, `verifier.rs`, `store.rs`, `workspace.rs`, `scoped.rs` (M4), `strategy.rs` (M4.1), `schema.sql`, `lib.rs`.
- `crates/cli` (`kive-cli`, binary `kive`): synchronous Clap CLI (`find-source`, `inspect-fact`, `cache-reset`).
- `crates/mcp` (`kive-mcp`, binary `kive-mcp`): read-only stdio MCP server using `rmcp 3.17.1` (`default-features = false`, `server`, `transport-io`), `tokio 1.55.1`, `schemars 1.2.3`. Exposes `find_source`, `inspect_fact`, and `inspect_provenance`.

Core invariants preserved:
- SQLite `APPLICATION_ID = 0x4b453032`, verifier policy `python-flat-v2/ts-0.27.3/python-0.25.0/i64-v1`.
- Default mode is **full observation** (`--scoped` is opt-in for facts only; search and provenance always use full observation).
- Without `--strategy`, `--db` mandates persistence and omitting `--db` or passing `--fresh` runs fresh. `--strategy auto` is opt-in and process-local (64-entry history cap).
- Windows persistence hashes the OS process token SID (`\0windows-token-sid-v1\0`); Unix hashes `geteuid()`. Legacy environment-derived Windows partitions remain untouched and isolated.
- Opened inputs and cache files/sidecars (`-journal`, `-wal`, `-shm`) reject symlinks, Windows reparse points, and multiple hard links.
- Value reuse is separated from evidence validation: ordered inputs are resolved from current bytes before matching memo signatures, and source spans/digests are sliced fresh from current bytes.
- Target Python code is never executed or imported.

## 4. Architectural decisions

See [decisions.md](decisions.md) and [decisions/README.md](decisions/README.md) (including [takeover-audit-2027-01-01.md](decisions/takeover-audit-2027-01-01.md)).

## 5. Supported verification scope

- Flat UTF-8 Python modules with ASCII identifiers.
- Top-level single-name assignments, explicit local `from module import NAME [as ALIAS]`, earlier bindings, decimal integer literals, parentheses, checked `i64` `+` and `*`.
- Default limits: 4,096 directory entries, 128 modules (`--large-workspace` raises to 20,000 / 10,000), 256 KiB/file, 4 MiB total, depth 48, 4,096 visits.
- Unsupported, cyclic, ambiguous, forward, overflowing, excluded, missing, or unprovable facts return `status: "unknown"` with no `value` or `evidence`.
- `max_bytes` on CLI counts pretty JSON + newline; on MCP it counts the single compact JSON payload (`structuredContent` / `content[0].text`), not the outer JSON-RPC frame.

## 6. Milestone history

| Milestone | Status (verified 2027-01-01) | Evidence |
|---|---|---|
| M1 | Complete, pushed (`58774bf`) | 12/12 tests ([m1.md](m1.md)) |
| M2 | Complete, pushed (`58774bf`) | 10/10 tests, seed `5368945` (`60` verified, `40` unknown; warm `[980, 110, 113, 67, 30]`, fresh `[980, 490, 0, 180, 70]`) ([m2.md](m2.md)) |
| M3 | Implemented & audited locally (uncommitted) | 9/9 Rust tests, `independent_client.py` (full & scoped), `audit_client.py` (3 configs), `demo.py` ([m3.md](m3.md), [m3-audit.md](m3-audit.md)) |
| M4 | Opt-in `--scoped` locally complete (uncommitted) | 6/6 Rust tests; archived 4,488-row suite + fresh takeover repro (`380` vs `980` reads on `mixed100`) ([m4-architecture.md](m4-architecture.md), [m4-consistency-model.md](m4-consistency-model.md), [benchmarks/m4-results.md](benchmarks/m4-results.md)) |
| M4.1 | Experimental opt-in `--strategy auto` locally complete (uncommitted) | 6 integration + 2 selector unit tests; `adaptive.py`; **negative held-out result** confirmed in takeover rerun (`74.1%` accuracy, `+42.44%` median gap, `+8.0%` cumulative vs `persistent`) ([m4.1-architecture.md](m4.1-architecture.md), [m4.1-cost-model.md](m4.1-cost-model.md), [benchmarks/m4.1-results.md](benchmarks/m4.1-results.md)) |
| M4.2 | Stabilization complete locally on Windows (uncommitted) | **50/50** Rust tests total (11 M3, 7 M4, 3 `kive-core` unit); plan-bound writer permits; `scoped.rs` dedup; strict `outputSchema`; opt-in `--compact`; CI prepared (unexecuted remotely) ([benchmarks/m4.2-results.md](benchmarks/m4.2-results.md), [decisions/m4.2-stabilization.md](decisions/m4.2-stabilization.md)) |
| M5 | Offline benchmark harness ready (mock only; no paid runs) | 36 tasks, 5 arms, 540-row demo + 180-row `--compact` demo ([../benchmarks/m5/README.md](../benchmarks/m5/README.md), [m5-plan.md](m5-plan.md)) |
| M6–M7 | Planned | See [../ROADMAP.md](../ROADMAP.md) |

## 7. Reproduction commands

From the KIVE repository root (write new outputs strictly under `target/`):

```sh
cargo fmt --all -- --check
cargo clippy --workspace --all-targets --locked --offline -- -D warnings
cargo test --workspace --locked --offline -- --nocapture
cargo build --workspace --release --locked --offline
uv run --no-project --python 3.12 python .github/check_licenses.py
uv run --no-project --python 3.12 --with mcp==2.4.1 python tests/mcp/independent_client.py
uv run --no-project --python 3.12 --with mcp==2.4.1 python tests/mcp/independent_client.py --scoped --bin-dir target/release
uv run --no-project --python 3.12 --with jsonschema==4.26.0 python tests/mcp/audit_client.py
uv run --no-project --python 3.12 --with jsonschema==4.26.0 python tests/mcp/audit_client.py --scoped --metrics
uv run --no-project --python 3.12 --with jsonschema==4.26.0 python tests/mcp/audit_client.py --scoped --strategy persistent --metrics
uv run --no-project --python 3.12 --with mcp==2.4.1 python tests/mcp/demo.py
uv run --no-project --python 3.12 --with mcp==2.4.1 --with jsonschema==4.26.0 python tests/mcp/adaptive.py
uv run --no-project --python 3.12 --with blake3==1.0.12 python benchmarks/m4.py --out target/m4-new
uv run --no-project --python 3.12 --with blake3==1.0.12 python benchmarks/m41.py --out target/m41-new
```

## 8. Research objectives and evidence separation

Working paper: *KIVE: Separating Value Reuse from Evidence Validation in Coding Agents*.
Targets (unmeasured in real agents): ≥40% lower uncached input tokens, ≥25% lower total cost, ≥25% lower repeated-task latency, 100% correctness within scope, zero stale reuse.
Keep five evidence streams strictly separate: (1) theory, (2) finite Python model (144 transitions, source absent), (3) Rust engine benchmarks, (4) synthetic MCP experiments, and (5) future real AI-agent trials ([research.md](research.md), [../research/protocol.md](../research/protocol.md)).

## 9. Known limitations and outstanding tasks

- Restricted flat Python subset; no package imports, dynamic dispatch, or runtime semantics.
- Mutable filesystems cannot guarantee atomic snapshots (two passes reduce exposure; races remain possible).
- Two directory enumerations remain per query even in `--scoped` mode.
- M4.1 `auto` loses to fixed `persistent` on held-out histories; do not tune on held-out seeds.
- M3, M4, M4.1, and M4.2 have **not** been executed on Linux or macOS CI yet (workflow prepared in `.github/workflows/rust.yml`).
- Real AI-agent token, cost, and latency benefits are completely unmeasured (M5 mock harness validates infrastructure only).
- Low-severity deferred audit items are listed in [decisions/m4.2-stabilization.md](decisions/m4.2-stabilization.md).

## 10. Publication restrictions and next actions

- Do **not** commit, push, publish releases, run paid API calls, or send repository content to external providers without explicit owner authorization.
- **Immediate next action:** Maintainer reviews [benchmarks/m4.2-results.md](benchmarks/m4.2-results.md) and [../benchmarks/m5/README.md](../benchmarks/m5/README.md), then decides whether to:
  1. Authorize committing M3/M4/M4.1/M4.2/M5-offline and pushing to trigger Linux/macOS CI.
  2. Authorize a real provider adapter for M5 with explicit model ID, budget cap, and repository list.
