# KIVE Known Issues and Limitations

[M5.3.1 corrections and residual risks](benchmarks/m5.3.1/README.md) supersede earlier action items. Windows owners can explicitly release an idle SQLite connection. Shadow lookup indexing preserves both inventories. Historical limitations below still apply to the old datasets.

Do **not** silently alter historical experimental data to hide defects listed here. Fix benchmark defects only in new runs writing to new output directories.

---

| ID | Severity | Status | Component | Summary |
|---|---|---|---|---|
| **KI-01** | High (research scope) | Open | Model / Autonomous eval | `qwen2.5-coder:1.5b` scored `0/4` on every arm in M5.3 `autonomous_freeform` (and failed M5.2 Run 1/2) |
| **KI-02** | Medium (benchmark bug) | Fixed locally in M5.3.1 | `benchmarks/m53/ollama_bench.py:66` | `dep_depth d=1` `chain_syms` bug sent `"settings.MINUTES"` instead of `"m0.V0"` to `B_native_opt_nodigest` |
| **KI-03** | Medium (model ceiling) | Open | `dep_depth` (`d=3`, `d=5`) | `1.5B` model read all correct files (`ev_ok=true`) yet guessed `6` instead of `20`/`48` |
| **KI-04** | Medium (scope limit) | By design | `crates/engine/src/verifier.rs` | `MAX_DEPTH=48` counts bindings + expression nodes; `depth_20` returns honest `unknown` |
| **KI-05** | Medium (platform) | Explicit release available | `crates/engine/src/store.rs` (`CachedConn`) | Windows reusable SQLite handle blocks external `remove_file`/`rename` while session stays active |
| **KI-06** | Medium (scaling) | Open | `crates/engine/src/workspace.rs` | Two directory enumerations per query even under `--scoped` (~`9–12 ms` at `10,000` files) |
| **KI-07** | Medium (selector) | Negative result | `crates/engine/src/strategy.rs` | M4.1 `--strategy auto` trails fixed `persistent` on held-out seeds (`+8.0%` cumulative in rerun) |
| **KI-08** | Medium (eval artifact) | Open (note in docs) | `benchmarks/m53/ollama_bench.py` / Ollama | Restarting `kive-mcp` does **not** clear Ollama's KV prefix cache slot |
| **KI-09** | Low (metadata bug) | Fixed locally in M5.3.1 | `docs/benchmarks/m5.3/data/budget.json` | Hardcoded `"milestone": "M5.2"` label from reused `BudgetLedger` helper |
| **KI-10** | Low | Changed in M5.3.1 | Compact references | 128 random bits plus a session counter. Restart requires a new lookup. The new token cost is unmeasured. |
| **KI-11** | Low (scope limit) | By design | `crates/engine/src/reader.rs` | `realistic_10000` (`409,972 B`) exceeds default `256 KiB` per-file cap |
| **KI-12** | Low (security boundary) | By design | Filesystem observation | Two live observations reduce exposure but cannot guarantee atomic snapshots against racing external writes |
| **KI-13** | Low (write churn) | Open | `Strategy::Persistent` / `Tiered` | `100%` edit churn makes `persistent` `2.41×` slower (`assign=600`) and post-audit `tiered` `+54.3%` slower (`assign=100`) than `fresh`; promotion causes `11–31 ms` p95 spikes |
| **KI-14** | Low (historical data) | Open | M5.2 Run 1 & Run 2 | Run 1 omitted `prompt_eval_cached_count` (`null`); Run 2 `T10 B` had a spurious `'module.NAME'` `unknown` match |
| **KI-16** | Critical | Fixed locally | Verifier | Python normalization could hide an ASCII rebind. v3 rejects unsupported identifier tokens in the proof closure and ignores v2 rows. |
| **KI-17** | High | Future runs repaired | Grading | Wrong, stale, abstained and missing evidence were conflated. Old tool bodies are unavailable. |
| **KI-18** | High | Future runs repaired | Experiment identity | Exclusive stage directories, observed runtime identity, shared guarded budget and per-attempt logs replace reusable M5.3 destinations. |
| **KI-19** | Low (durability floor) | Measured in M5.3.2 | `crates/engine/src/store.rs` | `DELETE+FULL` NTFS fsyncs (`4.2–6.2 ms`/commit) keep `200L` SQLite slower than fresh (`+65.3/+70.5 ms` / 12 steps, `2.36×` at `100%` edits) |
| **KI-20** | Medium (scope boundary) | Measured in M5.4 | Unmodified real Python repos | `0/66` (`0.0%`) non-test `.py` files across 8 upstream repos qualify for `python-flat-v3` `inspect_fact` (`0/17` probes verified, `0` false+, incl. `requests` `0x023402`); Track 1 kept strictly separate from Track 2 |
| **KI-21** | **High** (adoption blocker) | **Fixed (PR #6, hardened M5.6)** | `crates/engine/src/sensitive.rs` | Replaced blanket substring exclusion (which dropped `11/66` real library files) with context-aware path/content policies and explicit `Response::Restricted` (`0` false drops; hardened against annotated/multiline/escaped/concatenated/dict/default-arg secrets in M5.6) |
| **KI-22** | Medium (eval confound) | **Fixed (PR #6)** | `benchmarks/m55/autonomous_harness.py` | Separated native vs KIVE tool prompts/examples (zero `"e": true` leak), matched schemas, added unproductive-call guard and `model_failure` vs `kive_failure` attribution (historical M5.4 traces preserved untouched) |
| **KI-23** | High (soundness) | **Fixed locally in M5.6** | `reader.rs`, `verifier.rs`, `scoped.rs` | Closed three `python-flat-v4` holes: `def` signature calls + `global` targets, unchecked binary operator tokens (`1 / 0`), and unused-import `sys.modules` side effects (`python-flat-v5` isolates old scopes) |
| **KI-24** | Medium (scope boundary) | **Measured in M5.6** | Unmodified real Python repos | Under sound `python-flat-v5`, selective verification adds `0/57` symbols (`11/57` full-module verified, `0` false+); all `46` remaining upstream constants coexist with import-time control flow, external imports, `re.compile`, or dynamic namespace calls |
| **KI-15** | Low (historical source) | Missing | M0 finite model | Pre-migration 144-transition Python experiment source is absent from this repo |

---

### Detailed Notes, Reproduction & Next Steps

- **KI-01 — Autonomous free-form failures (`0/4` all arms in M5.3):**
  - *Details:* In [m5.3/data/ollama/results.jsonl](benchmarks/m5.3/data/ollama/results.jsonl), `B_native_opt_nodigest` hit 4 loops, `C_kive_inline_full` hit 3 loops + 1 non-loop miss (`blind_timeout`), and `E_kive_compact` hit 4 loops (`0` stale). Earlier, M5.2 Run 1 picked `search_text` `120/120` times and Run 2 copied `'module.NAME'`.
  - *Reproduction:* Inspect `experiment_kind == "autonomous"` rows in `docs/benchmarks/m5.3/data/ollama/results.jsonl`.
  - *Next step:* Evaluate stronger models (`7B+` local or authorized frontier API) in M5.4; separate tool-selection guidance experiments from payload serialization.

- **KI-02 — M5.3 `dep_depth d=1` `chain_syms` benchmark defect:**
  - *Affected:* [benchmarks/m53/ollama_bench.py](../benchmarks/m53/ollama_bench.py#L66) (`if dep_depth > 1 and sym.startswith("m")` should check `sym.startswith("m")`, not `dep_depth > 1`).
  - *Impact:* At `d=1` only (`2` rows), `B_native_opt_nodigest` queried `["m1.V1", "settings.MINUTES"]` instead of `["m1.V1", "m0.V0"]`, yielding `ev_ok=false`, `final_value=null`. Those rows are excluded from paired `d=1` CIs (`n=13` uses clean `continuity_200L` + `multi_size`). `d=3` and `d=5` were **not** affected.
  - *Next step:* Import-based routing now passes scripted checks. Historical rows 68 and 75 remain excluded.

- **KI-03 — `1.5B` multi-hop arithmetic failure (`dep_depth d=3, d=5`):**
  - *Impact:* `B_native_opt_nodigest` read every `m{i}.V{i}` (`ev_ok=true`) on all 4 rows (`d=3`: expected `20`; `d=5`: expected `48`) but generated `6` on every row.
  - *Next step:* Test stronger reasoning models in M5.4.

- **KI-04 — Depth-limit abstention (`depth_20`):**
  - *Reproduction:* Run `python3 benchmarks/m53/zero_llm_sweep.py` (`depths` array entry `depth: 20`). Returns `status: "unknown"`, `reason: "expression depth or traversal limit exceeded"`, `76 B`.
  - *Next step:* Do **not** weaken `MAX_DEPTH=48` silently; if deep config chains matter later, evaluate counting binding hops separately with explicit policy-version bump.

- **KI-05 — Windows SQLite file pinning:**
  - *Affected:* `crates/engine/src/store.rs` `CachedConn` (without `FILE_SHARE_DELETE`). External deletion/renaming of `cache.sqlite` fails while a `persistent` or promoted `tiered` `Session` stays open.
  - *Next step:* Consider drop-on-reset or explicit close API in M6.

- **KI-06 — Repeated directory enumeration:**
  - *Affected:* `workspace.rs` / `scoped.rs`. Both full and scoped modes enumerate directory entries twice per query for conservative negative/conflict checks (`~9–12 ms` at `10,000` files, doubled on `op=f` + `op=e`).
  - *Next step:* Investigate safe OS-level alternatives only in M6 without weakening conflict/deletion detection.

- **KI-07 — M4.1 `auto` negative held-out result:**
  - *Details:* See [m4.1-results.md](benchmarks/m4.1-results.md) and [takeover-audit.md](benchmarks/takeover-audit.md).
  - *Next step:* Keep `--strategy auto` experimental and untuned on held-out seeds.

- **KI-08 — Warm Ollama KV prefix cache across `kive-mcp` restarts:**
  - *Details:* In M5.3 `repeat_session`, restarting the `kive-mcp` child process did **not** reset Ollama's server-side KV cache slot. On `restart`, `C_kive_inline_full` re-hit `edit_45`'s prefix (`45.0` uncached tok) while `E_kive_compact` shifted slightly (`19.0 -> 25.5` uncached tok) alongside rotation of its old short prefix. Causality was not isolated.
  - *Next step:* Use validated reset and priming controls. A nonce alone establishes neither condition.

- **KI-09 — M5.3 `budget.json` `"milestone": "M5.2"` label:**
  - *Affected:* [docs/benchmarks/m5.3/data/budget.json](benchmarks/m5.3/data/budget.json) (records M5.3's `331/500` calls, `499.9 s`, but reused `m52.runner.BudgetLedger` which hardcoded `"milestone": "M5.2"`).
  - *Next step:* M5.3.1 passes a milestone and identity. The old budget is unchanged.

- **KI-10 — Compact handle restart expiry & rotation overhead:**
  - *Details:* Deliberate safety boundary — handles live only in memory per server session (`MAX_EVIDENCE_REFS=256`, FIFO eviction). After restart, callers re-query `op="f"`.

- **KI-11 — `realistic_10000` > `256 KiB` cap:**
  - *Details:* Rejected cleanly before execution (`exceeds_max_file_bytes_256kib`); documented in [m5.1-results.md](benchmarks/m5.1-results.md).

- **KI-12 — Residual filesystem TOCTOU race:**
  - *Details:* Two live passes reduce exposure; OS-level immutable snapshots are unavailable on general working trees.

- **KI-13 — High-churn persistence overhead & promotion tail spikes:**
  - *Details:* Keep `fresh` / `memory` available for high-churn sessions; see [m4.3-results.md](benchmarks/m4.3-results.md) and [review-699b6b1.md](benchmarks/review-699b6b1.md).

- **KI-14 & KI-15 — Historical archive gaps:**
  - See [m5.2-results.md](benchmarks/m5.2-results.md) and [migration.md](benchmarks/migration.md). Preserved honestly; do not backfill or fabricate.
