# KIVE status

## Current review

[PR #1](https://github.com/Gurtejhundal/KIVE/pull/1) merged into main. The M4.3 corrections at `7289471` passed Ubuntu, Windows and macOS on both [push](https://github.com/Gurtejhundal/KIVE/actions/runs/53175741438) and [PR validation](https://github.com/Gurtejhundal/KIVE/actions/runs/53175744646). [PR #2](https://github.com/Gurtejhundal/KIVE/pull/2) now targets main.

[Corrected results and validation](docs/benchmarks/review-699b6b1.md) supersede the native communication and provenance comparisons below. The Windows rerun passed 58 Rust tests, both independent MCP clients, eight regression tests and budget checks. M4.3 remains opt-in. M5 supports offline comparisons and sequential mock resume. Production model evaluation remains open.

## Historical milestone notes

M1 and M2 are published and were reproduced locally on Windows with 12 M1 tests, 10 M2 tests and one contracts doctest passing. The seeded edit replay matched the original counters. See [results](docs/benchmarks/migration.md). Check the current commit's GitHub Actions for platform status.

M3 is implemented and reviewed locally (uncommitted, unpublished) as a read-only stdio MCP server in `crates/mcp` (`kive-mcp`) using `rmcp 3.17.1`, exposing `find_source`, `inspect_fact` and `inspect_provenance` over `kive-core` with zero schema or verification-policy changes. M3 includes bounded in-flight concurrency (8 permits), payload-scoped `max_bytes` budgets (documented separately from the outer JSON-RPC frame), read-only `busy` vs `corrupt` diagnostics, and a portable independent Python MCP SDK check in [tests/mcp/independent_client.py](tests/mcp/independent_client.py). See [M3 notes](docs/m3.md). Cross-platform CI for M3 has not run yet.

The [independent M3 review](docs/m3-audit.md) reproduced the original baseline and repaired Windows identity, link handling, cancellation and provenance. M4 is implemented locally for review. The [opt-in fact policy](docs/m4-consistency-model.md) retained both observations while reducing logical source reads from 980 to 380 in the 100-edit release run. Full mode remains the default. Windows validation passed 38 Rust tests, two SDK configurations and independent wire checks. [Results, limitations and demo](docs/benchmarks/m4-results.md). Platform CI and maintainer approval remain outstanding. M5 has not started. Keep fresh comparison and independent oracles as the correctness baseline. [Context](PROJECT_CONTEXT.md) · [Test commands](CONTRIBUTING.md)

## M4.1 review

Adaptive execution is local and opt-in. Windows validation passed 46 Rust tests, the SDK and wire checks, and the adaptive demonstration. The held-out auto median was 4.27 ms versus 3.84 ms for fixed persistence. Keep the current default. [Engineering report and publication review](docs/benchmarks/m4.1-results.md). No M5 implementation or publication has occurred.

## Takeover audit (2027-01-01)

Antigravity audited M3, M4 and M4.1 in read-only audit/planning mode with zero Rust code edits. All 46 Rust tests, `fmt`, `clippy -D warnings`, release build, 128-package license check, 7 Python SDK/wire/demo checks, full `benchmarks/m4.py` counter reproduction, and `benchmarks/m41.py --suite heldout` rerun passed on Windows. Fresh held-out rerun reinforced the negative `auto` result (`74.07%` accuracy, `5.14 ms` auto vs `3.61 ms` persistent median, `+8.0%` cumulative vs persistent). See [handover](docs/handover.md), [audit findings](docs/decisions/takeover-audit-2027-01-01.md), [reproduction](docs/benchmarks/takeover-audit.md) and [M5 plan](docs/m5-plan.md).

## M4.2 stabilization and M5 offline preparation (2027-01-01)

Implemented locally (uncommitted, unpublished) from a recoverable `.cache/pre-m42/` snapshot (`SHA-256 30C74B3F...DF0D9`). Repaired `kive-mcp` writer-permit serialization via `Session::plan` / `Session::execute_plan` (`auto_fresh_db` at `c=16` on 120 assignments: `28.839 ms` / `554.8 r/s` → `10.290 ms` / `1554.9 r/s`, matching `fresh_scoped` `10.218 ms`), deduplicated queued `(module, name)` pairs in `scoped.rs`, tightened `outputSchema` (`required` + `additionalProperties: false`), added opt-in `--compact` (`tools/list` `22,081` → `9,514` B, `inspect_fact` wire `3,305` → `2,333` B with unchanged `721` B evidence; byte counts are **not** token reductions), added `--bin-dir` to MCP scripts, and prepared Linux/Windows/macOS CI in `.github/workflows/rust.yml` (unexecuted remotely). M4.1 `auto` remains opt-in and untuned.

Windows validation passed **50 Rust tests** (`m1`: 12, `m2`: 10, `m4`: 7, `m41`: 6, `kive-core` unit: 3, `m3`: 11, `kive-contracts` doctest: 1), `fmt`, `clippy -D warnings`, release build, 128-package license check, and all 8 SDK/wire/demo/adaptive checks. Built offline M5 harness under [benchmarks/m5/](benchmarks/m5/README.md) (36 tasks, 5 arms, mock adapter only, all provider token/cost fields strictly `null`); demo ran 540 rows (`target/m5-offline-demo/`, KIVE arms `1.000` correct / `0` stale, `A_native`/`E_file_cache` `0.944` due to 2 provenance tasks) plus 180-row `--compact` check. Pushed as PR #1 (`feature/m3-m42-m5-offline`, open/unmerged), passing GitHub Actions on Ubuntu, Windows, and macOS (6/6 runs). [M4.2 results](docs/benchmarks/m4.2-results.md) · [M4.2 decisions](docs/decisions/m4.2-stabilization.md).

## M4.3 communication, tiered execution and final audit (2027-01-01, local uncommitted)

Added opt-in `--minimal` single-tool MCP profile (`kive`, `op=f|s|e|p`, optional inline evidence `e: true` on `op=f`; `739 B` `tools/list` wire, `575 B` model-facing, `45 B` fact-only, `778 B` inline 1-turn vs `823 B` 2-turn `op=f`+`op=e`), safe L2 SQLite optimizations (`OnceLock` Windows SID, `FILE_READ_ATTRIBUTES` preflight, `SELECT`-before-`INSERT`, skip empty commits, `FileId`-verified connection reuse), bounded L1 `MemoryCache` (`256` entries / `8 MiB`, `Arc<Analysis>` + `Expression::approx_bytes`), and `Strategy::Memory`/`Tiered`. Audit repairs fixed Windows case-insensitive directory conflict detection (`SETTINGS/` vs `settings.py`), branch-prefixed `strategy.rs` history keys, and `-32800` MCP cancellation code. Added budget-gated, secret-redacting, resumable M5 runner ([experiment.py](benchmarks/m5/experiment.py), [config.example.json](benchmarks/m5/config.example.json), [test_budget_safety.py](benchmarks/m5/test_budget_safety.py)).

Local Windows validation passed **57 Rust tests** (`m1`: 12, `m2`: 10, `m4`: 7, `m41`: 6, `kive-core` unit: 8, `m3`: 13, `kive-contracts` doctest: 1), `fmt`, `clippy -D warnings`, release build, 128-package license check, 8 Python MCP checks, `test_budget_safety.py`, and M4.3 reproduction (`0` stale across `960` held-out queries `741293`/`319547`). M4.1 `auto` remains experimental and untuned. PR #1 remains open/unmerged (covering M3–M4.2 + initial M5 offline). M4.3 is **conditionally ready for M5** pending commit/CI on Ubuntu & macOS, pinned real-repo snapshots, and live-adapter authorization. [M4.3 results](docs/benchmarks/m4.3-results.md) · [M4.3 decisions](docs/decisions/m4.3-communication-and-tiers.md).

## Review of stacked PR #2 at 699b6b1

Earlier local-only notes are historical. PR #1 and PR #2 were open at review.
The review patch changes MCP reference identity and offline measurement rules.
The independent reviewer reported 57 Rust tests on Linux including the doctest,
the MCP clients, budget checks and eight additional Python regression tests.
The Windows-only test was excluded by its platform guard.

With seed 20270101, the offline runner executed 36 fixtures across six arms
and three trials. Every arm passed all 102 general observations. Only fixed
persistent scoped execution returned the requested graph facts for both
provenance tasks in every trial. The mock results cannot establish real-agent
costs, latency or token savings. See the current review for subsequent validation.
