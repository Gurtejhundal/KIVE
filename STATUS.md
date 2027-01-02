# KIVE status

## M5.3.1 local corrective implementation

Base `e6105ab` includes the merged M4.3 review and M5.3 archive. The local tree adds policy v3, 128-bit compact session prefixes, explicit SQLite release and benchmark corrections. Windows passed 64 tests per profile and eight MCP configurations. The five new seeds gave 10,000 matched decisions across ten configurations. No new model calls were made. See the [report and evidence](docs/benchmarks/m5.3.1/README.md). M5.4 remains unstarted.

## Historical review before the PR #2 merge

[PR #1](https://github.com/Gurtejhundal/KIVE/pull/1) merged into main. The M4.3 corrections at `7289471` passed Ubuntu, Windows and macOS on both [push](https://github.com/Gurtejhundal/KIVE/actions/runs/53175741438) and [PR validation](https://github.com/Gurtejhundal/KIVE/actions/runs/53175744646). [PR #2](https://github.com/Gurtejhundal/KIVE/pull/2) now targets main.

[Corrected results and validation](docs/benchmarks/review-699b6b1.md) supersede the native communication and provenance comparisons below. The Windows rerun passed 58 Rust tests, both independent MCP clients, eight regression tests and budget checks. M4.3 remains opt-in. M5 supports offline comparisons and sequential mock resume. Production model evaluation remains open.

## Historical milestone notes

M1 and M2 are published and were reproduced locally on Windows with 12 M1 tests, 10 M2 tests and one contracts doctest passing. The seeded edit replay matched the original counters. See [results](docs/benchmarks/migration.md). Check the current commit's GitHub Actions for platform status.

M3 is implemented and reviewed locally (uncommitted, unpublished) as a read-only stdio MCP server in `crates/mcp` (`kive-mcp`) using `rmcp 3.17.1`, exposing `find_source`, `inspect_fact` and `inspect_provenance` over `kive-core` with zero schema or verification-policy changes. M3 includes bounded in-flight concurrency (8 permits), payload-scoped `max_bytes` budgets (documented separately from the outer JSON-RPC frame), read-only `busy` vs `corrupt` diagnostics, and a portable independent Python MCP SDK check in [tests/mcp/independent_client.py](tests/mcp/independent_client.py). See [M3 notes](docs/m3.md). Cross-platform CI for M3 has not run yet.

The [independent M3 review](docs/m3-audit.md) reproduced the original baseline and repaired Windows identity, link handling, cancellation and provenance. M4 is implemented locally for review. The [opt-in fact policy](docs/m4-consistency-model.md) retained both observations while reducing logical source reads from 980 to 380 in the 100-edit release run. Full mode remains the default. Windows validation passed 38 Rust tests, two SDK configurations and independent wire checks. [Results, limitations and demo](docs/benchmarks/m4-results.md). Platform CI and maintainer approval remain outstanding. M5 has not started. Keep fresh comparison and independent oracles as the correctness baseline. [Context](PROJECT_CONTEXT.md) · [Test commands](CONTRIBUTING.md)

## M4.1 review

Adaptive execution is local and opt-in. Windows validation passed 46 Rust tests, the SDK and wire checks, and the adaptive demonstration. The held-out auto median was 4.27 ms versus 3.84 ms for fixed persistence. Keep the current default. [Engineering report and publication review](docs/benchmarks/m4.1-results.md). No M5 implementation or publication has occurred.

## Takeover audit (2027-01-01)

Antigravity audited M3, M4 and M4.1 in read-only audit/planning mode with zero Rust code edits. All 46 Rust tests, `fmt`, `clippy -D warnings`, release build, 128-package license check, 7 Python SDK/wire/demo checks, full `benchmarks/m4.py` counter reproduction, and `benchmarks/m41.py --suite heldout` rerun passed on Windows. Fresh held-out rerun reinforced the negative `auto` result (`74.07%` accuracy, `5.14 ms` auto vs `3.61 ms` persistent median, `+8.0%` cumulative vs persistent). See [handover](docs/HANDOVER.md), [audit findings](docs/decisions/takeover-audit-2027-01-01.md), [reproduction](docs/benchmarks/takeover-audit.md) and [M5 plan](docs/m5-plan.md).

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

## M5.1 local Ollama pilot and break-even sweep (2027-01-01, uncommitted)

Isolated suite under [benchmarks/m51/](benchmarks/m51/README.md) with zero Rust changes and zero external/paid API calls. Both prior pilot runs from `.cache/m5-ollama-c391c61/` reproduced identically (`96` calls; original file arms `16200` on edit, sensitivity `4/4` across all 5 arms). A capped 8-arm free-form multi-turn Ollama pilot (`qwen2.5-coder:1.5b` Q4_K_M, `num_predict=96`, `num_ctx=4096`) stopped cleanly at **`500/500`** cumulative calls (`99/112` task-runs; `S13` partial, `S14` unreached): `H_kive_minimal_progressive` `8/12` (`0` stale), `F_kive_minimal_tiered` `7/12` (`0` stale), `G_kive_minimal_inline` `6/13` (`0` stale), default MCP `C/D/E` `1–2/12–13` (`0` stale, solved blind `S06`), `A_native`/`B_file_cache` `0/12` (`2` stale each; `1.5B` stopped early and guessed `3600`). Minimal inline saved `63.1%` prompt tokens vs default MCP on `S05` (`760–764` vs `2,070`) and beat `A_native` latency by `0.66–1.12 s` on 2-turn wins, while **zero real-model prompt-token wins vs `A_native`** occurred on the reached 2-line target fixtures. A separate zero-LLM deterministic engine sweep (`5,992` rows, **`0` stale**, `11/11` edge cases passing) located the payload-byte crossover at **`50–100` source lines** (`816 B` `Min Tiered` vs `1,088 B` `Native` at `100` lines), confirmed no small-file repeat break-even up to `100` repeats, and recorded `depth_20` (`MAX_DEPTH=48` honest `unknown`) and `realistic_10000` (`>256 KiB` rejected). Larger matrix config prepared in [matrix_full.json](benchmarks/m51/matrix_full.json). [M5.1 results and charts](docs/benchmarks/m5.1-results.md).

## M5.2 focused token and latency break-even evaluation (2027-01-02, uncommitted)

Isolated 3-arm suite under [benchmarks/m52/](benchmarks/m52/README.md) (`499/500` separate budget calls, `num_ctx=8192`, `qwen2.5-coder:1.5b` Q4_K_M, zero Rust changes, M5.1 untouched). Discovered Ollama `0.40.26` exposes `prompt_eval_cached_count` and hits KV prefix cache at **`35.6 ms` vs `4,179 ms`** (`117×` faster) while reporting full logical `prompt_eval_count`. Run 1 (`120` rows, 6–8 tools) showed `120/120` first turns picking `search_text` (aborted uniformly by loop detection, `0` stale); Run 2 (`32` rows) showed `1.5B` copying literal `'module.NAME'` placeholders. A controlled **`200L` probe** (`11` calls, `4/4` ok, `0` stale) measured: `A_native_full_file` (`3,944` logical / **`3,476` uncached**, `45.73 s`), `A_native_opt` `locate_symbol` (`592` / **`297`**, `5.70 s`), `B_kive_minimal_inline` (`515` / **`448`**, `6.78 s`, `2` calls), `C_kive_minimal_progressive` (`776` / **`516`**, `9.15 s`). Thus inline KIVE saves **`87.1%` uncached tokens and `85.2%` latency vs `read_file`**, but loses **`-50.8%` uncached / `-19.0%` latency vs LSP-style `locate_symbol`** on `d=1` because **3 × 64-hex BLAKE3 digests tokenize at ~1 token/char** (`+407` tok for `818 B`!). In the zero-LLM realistic sweep (`10..2000L`, `depth 1..10`), answer-only (`76 B`) beats `locate_symbol` (`430 B`) everywhere, and KIVE holds **`1` tool call vs `11`** at `d=10`. [M5.2 results and 10 charts](docs/benchmarks/m5.2-results.md).

## Repository publication and showcase (2027-01-02)

All completed implementation, M5.1/M5.2 harnesses, sanitized raw JSONL/CSV/JSON archives (`docs/benchmarks/m5.1/data/`, `docs/benchmarks/m5.2/data/`, `docs/benchmarks/m5-ollama-pilot/`), unmodified original charts (`docs/benchmarks/charts/m5.1/`, `docs/benchmarks/charts/m5.2/`), the [central research index](docs/benchmarks/README.md), and the redesigned [README.md](README.md) are prepared for publication on `main`. No M5.3 work or core engine changes were introduced.

## M5.3 model-facing context optimization and handover publication (2027-01-02)

Added opt-in `--evidence-mode compact` (`[path, line]`) and `--evidence-mode compact-source` (`[path, line, source]`) requiring `--minimal`, session- and workspace-bound `<8 base62>-<seq>` handles (48-bit OS randomness via existing `getrandom`, FIFO eviction at 256 entries, fail-closed), and live-revalidated full BLAKE3 audit recovery via `op="a"` with zero new dependencies. Default `--evidence-mode full` is unchanged. Local Windows validation passed `fmt`, `clippy -D warnings`, **60 Rust tests** (including 100 edits seed `5368945` + 1,100 edits across seeds `100001..100005` verifying `op="a"` digests), release build, and 5/5 independent MCP checks.

Isolated 14-variant ablation (`15` calls) confirmed BLAKE3 digests caused `47.0%` of `A_full_inline`'s token delta, while readable keys cost 1 token vs single-letter keys. Controlled Ollama evaluation (`331/500` budget calls, `499.9 s`, `qwen2.5-coder:1.5b` Q4_K_M, `num_ctx=8192`) beat the digest-free `locate_symbol` baseline on `continuity_200L` (`n=5/arm`, all `5/5` ok, `0` stale): `E_kive_compact` used `194.4` vs `408.0` logical (`-52.4%`), `93.6` vs `178.4` uncached prompt tokens (`-47.5%`), and `2,304.0` vs `3,125.2 ms` mean E2E (`-26.3%`); `G_kive_compact_source` used `124.4` uncached (`-30.3%`) and `2,548.9 ms` (`-18.4%`). Paired `d=1` bootstrap 95% CIs (`n=13`): `E-B` `-83.8 [-96.0, -70.1]` uncached / `-825.0 [-918.6, -719.9] ms`. Negative result: `autonomous_freeform` scored `0/4` across all arms (`0` stale; `1.5B` tool-selection loops). Disclosed harness bug: `dep_depth` `d=1` passed `"settings.MINUTES"` instead of `"m0.V0"` to `B_native_opt_nodigest` (`d=3`/`d=5` unaffected).

Consolidated remaining raw archives from `target/` (`m4.2/data/`, `m4.3/data/`, `m5-offline/data/`, `takeover-audit/data/`), added [docs/HANDOVER.md](docs/HANDOVER.md), [docs/RESEARCH_HISTORY.md](docs/RESEARCH_HISTORY.md), [docs/KNOWN_ISSUES.md](docs/KNOWN_ISSUES.md), and [docs/benchmarks/ARCHIVE_MANIFEST.json](docs/benchmarks/ARCHIVE_MANIFEST.json). Preparing publication push to `Gurtejhundal/KIVE` `main` (no release/tag, no M5.4 started). [Architecture](docs/m5.3-architecture.md) · [Results & 15 charts](docs/benchmarks/m5.3-results.md).
