# KIVE

**Knowledge Indexing and Verification Engine**

[M5.6 selective verification](docs/benchmarks/m5.6/README.md) · [M5.5 capability expansion](docs/benchmarks/m5.5/README.md) · [M5.3.1 corrective report](docs/benchmarks/m5.3.1/README.md) · [Independent audit](docs/benchmarks/m5.3.1/audit/KIVE-M5.3.1-audit.md) · [Benchmark methodology](benchmarks/m53/README.md) · [Raw evidence](docs/benchmarks/m5.3.1/runs/) · [Research history](docs/RESEARCH_HISTORY.md) · [Known issues](docs/KNOWN_ISSUES.md) · [Roadmap](ROADMAP.md)

An open-source research infrastructure for persistent, verifiable knowledge reuse in AI agents.

---

## 1. Project Introduction

KIVE is an experimental Rust engine that reads source files, persists evidence-linked facts in SQLite, and selectively revalidates those facts as the workspace evolves. The current implementation analyzes flat UTF-8 **Python** modules over a bounded static integer subset and exposes both a CLI (`kive`) and a read-only stdio Model Context Protocol server (`kive-mcp`).

Built in Rust with Tree-sitter, BLAKE3, SQLite, Serde, Clap, Tokio, and `rmcp`. Licensed under **MIT OR Apache-2.0**.

## 2. The Problem KIVE Addresses

AI agents repeatedly read, interpret, and reconstruct facts they have already established. Every new session risks redundant file reading, extra token consumption, and added latency.

Conventional caches keep old answers, but keeping an answer does not prove it remains valid. Suppose `session.py` declares `TTL_SECONDS = MINUTES * 60` while `settings.py` declares `MINUTES = 30`. Changing `settings.py` to `45` leaves `session.py`'s fingerprint untouched, yet the verified value changes from `1,800` to `2,700`.

**Remember what has been verified. Revalidate what has changed. Recompute only when necessary.**

## 3. Research Hypothesis

| Metric | Research target |
|---|---:|
| Uncached input token reduction | ≥40% |
| Execution cost reduction | ≥25% |
| Repeated-task latency reduction | ≥25% |
| Accuracy degradation | ≤2 percentage points |
| Stale knowledge reuse | Below 1% |

These are research objectives, not established performance guarantees. They do not claim universal 100% accuracy, zero stale reuse, or proven persistent-memory LLM token savings. Evaluation on stronger models, real Python repositories, and paid provider billing remains pending.

## 4. How KIVE Works

KIVE separates **value reuse** from **evidence validation**:

- Value change (`MINUTES = 30 → 45`): detects the modified dependency, recomputes `TTL_SECONDS = 2700`, and refreshes evidence.
- Equal-value rewrite (`MINUTES = 30 → 15 + 15`): revalidates the edited binding, recognizes the value is still `30`, reuses eligible downstream arithmetic, and updates evidence spans and digests.
- Comment or line shift: keeps the computed value while updating exact 1-based line numbers and byte ranges.
- Import switch, deletion, ambiguity, or unsupported dynamic syntax: replaces edges or returns `unknown` instead of serving stale knowledge.

## 5. Three-Engine Architecture

```mermaid
flowchart LR
    Agent[AI Agent / CLI] --> MCP[kive-mcp / kive CLI]
    Src[Python Modules] --> R[Read Engine]
    MCP --> R
    R -->|bindings and spans| V[Revalidation Engine]
    V <-->|candidates and checked results| K[Knowledge Engine]
    K <--> DB[(SQLite)]
    V -->|verified evidence or unknown| MCP
    style V fill:#800d30,color:#fff,stroke:#800d30
```

| Engine | Responsibility |
|---|---|
| Read Engine | Tree-sitter locates declarations, imports, and call hints within a byte budget. |
| Knowledge Engine | SQLite stores workspace-isolated fingerprints, normalized operations, spans, dependency edges, and values. |
| Revalidation Engine | Checks live source bytes, ordered dependency values, and fresh evidence before reusing arithmetic. |

Optional layers (all opt-in, defaults unchanged): dependency-scoped reads (`--scoped`, M4), experimental strategy selection (`--strategy auto`, M4.1), compact diagnostics (`--compact`, M4.2), bounded L1 `MemoryCache` and lazy RO/promoted `tiered` execution (`--strategy memory|tiered`, M4.3), the single-tool `--minimal` MCP profile (`kive`, `op=f|s|e|p|a`, optional inline `e: true`), and compact model-facing evidence (`--evidence-mode compact|compact-source`, requiring `--minimal`, M5.3) with live-revalidated full BLAKE3 audit recovery via `op="a"`.

M5.3.1 hardens the verifier boundary with policy `python-flat-v3/ts-0.27.3/python-0.25.0/i64-v1` (enforcing ASCII identifiers across participating modules and isolating prior v2 SQLite scopes without deleting them), widens compact session-handle prefixes to 22 base62 characters encoding 128 random bits (`<22 base62>-<seq>`), exposes `Session::release_connection(&mut self)` for explicit Windows SQLite maintenance, and builds a lazy per-observation case-folding index for Windows shadow checks without dropping either independent live observation.

## 6. Traditional AI vs KIVE Workflow

```mermaid
flowchart TD
    subgraph Traditional["Traditional AI Agent"]
        T1[Search files] --> T2[Read full source / hop imports]
        T2 --> T3[Reason and calculate in LLM]
        T3 --> T4[Repeat next session]
    end
    subgraph Kive["KIVE-Assisted Agent"]
        K1[Query kive fact] --> K2[Scoped live byte check + SQLite/L1]
        K2 --> K3[Deterministic static verification]
        K3 --> K4[Return value + evidence or unknown]
    end
    style K3 fill:#800d30,color:#fff,stroke:#800d30
```

## 7. Verified Knowledge Lifecycle

**Information → Understanding → Verified Knowledge → Reuse → Selective Revalidation**

KIVE is not a vector database, conversation log, or unverified response cache. Source bytes remain authoritative; every verified claim carries workspace, verifier-version, and live-digest bindings, and returns `unknown` whenever proof fails.

## 8. Performance Highlights (Historical Controlled Results & M5.3.1 Offline Attribution)

### Historical M5.3 Controlled Comparison (Archived Binary, Empty Storage)

Archived in **M5.3** (`qwen2.5-coder:1.5b` Q4_K_M on local CPU Ollama, `num_ctx=8192`, `temperature=0`, `seed=20270503`). Five paired repetitions shared a single 200-line fixture on a prescribed route. Each KIVE request started with **empty storage**, first-turn KV prefix-cache credits differed across arms, and **no cold-cache reset was established**. These are **historical observations**, not newly validated M5.3.1 LLM results. Raw trace: [docs/benchmarks/m5.3/data/ollama/results.jsonl](docs/benchmarks/m5.3/data/ollama/results.jsonl) · Reclassification: [docs/benchmarks/m5.3.1/runs/regrade02/summary.json](docs/benchmarks/m5.3.1/runs/regrade02/summary.json).

| Historical metric (`continuity_200L`, `n=5` pairs) | Digest-free native (`locate_symbol`) | KIVE compact | Relative reduction |
|---|---:|---:|---:|
| Logical prompt tokens | 408.0 | 194.4 | **52.35%** |
| Reported uncached prompt tokens | 178.4 | 93.6 | **47.53%** |
| First-turn KV cache credit | 13.6 | 44.8 | — |
| Cache-adjusted accounting sensitivity (uncached + first-turn credit) | 192.0 | 138.4 | **27.9%** (27.92%) |
| End-to-end latency | 3,125.17 ms | 2,304.00 ms | **26.28%** |

Adding first-turn credit back is an **arithmetic accounting sensitivity only** — it cannot simulate cold inference or adjust latency. Enumerating all 3,125 ordered paired resamples yields descriptive 95% intervals of `35.34–54.48%` (uncached) and `18.61–31.17%` (latency), both crossing the aspirational research targets. Historical autonomous free-form trials scored **0/4 per arm** (11 loop aborts, 1 wrong answer).

### M5.3.1 Offline Persistent-Memory Attribution (Zero LLM Calls)

Measured locally in **M5.3.1** across two executions of the same six fixture seeds (`531711`, `531713`, `531719`, `531721`, `531731`, `531739`), two fixture sizes (`200L`, `1,200L`), six arms, and 12-step histories (`864/864` checks per run; `1,728` total repeatability checks, not 12 independent seeds). Raw outputs: [runs/attribution01/](docs/benchmarks/m5.3.1/runs/attribution01/) · [runs/attribution02/](docs/benchmarks/m5.3.1/runs/attribution02/).

| Arm | Median engine ms (run 1 / 2) | Payload bytes | Reads | Parses | Evaluated | Reused | Revalidated |
|---|---:|---:|---:|---:|---:|---:|---:|
| A Optimized native (AST lookup) | 3.17 / 3.72 | 39,654 | 276 | 132 | — | — | — |
| B Full fresh | 7.94 / 11.14 | 103,810 | 552 | 276 | 396 | 0 | 396 |
| C Compact fresh | 7.84 / 10.28 | 14,233 | 552 | 276 | 396 | 0 | 396 |
| D Compact SQLite | 9.53 / 9.93 | 14,233 | 552 | **84 (-69.6%)** | **156 (-60.6%)** | **240** | 396 |
| E Compact memory | 5.01 / 6.17 | 14,233 | 552 | 132 | 396 | 0 | 396 |
| F Compact tiered | 8.04 / 8.40 | 14,233 | 552 | 101 / 103 | 396 | 0 | 396 |

- Relative to compact fresh (`C`), persistent SQLite (`D`) reduced **parsing by 69.6%** (`276 → 84`) and **binding evaluations by 60.6%** (`396 → 156`), reusing `240` bindings.
- **Negative finding — whole-history SQLite time:** SQLite persistence **increased average whole-history engine time** compared with `C` in both runs at both sizes (`+56.8 ms` / `+69.2 ms` at 200L; `+27.6 ms` / `+23.8 ms` at 1,200L; descriptive 95% intervals all above zero). At 1,200L, first-repeat median engine time improved (`14.75 → 7.13 ms` and `14.61 → 7.84 ms`), but initial access, rewrites, and restoration erased that gain across the full 12-step schedule.
- All compact storage arms (`C–F`) emitted identical payload bytes (`14,233 B`). Persistent-memory LLM token savings and monetary savings remain **unproven**.
- After widening compact session handles to 128-bit base62 prefixes (`<22 base62>-<seq>`), actual 200L minimal MCP payload bytes ([runs/zero03/sweep.json](docs/benchmarks/m5.3.1/runs/zero03/sweep.json)) increased by `+14 B` (`120 → 134 B` compact, `195 → 209 B` compact-source, `53 → 67 B` answer-only, `859 → 873 B` full audit recovery; full inline unchanged at `818 B`). No new LLM token measurement was run on these lengths.

### Historical M5.2 Controlled Probe (200-Line Fixture, Pre-Compaction)

Measured locally in **M5.2** on a **200-line realistic Python configuration fixture** (`settings.py` = 5,857 B, `MINUTES = 30` at randomized line 33; `session.py` = 676 B) using `qwen2.5-coder:1.5b` (Q4_K_M) on CPU Ollama `0.40.26` (`num_ctx=8192`, `num_predict=96`, `temperature=0`, no edit in this probe). Raw trace: [docs/benchmarks/m5.2/data/probe200/results.json](docs/benchmarks/m5.2/data/probe200/results.json).

| Metric | Native Full File | Native Locate Symbol | KIVE Minimal Inline | KIVE Minimal Progressive |
|---|---:|---:|---:|---:|
| Logical prompt tokens | 3,944 | 592 | 515 | 776 |
| Uncached prompt tokens | 3,476 | 297 | 448 | 516 |
| Total tokens | 3,999 | 649 | 560 | 870 |
| End-to-end latency | 45.73s | 5.70s | 6.78s | 9.15s |
| Model invocations | 3 | 3 | 2 | 3 |
| Controlled task correctness | Correct | Correct | Correct | Correct |

**Against naive full-file reading (`read_file`):**
- **86.9%** logical prompt token reduction (`515` vs `3,944`)
- **87.1%** uncached prompt token reduction (`448` vs `3,476`)
- **86.0%** total token reduction (`560` vs `3,999`)
- **85.2%** end-to-end latency reduction (`6.78s` vs `45.73s`, approximately **6.7× faster**)
- **33.3%** fewer model invocations (`2` vs `3`)

**Against optimized native targeted retrieval (`locate_symbol`, fixture-specific Python AST lookup):**
- **13.0%** fewer logical prompt tokens (`515` vs `592`)
- **50.8% more** uncached prompt tokens (`448` vs `297`)
- **19.0% higher** end-to-end latency (`6.78s` vs `5.70s`)
- **1 fewer** model invocation (`2` vs `3`)

These are preliminary single-fixture controlled results on one 1.5B local CPU model, **not** general performance guarantees. Full-file reading is shown alongside targeted AST lookup so both baselines are visible.

## 9. Experimental Results Summary

- **M1–M2 synthetic replay (seed `5368945`, 100 edits):** 60 verified / 40 expected `unknown`, 0 stale; parsing dropped `490 → 110`, binding evaluations `180 → 67`, arithmetic `70 → 30`. [migration.md](docs/benchmarks/migration.md)
- **M4 scoped reads (seed `5368945`, release):** logical source reads `980 → 380` (`-61.2%`), source bytes `61,900 → 18,468` (`-70.2%`). Dense 10-file workload was 19.4% slower. [m4-results.md](docs/benchmarks/m4-results.md)
- **M4.1 adaptive selection (negative result):** held-out `auto` trailed fixed `persistent` (`4.27 ms` vs `3.84 ms` median; takeover audit rerun `5.14 ms` vs `3.61 ms`). Kept experimental and opt-in. [m4.1-results.md](docs/benchmarks/m4.1-results.md)
- **M4.2 concurrency & compact MCP:** `auto_fresh_db` (`c=16`) `28.84 ms → 10.29 ms`; `--compact` `tools/list` `22,081 → 9,514 B` (bytes, not tokens). [m4.2-results.md](docs/benchmarks/m4.2-results.md)
- **M4.3 minimal MCP & review `699b6b1`:** minimal `tools/list` `739 B` wire (`575 B` model-facing); random 128-bit refs `76 B` fact-only, `809 B` inline, `885 B` separate; 0 stale across 960 held-out queries. [review-699b6b1.md](docs/benchmarks/review-699b6b1.md)
- **M5.1 local Ollama pilot (`500/500` calls, `5,992` engine-sweep rows):** archived pilot reproduction with 99/112 planned arm-tasks completed in the subsequent evaluation; minimal inline cut prompt tokens `63.1%` vs default MCP on `S05` (`760–764` vs `2,070`); the engine sweep recorded zero stale flags, 12 depth-limit misses and a `50–100` compact-line byte crossover. [m5.1-results.md](docs/benchmarks/m5.1-results.md)
- **M5.2 focused break-even (`499/500` calls):** discovered Ollama `0.40.26` exposes `prompt_eval_cached_count` (`35.6 ms` KV cache hit vs `4,179 ms` cold), captured the `200L` controlled comparison above, and pinpointed BLAKE3 hex-digest tokenization as the main overhead vs `locate_symbol`. [m5.2-results.md](docs/benchmarks/m5.2-results.md)

- **Historical M5.3** recorded 52.35% fewer logical prompt tokens, 47.53% fewer uncached prompt tokens and 26.28% lower elapsed time for compact versus digest-free AST retrieval. Five controlled pairs shared a single 200-line fixture. Each KIVE request started with empty storage. First-turn cache credits differed. Adding those credits back gives 27.9% as an accounting sensitivity. No cold-cache comparison was established. Autonomous success was 0/4 per arm. [Original results](docs/benchmarks/m5.3-results.md)
- **Local M5.3.1** rejects ambiguous Unicode identifier bindings, isolates old v2 databases by policy v3, and repairs benchmark grading, routing, cache accounting, and run identity. In the offline 12-step histories, SQLite cut parsing by 69.6% and binding evaluations by 60.6% but increased average whole-history engine time in both runs at both sizes. Compact storage arms returned identical bytes. Monetary savings and live-model effects remain unknown. [Corrections and measurements](docs/benchmarks/m5.3.1/README.md)

## 10. Independent Audit Findings and M5.3.1 Corrections

The independent read-only audit of `e6105ab` ([KIVE-M5.3.1-audit.md](docs/benchmarks/m5.3.1/audit/KIVE-M5.3.1-audit.md) · [evidence zip](docs/benchmarks/m5.3.1/audit/KIVE-M5.3.1-evidence.zip)) reproduced historical ASCII mixed-edit results, identified one critical semantic verifier defect and several benchmark methodology defects, and recommended holding broader evaluation until resolved. All corrections below are documented in [docs/benchmarks/m5.3.1/README.md](docs/benchmarks/m5.3.1/README.md):

| Finding | Pre-fix status | M5.3.1 correction |
|---|---|---|
| **P0 Unicode identifier collision** (`K = 30`, `K = 45` U+212A Kelvin sign, `V = K * 60`) | `10/10` configs falsely returned `Verified 1800` (Python NFKC treats `K` as `K`, requiring `unknown`) | Enforced ASCII identifier admission across assignment targets, local aliases, imports, and RHS nodes (plus disallowed `__debug__`); `10/10` configs now return `unknown` and are regression-tested. Comments, strings, and unrelated Unicode modules remain usable. |
| **Legacy cache contamination** | Prior v2 databases stored facts parsed without the identifier gate | Bumped verifier policy to `python-flat-v3/ts-0.27.3/python-0.25.0/i64-v1`. L1 keys and L2 scopes isolate v2 rows without deleting or rewriting existing databases. |
| **P1 Grading conflated wrong, stale, and unknown** | Unedited depth misses and invalid routes were flagged stale; hardcoded `1800` proxy; partial evidence checks | Separated final accuracy, engine accuracy, evidence, abstention, prior-value matches, loops, turn limits, and errors. Historical reanalysis quarantined rows `68`/`75`, left `4` genuine unedited depth misses (`6` vs `20`/`48`), and found `0/12` eligible post-edit final values stale (evidence freshness unobservable due to missing tool bodies). |
| **P1 Routing, cache credit, and run identity** | `d=1` depth branch forced `settings.MINUTES` instead of `m0.V0`; missing credit became `0`; fixed outputs truncated while ledger grew; `M5.2` hardcoded | Prospective import-based routing verified at depths `1/3/5`; missing credit preserved as unavailable; first-turn credit recorded; exclusive run dirs, runtime digest preflight, atomic ledger, and per-attempt logging added (model path exercised with stubs only). |
| **P2 Reliability and handle sizing** | 8-digit base62 prefix truncated 48-bit space; Windows SQLite handle pinning; repeated case-shadow rescans | 22-digit base62 prefix encodes all 128 random bits (`+14 B` compact payload tradeoff, tokens unmeasured); added `Session::release_connection(&mut self)`; added per-observation lazy Windows shadow index. |

## 11. Historical Benchmark Visualizations (Original M5.2 & M5.3 Archives)

All 10 embedded charts below are unmodified original outputs from **M5.2** stored in [docs/benchmarks/charts/m5.2/](docs/benchmarks/charts/m5.2/) with machine-readable data in [chart_data.json](docs/benchmarks/charts/m5.2/chart_data.json). Each caption distinguishes **measured LLM tokens**, **deterministic payload bytes (not tokens)**, **tool-only latency**, and **end-to-end latency**.

The 15 original **M5.3** charts (PNG + SVG) remain preserved unmodified in [docs/benchmarks/charts/m5.3/](docs/benchmarks/charts/m5.3/) (listed in [ARCHIVE_MANIFEST.json](docs/benchmarks/ARCHIVE_MANIFEST.json)). Interpret them strictly as historical M5.3 outputs subject to the M5.3.1 audit disclosures above (empty KIVE storage, unequal first-turn KV credits, ablation key-order variation, `d=1` routing defect excluded from paired pools, and pre-M5.3.1 `8`-digit handles). No historical chart file has been altered.

### Performance Comparison

#### Total Tokens vs Source Lines (`02_total_tokens_vs_lines`)
![200-line realistic fixture real Ollama token breakdown](docs/benchmarks/charts/m5.2/02_total_tokens_vs_lines.png)

Compares logical prompt tokens, uncached prompt tokens, and total tokens (prompt + generated) on the 200-line realistic fixture with all four arms returning `1800` and valid evidence (`qwen2.5-coder:1.5b`, `num_ctx=8192`).
**Principal finding:** `KIVE Min Inline` cuts total tokens by `86.0%` vs `Native Full File` (`560` vs `3,999`) and `13.7%` vs `Native Locate Sym` (`560` vs `649`), yet consumes `50.8%` more **uncached** prompt tokens than `Native Locate Sym` (`448` vs `297`).
**Limitations:** Single controlled 200-line fixture (`n=1` per arm) with explicit argument enums on one 1.5B CPU model.

#### Native vs KIVE Overview (`10_native_vs_kive_overview`)
![200-line overview of uncached prompt tokens, end-to-end latency, and model invocations](docs/benchmarks/charts/m5.2/10_native_vs_kive_overview.png)

Side-by-side summary of uncached prompt tokens, end-to-end wall latency, and model invocations across the same four 200-line controlled runs.
**Principal finding:** `KIVE Min Inline` uses the fewest model invocations (`2` vs `3`) and beats full-file reading by `6.7×` (`6.78s` vs `45.73s`), while `Native Locate Sym` achieves the lowest uncached tokens (`297`) and fastest end-to-end time (`5.70s`).
**Limitations:** CPU-only local inference (`num_thread=6`); does not reflect GPU or cloud API latency/pricing.

### Context and Evidence Overhead

#### Per-Tool Evidence Overhead (`07_evidence_overhead`)
![Per-tool uncached context token increase on the 200-line fixture](docs/benchmarks/charts/m5.2/07_evidence_overhead.png)

Measured turn-over-turn `prompt_eval_count` increase immediately after each tool result on the 200-line fixture (actual Ollama LLM tokens, not byte estimates).
**Principal finding:** `kive_fact` answer+ref (`76 B`) adds only `+79` tokens, whereas `818 B` inline evidence adds `+407` tokens (`+435` when fetched separately via `kive_evidence`) — vs `+121`/`+147` per `locate_symbol` call and `+3,092` for `read_file`. Full 64-hex BLAKE3 digests tokenize near 1 token/char in Qwen2.5 BPE.
**Limitations:** Tokenizer behavior is specific to Qwen2.5; other tokenizers may encode hex strings differently.

#### Payload Bytes vs Source Lines (`01_prompt_tokens_vs_lines`)
![Zero-LLM deterministic payload bytes vs source lines](docs/benchmarks/charts/m5.2/01_prompt_tokens_vs_lines.png)

Deterministic zero-LLM sweep plotting model-facing JSON **payload bytes (NOT model tokens)** across `10..2,000` realistic config lines.
**Principal finding:** `Full File` grows linearly (capped at 32 KB on `2,000L`), while `KIVE Min Inline` (`814–822 B`), `Locate Symbol` (`426–432 B`), and `KIVE Answer-Only` (`76 B`) stay constant regardless of file length.
**Limitations:** Zero-LLM transport/payload bytes only; must not be interpreted as measured model token counts.

### Latency and Caching

#### Tool Latency and Ollama KV Prefix-Cache Probe (`03_latency_vs_lines`)
![Tool latency vs source lines and Ollama 0.40.26 KV prefix cache probe](docs/benchmarks/charts/m5.2/03_latency_vs_lines.png)

Left: zero-LLM **tool-only wall time** (`10..2,000L`). Right: 4-call **end-to-end prompt evaluation probe** on Ollama `0.40.26` with the same `609` logical prompt tokens.
**Principal finding:** Rust engine verification stays `7.4–39.3 ms` (small compared with seconds of CPU inference), and Ollama's KV prefix cache reduces `prompt_eval_duration` from `4,179 ms` cold to `35.6 ms` on exact repeat (`117×` faster) while still reporting `609` logical tokens.
**Limitations:** Tool latency excludes model inference; prefix-cache timing reflects local `OLLAMA_NUM_PARALLEL=1` single-slot reuse.

### Break-Even Analysis

#### Payload Break-Even Deltas (`08_breakeven_curve`)
![Payload byte delta vs naive full-file read and vs optimized locate_symbol](docs/benchmarks/charts/m5.2/08_breakeven_curve.png)

Zero-LLM **payload byte deltas** (`< 0` favors KIVE) across `10..2,000` lines relative to both `Full File` (left) and `Locate Symbol` (right).
In these measured fixtures, answer-only responses were smaller than full files at 10 lines and inline responses were smaller from 50 lines. Inline evidence remained larger than depth-one targeted retrieval. Answer-only omits evidence and supplies a different service.
**Limitations:** Payload bytes at depth 1 only; excludes multi-hop round-trip savings and LLM prompt-cache effects.

### Dependency Scalability

#### Tool Round-Trips and Bytes vs Dependency Depth (`05_calls_vs_depth`)
![Required tool calls and cumulative response bytes vs dependency depth](docs/benchmarks/charts/m5.2/05_calls_vs_depth.png)

Deterministic zero-LLM sweep across cross-module dependency chains of depth `1, 3, 5, 10` (`m0` through `m{d}`).
**Principal finding:** `Native Locate Symbol` requires `d + 1` sequential tool calls (`2, 4, 6, 11`), while `KIVE Min Inline` resolves the entire chain in `1` tool call (`726–4,609 B` inline evidence, `73–75 B` answer-only).
**Limitations:** Deterministic tool-call count, not a guarantee that real AI models always follow optimal call paths or beat native tokens at every depth.

### Accuracy and Research Limitations

#### Accuracy Across Tool-Schema Regimes (`04_correctness_vs_lines`)
![Task accuracy across M5.2 Run 1, Run 2, and 200-line controlled probe](docs/benchmarks/charts/m5.2/04_correctness_vs_lines.png)

Task accuracy across M5.2's three actual `qwen2.5-coder:1.5b` regimes: Run 1 (`120` rows, unconstrained 6–8 tool menu), Run 2 (`32` rows, canonical tool with `'module.NAME'` placeholder), and the controlled `200L` probe (`4/4`).
**Principal finding:** Unconstrained `1.5B` tool selection collapsed (`0–3%` in Run 1; `0–10%` in Run 2 including one spurious `unknown` match on `T10 B`), while the controlled `200L` probe achieved `100%` (`4/4`) across all arms.
The four controlled outcomes concern one fixture and a prescribed route. They provide no estimate of autonomous accuracy.

#### Run 1 Repeated-Session Curve (`06_cumulative_tokens_repeats`)
![Run 1 loop-aborted repeated session cumulative prompt tokens](docs/benchmarks/charts/m5.2/06_cumulative_tokens_repeats.png)

Cumulative logical prompt tokens across `Cold → Warm 1 → Warm 2 → Restart` in M5.2 Run 1 (`200L`).
**Principal finding:** All three arms repeatedly hit `search_text` loop-aborts rather than reusing verified knowledge; shown strictly to document the failure mode honestly.
**Limitations:** **Not** a successful knowledge-reuse measurement — every point in this curve comes from loop-aborted Run 1 tasks.

#### Run 1 Outcome and Failure Classification (`09_failure_classification`)
![Run 1 outcome classification across 39 supported blocks per arm](docs/benchmarks/charts/m5.2/09_failure_classification.png)

Separates `Correct`, `Stale Reuse`, `Wrong Guess`, `Loop/Tool Fail`, and `Overflow` across the 39 supported complete 3-arm blocks in Run 1.
Run 1 recorded 116 loop aborts among 120 attempts. All first actions used text search. The low answer count limits any inference about stale reuse.
**Limitations:** Low task completion in Run 1 means zero observed stale reuse must not be generalized as guaranteed zero staleness.

## 12. Current Findings and Limitations

### Evidence serialization overhead
Full 64-hex BLAKE3 digests and the 32-hex random reference identifier add heavy model-facing token cost because Qwen2.5 BPE splits hex near 1 token/char:
- KIVE answer-only response: `76 B`, approximately **`+79`** uncached tokens
- KIVE inline evidence: `818 B`, approximately **`+407`** uncached tokens
- KIVE separate evidence: `818 B`, approximately **`+435`** uncached tokens
- Native 200-line full-file reading: `6,127 B`, approximately **`+3,092`** uncached tokens

M5.3 added opt-in compact evidence and live full audit recovery. The historical ablation also varied key order. M5.3.1 preserves key order for single-field removals and uses a longer session identifier.

### Remembering can be slower than recalculating
For shallow (`d=1`), simple static declarations, an optimized AST locator (`locate_symbol`) returns only `430 B` (`297` uncached tokens, `5.70 s` E2E) — outperforming KIVE's current inline evidence (`818 B`, `448` uncached tokens, `6.78 s` E2E). Full SQLite persistence also adds write overhead under continuous edits (`D_kive_persistent` rose from `381 ms` at 0% edits to `1,025 ms` at 100% edits in M5.1's 100-step stream).

### Model limitations
All 120 first actions in M5.2 Run 1 chose text search, and 116 trials recorded loop aborts. Run 2 included a spurious match on the literal placeholder `module.NAME`. The 4/4 controlled probe did not establish autonomous accuracy.

### Dependency resolution
Measured **deterministic tool-call workload** (not a guarantee about real LLM call counts):

| Dependency depth | Native Locate Symbol | KIVE Inline |
|---|---:|---:|
| 1 | 2 | 1 |
| 3 | 4 | 1 |
| 5 | 6 | 1 |
| 10 | 11 | 1 |

At depth 20 (`m0..m20`), KIVE's `MAX_DEPTH=48` verifier limit (counting bindings and expression nodes) returns honest `unknown`.

### Stale knowledge
Historical zero flags in M5.1 and M5.2 provide limited evidence where tasks ended before answering. The M5.3.1 reanalysis found 0 stale final values among 12 eligible M5.3 post-edit answers. Historical evidence freshness is unobservable because tool bodies were missing.

## 13. Verification Scope and Technical Limitations

- Flat UTF-8 Python modules only; ASCII identifiers enforced across assignment targets, local aliases, imported modules/names, and admitted RHS expressions (`__debug__` disallowed); explicit local `from module import NAME [as ALIAS]`, decimal integers, parentheses, checked signed 64-bit `+` and `*`. Non-ASCII identifiers in participating modules prevent fact proof (comments, strings, and unrelated modules remain usable). Booleans, calls, division, dynamic rebinding, duplicate names, forward references, and cycles return `unknown`.
- Verifier policy: `python-flat-v3/ts-0.27.3/python-0.25.0/i64-v1` (legacy v2 SQLite scopes are retained and ignored).
- Default limits: `4,096` entries, `128` modules (`20,000` / `10,000` with `--large-workspace`), `256 KiB`/file, `4 MiB` total, `MAX_DEPTH=48`, `MAX_VISITS=4096`.
- KIVE never executes target Python code. Two live observations cannot guarantee an atomic snapshot against concurrent external edits.
- On Windows, call `Session::release_connection(&mut self)` before renaming/moving an idle SQLite cache file; cross-process contention still requires coordination.
- Local CPU Ollama inference reports zero monetary savings; real open-source Python repositories, stronger models, cold-cache resets, and paid cloud API billing remain untested.

## 14. Installation and Quick Start

Requires stable Rust, Cargo, and a native C compiler (for Tree-sitter).

```sh
git clone https://github.com/Gurtejhundal/KIVE.git
cd KIVE
cargo install --locked --path crates/cli
kive --root fixtures/m1 find-source payment --depth 1
kive --root fixtures/m1 inspect-fact session.TTL_SECONDS
```

Run the stdio MCP server with opt-in scoped minimal tiered mode (default 3-tool mode and `--evidence-mode full` are unchanged):

```sh
cargo build --workspace --locked --release
target/release/kive-mcp --root fixtures/m1 --scoped --minimal --strategy tiered
# Optional compact model-facing evidence (requires --minimal; op="a" recovers full BLAKE3 audits):
target/release/kive-mcp --root fixtures/m1 --scoped --minimal --evidence-mode compact
```

Retire pre-M5.3.1 (`python-flat-v2`) executables for normal verification; policy v3 isolates old SQLite scopes automatically without deleting them.

CLI walkthroughs: [docs/m1.md](docs/m1.md) · [docs/m2.md](docs/m2.md) · [docs/m3.md](docs/m3.md) · [M5.3 context compaction](docs/m5.3-architecture.md).

## 15. Validation Results and Benchmark Reproduction

### Reported M5.3.1 Validation (Windows 11 Local, Offline)

Reported in [docs/benchmarks/m5.3.1/README.md](docs/benchmarks/m5.3.1/README.md) (stable Rust `1.101.0` MSVC, Python `3.12.6`, `mcp 2.4.1`, `jsonschema 4.26.0`, `blake3 1.0.12`, zero model calls, zero paid API calls). Release `kive-mcp` SHA-256: `255670de26690290586e28878d4d4ccb085902549bfbe788f6b881e771ba27bc`. Cross-platform GitHub Actions CI runs upon push.

| Check | Reported result | Evidence log / artifact |
|---|---:|---|
| Rust debug test suite (incl. doctest) | **64/64 passed** | [checks/rust.log](docs/benchmarks/m5.3.1/checks/rust.log) |
| Rust release test suite (incl. doctest) | **64/64 passed** | [checks/rust-release.log](docs/benchmarks/m5.3.1/checks/rust-release.log) |
| Release MCP client configurations | **8/8 passed** | [runs/validation/validation.json](docs/benchmarks/m5.3.1/runs/validation/validation.json) |
| Benchmark regression tests | **11/11 passed** | [checks/final-tests.log](docs/benchmarks/m5.3.1/checks/final-tests.log) |
| Mixed-edit decisions (5 seeds × 200 × 5 strategies × 2 scopes) | **10,000/10,000 matched** | [runs/mixed02/summary.json](docs/benchmarks/m5.3.1/runs/mixed02/summary.json) (matches `mixed01` byte-for-byte) |
| M4 validation observations (correctness) | **4,488 rows** (3,048 Verified, 1,440 Unknown) | [runs/m4/raw.csv](docs/benchmarks/m5.3.1/runs/m4/raw.csv) · [checks/m4.log](docs/benchmarks/m5.3.1/checks/m4.log) |
| Offline attribution checks (2 runs × 864, same 6 seeds) | **1,728 passed** | [runs/attribution01/](docs/benchmarks/m5.3.1/runs/attribution01/) · [runs/attribution02/](docs/benchmarks/m5.3.1/runs/attribution02/) |
| Historical archive SHA-256 verification | **162/162 matched** | [docs/benchmarks/ARCHIVE_MANIFEST.json](docs/benchmarks/ARCHIVE_MANIFEST.json) |

Additional reported checks: `rustfmt`, `clippy --all-targets -D warnings`, locked offline debug/release builds, and 128-package license review. During publication handover, archive hashes (`162/162`), `m5.3.1/MANIFEST.json` (`99/99`), raw log/record counts, and secret scanning were independently checked without rerunning the Rust/benchmark suites.

### Reproduction Commands

Use new output paths. The [M5.3.1 offline commands](benchmarks/m53/README.md) cover migration, mixed edits, attribution and historical reclassification.

```sh
# Locked Rust verification and license check
cargo fetch --locked
cargo fmt --all -- --check
cargo clippy --workspace --all-targets --locked --offline -- -D warnings
cargo test --workspace --locked --offline
cargo build --workspace --release --locked --offline
python3 .github/check_licenses.py

# Offline M5 harness and M5.1/M5.2 zero-LLM sweeps
uv run --no-project --python 3.12 --with blake3==1.0.12 python benchmarks/m5/runner.py --out target/replay-m5 --trials 3
uv run --no-project --python 3.12 --with blake3==1.0.12 python benchmarks/m51/engine_sweep.py --out target/m51-engine-sweep
uv run --no-project --python 3.12 --with blake3==1.0.12 python benchmarks/m52/verify_fixtures.py
uv run --no-project --python 3.12 --with blake3==1.0.12 python benchmarks/m52/realistic_sweep.py
```

Local Ollama reproduction requires `qwen2.5-coder:1.5b` (Q4_K_M, digest `d7372fd828518a4d38b1eb196c673c31a85f2ed302b3d1e406c4c2d1b64a0668`) served locally at `127.0.0.1:11439` with `OLLAMA_NO_CLOUD=1`. See [benchmarks/m51/README.md](benchmarks/m51/README.md) and [benchmarks/m52/README.md](benchmarks/m52/README.md).

## 16. Development Roadmap and Future Phases

| Milestone | Status |
|---|---|
| M1–M4.3 Core architecture | Complete |
| M5 Offline infrastructure | Complete |
| M5.1 Real-agent pilot | Initial evaluation complete |
| M5.2 Break-even evaluation | Initial evaluation complete |
| M5.3 Model-facing context optimization | Historical evaluation archived ([m5.3-results.md](docs/benchmarks/m5.3-results.md)) |
| M5.3.1 Verifier and benchmark corrections | Merged in PR #3 ([m5.3.1 report](docs/benchmarks/m5.3.1/README.md)) |
| M5.3.2 Persistence overhead optimization | Merged in PR #4, `25889cc` ([m5.3.2 report](docs/benchmarks/m5.3.2/README.md)) — strictly **engine-level** (its `7.9×` in-process `memory` speedup is not an AI-agent speedup, and in-process L1 reuse is distinct from durable cross-process SQLite persistence) |
| M5.4 Live eval & real-repo gap assessment | Merged in PR #5, `076d457` ([M5.4 report](docs/benchmarks/m5.4/README.md)) |
| M5.5 Practical capability expansion (`python-flat-v4`, `KI-21`, `KI-22`) | Local `m5.5-capability-expansion` (**unpushed, unmerged** — [design](docs/m5.5-capability-expansion.md) · [security policy](docs/security-policy.md) · [8-repo eval](docs/benchmarks/m5.5/README.md)) |
| M6 Reliability and scalability | Planned |
| M7 Research publication | Planned |

### Three-Phase Architecture

| Phase | Name | Scope | Status |
|---|---|---|---|
| **Phase 1** | **KIVE** | Knowledge Indexing and Verification Engine | Active (implemented through local M5.3.1) |
| **Phase 2** | **KIVIX** | AI-native filesystem | **Planned — not implemented** |
| **Phase 3** | *(Unnamed)* | Intelligent file management application | **Planned — not implemented** |

Full details: [ROADMAP.md](ROADMAP.md) · [STATUS.md](STATUS.md) · [docs/HANDOVER.md](docs/HANDOVER.md).

## 17. Documentation and Research Reports

- **M5.3.1 audit & corrective evidence:** [Independent M5.3.1 audit](docs/benchmarks/m5.3.1/audit/KIVE-M5.3.1-audit.md) ([evidence zip](docs/benchmarks/m5.3.1/audit/KIVE-M5.3.1-evidence.zip)) · [Corrective implementation report](docs/benchmarks/m5.3.1/README.md) · [Benchmark methodology](benchmarks/m53/README.md) · [Raw experimental evidence](docs/benchmarks/m5.3.1/runs/) · [Validation logs](docs/benchmarks/m5.3.1/checks/) · [M5.3.1 manifest](docs/benchmarks/m5.3.1/MANIFEST.json) · [Archive verification](docs/benchmarks/m5.3.1/verification.json)
- **Central research index & integrity:** [docs/benchmarks/README.md](docs/benchmarks/README.md) · [docs/benchmarks/ARCHIVE_MANIFEST.json](docs/benchmarks/ARCHIVE_MANIFEST.json) *(note: `docs/benchmarks/m5.3.1/changes.json` preserves Codex's pre-publication snapshot hashes prior to the final `README.md` and `docs/HANDOVER.md` publication updates)*
- **Architecture & consistency:** [docs/architecture.md](docs/architecture.md) · [docs/m4-consistency-model.md](docs/m4-consistency-model.md) · [docs/m4.1-architecture.md](docs/m4.1-architecture.md) · [docs/m4.1-cost-model.md](docs/m4.1-cost-model.md) · [docs/m5.3-architecture.md](docs/m5.3-architecture.md)
- **Decision records:** [docs/decisions.md](docs/decisions.md) · [docs/decisions/m4.2-stabilization.md](docs/decisions/m4.2-stabilization.md) · [docs/decisions/m4.3-communication-and-tiers.md](docs/decisions/m4.3-communication-and-tiers.md) · [docs/decisions/takeover-audit-2027-01-01.md](docs/decisions/takeover-audit-2027-01-01.md)
- **Research reports:** [M1–M2](docs/benchmarks/migration.md) · [M4](docs/benchmarks/m4-results.md) · [M4.1](docs/benchmarks/m4.1-results.md) · [M4.2](docs/benchmarks/m4.2-results.md) · [M4.3](docs/benchmarks/m4.3-results.md) · [Review `699b6b1`](docs/benchmarks/review-699b6b1.md) · [M5 Ollama Pilot](docs/benchmarks/m5-ollama-pilot/REPORT.md) · [M5.1](docs/benchmarks/m5.1-results.md) · [M5.2](docs/benchmarks/m5.2-results.md) · [M5.3 (historical)](docs/benchmarks/m5.3-results.md) · [M5.3.1](docs/benchmarks/m5.3.1/README.md)
- **Research plan, transparency & handover:** [docs/HANDOVER.md](docs/HANDOVER.md) · [docs/RESEARCH_HISTORY.md](docs/RESEARCH_HISTORY.md) · [docs/KNOWN_ISSUES.md](docs/KNOWN_ISSUES.md) · [ROADMAP.md](ROADMAP.md) · [docs/research.md](docs/research.md) · [docs/m5-plan.md](docs/m5-plan.md)

## 18. Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) and [PROJECT_CONTEXT.md](PROJECT_CONTEXT.md). Keep changes focused, use synthetic offline fixtures, preserve fresh/full-observation defaults, record exact measured counters and failures, and run the locked checks before submitting a change.

## 19. Licensing

KIVE is dual-licensed under [MIT](LICENSE-MIT) OR [Apache-2.0](LICENSE-APACHE). Third-party dependency terms are recorded in [THIRD_PARTY.md](THIRD_PARTY.md) and [licenses/THIRD-PARTY.txt](licenses/THIRD-PARTY.txt).

Public project overview: [Gurtejhundal/we-will-name-it](https://github.com/Gurtejhundal/we-will-name-it)
