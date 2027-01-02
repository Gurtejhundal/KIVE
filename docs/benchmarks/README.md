# KIVE Research and Benchmark Index

Central index of every completed KIVE milestone report, raw measurement archive, chart collection, and reproduction entry point. Historical reports are preserved verbatim rather than overwritten by later conclusions. See also [HANDOVER.md](../HANDOVER.md), [RESEARCH_HISTORY.md](../RESEARCH_HISTORY.md), [KNOWN_ISSUES.md](../KNOWN_ISSUES.md), and the SHA-256 [ARCHIVE_MANIFEST.json](ARCHIVE_MANIFEST.json).

## Milestone Overview

| Milestone | Report | Status | Next Technical Decision |
|---|---|---|---|
| M1–M2 | [migration.md](migration.md) · [docs/m1.md](../m1.md) · [docs/m2.md](../m2.md) | Complete | Expose read-only engine over stdio MCP (M3) |
| M3 & Audit | [docs/m3.md](../m3.md) · [docs/m3-audit.md](../m3-audit.md) | Complete | Reduce redundant filesystem reads via opt-in scoping (M4) |
| M4 | [m4-results.md](m4-results.md) · [m4/](m4/) | Complete (opt-in `--scoped`) | Test whether runtime strategy selection cuts cost (M4.1) |
| M4.1 | [m4.1-results.md](m4.1-results.md) · [m4.1/](m4.1/) | Experimental opt-in | Stabilize concurrency, schemas and response overhead (M4.2) |
| Takeover Audit | [takeover-audit.md](takeover-audit.md) | Complete | Repair writer semaphore, schema, and visit limits (M4.2) |
| M4.2 | [m4.2-results.md](m4.2-results.md) | Complete | Reduce tool-schema and persistence overhead (M4.3) |
| M4.3 | [m4.3-results.md](m4.3-results.md) | Complete (opt-in `--minimal` / `tiered`) | Independently verify reference safety and baseline accounting |
| Review `699b6b1` | [review-699b6b1.md](review-699b6b1.md) · [review-699b6b1/](review-699b6b1/) | Complete (supersedes older M4.3 native byte accounting) | Run first real local LLM feasibility pilot |
| M5 Offline | [benchmarks/m5/README.md](../../benchmarks/m5/README.md) | Complete (mock-only harness) | Evaluate on local Ollama before any paid API calls |
| M5 Ollama Feasibility | [m5-ollama-pilot/REPORT.md](m5-ollama-pilot/REPORT.md) | Complete (CPU feasibility pilot) | Expand to multi-task break-even evaluation (M5.1) |
| M5.1 Pilot | [m5.1-results.md](m5.1-results.md) · [m5.1/data/](m5.1/data/) · [charts/m5.1/](charts/m5.1/) | Initial evaluation complete (`500/500`) | Run focused realistic-config break-even evaluation (M5.2) |
| M5.2 Break-Even | [m5.2-results.md](m5.2-results.md) · [m5.2/data/](m5.2/data/) · [charts/m5.2/](charts/m5.2/) | Initial evaluation complete (`499/500`) | Design compact model-facing evidence mode (M5.3) |
| M5.3 Context Opt | [m5.3-results.md](m5.3-results.md) · [m5.3/data/](m5.3/data/) · [charts/m5.3/](charts/m5.3/) | Initial evaluation archived (`331/500`) | Audit & repair verifier/grading (M5.3.1) |
| M5.3.1 Corrections | [m5.3.1/README.md](m5.3.1/README.md) · [audit](m5.3.1/audit/KIVE-M5.3.1-audit.md) | Merged (PR #3, `69b5a0a`) | Investigate persistence overhead (M5.3.2) |
| M5.3.2 Persistence | [m5.3.2/README.md](m5.3.2/README.md) · [data/](m5.3.2/data/) · [charts/](m5.3.2/charts/) | Merged (PR #4, `25889cc`; engine-level only) | Prepare real-repo M5.4 evaluation |
| M5.4 Live Eval & Gap Audit | [m5.4/README.md](m5.4/README.md) · [data/](m5.4/data/) · [../m5.4-protocol.md](../m5.4-protocol.md) | Merged (PR #5, `076d457`) | Fix `KI-21`/`KI-22` & expand subset (M5.5) |
| M5.5 Capability Expansion | [m5.5/README.md](m5.5/README.md) · [data/](m5.5/data/) · [../m5.5-capability-expansion.md](../m5.5-capability-expansion.md) · [security](../security-policy.md) | Merged (PR #6, `3e50d83`) | Investigate selective symbol verification (M5.6) |
| M5.6 Selective Verification | [m5.6/README.md](m5.6/README.md) · [data/](m5.6/data/) · [../m5.6-selective-verification.md](../m5.6-selective-verification.md) | Complete locally (**unpushed/unmerged**) | Owner review & optional live-eval authorization |

---

## Detailed Milestone Records

### M1 & M2 — Source Reading, Fresh Verification, Persistence and Selective Revalidation
- **Objective:** Build the Read Engine, SQLite Knowledge Engine, and Revalidation Engine over a flat static-Python subset.
- **Status:** Complete (12 M1 + 10 M2 + 1 contracts doctest passing on Ubuntu, Windows, and macOS).
- **Methodology:** 100 seeded mixed edits (seed `5368945`) comparing fresh verification against SQLite reuse with independent evidence checks.
- **Results:** 60 verified / 40 expected `unknown`, 0 mismatches, 0 stale; parsing dropped `490 → 110`, binding evaluations `180 → 67`, arithmetic `70 → 30`, reused bindings `0 → 113`.
- **Problems & Limitations:** File reads remained `980` in both arms (full-workspace scan twice per query); flat static integer subset only; no real-agent tokens measured.
- **Raw Data & Report:** [migration.md](migration.md).
- **Reproduction:** `cargo test --workspace --locked --offline` and commands in [docs/m1.md](../m1.md), [docs/m2.md](../m2.md).
- **Charts:** None (tabular replay).
- **Next Decision:** Wrap `kive-core` in a read-only stdio MCP server (M3).

### M3 & Independent M3 Audit — Read-Only MCP Integration
- **Objective:** Expose `find_source`, `inspect_fact`, and `inspect_provenance` over stdio MCP via `rmcp`.
- **Status:** Complete and merged in PR #1.
- **Methodology:** Rust integration tests, independent Python MCP SDK client (`tests/mcp/independent_client.py`), adversarial link/junction/identity/cancellation audits.
- **Results:** All 7 audit findings resolved (hard-link checks, junction handling, Windows SID identity, provenance validation, cancellation/permits, input ordering, error reflection).
- **Problems & Limitations:** Residual TOCTOU filesystem race window; large tool-schema overhead in default profile; payload-scoped `max_bytes` excludes JSON-RPC framing.
- **Raw Data & Report:** [docs/m3.md](../m3.md) · [docs/m3-audit.md](../m3-audit.md).
- **Reproduction:** See [tests/mcp/README.md](../../tests/mcp/README.md).
- **Charts:** None.
- **Next Decision:** Reduce filesystem reads for sparse dependency closures (M4).

### M4 — Opt-In Scoped Fact Verification
- **Objective:** Limit fact validation reads to reachable dependency closures via `--scoped`.
- **Status:** Complete (opt-in; full scan remains default).
- **Methodology:** 100-edit release replay (`seed 5368945`) plus sparse (`10..10,000` files) and dense (`10`-file) synthetic workloads.
- **Results:** Logical source reads `980 → 380` (`-61.2%`), source bytes `61,900 → 18,468` (`-70.2%`), 60 verified / 40 `unknown`, 0 stale.
- **Problems & Limitations:** Unrelated syntax errors outside the closure can go unseen; directory enumeration ran 200 times; dense 10-file workload was 19.4% slower.
- **Raw Data & Report:** [m4-results.md](m4-results.md) · [m4/](m4/) · [consistency model](../m4-consistency-model.md).
- **Reproduction:** `python benchmarks/m4.py` (see [m4-results.md](m4-results.md)).
- **Charts:** None.
- **Next Decision:** Investigate opt-in adaptive execution within fixed scope (M4.1).

### M4.1 — Experimental Adaptive Strategy Selection
- **Objective:** Select `fresh` vs `persistent` automatically (`--strategy auto`) without changing proof scope.
- **Status:** Experimental opt-in (negative held-out result; kept untuned).
- **Methodology:** 100-edit and 1,000-edit replays plus held-out 432-query evaluation across 8 histories (later reinforced in [takeover-audit.md](takeover-audit.md)).
- **Results:** Held-out `auto` median `4.27 ms` vs fixed `persistent` `3.84 ms` (takeover audit rerun: `5.14 ms` vs `3.61 ms`, `74.07%` selection accuracy).
- **Problems & Limitations:** Selection trails fixed persistence on held-out workloads; fixed-path speedups must not be attributed to the selector.
- **Raw Data & Report:** [m4.1-results.md](m4.1-results.md) · [m4.1/](m4.1/) · [takeover-audit.md](takeover-audit.md) · [takeover-audit/data/](takeover-audit/data/).
- **Reproduction:** See [m4.1-results.md](m4.1-results.md).
- **Charts:** None.
- **Next Decision:** Fix writer-permit serialization, schemas, and communication size (M4.2).

### M4.2 — Engineering Stabilization & Compact MCP
- **Objective:** Fix concurrency serialization, tighten `outputSchema`, deduplicate `scoped.rs` visits, add opt-in `--compact`, prepare cross-platform CI, and scaffold offline M5.
- **Status:** Complete (merged in PR #1; CI green on Ubuntu, Windows, macOS).
- **Methodology:** Concurrent MCP load probe (`c=1..16`), JSON Schema validation, response byte accounting, 50 Rust tests.
- **Results:** `auto_fresh_db` (`c=16`): `28.84 ms / 554.8 r/s → 10.29 ms / 1,554.9 r/s`; `--compact` `tools/list` `22,081 → 9,514 B`, `inspect_fact` `3,305 → 2,333 B` (bytes, not tokens).
- **Problems & Limitations:** Compact tool definitions (`9,887 B` with native baseline) still dominated communication overhead; offline mock had a grader-object bug later fixed in `699b6b1`.
- **Raw Data & Report:** [m4.2-results.md](m4.2-results.md) · [m4.2/data/](m4.2/data/) · [decisions](../decisions/m4.2-stabilization.md).
- **Reproduction:** `python benchmarks/m42_measure.py` and [benchmarks/m5/README.md](../../benchmarks/m5/README.md).
- **Charts:** None.
- **Next Decision:** Build single-tool minimal MCP and tiered execution (M4.3).

### M4.3 & Independent Review `699b6b1` — Minimal MCP & Tiered Execution
- **Objective:** Add opt-in `--minimal` single-tool profile (`kive`, `op=f|s|e|p`, inline `e: true`), bounded L1 `MemoryCache`, safe L2 SQLite optimizations, and restart-safe 128-bit random evidence references.
- **Status:** Complete and merged in PR #2 (`c391c61`).
- **Methodology:** 960 held-out queries across seeds `741293`/`319547`, 648-row offline M5 rerun (`seed 20270101`), 58 Windows Rust tests, budget-safety tests.
- **Results:** Minimal discovery `739 B` wire (`575 B` model-facing); random 128-bit ref made fact-only `76 B`, separate `op=f`+`op=e` `885 B`, inline `809 B`. Zero stale answers in 960 held-out queries. Corrected `A_native` mean payload was `187.5 B` (fixing old `6,581.7 B` grader-object artifact).
- **Problems & Limitations:** Only fixed `persistent scoped` passed `T31`/`T32` provenance (`6/6`); continuous small-file edits remain slower under tiered/persistent than fresh; evidence refs expire on eviction/restart.
- **Raw Data & Report:** [m4.3-results.md](m4.3-results.md) · [m4.3/data/](m4.3/data/) · [review-699b6b1.md](review-699b6b1.md) · [review-699b6b1/](review-699b6b1/).
- **Reproduction:** See [review-699b6b1.md](review-699b6b1.md).
- **Charts:** None.
- **Next Decision:** Run first real local Ollama feasibility pilot.

### M5 Offline Harness & M5 Local Ollama Feasibility Pilot
- **Objective:** Validate provider-independent runner / budget safety (mock) and run the first real local CPU model feasibility test (`qwen2.5-coder:1.5b`, Q4_K_M, `Ollama 0.40.26`).
- **Status:** Complete (`m5` offline mock + `m5-ollama-pilot` preserved from `c391c61`).
- **Methodology:** 540–648 mock rows (`benchmarks/m5/`) + 5-arm shuffled 4-phase local Ollama block (`cold`, `repeat`, `edit`, `delete`, seed `5368945`, original vs premature-guess-scrubbed sensitivity run).
- **Results:** Sensitivity run: all 5 arms `4/4`; `A_native`/`E_file_cache` `12` calls / `1,695` ptok / `1.66–1.68 s`; `F_kive_minimal_tiered` `8` calls / `2,001` ptok / `2.65 s` (`-33.3%` calls, `+18.1%` prompt count, `+57.7%` latency).
- **Problems & Limitations:** Tiny 2-file fixture, fixed known symbol, constrained action menu, no blind discovery, no provider billing.
- **Raw Data & Report:** [benchmarks/m5/README.md](../../benchmarks/m5/README.md) · [m5-offline/data/](m5-offline/data/) · [m5-ollama-pilot/REPORT.md](m5-ollama-pilot/REPORT.md) · [m5-ollama-pilot/](m5-ollama-pilot/).
- **Reproduction:** See [m5-ollama-pilot/REPORT.md](m5-ollama-pilot/REPORT.md).
- **Charts:** None.
- **Next Decision:** Run controlled multi-scenario evaluation and staged break-even sweep (M5.1).

### M5.1 — Controlled Local Ollama Pilot & Staged Engine Sweep
- **Objective:** Reproduce prior pilot (`96` calls), evaluate 8 arms across 14 scenarios incl. blind NL discovery (`≤500` cumulative calls), and run a zero-LLM staged sweep (`10..10,000` files, `10..10,000` lines, depths `1..20`, repeats `1..100`, edit rates `0..100%`).
- **Status:** Initial evaluation complete (`500/500` capped, `99/112` pilot task-runs, `5,992` engine-sweep rows).
- **Methodology:** `qwen2.5-coder:1.5b` Q4_K_M, `num_ctx=4096`, `num_predict=96`, uniform premature-guess scrubbing; separate zero-LLM deterministic sweep.
- **Results:** Exact prior pilot reproduction (`16200` → `2700`). Pilot: `H_kive_minimal_progressive` `8/12` (`0` stale), `F` `7/12`, `G` `6/13`, default MCP `C/D/E` `1–2` (solved blind `S06`), `A/B` `0/12` (`2` stale each due to `1.5B` guessing `3600`). Minimal inline saved `63.1%` prompt tokens vs default MCP on `S05`. Engine sweep (`0` stale, `11/11` edge cases): payload crossover at `50–100` compact lines (`816 B` vs `1,088 B`).
- **Problems & Limitations:** `S13` partial (`3/8`), `S14` (`200L`) unreached before cap; `depth_20` hit `MAX_DEPTH=48` (`unknown`); `realistic_10000` rejected (`>256 KiB`); small-file repeats never broke even up to `100` repeats; no loop detection yet.
- **Raw Data & Report:** [m5.1-results.md](m5.1-results.md) · [m5.1/data/](m5.1/data/).
- **Reproduction:** [benchmarks/m51/README.md](../../benchmarks/m51/README.md).
- **Charts:** [charts/m5.1/](charts/m5.1/) (6 PNG + 6 SVG).
- **Next Decision:** Fix loop detection and cache-reset weaknesses and run the focused `200L` break-even evaluation (M5.2).

### M5.2 — Focused Token and Latency Break-Even Evaluation
- **Objective:** Evaluate 3 arms (`A_native_opt` with `locate_symbol`/`search_text`/`read_lines`/`read_file`, `B_kive_minimal_inline`, `C_kive_minimal_progressive`) on realistic multi-module configs (`10..2,000L`, `depth 1..10`) within `500` additional local calls (`num_ctx=8192`).
- **Status:** Initial evaluation complete (`499/500` calls, `610.9 s`).
- **Methodology:** 4-call Ollama KV prompt-cache probe, Run 1 (`120` rows, free 6–8 tools with uniform loop detection), Run 2 (`32` rows, canonical tool), controlled `200L` 4-arm probe (`11` calls, `4/4` correct), and zero-LLM realistic sweep (`10..2,000L`, `depth 1..10`).
- **Results:** On `200L`, `B` saved `86.9%` logical / `87.1%` uncached tokens and `85.2%` latency (`6.78 s` vs `45.73 s`) vs `read_file`, but lost `-50.8%` uncached (`448` vs `297`) and `-19.0%` latency (`6.78 s` vs `5.70 s`) vs `locate_symbol`. Ollama `0.40.26` exposed `prompt_eval_cached_count` (`35.6 ms` repeat vs `4,179 ms` cold). Zero stale answers across all `156` M5.2 rows.
- **Problems & Limitations:** Run 1 picked `search_text` `120/120` times; Run 2 copied `'module.NAME'`; raw 64-hex BLAKE3 digests + 32-hex random `ref` tokenize at ~1 token/char in Qwen2.5 BPE (`+407` uncached tok for `818 B` inline evidence).
- **Raw Data & Report:** [m5.2-results.md](m5.2-results.md) · [m5.2/data/](m5.2/data/).
- **Reproduction:** [benchmarks/m52/README.md](../../benchmarks/m52/README.md).
- **Charts:** [charts/m5.2/](charts/m5.2/) (10 PNG + 10 SVG + [chart_data.json](charts/m5.2/chart_data.json)).
- **Next Decision:** Separate machine-verification metadata from model-facing context in M5.3 before testing stronger models and real repositories (M5.4).

### M5.3 — Model-Facing Context Optimization
- **Objective:** Isolate why KIVE inline evidence lost to `locate_symbol` in M5.2 and implement an opt-in compact model-facing representation preserving live-revalidated full cryptographic audit recovery (`op="a"`).
- **Status:** Initial evaluation complete (`331/500` budget calls, `499.9 s`; local uncommitted; zero new dependencies).
- **Methodology:** 14-variant single-variable Ollama ablation (`15` calls), zero-LLM sweeps (`10..5,000L`, `depth 1..20`, 9 lifecycle checks), and counterbalanced `127`-row Ollama benchmark (`qwen2.5-coder:1.5b` Q4_K_M, `num_ctx=8192`) including fair digest-free `B_native_opt_nodigest` and `autonomous_freeform`.
- **Results:** BLAKE3 digests caused `47.0%` of `A_full_inline`'s token delta. On `continuity_200L` (`n=5/arm`, all `5/5` ok, `0` stale), `E_kive_compact` beat digest-free `B_native_opt_nodigest` by **`-47.5%` uncached tokens** (`93.6` vs `178.4`) and **`-26.3%` E2E latency** (`2,304.0` vs `3,125.2 ms`); `G_kive_compact_source` beat it by `-30.3%` uncached / `-18.4%` E2E. Paired `d=1` bootstrap 95% CIs (`n=13`): `E-B` `-83.8 [-96.0, -70.1]` uncached / `-825.0 [-918.6, -719.9] ms`. `E_kive_compact_audit` recovered full BLAKE3 audits on `3/3` trials (`505.7` uncached, `5.63 s`). All 60 Rust tests (incl. 1,200 mixed edits) and 5/5 MCP clients passed.
- **Problems & Limitations:** `autonomous_freeform` scored `0/4` across all arms (`0` stale; `1.5B` loops); `dep_depth` `d=1` had a `chain_syms` harness bug for `B_native_opt_nodigest` (`d=3`/`d=5` unaffected, where `1.5B` guessed `6` vs `20`/`48`); `budget.json` retained `"milestone": "M5.2"` label; `depth_20` returned `unknown` (`MAX_DEPTH=48`).
- **Raw Data & Report:** [m5.3-results.md](m5.3-results.md) · [../m5.3-architecture.md](../m5.3-architecture.md) · [m5.3/data/](m5.3/data/).
- **Reproduction:** [benchmarks/m53/README.md](../../benchmarks/m53/README.md).
- **Charts:** [charts/m5.3/](charts/m5.3/) (15 PNG + 15 SVG + [chart_data.json](charts/m5.3/chart_data.json)).
- **Next Decision:** Fix `d=1` `chain_syms` and evaluate stronger models (`7B+` or authorized API) on pinned real Python repositories in M5.4.
