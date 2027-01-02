# KIVE Research History

Chronological ledger of hypotheses, implementations, methodology corrections, negative results, and open questions across M0–M5.3.

**Evidence-state legend:** `Proposed` · `Implemented` · `Tested` · `Independently Reproduced` · `Preliminary` · `Invalidated` · `Unresolved`.

---

## M0 — Concept & Pre-Migration Finite Model (`Historical / Source Absent`)
- **Hypothesis:** Separating value reuse from evidence validation avoids stale answers under indirect edits and equal-value rewrites.
- **Record:** A finite Python model reportedly examined `144` transitions under four policies before migration into this repository.
- **Status:** `Proposed` / `Historical` — **experiment source and raw outputs are missing** from this checkout (noted in [migration.md](benchmarks/migration.md)). Do not cite exact numbers from M0 without recovering the source.

## M1 — Read Engine & Fresh Deterministic Verification (`2027-01-01`)
- **Implemented & Tested:** Tree-sitter Python parser, bounded source retrieval (`find-source`), flat static integer verifier (`inspect-fact`), exact byte spans, BLAKE3 full-file digests, two-pass live observation.
- **Independently Reproduced:** `12/12` CLI acceptance tests passing across Ubuntu, Windows, and macOS CI.
- **Unresolved:** Full-workspace scans read every module twice; flat integer subset only.

## M2 — SQLite Persistence & Selective Revalidation (`2027-01-01`)
- **Hypothesis:** Persistent dependency-linked facts can reuse pure arithmetic when ordered input values stay equal while always refreshing live evidence.
- **Independently Reproduced:** Seed `5368945` (`100` mixed edits): `60` verified / `40` expected `unknown`, `0` stale; parses `490 -> 110` (`-77.6%`), binding evals `180 -> 67` (`-62.8%`), arithmetic `70 -> 30` (`-57.1%`); file reads stayed `980` ([migration.md](benchmarks/migration.md)).
- **Status:** `Implemented`, `Tested`, `Independently Reproduced` (Windows/Ubuntu/macOS).

## M3 & Independent Security Audit (`2027-01-01`)
- **Implemented & Tested:** Read-only stdio MCP server (`kive-mcp`, `rmcp 3.17.1`), `find_source`/`inspect_fact`/`inspect_provenance`, 8-permit concurrency gate, payload-scoped `max_bytes`, portable Python SDK client ([tests/mcp/independent_client.py](../tests/mcp/independent_client.py)).
- **Corrections (Audit):** Repaired 7 findings including Windows process-token SID partitioning (replacing environment-derived partitions), hard-link/junction rejection, cancellation permit retention, provenance input ordering, and error sanitization ([m3-audit.md](m3-audit.md)).
- **Status:** `Implemented`, `Tested`, `Independently Reproduced` (PR #1 CI green on Ubuntu/Windows/macOS).

## M4 — Dependency-Scoped Verification (`2027-01-01`)
- **Hypothesis:** Reading only the reachable import closure cuts filesystem I/O without sacrificing freshness.
- **Independently Reproduced:** Seed `5368945` release replay (`100` edits): reads `980 -> 380` (`-61.2%`), bytes `61,900 -> 18,468` (`-70.2%`), `0` stale; `sparse_10000` dropped `100,000 -> 20` reads ([m4-results.md](benchmarks/m4-results.md), reproduced in [takeover-audit.md](benchmarks/takeover-audit.md)).
- **Limitation / Negative:** Unrelated syntax errors outside the closure may go unseen (hence `--scoped` is opt-in); dense 10-file workload was `19.4%` slower.
- **Status:** `Implemented`, `Tested`, `Independently Reproduced`.

## M4.1 — Adaptive Strategy Selection (`2027-01-01`)
- **Hypothesis:** A bounded online cost model (`--strategy auto`) can pick `fresh` vs `persistent` faster than either fixed policy.
- **Independently Reproduced (Negative Result):** Held-out `n=432` queries (seeds `156139`, `864197`): `auto` median `4.27 ms` vs fixed `persistent` `3.84 ms` (`80.8%` selection accuracy). Takeover rerun widened the gap (`5.14 ms` vs `3.61 ms`, `74.07%` accuracy, `+8.0%` cumulative; [takeover-audit.md](benchmarks/takeover-audit.md)).
- **Status:** `Implemented` (experimental opt-in, untuned), `Invalidated` (claim that heuristic beats fixed persistence on tested workloads).

## M4.2 — Stabilization, Concurrency & Compact MCP (`2027-01-01`)
- **Implemented & Tested:** `Session::plan`/`execute_plan` released writer permit for planned `fresh` calls (`auto_fresh_db` `c=16`: `28.84 ms / 554.8 r/s -> 10.29 ms / 1,554.9 r/s`), `scoped.rs` visit dedup, strict `outputSchema`, opt-in `--compact` (`tools/list` `22,081 -> 9,514 B`), cross-platform CI ([m4.2-results.md](benchmarks/m4.2-results.md), [raw data](benchmarks/m4.2/data/)).
- **Problem Discovered:** Even `--compact` (`9,887 B` with native tools) introduced severe tool-definition overhead relative to `373 B` native definitions.
- **Status:** `Implemented`, `Tested` (PR #1 green across 3 OSes).

## M4.3 — Minimal MCP, L1 Memory & L2 Tiered Execution (`2027-01-01`)
- **Implemented & Tested:** Opt-in single-tool `--minimal` (`kive`, `op=f|s|e|p`, inline `e: true`), bounded L1 `MemoryCache` (`256` entries / `8 MiB`), safe L2 optimizations (`OnceLock` SID, `FILE_READ_ATTRIBUTES`, `SELECT`-before-`INSERT`, skip empty commits, `FileId`-verified connection reuse), `Strategy::Memory`/`Tiered`, branch-prefixed history keys, Windows case-insensitive conflict fix, `-32800` cancellation ([m4.3-results.md](benchmarks/m4.3-results.md), [raw data](benchmarks/m4.3/data/)).
- **Negative Findings:** Continuous `100%` edits made `persistent` `2.41×` slower than `fresh` (`assign=600`) and post-audit `tiered` `+54.3%` slower than `fresh` (`assign=100`); promotion caused `11–31 ms` p95 spikes.
- **Status:** `Implemented`, `Tested` (PR #2 merged at `c391c61`).

## Independent Review `699b6b1` (`2027-01-01`)
- **Invalidated Conclusions:**
  1. Earlier offline M5 `A_native` mean payload of `6,581.7 B` was a **grader-object accounting bug**; actual compact native response was **`187.5 B`**.
  2. Earlier `T31`/`T32` provenance pass credit allowed symbol-only responses; corrected grading showed only fixed `persistent scoped` passed `6/6` ([review-699b6b1.md](benchmarks/review-699b6b1.md)).
- **Implemented Corrections:** Replaced sequential `k1` refs with 128-bit CSPRNG hex IDs (`45 -> 76 B` fact-only, `809 B` inline, `885 B` separate); `960` held-out queries (`741293`, `319547`) showed `0` stale answers.
- **Status:** `Implemented`, `Independently Reproduced` (Linux + Windows).

## M5 Offline & Local Ollama Feasibility Pilot (`2027-01-01`)
- **Offline Mock (`benchmarks/m5/`):** `648`-row mock demo verified harness fairness, budget gates, and resume safety; **zero real LLM claims** (all provider metrics `null`).
- **First Real Local LLM (`m5-ollama-pilot/`):** `qwen2.5-coder:1.5b` Q4_K_M, CPU `Ollama 0.40.26`, `num_ctx=4096`, `48+48` calls. Initial apparent accuracy advantage (`3/4` vs `4/4`, file arms outputting `16200`) **disappeared** after scrubbing premature guesses from assistant history (`4/4` all arms; `F_kive_minimal_tiered`: `-33.3%` calls, `+18.1%` prompt tokens, `+57.7%` median latency vs file arms; [REPORT.md](benchmarks/m5-ollama-pilot/REPORT.md)).
- **Status:** `Preliminary` (tiny 2-file fixture, invalidated initial accuracy gap).

## M5.1 — 8-Arm Pilot & Zero-LLM Engine Sweep (`2027-01-01`)
- **Executed:** `500/500` capped Ollama calls (`99/112` task-runs; `S13` partial, `S14` `200L` unreached) + `5,992`-row zero-LLM engine sweep (`0` stale; [m5.1-results.md](benchmarks/m5.1-results.md)).
- **Preliminary Findings:** Exact reproduction of prior pilot. Minimal inline saved `63.1%` prompt tokens vs default MCP on `S05` (`760–764` vs `2,070`). Zero-LLM payload crossover appeared at `50–100` compact lines (`816 B` vs `1,088 B`). Small-file repeats never broke even up to `100` repeats. `depth_20` hit `MAX_DEPTH=48`; `realistic_10000` exceeded `256 KiB`.
- **Status:** `Preliminary` (no loop detection; `A/B` `0/12` from `1.5B` early-stop guessing).

## M5.2 — Focused `200L` Break-Even & KV Cache Discovery (`2027-01-02`)
- **Executed:** `499/500` separate Ollama calls (`num_ctx=8192`; [m5.2-results.md](benchmarks/m5.2-results.md)).
- **Methodology Discovery:** Ollama `0.40.26` exposes `prompt_eval_cached_count`; KV cache hit ran in `35.6 ms` vs `4,179 ms` cold (`117×` faster) while reporting full logical `prompt_eval_count`.
- **Preliminary Findings:** On `200L` (`n=1/arm`, `4/4` ok, `0` stale), `KIVE Min Inline` beat `read_file` by `-87.1%` uncached tokens (`448` vs `3,476`) and `-85.2%` latency (`6.78 s` vs `45.73 s`), **but lost** to `locate_symbol` by `+50.8%` uncached tokens (`448` vs `297`) and `+19.0%` latency (`6.78 s` vs `5.70 s`).
- **Root Cause Identified:** Raw 64-hex BLAKE3 digests + 32-hex random `ref` tokenize near ~1 token/char in Qwen2.5 BPE (`+407` uncached tokens for `818 B`).
- **Negative Findings:** Run 1 (`120` rows) picked `search_text` `120/120` times (uniform loop-aborts); Run 2 (`32` rows) copied literal `'module.NAME'`.
- **Status:** `Preliminary` (single controlled `200L` replicate).

## M5.3 — Model-Facing Context Optimization (`2027-01-02`)
- **Ablation (`15` calls, `14/14` ok):** Removing BLAKE3 digests alone cut `A_full_inline` token delta by **`47.0%`** (`+372 -> +197`); readable keys cost only **1 token** more than single-letter keys (`+36` vs `+35`; [ablation.json](benchmarks/m5.3/data/ablation/ablation.json)).
- **Implemented & Tested:** Opt-in `--evidence-mode compact` (`[path, line]`) and `compact-source` (`[path, line, source]`), `<8 base62>-<seq>` handles (48-bit OS CSPRNG prefix + monotonic counter + workspace binding + FIFO 256), and live-revalidated `op="a"` full BLAKE3 audit recovery. `60/60` Rust tests (incl. `1,200` mixed edits verifying `op="a"` digests) and `5/5` MCP checks passed ([m5.3-architecture.md](m5.3-architecture.md)).
- **Preliminary Controlled Results (`331/500` calls, `qwen2.5-coder:1.5b` Q4_K_M, `num_ctx=8192`):**
  - `continuity_200L` (`n=5/arm`, all `5/5` ok, `0` stale): `E_kive_compact` beat digest-free `B_native_opt_nodigest` by **`-52.4%` logical** (`194.4` vs `408.0`), **`-47.5%` uncached** (`93.6` vs `178.4`), and **`-26.3%` E2E latency** (`2,304.0` vs `3,125.2 ms`).
  - Paired `d=1` 95% bootstrap CIs (`n=13`): `E-B` `-83.8 [-96.0, -70.1]` uncached tok, `-825.0 [-918.6, -719.9] ms`.
  - `E_kive_compact_audit` (`op="f"`+`op="a"`): `3/3` recovered full BLAKE3 audits (`505.7` uncached, `5.63 s`).
- **Negative / Defect Disclosures:** `autonomous_freeform` scored **`0/4` on every arm** (`0` stale); `dep_depth d=1` had a `chain_syms` harness bug for `B_native_opt_nodigest` (`d=3`/`d=5` unaffected, where `1.5B` guessed `6` vs `20`/`48`); `budget.json` retained `"milestone": "M5.2"` label; `depth_20` hit `MAX_DEPTH=48` ([m5.3-results.md](benchmarks/m5.3-results.md)).
- **Status:** `Implemented`, `Tested`, `Preliminary` (controlled `1.5B` synthetic results; **unverified on stronger models, real Python repos, or paid provider billing**).

## M5.3.1 local corrections

The [takeover audit](benchmarks/m5.3.1/audit/KIVE-M5.3.1-audit.md) found a false 1800 across ten configurations and independently reproduced the original ASCII experiments. Policy v3 now rejects the collision and isolates v2 rows. The original audit and its sanitized archive remain intact.

The [new report](benchmarks/m5.3.1/README.md) distinguishes historical data, retrospective labels and 864 new offline measurements. Six historical stale flags were unedited. Two trials had invalid routing and four were genuine answer errors. Credit addback yields 27.9% versus the observed 47.53% uncached reduction on one fixture. No new inference occurred. SQLite reused 240 bindings while increasing average history time on this host. This leaves model, generalization and monetary hypotheses open.

## M5.3.2 persistence overhead investigation (`2027-01-02`, merged in PR #4, `25889cc`)

Merged PR #3 (`69b5a0a`), reproduced M5.3.1 baseline on AMD Ryzen 7 5800HS / NVMe SSD, profiled every pipeline stage, rejected `WAL`/`synchronous=NORMAL` (no durability compromise), and implemented BLAKE3-verified L1 read-through in `Strategy::Persistent`, `new_scope`/`known_absent` dead-SQL skips, and `TierCost::default().ewma_l2_write_ns = 8 ms` ([m5.3.2/README.md](benchmarks/m5.3.2/README.md)). Paired whole-history deltas vs `C` flipped negative at `1,200L` `D-C` (`+20.41/+7.12 → -11.99/-7.52 ms`) and `200L` `F-C` (`+8.18/+11.14 → -11.36/-15.96 ms`); `200L` `D-C` remained `+65.28/+70.51 ms` due to irreducible `DELETE+FULL` NTFS fsyncs (`4.2–6.2 ms`/commit). A `335`-sequence break-even sweep (`0` stale) located cross-process `persistent` wins at `500L × 10`, `1,200L × 5`, and `2,000L × 2` (`-9.5%` to `-48.2%`). In-process `memory`/`tiered` reached `7.9×` faster than `fresh` on `2,000L × 25` engine repeats — strictly an **engine-level** speedup, not an AI-agent speedup, and distinct from durable cross-process SQLite persistence. Passed `65/65` Rust tests (debug + release), `8/8` MCP clients, `10,000/10,000` mixed edits, and Ubuntu/Windows/macOS CI (`53283011783`, `53283018713`).

## M5.4 live evaluation & real-world capability assessment (`2027-01-02`, merged in PR #5, `076d457`)

Downloaded `qwen2.5-coder:3b` Q4_K_M (`f72c60cabf62...`, Ollama `0.40.26`) and fetched all 8 pinned repo tarballs safely (no target execution). Executed `282/400` calls / `962.2 s` (`16.0 min`, `\$0` paid APIs) with experimentally verified cold/warm worker resets (`0` → `33` cached tokens) and `verified_warm_storage` DB-clone probes (`parses=0, reused_facts=3`). Found `0/66` unmodified `.py` files verifiable (`17/17` `unknown`, `0` false+, `7/8` `find_source` inside `src/<pkg>/`) and discovered `KI-21`: `workspace::sensitive(&text)` silently drops `11/66` (`16.7%`) real library files (`bottle.py`, `six.py`, `signer.py`, etc.). On separate derived flat-config overlays, KIVE scored `26/26` controlled and `14/14` `AUTOJ` exact (`0` stale; `B` confounded in `AUTOJ` by `"e": true` example leak, `KI-22`), cut cold uncached input tokens `-10.7%` to `-16.3%` vs `B_native_opt` (`-45%` warm, `-92.5%` vs `A_native_full`), cut scratchpad generated tokens `-41%` to `-44%` and E2E `-30%` to `-36%`, and showed **no** LLM E2E latency gain from `persistent` over `fresh` (engine `-89.5%` drowned by `~5.4 s` CPU inference). Passed Ubuntu/Windows/macOS CI (`53287464320`, `53287485592`). [M5.4 report](benchmarks/m5.4/README.md).

## M5.5 practical capability expansion (`2027-01-02`, merged in PR #6, `3e50d83`)

Fixed `KI-21` (`sensitive.rs`, explicit `Response::Restricted`), implemented `python-flat-v4` (`FactValue` `Int`/`Bool`/`Str`/immutable `Tuple` with zero coercion, hex/bin/oct literals, docstrings, constant expressions, typed assignments, undecorated `def` coexistence, bounded nested `src/` packages + static relative imports), fixed `KI-22` (`benchmarks/m55/autonomous_harness.py`), and added explicit policy versioning to `benchmarks/m54/{oracle,harness,test_m54}.py` (`0e359f3`). On the same 8 pinned repos: `find_source` root probes `0/8 → 24/24` (`bottle.Bottle` line `585` w/ `--max-bytes 32768`), `inspect_fact` `0 → 8` sampled exact facts (`requests.__version__.__build__ = 144386`, `dotenv.version.__version__ = "1.2.5"`), `0` false+, `0` false `sensitive` drops, `0` stale; derived `src/`-package overlay `6/6` passed. Passed Ubuntu/Windows/macOS CI (`53290046797`, `53290062048`). [M5.5 report](benchmarks/m5.5/README.md).

## M5.6 selective knowledge verification (`2027-01-02`, local unpushed/unmerged branch `m5.6-selective-verification`)

Investigated conservative selective symbol-level verification inside otherwise unsupported modules under `python-flat-v5/ts-0.27.3/python-0.25.0/selective-v1`. Closed three real `v4` soundness holes (`def` default/annotation calls + `global` mutation, `/` operator in `static_rhs` e.g. `1 / 0`, unused-import `sys.modules` side effects across `verifier.rs` and `scoped.rs`), hardened `sensitive.rs` against 5 adversarial secret bypass classes (UTF-8-safe), and prepared dry-run unconfounded `qwen2.5-coder:3b` protocol (`benchmarks/m56/live_protocol.py`, zero live calls/downloads/paid APIs). Probing ALL `57` top-level constants across the `66` unmodified upstream files yielded **`11/57` full-module verified** (`2/66` files), **`0/57` additional selective verified** (`0` false+, `0` false drops, `0` stale), `24/24` separate `find_source` probes, and `9/9` derived mixed-module overlay checks. Negative/boundary result: real Python libraries rarely separate constants from import-time control flow, external imports, regex compilation, or dynamic helpers. [M5.6 report](benchmarks/m5.6/README.md) · [design](m5.6-selective-verification.md).

## M5.4 offline evaluation preparation (`2027-01-02`, local branch `m5.4-real-world-evaluation`)

Pinned 8 permissive-license Python repositories (noting all 8 unmodified upstream codebases fall outside `python-flat-v3` for `inspect_fact`, including `psf/requests`'s hex literal `__build__ = 0x023402`), built an independent non-executing AST/`tokenize`/`blake3` oracle, validated cold/warm cache receipts (`unclassified` without proof), hard-guarded mock-only 6-arm harness, and seed-cluster bootstrap analyzer ([m5.4-protocol.md](m5.4-protocol.md), [benchmarks/m54/](../benchmarks/m54/README.md)). Zero model downloads, zero live LLM runs, zero paid APIs. Passed `test_m54.py` and 3-seed mock E2E runs (`198` rows each, `1.000` agreement, `0` stale, LLM fields strictly `null`).

## Unresolved Questions
1. Performance on `7B+` local / frontier API models and pinned real open-source Python repositories (M5.4).
2. Autonomous tool-selection accuracy when stronger models use compact KIVE vs optimized native tools.
3. End-to-end dollar cost per correct task under real provider prefix caching.
4. Literature novelty against existing code-linked memory and incremental build systems.
