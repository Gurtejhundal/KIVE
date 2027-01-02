# KIVE M5.4 — Live Evaluation & Real-World Capability Assessment

**Branch:** `m5.4-real-world-evaluation` (local only — **unpushed, unmerged**) · **Base:** `25889cc75f64446e27b53deb8ba3348d04a412e0` (PR #4 merged) · **Verifier policy:** `python-flat-v3/ts-0.27.3/python-0.25.0/i64-v1` (unchanged — not expanded during baseline evaluation) · **Model:** `qwen2.5-coder:3b` Q4_K_M (`f72c60cabf6237b07f6e632b2c48d533cef25eda2efbd34bed21c5e9c01e6225`) · **Runtime:** local CPU `Ollama 0.40.26` (`num_ctx=8192`, `temperature=0`, `OLLAMA_NO_CLOUD=1`).

**Budget used:** **`282 / 400`** total HTTP calls · **`962.2 s` (`16.0 min`) / `60.0 min`** live inference wall clock · **`\$0.00`** spent (zero paid APIs, zero additional models downloaded, zero target Python executed).

> **Note on observed vs universal correctness:** Passing `0` false positives and `0` stale reuses reflects **observed behavior on the evaluated sample**, never a universal correctness guarantee across unseen repositories, prompts, or models.

---

## 1. Acceptance Criteria Reconciliation & Experimental Cache Verification

Reconciled [benchmarks/m54/analyze.py](../../../benchmarks/m54/analyze.py) before live collection:
- `verified_false_positive_rate_max = 0.0` (`0` incorrect verified conclusions in scope)
- `stale_reuse_rate_max = 0.0` (`0` observed stale verified reuses)
- `final_accuracy_delta_min = 0.0` (`0 pp` accuracy degradation)
- Token/cost/latency targets remain aspirational: `>=40%` uncached input tokens, `>=25%` cost, `>=25%` E2E latency.

**Experimental cold/warm Ollama worker-reset verification** ([cache_verification.jsonl](data/live/cache_verification.jsonl)):
- Fresh sacrificial worker cold probe: `prompt_eval_cached_count = 0`, `load_duration_ms = 2,574.5 ms`, `wall_ms = 3,094.0 ms`.
- Same sacrificial worker warm repeat: `prompt_eval_cached_count = 33`, `wall_ms = 187.0 ms` (`16.5×` faster).
- Target runs restarted isolated single-slot `ollama serve` processes (`OLLAMA_NUM_PARALLEL=1`, `OLLAMA_MAX_LOADED_MODELS=1`) before cold tasks and logged explicit priming calls for warm tasks (`worker_cache_state`: `verified_cold_worker` or `verified_warm_worker`, **zero** silent defaults).
- **Storage verification:** `1,200L` and `200L` `D_kive_persistent` restarts were independently confirmed **`verified_warm_storage`** (`parses = 0, reused_facts = 3`) via a side-channel `--metrics` read on a disposable DB clone at the exact same canonical workspace root.

---

## 2. Track 1 — Unmodified Real-World Repositories (`8` Pinned Repos, `66` Non-Test `.py` Files)

Raw records: [capability_audit.json](data/audit/capability_audit.json) · [capability_audit.md](data/audit/capability_audit.md) · [fetch_summary.json](data/audit/fetch_summary.json) · [track1_real.jsonl](data/live/track1_real.jsonl) · [track1_tool_first.jsonl](data/live/track1_tool_first.jsonl).

### Offline Capability Audit (`kive-mcp` Baseline, Zero Target Execution)
- **`66` non-test `.py` files** audited across `bottlepy/bottle`, `benjaminp/six`, `pytest-dev/iniconfig`, `hukkin/tomli`, `pallets/itsdangerous`, `theskumar/python-dotenv`, `psf/requests`, and `pallets/click` (tarball extraction safely skipped `4` symlinks in `python-dotenv` and `2` in `requests`).
- **Supported `inspect_fact` coverage: `0 / 66` (`0.0%`).** Only `2 / 66` (`3.03%`) even passed the coarse AST top-level check (`python-dotenv/src/dotenv/version.py` string-only, `requests/src/requests/__version__.py` hex literal `__build__ = 0x023402`).
- **`17` live `kive-mcp` probes on unmodified snapshots:**
  - `inspect_fact`: **`0/17` verified, `17/17` `unknown`** (`0` false positives!). Exact reasons included `expected a decimal integer` (`__version__.__build__`), `unsupported integer expression` (`version.__version__`), `unsupported or dynamic statement`, and `missing or excluded module`.
  - `find_source` (`op="s"`, pointed inside flat `src/<pkg>/`): **`7/8` `source`**, `1` `ambiguous` (`six.add_metaclass`). At repo root `.`, `0/8` found targets (`src/` nesting + sensitive filter below).
- **Major real-world discovery (`KI-21`):** `crates/engine/src/workspace.rs` `sensitive(&text)` substring-matches `"secret"`, `"credential"`, `"password"`, `"api_key"`, `"private_key"`, `"access_token"` anywhere inside source code/docstrings — silently dropping **`11 / 66` (`16.7%`)** real library files, including **`bottle.py`**, **`six.py`**, **`itsdangerous/serializer.py`**, **`itsdangerous/signer.py`**, **`requests/{adapters,auth,sessions,utils}.py`**, and **`click/{__init__,core,decorators}.py`**!

### Ranked Real-World Capability Gap Table (`66` Files)

| Rank | Category | Repos | Files (%) | Occurrences | Impact | Complexity | Correctness Risk |
|---:|---|---:|---:|---:|---|---|---|
| 1 | `strings_and_booleans` | 8/8 | 64 (97.0%) | 5,323 | Blocks version strings, flags, config labels | Low-Medium | Low-Medium (`bool` subclasses `int`) |
| 2 | `unsupported_expressions` | 8/8 | 62 (93.9%) | 9,595 | Calls, attributes, `/`, bitwise, unary, f-strings, ternary | Medium-High | High |
| 3 | `dependency_resolution` | 8/8 | 56 (84.8%) | 286 | `import x`, dotted/multi/wildcard imports | Medium-High | High |
| 4 | `collections` | 8/8 | 55 (83.3%) | 1,875 | Dicts, tuples, lists, sets, comprehensions | Medium-High | High (aliasing/mutability) |
| 5 | `functions_and_classes` | 8/8 | 54 (81.8%) | 597 | Marks nearly every real module `static_module=false` | High | Very High |
| 6 | `source_discovery_and_semantics` | 8/8 | 42 (63.6%) | 115 | Docstrings, `if/try/with`, size/module caps (+ `11/66` dropped by `sensitive(&text)`!) | Medium | Medium-High |
| 7 | `nested_directories_packages` | 7/8 | 61 (92.4%) | 61 | Blocks `src/`-layout packages from repo root | Medium | High |
| 8 | `type_annotations` | 7/8 | 52 (78.8%) | 2,899 | `AnnAssign` marks module non-static | Low-Medium | Medium |
| 9 | `relative_imports` | 6/8 | 42 (63.6%) | 280 | Blocks intra-package chains | Medium | High |
| 10 | `hex_oct_bin_literals` | 2/8 | 3 (4.5%) | 3 | Blocks `0x023402` (`requests.__version__.__build__`) | Low | Low |

### Live `qwen2.5-coder:3b` on Unmodified Real Repos (`track1`, `track1_tool_first`, `T1J`)
- **Unconstrained (`track1`, `16` runs):** `0/8` `B_native_opt` (`1.0` call, `149.6` uncached tok), `0/8` `C_kive_fresh` (`1.0` call, `171.6` uncached tok). **`3B` skipped tools and guessed on Turn 1 on `16/16` tasks** (e.g., line `1` or `"0x0"` or `"0.1.0"`). Even with `format="json"` (`T1J`, `0/4`), `3B` still hallucinated on Turn 1!
- **Tool-first (`track1_tool_first`, `16` runs):**
  - `B_native_opt`: `0/8` answer correct (`2.875` calls, `208.0` uncached tok, `8,925.6 ms` E2E).
  - `C_kive_fresh`: `0/8` answer correct (`3.0` calls, `227.5` uncached tok, `7,322.4 ms` E2E), **`kive_abstained = 1/8`** (`t1_requests_build`), **`fallback_used = 7/8`**. On Turn 2 after premature-answer rejection, `3B` called `search_files` (which returns filenames only, no line numbers!) and guessed `1` again.
- **Conclusion:** Track 1 **cannot** be credited to derived overlays. Unmodified repos currently get `0%` `inspect_fact` verification and `16.7%` accidental `sensitive(&text)` file exclusion, and `3B` lacked the discipline to read line numbers on unmodified code.

---

## 3. Track 2 — Derived Flat-Config Overlays (`200L` & `1,200L`, Strictly Separate from Track 1)

Raw records: [track2_controlled.jsonl](data/live/track2_controlled.jsonl) · [track2_auto.jsonl](data/live/track2_auto.jsonl) · [diag_followup.jsonl](data/live/diag_followup.jsonl) · [diag_replicates.jsonl](data/live/diag_replicates.jsonl) · [live_summary.md](data/live/live_summary.md).

### A. Controlled Multi-Turn Lifecycle (No Scratchpad — Discloses `3B` Mental-Arithmetic Ceiling)

| Bucket \| Arm | N | LLM Ans OK | LLM Ev OK | False+ | LLM Stale | Calls | Logical Tok | Uncached Tok | Engine ms | E2E ms |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `200L cold \| A_native_full` | 1 | 0 | 0 | 1 | 0/0 | 2.0 | 2,950.0 | 2,768.0 | 1.02 | 31,562.0 |
| `200L cold \| B_native_opt` | 4 | 0 | 0 | 4 | 0/0 | 2.0 | 478.0 | 249.0 | 1.43 | 7,741.8 |
| `200L cold \| C_kive_fresh` | 4 | **4** | **4** | 0 | 0/0 | 1.0 | 208.5 | **208.5** | 2.63 | **5,679.5** |
| `200L cold \| D_kive_persistent` | 4 | **4** | **4** | 0 | 0/0 | 1.0 | 208.8 | **208.8** | 12.12 | **5,726.5** |
| `200L cold \| E_kive_memory` | 1 | **1** | **1** | 0 | 0/0 | 1.0 | 208.0 | 208.0 | 2.75 | 6,140.0 |
| `200L cold \| F_kive_tiered` | 1 | **1** | **1** | 0 | 0/0 | 1.0 | 209.0 | 209.0 | 2.94 | 6,516.0 |
| `200L warm \| B_native_opt` | 4 | 0 | 0 | 4 | 0/0 | 2.0 | 477.0 | 67.8 | 1.09 | 4,746.0 |
| `200L warm \| C_kive_fresh` | 4 | **4** | **4** | 0 | 0/0 | 1.0 | 207.0 | **36.8** | 2.96 | 2,839.8 |
| `200L warm \| D_kive_persistent` | 4 | **4** | **4** | 0 | 0/0 | 1.0 | 207.3 | **37.3** | 5.95 | **2,582.0** |
| `200L warm \| E_kive_memory` | 4 | **4** | **4** | 0 | 0/0 | 1.0 | 207.3 | 37.3 | 2.45 | 2,648.3 |
| `200L warm \| F_kive_tiered` | 4 | **4** | **4** | 0 | 0/0 | 1.0 | 207.3 | 37.3 | 2.79 | 2,609.3 |
| `1,200L cold \| B_native_opt` | 3 | 0 | 0 | 3 | 0/0 | 2.0 | 478.0 | 249.0 | 5.35 | 7,099.3 |
| `1,200L cold \| C_kive_fresh` | 3 | **3** | **3** | 0 | 0/0 | 1.0 | 207.7 | **207.7** | 8.12 | **5,401.3** |
| `1,200L cold \| D_kive_persistent` | 3 | **3** | **3** | 0 | 0/0 | 1.0 | 209.3 | **209.3** | 22.07 | 5,604.3 |
| `1,200L cold \| F_kive_tiered` | 3 | **3** | **3** | 0 | 0/0 | 1.0 | 209.3 | 209.3 | 7.59 | 5,432.3 |

*(Note: `A_native_full` was run on `200L` only because `1,200L` full-file dumps exceed `num_ctx=8192`. Without a reasoning scratchpad, `B_native_opt` and `A_native_full` guessed `3600` or `30` on `12/12` runs.)*

**Persistent engine savings vs E2E reality (`1,200L` `D_kive_persistent`):**
- Engine time dropped **`-89.5%`** on restart (`42.37 ms` initial → `19.42 ms` `edit_45` → **`4.44 ms` restart**, `verified_warm_storage`, `parses=0, reused_facts=3`).
- Yet E2E latency stayed `5,406 ms` (`D` restart) vs `5,401 ms` (`C` mean) — **engine savings (`~4–12 ms`) are completely dwarfed by `~5.4 s` CPU LLM inference.**

### B. Scratchpad Fairness Check (Allows `"reasoning"` Field so `B_native_opt` Can Compute Arithmetic!)

| Size / Arm | N | Ans OK | Ev OK | Mean Uncached Tok | Mean Gen Tok | Mean E2E ms |
|---|---:|---:|---:|---:|---:|---:|
| `200L \| B_native_opt` | 3 | 2/3 *(1 cut at 220 tok)* | 0/3 | 212.0 | 198.0 | 17,411.7 |
| `200L \| C_kive_fresh` | 3 | **3/3** | **3/3** | **189.3 (`-10.7%`)** | **110.3 (`-44.3%`)** | **11,187.3 (`-35.7%`)** |
| `1,200L \| B_native_opt` | 3 | 3/3 | 0/3 | 212.0 | 174.7 | 14,692.7 |
| `1,200L \| C_kive_fresh` | 3 | 3/3 | 1/3 | **188.7 (`-11.0%`)** | **99.0 (`-43.3%`)** | **9,838.7 (`-33.0%`)** |
| `1,200L \| D_kive_persistent` | 3 | 3/3 | 2/3 | 190.7 (`-10.0%`) | 102.3 (`-41.4%`) | 10,224.3 (`-30.4%`) |

*(Even with KIVE returning exact `[["settings.py", L], ["session.py", 1], ["session.py", 2]]`, `3B` occasionally dropped `session.py` when rewriting JSON inside the scratchpad test — `3/6` misses on `1,200L`!)*

### C. Autonomous Free-Form Tool Selection (`track2_auto` + `AUTOJ`)
- **Without `format="json"` or example (`track2_auto`, `18` tasks / `90` calls):** `0/18` across ALL arms (`90/90` calls emitted a `2`-token stop with `parse_error=True`).
- **With Ollama `format="json"` + 1-line example (`AUTOJ`, `n=7/arm`: `4×200L` + `3×1,200L`):**
  - `C_kive_fresh`: **`7/7` exact answer + evidence** (`241.1` uncached tok, `68.7` gen tok, `8,939.7 ms` E2E, `0` loops).
  - `D_kive_persistent`: **`7/7` exact answer + evidence** (`241.7` uncached tok, `68.7` gen tok, `8,433.1 ms` E2E, `0` loops).
  - **`B_native_opt` (`CONFOUNDED — DO NOT COMPARE ACCURACY!`):** `0/7` because the shared system prompt included `Example KIVE call: ... {"e": true}`, and `3B` leaked `"e": true` into `search_files` on **`7/7` trials**, returning `{"files":[]}` and answering `-1`! Disclosed transparently as a prompt-confound finding.

---

## 4. Answers to All 7 M5.4 Research Questions

1. **Does KIVE reduce tokens compared with optimized native retrieval (`B_native_opt`)?**
   - **Cold uncached input tokens: modestly, BELOW the `40%` target** (`-10.7%` to `-11.0%` on 1-shot scratchpad; `-16.3%` on controlled multi-turn `200L`/`1,200L`).
   - **Warm-worker uncached input tokens: YES (`-45.0%` to `-45.8%`, `36.8–37.3` vs `67.8`)** and **logical input tokens `-56.6%` (`207` vs `477`)** because KIVE resolves in 1 tool turn vs 2 AST hops.
   - **Generated tokens (scratchpad): YES (`-41.4%` to `-44.3%`, `99–110` vs `175–198`)**, cutting E2E latency **`-30.4%` to `-35.7%`** because `3B` avoids mental arithmetic.
   - **Versus full-file reading (`A_native_full` on `200L`):** `-92.5%` uncached tokens (`208.5` vs `2,768.0`) and `-82.0%` E2E latency (`5.68 s` vs `31.56 s`).
2. **Does persistent knowledge (`D`) provide additional benefits over fresh KIVE (`C`)?**
   - **At the engine level:** yes on `1,200L` restarts (`parses=0, reused_facts=3`, `4.44 ms` vs `8.12 ms` `C` mean / `42.37 ms` `D` cold).
   - **At the LLM token & E2E level:** **NO measurable benefit** (`209.3` vs `207.7` tok, `5,604` vs `5,401 ms` mean E2E on `1,200L`; `2,582` vs `2,840 ms` on `200L` warm). Model inference dominates wall clock by `~100–1,000×`.
3. **Does KIVE improve or degrade final answer accuracy?**
   - On supported **derived flat-config overlays**: KIVE **dramatically improved** observed accuracy (`26/26` controlled, `14/14` `AUTOJ`, `15/15` scratchpad answers, `0` false positives, `0/0` stale) vs `B_native_opt` (`0/11` no-scratchpad, `5/6` scratchpad answers, `0/6` exact evidence).
   - On **unmodified real repos**: **neutral/zero** (`0/8` both arms — KIVE abstained honestly on `17/17` direct probes, never fabricating answers).
4. **Can the model (`qwen2.5-coder:3b`) use KIVE autonomously?**
   - **Conditionally yes on flat config tasks** when given `format="json"` and a 1-line tool example (`14/14` `C`+`D` `AUTOJ` exact!). **No** without structured JSON (`0/18` in `track2_auto`) and **no** on unmodified real-repo questions where `3B` prematurely guessed on Turn 1 (`0/16` `track1`, `0/4` `T1J`).
5. **How often does KIVE need to abstain?**
   - **`100%` (`17/17` probes, `0/66` eligible files)** on the 8 unmodified open-source Python repositories.
6. **Which missing capabilities most severely restrict practical adoption?**
   - (a) `workspace::sensitive(&text)` substring false positives dropping **`16.7%` (`11/66`)** real library files (`KI-21`); (b) flat-root only (blocks `src/` packages & relative imports in `7/8` repos); (c) `strings_and_booleans`, `collections`, `unsupported_expressions`, `type_annotations`, and `functions_and_classes` (`80–97%` of files); (d) hex literals (`0x023402` in `requests`).
7. **Is the current architecture suitable for eventual integration into KIVIX?**
   - **As a sound, read-only, fail-closed verification kernel: YES** (zero observed false positives or stale reuses across M1–M5.4, clean separation of value reuse vs live evidence, deterministic storage isolation, strong cross-process proof integrity).
   - **As a drop-in general code index/verifier for unmodified real Python repositories: NO** — premature to start KIVIX until the source-safety filter (`KI-21`), nested package resolution, and read-only structural/constant coverage (without building a full Python interpreter) are carefully designed and benchmarked, and stronger (`7B+` / API) models are evaluated without prompt confounds.

---

## 5. Prioritized Recommendations for Next Milestone (M5.5 — Do Not Start KIVIX Yet)

1. **Fix `KI-21` (High impact, Low complexity):** replace naive substring matching in `workspace::sensitive(&text)` with secret-value/assignment pattern detection + explicit path patterns so `bottle.py`, `six.py`, `signer.py`, and `requests/auth.py` stop vanishing silently — with a regression test protecting real secret files.
2. **Design safe `python-flat-v4` scope expansion (careful RFC + policy bump, NOT a Python interpreter):**
   - Low-risk wins first: hex/oct/bin integer literals (`0x023402`), bare module docstrings (ignored as metadata, verified non-binding), `str`/`bool` literal facts (strictly separated from `int`!).
   - Medium-risk next: `src/` package roots + explicit relative imports (preserving shadow/case/symlink checks!).
3. **Run unconfounded stronger-model eval:** give native and KIVE arms **separate, tool-matched system prompts** (zero cross-arm argument leakage!) on `qwen2.5-coder:7b` (when RAM permits) or an authorized capped frontier API to separate model ceiling from infrastructure value.
4. **Keep `Strategy::Persistent` focused on cross-session/large-file engine integrity** rather than expecting it to speed up single-call CPU LLM inference.
5. **Preserve strict KIVE abstention** — never sacrifice `0` false positives to chase higher coverage numbers.
