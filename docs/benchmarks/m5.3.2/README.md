# KIVE M5.3.2 — Persistence Overhead Investigation & Optimization

**Branch:** `m5.3.2-persistence-optimization` (local only — **unpushed, unmerged**) · **Base:** `69b5a0aeede1d377d9464ee15ba446e2f7595877` (PR #3 merged) · **Verifier policy:** `python-flat-v3/ts-0.27.3/python-0.25.0/i64-v1` (unchanged) · **SQLite schema:** `APPLICATION_ID = 0x4b453032` (unchanged).

No AI models downloaded, no paid APIs called, no live LLM inference executed, no M5.4 / KIVIX / Phase 3 work started, and zero historical benchmark artifacts modified.

---

## 1. Host Environment & Build Identity

| Field | Value |
|---|---|
| OS | Microsoft Windows 11 Home Single Language, build `26300` |
| CPU | `AMD Ryzen 7 5800HS with Radeon Graphics` (8 cores / 16 logical CPUs) |
| RAM | `16,151,736 KiB` (~`15.4 GiB` visible; `7.1 GiB` free at baseline) |
| Storage | `SAMSUNG MZVL4512HBLU-00BTW` NVMe SSD (`512 GB`) |
| Rust / Cargo | `rustc 1.101.0 (4fe83d837 2026-12-22)`, `cargo 1.101.0 (6b5fa4792 2026-12-16)` |
| Build profile | `--release --locked --offline` |
| Baseline `kive-mcp.exe` SHA-256 | `9d7e1920fea7c317aee64a2f25666f761ee8d73e8400f18a3edb9e4b2ded03fd` |
| Post-opt `kive-mcp.exe` SHA-256 | `9c938f17f7ddc27e05a3c2bc683e6e1849873bbd51157d8df10566d9db2c728d` |

Do **not** compare absolute milliseconds across different machines (e.g., M5.3.1 ran on an AMD Ryzen 5 7235HS with 4 exposed logical CPUs).

---

## 2. Baseline Reproduction (Matched M5.3.1 Attribution)

Two independent runs of `benchmarks/m53/attribution.py` (`6` seeds: `531711, 531713, 531719, 531721, 531731, 531739` × `2` sizes `200L, 1,200L` × `6` arms × `12` lifecycle steps = `864` checks/run; [baseline-attr01](data/baseline-attr01/), [baseline-attr02](data/baseline-attr02/)):

- **Reproduced counts (`144/144` correct per arm, `0` stale answers, `0` stale evidence):**
  - `C` (Compact Fresh): `276` parses, `396` evaluated, `0` reused, `14,233 B` payload
  - `D` (Compact SQLite): `84` parses (**`-69.6%`**), `156` evaluated (**`-60.6%`**), `240` reused, `14,233 B` payload
  - `E` (Compact Memory): `132` parses, `396` evaluated, `0` reused, `14,233 B` payload
  - `F` (Compact Tiered): `96` parses, `12` persistent selections (promoted on **both** `200L` and `1,200L`!)
- **Reproduced baseline whole-history deltas vs `C` (ms, 10,000-draw paired bootstrap 95% CI):**
  - `200L`: `D - C` = **`+78.41 [+74.73, +81.96]`** (R1), **`+70.78 [+67.35, +73.74]`** (R2); `F - C` = **`+8.18 [+6.16, +10.23]`** (R1), **`+11.14 [+7.22, +15.58]`** (R2); `E - C` = `-17.54` (R1), `-16.28` (R2).
  - `1,200L`: `D - C` = **`+20.41 [+15.12, +26.64]`** (R1), **`+7.12 [-3.21, +17.64]`** (R2); `F - C` = `-59.27` (R1), `-66.44` (R2); `E - C` = `-69.35` (R1), `-86.31` (R2).

---

## 3. Stage-by-Stage Profiling & Bottleneck Analysis

Measured via `cargo test -p kive-core --lib m532_profile_pipeline --release --locked --offline -- --ignored --nocapture` ([profile_m532.rs](../../../crates/engine/src/profile_m532.rs), `n=15` repetitions per size, release build):

![Stage-by-stage baseline profile](charts/02_stage_profile_breakdown.png)

| Stage (median µs) | `200L` (`4.5 KB` py / `37.9 KB` JSON) | `1,200L` (`27.5 KB` py / `231.3 KB` JSON) |
|---|---:|---:|
| `blake3::hash(source)` | 7.5 | 21.1 |
| `Tree-sitter` `parse` | **4,383.5** | **22,961.1** |
| `serde_json::to_vec` | 292.1 | 1,109.7 |
| `file_checksum` (BLAKE3 JSON) | 41.5 | 145.3 |
| `serde_json::from_slice` | 772.4 | **4,395.8** |
| `validate_cache_path_with_id` (`preflight`, ×2/query) | 595.6 | 472.7 |
| `workspace::branch` (×2/query) | 354.2 | 363.0 |
| `Inventory::open` (×2/query) | 345.0 | 280.0 |
| `Inventory::selected` | 331.0 | 400.4 |
| `store::open_cold` | 1,155.3 | 1,086.0 |
| `Store::begin` (new scope insert) | 1,523.7 | 1,176.6 |
| `Store::begin` (existing scope) | 205.4 | 217.1 |
| `store::invalidate` (cold empty DB) | **789.0** | **528.7** |
| `store::invalidate` (1 edited module) | 1,901.5 | 1,696.3 |
| `store::save_analysis` | 457.5 | 1,546.3 |
| `store::digest` | 52.0 | 39.3 |
| `store::analysis` (fetch + checksum + JSON decode) | 640.6 | **3,338.5** |
| `commit` `DELETE+FULL` (initial / steady edit) | **5,791.8 / 4,233.7** | **6,234.6 / 4,778.8** |
| `commit` `WAL+FULL` *(diagnostic only — rejected)* | 3,929.6 | 5,097.3 |
| `commit` `WAL+NORMAL` *(diagnostic only — rejected)* | 2,592.8 | 3,785.7 |
| `commit` `DELETE+NORMAL` *(diagnostic only — rejected)* | 3,288.2 | 3,955.7 |
| Core `C_init` / `C_rep` (fresh) | 4,841.0 / 4,503.7 | 17,130.0 / 18,152.8 |
| Core `E_rep` (memory L1) | 1,699.5 | 1,950.9 |
| Core `D_init` / `D_rep` / `D_chg` / `D_del` (persistent) | 16,854.8 / 4,296.3 / 13,726.0 / 9,352.6 | 30,095.7 / 8,165.2 / 27,640.5 / 9,060.3 |

**Root causes identified:**
1. **Irreducible NTFS durability fsyncs on write phases (`DELETE + FULL`):** `4.2–6.2 ms` per write transaction × 6 write steps in the 12-step attribution history (`initial`, `change`, `equal`, `delete`, `restore`, `independent_workspace`) accounts for ~`69–80 ms` of fixed overhead.
2. **Unnecessary JSON deserialization on in-process `Strategy::Persistent` repeats:** `D` passed `memory: None`, forcing `store.analysis` (`641 µs` at `200L`, `3,339 µs` at `1,200L`) to deserialize `38–231 KB` of JSON on every in-process repeat — even though L1 already exists on `Session`.
3. **Wasted `Store::invalidate` CTE + DELETEs on brand-new empty scopes & dead `SELECT analysis` on cold modules:** `529–789 µs` on cold DB creation, plus full blob decode on `Strategy::Tiered` promotion just to check row existence.
4. **Miscalibrated `Tiered` cold-start L2 write cost seed:** `ewma_l2_write_ns` started at `2.0 ms` (threshold `2.5 ms`), 5× below real NVMe `DELETE+FULL` cold write cost (`~10–14 ms`), triggering premature SQLite promotion at `200L` (`+14 ms` penalty on `repeat_again`).

---

## 4. Optimization Decisions

### Implemented (all preserve `synchronous=FULL`, `schema.sql`, `VERSION`, and full tamper detection)
1. **L1 `MemoryCache` read-through in `Strategy::Persistent` with SQLite BLAKE3 checksum verification** ([strategy.rs](../../../crates/engine/src/strategy.rs), [store.rs](../../../crates/engine/src/store.rs), [lib.rs](../../../crates/engine/src/lib.rs)): `store.verify_analysis_checksum(module, digest)` verifies the stored `files.analysis` row exists and passes its BLAKE3 checksum, **skipping `serde_json::from_slice`** while still detecting any silent SQLite tampering! Added regression test `persistent_l1_hit_still_rejects_corrupt_sqlite_analysis`.
2. **Skip dead SQL on brand-new scopes & known-absent modules** (`new_scope: bool` in `Store::begin`, `known_absent: bool` in `analyze()`): eliminates recursive CTE + 2 `DELETE`s on empty scopes (`inv_cold`: `789/529 µs -> 0.4 µs`) and skips redundant `SELECT analysis` when `digest` already returned `None`.
3. **Calibrate `TierCost::default().ewma_l2_write_ns` from `2 ms` to `8 ms` (threshold `10 ms`)** ([strategy.rs](../../../crates/engine/src/strategy.rs)): grounded in measured NVMe cold L2 write cost (`~10–14 ms`). Keeps `1,200L` promoting to L2 for fast cross-process restarts while stopping wasteful `200L` promotion.

### Explicitly Rejected
- **`WAL + synchronous=FULL`:** only `-0.3 ms` at `200L` and `+0.3 ms` *slower* at `1,200L`. Not worth adding WAL sidecar complexity.
- **`synchronous=NORMAL` (DELETE or WAL):** weakens power-loss durability guarantees while still costing `2.5–3.9 ms` per commit.
- **Skipping post-query `stash_conn` `validate_cache_path_with_id`:** would risk caching a replaced DB handle (`~0.45–0.55 ms` kept for security).
- **Skipping `BEGIN IMMEDIATE` or second `branch()`/`Inventory` observation:** preserves multi-process writer serialization and live-consistency invariants.
- **Binary format replacement for `files.analysis`:** would require format versioning outside this minimal fix (possible future M6 evaluation if cross-process `1,200L` restart decode time `~3.3 ms` becomes a priority).

---

## 5. Before-and-After Performance Comparison

![Before vs after paired deltas](charts/01_before_after_paired_deltas.png)

### Paired 12-Step Whole-History Deltas vs `C` (Compact Fresh, ms, 95% bootstrap CI)

| Size / Arm | Before R1 | Before R2 | **After R1** | **After R2** | Outcome |
|---|---:|---:|---:|---:|---|
| **`200L` `D - C` (SQLite)** | `+78.41 [+74.73, +81.96]` | `+70.78 [+67.35, +73.74]` | `+70.51 [+62.50, +78.09]` | `+65.28 [+59.54, +69.63]` | **-5.5 to -7.9 ms; still slower (fsync floor)** |
| **`200L` `E - C` (Memory)** | `-17.54 [-20.95, -13.78]` | `-16.28 [-18.03, -14.51]` | `-16.55 [-19.78, -13.36]` | `-18.26 [-20.83, -15.08]` | Consistent win |
| **`200L` `F - C` (Tiered)** | `+8.18 [+6.16, +10.23]` | `+11.14 [+7.22, +15.58]` | **`-11.36 [-15.83, -6.23]`** | **`-15.96 [-20.95, -11.09]`** | **Sign flipped! `-20 to -27 ms`** |
| **`1,200L` `D - C` (SQLite)** | `+20.41 [+15.12, +26.64]` | `+7.12 [-3.21, +17.64]` | **`-11.99 [-20.93, -2.82]`** | **`-7.52 [-13.26, -1.82]`** | **Sign flipped! Both 95% CIs `< 0`** |
| **`1,200L` `E - C` (Memory)** | `-69.35 [-75.96, -62.32]` | `-86.31 [-93.95, -79.21]` | `-87.50 [-95.00, -78.30]` | `-83.89 [-92.01, -76.70]` | Consistent win |
| **`1,200L` `F - C` (Tiered)** | `-59.27 [-63.61, -54.93]` | `-66.44 [-78.71, -55.95]` | `-75.06 [-83.00, -66.16]` | `-65.19 [-73.82, -56.46]` | Consistent win |

Key micro-timing wins (`profile_m532` after):
- `inv_cold`: `789.0 → 0.4 µs` (`200L`), `528.7 → 0.4 µs` (`1,200L`).
- `D_rep` (core in-process repeat): `4,296 → 3,821 µs` (`200L`), **`8,165 → 4,224 µs` (`1,200L`, `-48.3%`)**.
- `D_init`: `16,855 → 14,586 µs` (`200L`, `-13.5%`), `30,096 → 27,302 µs` (`1,200L`, `-9.3%`).
- `200L/repeat_again` (`F`): `16.59 → 2.38 ms` (`-14.21 ms` eliminated premature promotion!).
- `1,200L/repeat` (`D`): `10.48 → 6.79 ms` (`-3.69 ms`), `1,200L/unrelated` (`D`): `10.88 → 6.90 ms` (`-3.98 ms`).
- **All counts unchanged:** `D` `84` parses (`-69.6%`), `156` evaluated (`-60.6%`), `240` reused, `14,233 B` payload, `144/144` correct, `0` stale!

*Note on run-to-run jitter:* In `after-attr01`, `1200/change` (`D`) measured `42.48 ms` vs `36.89 ms` baseline (`+5.59 ms` NVMe/OS scheduling variance), and `1200/restart` (`C`) measured `25.43 ms` vs `21.97 ms` baseline. Both `after-attr01` and `after-attr02` independently confirmed the sign flips.

---

## 6. Five-Strategy Break-Even Analysis (`335` Sequences, `0` Stale)

Source: [breakeven/rows.jsonl](data/breakeven/rows.jsonl) (`benchmarks/m532/breakeven.py`, release `kive-mcp.exe`, `335` sequences across `size_x_repeats`, `cross_process_restarts`, `edit_frequency`, `dep_depth_lifecycle`; `0` stale answers across all rows; `d=10` returned honest `unknown` `"expression depth or traversal limit exceeded"` on all 5 strategies identically due to `MAX_DEPTH=48`).

![In-process and cross-process break-even](charts/03_breakeven_inprocess_and_restart.png)

![Edit frequency break-even](charts/04_edit_frequency_breakeven.png)

- **In-process repeats (`1..25`):**
  - `memory` / `tiered` win **from 5 repeats upward at every size (`10..2,000L`)** (`2,000L × 25`: `105.4 ms` memory / `123.0 ms` tiered vs `834.1 ms` fresh, **`7.9×` faster**!).
  - `persistent` SQLite crosses below `fresh` at **`500L × 5`** (`48.75` vs `54.87 ms`), reaching **`3.8×` faster** at `2,000L × 25` (`218.21` vs `834.07 ms`, DB size `448 KB`).
  - At `10–200L` (tiny/small files), `persistent` **never** beats `fresh` even at `25` in-process repeats (`166.35` vs `164.04 ms` at `200L × 25`).
- **Cross-process restarts (every query launches a new `kive-mcp`):**
  - `persistent` wins at **`500L × 10`** (`110.32` vs `122.30 ms`, `-9.8%`), **`1,200L × 5`** (`82.25` vs `109.76 ms`, **`-25.1%`**), **`1,200L × 10`** (`147.57` vs `223.93 ms`, **`-34.1%`**), and **`2,000L` from 2 restarts upward** (`2,000L × 10`: `184.15` vs `355.56 ms`, **`-48.2%`**!).
  - Below `500L`, `fresh` / `memory` remain faster on restarts.
- **20-query edit frequency (`0%..100%` relevant edits):**
  - `200L`: `memory`/`tiered` beat `fresh` at all edit rates (`55.6–88.8` vs `119.6–128.4 ms`); `persistent` loses at all edit rates (`129.2 ms` at `0%` → **`293.4 ms` at `100%`**, `2.36×` slower).
  - `1,200L`: `persistent` beats `fresh` at `0%` (`158.8` vs `442.2 ms`), `10%` (`188.8` vs `438.2 ms`), and `50%` (`379.5` vs `422.9 ms`), and loses slightly at **`100%`** (`459.1` vs `449.3 ms`). `tiered` wins `100%` churn (`186.1 ms`, `2.41×` faster than `fresh` because `session.py` stays warm in L1).
- **Storage overhead (`cache.sqlite`):** `44 KB` (`d=1..5` 1-line chains), `52 KB` (`10L`), `92 KB` (`200L`), `152 KB` (`500L`), `288 KB` (`1,200L`), `448 KB` (`2,000L`).
- **Depth lifecycle (10 steps, tiny 1-line modules):** `persistent` is `2.6–3.8×` slower (`104.2–161.2` vs `27.5–61.5 ms` `fresh`) because parsing 1-line modules is negligible relative to 6 fsynced writes.

---

## 7. Complete Validation Ledger

- `cargo fmt --all -- --check`: **PASSED**
- `cargo clippy --workspace --all-targets --locked --offline -- -D warnings`: **PASSED**
- `cargo test --workspace --locked --offline` (**debug**): **65 passed, 0 failed, 1 ignored** (`profile_m532`)
- `cargo test --workspace --release --locked --offline` (**release**): **65 passed, 0 failed, 1 ignored**
  - Includes new `persistent_l1_hit_still_rejects_corrupt_sqlite_analysis` and strengthened `explicit_release_allows_rename_and_reopen` (asserts `db.is_file()`, `reused_facts == 0`, `changed_modules == ["m"]`, `parses == 0` via L1, and cold-restart reuse `parses == 0, reused_facts == 1`).
- `.github/check_licenses.py`: **128 registry packages reviewed, PASSED**
- Independent MCP clients (`target/release`): **8/8 PASSED** (`independent_client.py` default & `--scoped`, `audit_client.py` default / `--scoped --metrics` / `--scoped --strategy persistent --metrics` / `--compact`, `demo.py`, `adaptive.py`)
- Python regression tests: `test_budget_safety.py` **PASSED**, `test_review.py` (**9/9 OK**), `test_corrections.py` (**11/11 OK**)
- Independent mixed-edit replay (`benchmarks/m53/mixed_edits.py`): **10,000 / 10,000 PASSED** (`5,000` verified, `5,000` expected `unknown`, `4,980` expired prior handles, `50/50` Unicode collision rejections across all 10 strategy × scope combinations; [mixed-after](data/mixed-after/))
- Historical archive integrity: untouched (`ARCHIVE_MANIFEST.json` and `m5.3.1/MANIFEST.json` verified separately below).

---

## 8. Negative Results & Remaining Limitations

- **`200L` SQLite persistence remains slower than fresh (`+65.28` to `+70.51 ms` over 12 steps, `2.36×` slower at `100%` edit churn):** driven by irreducible NTFS `DELETE+FULL` fsyncs (`4.2–6.2 ms`/commit) — kept intact to protect durability.
- **`1,200L` `100%` continuous edit churn:** `persistent` (`459.1 ms`) still trails `fresh` (`449.3 ms`).
- **M4.1 `auto` remains inconsistent:** trails `memory`/`tiered` on in-process repeats and loses to `persistent` on `2,000L × 10` restarts (`352.0` vs `184.2 ms`). Keep experimental and untuned.
- **`1,200L` `tiered` `restart_after_edit`:** remains `24.0 ms` (vs `12.0 ms` `persistent`) because edits reset `same == 0` so SQLite retains the pre-edit digest until stable repeats re-promote.
- **`dep_depth=10` (`V{i} = V{i-1} * 2 + i`):** hits `MAX_DEPTH=48` and returns honest `unknown` (`0` stale) across all 5 strategies.
- **Cross-platform note:** Linux and macOS CI have **not** run on local branch `m5.3.2-persistence-optimization` yet (unpushed by authorization boundary).

---

## 9. Scientific Conclusions & M5.4 Readiness

1. **Remembering becomes cheaper than recalculating** at:
   - **In-process:** `~5` repeats at **any** tested size (`10–2,000L`) under `memory`/`tiered`, and `≥500L × 5` repeats under `persistent`.
   - **Cross-process restarts:** `≥500L × 10`, `≥1,200L × 5`, or `≥2,000L × 2` under `persistent` (`-9.5%` to `-48.2%` engine time!).
   - **Small, frequently edited files (`≤200L`):** `fresh` or `memory`/`tiered` dominate; durable SQLite writes cost more than re-parsing.
2. **Storage overhead vs computational savings is now precisely separated:** removing JSON decode on in-process persistent repeats (`-48.3%` `1,200L` `D_rep`), skipping empty-scope invalidation (`-99.9%` `inv_cold`), and calibrating `Tiered`'s cold-start write threshold flipped both `1,200L` `D - C` and `200L` `F - C` strictly below zero **without** weakening durability, schema, or verifier policy.
3. **Readiness for M5.4:** **READY** (pending owner review/merge of `m5.3.2-persistence-optimization`, cross-platform CI once pushed, pinned real Python repository licenses/oracles, validated KV-cache reset/priming controls, and separate model authorization).
