# KIVE | Independent Phase 1 takeover and audit

**2 January 2027 · M5.3.1 · Read-only review of [e6105ab](https://github.com/Gurtejhundal/KIVE/tree/e6105ab82733374652b9f99e58aff403e57ae941)**

**Decision — Hold broader evaluation until the verifier and grading defects are fixed.** The deterministic engine reproduced the published mixed-edit results. A new, valid Python fixture nevertheless received a false Verified answer across ten configurations. The model benchmark supports a narrower finding about compact communication on a prescribed task. It cannot show a persistent-memory benefit, autonomous reliability or cost savings.

The companion evidence archive includes fresh results, reproduction scripts, the initial permission failures, successful reruns and independent calculations. All file paths below refer to the pinned checkout unless stated otherwise.

## 1. Understanding and acceptance standard

KIVE verifies a small class of declarations a coding agent would otherwise have to locate and compute. For a timeout derived from an imported constant, identical consumer bytes do not establish freshness. The engine must resolve the current provider, validate its contents and refresh the proof even when the resulting number stays equal. A missing or unsupported proof must abstain.

The project is in Phase 1. Filesystem work and file-management applications remain out of scope. The acceptance criteria for continued development are zero false verification in scope, conservative rejection outside scope, zero observed stale reuse and no degradation of final task accuracy. Report coverage, expected and unexpected abstentions and fallback separately. The 40% uncached-input, 25% latency and 25% monetary targets remain hypotheses. Older tolerances of two percentage points or 1% stale in the planning material do not relax these criteria.

## 2. Repository integrity and publication

- Cloned [Gurtejhundal/KIVE](https://github.com/Gurtejhundal/KIVE) under `work/KIVE`. Local HEAD, origin/main, origin/HEAD and live GitHub HEAD/main agreed on **`e6105ab82733374652b9f99e58aff403e57ae941`**. Git reported 26 reachable commits, 283 tracked files, no tag in the clone, a clean index and worktree, and a successful full object check.
- Verified **162/162** entries and **18,507,508 bytes** against `docs/benchmarks/ARCHIVE_MANIFEST.json` using exact Git blob bytes. The manifest alone is unlisted. Parsed archived JSON, JSONL and CSV. Reconciled all 127 M5.3 CSV rows with JSONL and summed all 316 trace turns. These checks establish internal agreement, not independent authentication of historical execution.
- [GitHub Actions run 53259345889](https://github.com/Gurtejhundal/KIVE/actions/runs/53259345889) succeeded for this SHA on Windows, Ubuntu and macOS. The license step runs on Linux in CI. Only Windows was rerun locally.
- Merge commits `ea27c2a` and `c391c61` supersede older “open” and “unpublished” status notes. `7289471` contains the correction to the review of `699b6b1`. M5.1–2 artifacts landed in `52268c2`, M5.3 implementation in `d048213`, tests in `064b610`, research materials in `2dbf89a`, handover in `adf377c` and manifest normalization in `e6105ab`. Publication here means present on main. Workspace packages have `publish = false`.
- No tracked files, historical measurements or promotional repository were changed. No commit or push. Original MIT OR Apache-2.0 licensing and third-party notices remain intact.

## 3. Architecture and proof boundaries

| Component | Implementation and review conclusion |
|---|---|
| Contracts and CLI | `crates/contracts/src/lib.rs` defines dependency-free types and proposed traits. The active core uses its own request/response types and shared Evidence. `crates/cli` provides source, fact and cache-reset operations. Default full observation, fresh without a DB. |
| Read engine | `workspace.rs`, `reader.rs`, `search.rs` and `scoped.rs` combine exact inventory, exclusions, link checks, Tree-sitter, bounded search and current-source discovery. Search expansions are hints. Scoped fact discovery includes missing names and competing paths. It can admit a fact despite an unrelated broken file. |
| Knowledge | `schema.sql` stores scopes, files with serialized analyses, facts with operation signatures and dirty flags, and positional edges. SQLite application ID is `0x4b453032`. Scope uses canonical root, OS identity, Git HEAD text and verifier policy. Symbolic HEAD is a branch label, not a commit snapshot. L1 stores parsed analyses by root, version, module and digest, bounded to 256 entries and an estimated 8 MiB. |
| Revalidation | `lib.rs:453–561`, `store.rs:372–516`, `verifier.rs`. Walk prior reverse edges, mark affected rows dirty, resolve current bindings and ordered inputs, reuse matching arithmetic, publish fresh edges and re-slice source. A second observation checks the full or touched input set, with a retry on drift. Pending transactions roll back on disagreement. |
| Scheduling and MCP | `strategy.rs` separates planning from execution. Fresh, persistent, memory, tiered and experimental auto are distinct. `crates/mcp` uses rmcp/Tokio, eight workers and a planned persistent writer gate. Standard three-tool mode, compact schemas and minimal single-tool mode serve different purposes. Only minimal supports compact evidence. Defaults retain full evidence. |
| Experimental infrastructure | `benchmarks/m5` provides mocks, grading, budget and resume tests. `m51`, `m52` and `m53` provide synthetic generators, local Ollama loops, analyzers and zero-model sweeps. The M5.3 loop constructs its own JSON actions over an MCP client. It does not measure an agent discovering the native server interface. |

The supported core is flat UTF-8 source, simple earlier integer bindings, explicit local imports, parentheses and checked signed 64-bit addition/multiplication. Limits include 48 combined depth, 4,096 visits, 256 KiB/file and 4 MiB total. There is no reason to weaken them. Two observations do not make an atomic snapshot. Correctness assumes a stable approved root, a private intact cache and cooperating writers. The cache checksums detect accidental damage. Filename filters cannot guarantee secret removal. No target Python was executed or imported.

## 4. Actual milestone status

| Milestone | Evidence-backed status |
|---|---|
| M0 | Pre-migration 144-transition experiment reported only. Source unavailable. |
| M1–M2 | Implemented and published. Fresh verification, SQLite and seeded CLI replay reproduced. |
| M3 and audit | Merged. SDK, wire, isolation, error, cancellation and edit tests passed. |
| M4 | Merged, opt-in. Mixed-edit counters reproduced. Larger scale results remain historical. |
| M4.1 | Implemented and experimental. Both archived held-out sets favor fixed persistence over auto. |
| M4.2 | Merged. Plan-bound writers, scoped deduplication, schemas and compact mode tested. Historical concurrency probes have different fixtures. |
| M4.3 and review | Merged. L1/L2, minimal protocol, memory and tiered paths tested. Corrected native bytes and provenance grading supersede the old demo. |
| M5 | Offline mock and local pilot archived. Reproduced the corrected 648-row mock matrix. |
| M5.1 | Eight-arm, budget-truncated pilot and 5,992-row engine archive present. Larger matrix explicitly prepared only. |
| M5.2 | Three-arm tool experiments, cache probe, targeted run, four-arm controlled probe and deterministic sweeps published. Replayed the fixture checks and size/depth sweep. |
| M5.3 | Compact modes, live audits, mixed-edit tests, 14-variant ablation, zero-model sweep and 127 model rows published. Local deterministic replay and independent statistical recalculation complete. No new model inference. |
| M5.3.1 onward | This audit is complete. Proposed corrections await approval. M5.4 and later work is not implemented by this review. |

## 5. Independently verified findings

### Local execution

Locked stable builds succeeded in debug and release. Formatting, Clippy with warnings denied, the 128-package license inventory and all **60 debug-profile Rust tests** passed, including the doctest. The first sandbox run stopped when Windows denied a junction fixture. The complete rerun passed with the required permission. Eight release-binary MCP configurations passed, including four wire configurations rerun for the same permission. Budget safety and all eight review regressions passed. These were environment failures, retained in the evidence.

**M2/M4, seed 5368945.** Each cell below is a total over the corresponding edit sequence, excluding setup. All 3,300 measured rows agreed with the M4 archive for status, value, evidence identifier and listed counters. The first 100 edits recur in the longer sequence.

| Edits / transport | Policy | Verified / Unknown | Reads | Source bytes | Parses | Evaluated | Arithmetic |
|---|---|---:|---:|---:|---:|---:|---:|
| 100 CLI | Fresh full | 60 / 40 | 980 | 61,900 | 490 | 180 | 70 |
| 100 CLI | Persistent full | 60 / 40 | 980 | 61,900 | 110 | 67 | 30 |
| 100 CLI | Persistent scoped | 60 / 40 | 380 | 18,468 | 110 | 67 | 30 |
| 1,000 MCP | Fresh full | 600 / 400 | 9,650 | 621,264 | 4,825 | 1,800 | 700 |
| 1,000 MCP | Persistent full | 600 / 400 | 9,650 | 621,264 | 1,099 | 629 | 295 |
| 1,000 MCP | Persistent scoped | 600 / 400 | 3,800 | 186,670 | 1,099 | 629 | 295 |

All expected abstentions matched. The 60% verification rate reflects the deliberately mixed cases. Persistent full cuts computation while scoped admission cuts logical source I/O. Physical disk I/O is unmeasured.

- **Independent lifecycle.** Twelve steps × five requested strategies × two scopes. All 90 expected verified results had matching values, symbols, source text, locations and file digests on audit. All 30 expected Unknowns omitted values, handles and evidence. Of 80 preceding handles checked, 50 expired after relevant changes and 30 remained valid. Ten restarts rejected old references and re-established the right value. Direct read-only SQLite inspection confirmed the persistent graph moved from `a.M` to `b.M` on an equal-value switch and cleared invalid edges. This hand-built sequence is separate from the failing fixture in §7.
- **Mock M5.** Each of six arms passed 102/102 general observations. Only fixed persistent scoped passed 6/6 graph requests. The other five each passed 0/6 on that capability. Provider usage and cost stayed null. The old M4.3 demo’s 6,582-byte native result and broad provenance credit are superseded.
- **M5.2 and M5.3.** All 30 distinct M5.2 fixtures matched, including 28 verified and two expected Unknowns. Both zero-model sweeps matched archived non-timing size/depth fields. M5.3 had nine passing lifecycle cases. The 200-line result was 818 B full, 195 B compact with source, 120 B compact, 53 B answer with handle, and 859 B for a standalone audit. At depth 20, all three evidence modes abstained. The 76-byte refusal is not an answer-size win.
- **Compact Rust replay.** The 1,200 edits passed under scoped fresh mode, with full audit checks on verified answers. The test uses no DB (`crates/mcp/tests/m3.rs:1343–1362,1615–1719`). It does not by itself validate persistent or tiered behavior.

### Recalculated from the original model traces

The historical controlled workload used Qwen2.5-Coder 1.5B Q4_K_M, temperature 0, seed 20270503 and 8,192 context. All five runs per arm used one 200-line fixture. Means below refer only to that historical machine.

| Arm | Calls | Logical | Cached | Uncached | Generated | Tool ms | Prompt ms | Generation ms | Wall ms | Correct |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Native, digest omitted | 3 | 408.0 | 229.6 | 178.4 | 57 | 2.63 | 1,158.4 | 1,926.3 | 3,125.2 | 5/5 |
| KIVE full inline | 2 | 520.2 | 85.2 | 435.0 | 45 | 5.75 | 2,707.7 | 1,703.7 | 4,452.9 | 5/5 |
| KIVE compact-source | 2 | 216.6 | 92.2 | 124.4 | 45 | 6.25 | 848.2 | 1,658.8 | 2,548.9 | 5/5 |
| KIVE compact | 2 | 194.4 | 100.8 | 93.6 | 45 | 5.57 | 654.7 | 1,615.8 | 2,304.0 | 5/5 |

Compact saved **52.35% logical, 47.53% uncached and 26.28% elapsed** under that procedure. Tool time is client-observed MCP round-trip versus in-process native work. Wall time includes additional loading and orchestration. All 25 continuity rows had zero stale flags. They involved no source changes.

| Paired difference from native | Pairs | Uncached tokens, mean [95% interval] | Wall ms, mean [95% interval] |
|---|---:|---:|---:|
| Compact, 200 lines only | 5 | −84.8 [−99.8, −62.2] | −821.2 [−989.7, −580.7] |
| Compact, multi-size only | 8 | −83.1 [−99.8, −65.5] | −827.3 [−925.2, −737.0] |
| Compact, published pool | 13 | −83.8 [−96.0, −70.1] | −825.0 [−918.6, −719.9] |
| Compact-source, published pool | 13 | −51.0 [−64.5, −36.1] | −585.7 [−663.5, −507.2] |
| Full inline, published pool | 13 | +251.2 [+241.0, +263.2] | +1,238.6 [+1,153.2, +1,340.3] |

I independently reproduced all 12 published pooled intervals using sorted blocks, paired resampling, 2,000 draws, seed 42 and the original percentile indices. The five-pair calculation enumerates all 3,125 ordered resamples. For the 200-line ratio of means, the 95% descriptive intervals are **35.3–54.5% uncached** and **18.6–31.2% elapsed**. Both cross their target thresholds. These intervals describe repeat variability conditional on a shared fixture, order and cache regime. They cannot support population inference across repositories or models.

## 6. Historical findings and limits of verification

**Archive arithmetic checked, execution not repeated**

- M4.1’s two archived sets each contain 432 held-out observations per arm. Auto versus persistent medians were 4.27 vs 3.84 ms and 5.14 vs 3.61 ms. Auto’s cumulative penalties were 3.25% and 8.04%. Retain the negative result. M4’s “dense” scale benchmark bounds the reachable graph to ten modules even at 10,000 files.
- M4.2’s available 350-assignment raw rows at concurrency 16 yield 47.164 → 46.482 ms. Selection switched from fresh to persistent. The separate 120-assignment 28.839 → 10.290 ms claim has a report table but no corresponding round data in the manifest. The current script hardcodes 350.
- Three M4.3 held-out archives each sum to 960 queries and zero recorded stale counts. Under continuous edits, the original 600-assignment persistent/fresh cumulative ratio is 616.14/256.09 = 2.41. On the post-audit 100-assignment fixture tiered took 154.15 vs 99.91 ms, a 54.3% penalty. These are different cells.
- The original Ollama pilot and its archived replication give both file arms 3/4. The sensitivity reruns give every arm 4/4. M5.1 used 96 prior reproduction calls plus 404 pilot calls for 99/112 planned arm-tasks. Progressive minimal achieved 8/12 and native 0/12. The engine archive has 5,992 rows and zero stale flags, but 12 incorrect rows from depth-20 abstentions. No evidence supports extending the narrower accuracy claims to arbitrary repositories.
- M5.2 used 4 cache probes + 402 first-run + 82 targeted + 11 controlled calls = 499. All 120 first actions chose text search, but only **116** rows set loop-aborted. The targeted deletion “success” asked for literal `module.NAME`. The 200-line single-replicate probe recorded 448 uncached tokens and 6.78 s for inline KIVE, versus 297 and 5.70 s for targeted native, and 3,476 and 45.73 s for full-file native. The optimized comparison was negative. Run 1 lacks usable per-turn cache accounting.
- M5.3’s 316 traced calls plus one empty-payload measurement and 14 variants reconcile to 331 chat calls. Four lifecycle requests are separate. All variants answered 1800. The 372 → 197 logical-token delta gives 47.04% for removing digest fields in this example. Outer key order also changed, so exact single-factor attribution is unwarranted. The one-token difference pertains to the two location-tuple key variants.

**Still unverified** — the missing M0 model, the original host/runtime and binary provenance as an independently recreated environment, provider billing, real-agent audit frequency, strong-model behavior, real-repository accuracy and long-running deployment safety. No new Ollama, cloud or paid run occurred.

## 7. Prioritized defects and engineering decisions

### P0 · False Verified on an unsupported identifier collision

A plain ASCII query for `x.V` returns **1800** for this UTF-8 file. The second identifier is U+212A KELVIN SIGN.

```python
K = 30
K = 45
V = K * 60
```

The independent Python 3.12 AST contains assignment targets `K, K, V`. The later declaration gives 45 × 60 = 2700 under Python name semantics. KIVE’s bounded policy must **return Unknown** for the duplicate or unsupported binding. Replacing the Kelvin sign with ASCII K already does so. No target code was run.

The release MCP returned Verified 1800 in **10/10** configurations, full and scoped crossed with fresh, persistent, memory, tiered and auto requests. The prior handle failed closed after the edit. The newly issued handle returned 1800 and an audit with correct current file digests and byte slices, omitting the competing line. The debug fresh CLI also verified 1800. This is a semantic admission defect independent of caching. It demonstrates neither a stale cache hit nor an error in the historical ASCII fixtures.

**Cause and proposed correction.** `workspace.rs:142` checks ASCII names and `lib.rs:468` checks query components. `reader.rs:148–190` records raw assignment targets and local aliases, while `verifier.rs` compiles raw identifier spellings. Apply the ASCII policy to all identifiers that can affect fact admission in a participating module, including other bindings, references and local aliases. Preserve Unicode comments and strings. Reject unsupported modules conservatively. Add positive and negative tests for fresh, warmed, restart, equal-value, alias and scoped cases. Bump the verifier policy so previous analyses cannot bypass the new gate. No schema change appears necessary. Until repaired, do not rely on KIVE verification for modules with unvalidated identifier spellings.

### P1 · Grading conflates wrong, stale and unknown

`benchmarks/m53/ollama_bench.py:228–246,379–417` marks wrong answers as stale in controlled runs. All **six** raw stale flags are native, unedited depth tasks. Two are null after a bad forced lookup. Four answered 6 instead of 20 or 48 despite visiting the correct files. These are not evidence of stale reuse. For autonomous runs, 1800 is a hardcoded stale proxy, and task correctness ignores the evidence-required flag. The mock analyzer also divides by all verified/source responses rather than answered post-edit tasks.

Compact grading checks paths and just the first line, overlooking the remaining locations and compact-source text. A successful final answer could obscure an incorrect engine result. Preserve a side record of the actual tool response and grade it against an independent current-source oracle. Score answer, evidence, post-edit stale value, stale evidence, unsupported input, refusal, transport failure and loop abort separately. Report a missing denominator as unavailable. Never award credit for Unknown on the wrong query.

### P1 · Invalid native routing and cache attribution

`ollama_bench.py:66` forces `settings.MINUTES` instead of `m0.V0` for both depth-one chain fixtures. An independent no-model replay followed the actual import for seeds 55001 and 55101. Both corrected lookups found `V0 = 3` supporting `V1 = V0 * 2`. This validates routing only. It cannot supply the missing model answers or timings. Quarantine the two rows and all comparisons against them. They never entered the published 13-pair pool. The deeper four failures remain valid final-answer misses, with no jointly correct deep pairs for the analyzer.

The headline experiment gives each KIVE arm a new temporary workspace, new DB path and new server for one fact. The tiered cold plan selects memory (`strategy.rs:172–224`). There is no previous fact to reuse. Cache imbalance and other treatment differences are quantified below.

### P1 · Run identity and evidence retention

The M5.3 runner writes expected model metadata from constants without the M5.2 main routine’s installed-digest check. It opens the result stream in write mode while the reused ledger loads prior usage. A second invocation can replace results but accumulate charges. The ledger writes M5.2 on M5.3 runs (`m52/runner.py:187–202`). This label error did not alter the reconciled totals. Missing cached-token counts are silently treated as zero, and trace length can omit charged calls that fail before a step is appended. No trace-count mismatch was observed in these 127 rows.

Require immutable run directories, actual model/runtime preflight, run IDs, Git and binary identities, per-attempt logs and explicit unavailable telemetry. Reject incompatible resumes. Preserve the original run and publish corrections as separate artifacts.

### P2 · Reference lifetime, limits and platform caveats

- `crates/mcp/src/server.rs:35–146,450–583` binds symbol, value, workspace and ordered file/digest pairs, then reruns the fact for evidence or full audit. Mismatches evict the handle. FIFO capacity is 256. Standard full-mode references use 128 random bits. Compact references use six random bytes rendered into eight base62 characters plus a sequence. Eight digits have fewer possible values than six arbitrary bytes. Cross-session uniqueness is probabilistic. No alias was observed. Avoid absolute non-alias claims and consider a longer session identifier with separately remeasured overhead.
- A stale or missing reference produces a structured Unknown. Invalid protocol arguments remain JSON-RPC errors. The benchmark client raises on protocol errors. Record both the tool error flag and structured reason to distinguish unsupported facts from budgets and operational failures. The sweep’s `old_ref_rejected` field defaults true even on steps where no lookup occurred. Use null for untested steps.
- Directory inventories run twice. Windows connection reuse can hold SQLite files open. Preserve the second observation and default full mode. Consider explicit connection release after measuring contention. Do not change depth limits to improve coverage.

## 8. Research methodology and autonomous diagnosis

### What drove the headline gain

The controlled system specifies actions and argument enums, including native dependencies. Native gets resolved source, imports and two lookups. KIVE computes the integer and returns locations in one lookup. The native implementation parses Python ASTs and computes a digest before removing it from the response. It is a synthetic locator, not a measured language server. The benchmark is useful as a bundled comparison. It does not isolate memory, communication or reasoning.

- The per-repetition nonce was shared across arms (`ollama_bench.py:457–469`). First-turn cached counts were **16, 4, 16, 16, 16** for native and **55, 55, 4, 55, 55** for compact. Crediting neither arm for first-turn cache hits while retaining subsequent observed hits yields 192.0 vs 138.4 tokens, **27.9%** lower. This is an accounting sensitivity, not a cold inference rerun. No adjusted latency can be inferred. Restarting only MCP left model KV state warm, with compact means of 19 uncached at edit and 25.5 on restart.
- The timer starts after server initialization and includes shutdown for owned sessions. Reused sessions have different boundaries. Autonomous engine and load times are hardcoded zeros. Capture setup, tool execution, transport, prompt evaluation, generation, cleanup, retries and overall wall time separately. Record any timer overlap.
- The pooled 13 blocks combine five repetitions of one fixture with two seeds at each of four sizes. All 13 passed, so success filtering did not change these intervals. In general it creates selection bias. Preserve all rows for accuracy and cost per correct task. Use independent histories as clusters and vary expected constants. Repeating 1800 cannot rule out guessing.

### Why autonomous tool use failed

**0/4 per arm, 11 duplicate-loop aborts and one wrong answer.** I replayed each of the 12 archived first actions against regenerated fixtures without calling a model. All response byte lengths matched. Original full response bodies are unavailable, so length agreement cannot prove byte identity.

| First action | Count | Replay and outcome |
|---|---:|---|
| Literal search | 8 | Seven qualified names and one phrase produced no matches. All eight repeated the same action. |
| Compact fact | 2 | The edited fixture returned 2700 and deletion returned Unknown. Both loops repeated despite usable results. |
| Source search | 2 | A space-containing query was invalid and repeated. The other found the formula, then answered 3600 instead of 1500 without resolving the base. |

The immediate causes are poor query choice and failure to stop or recover. Tool descriptions omit useful argument formats, results appear as user text, assistant choices are rewritten, the second duplicate receives a warning and the third terminates. The action schema prevents an initial answer but permits one thereafter. The maximum recorded autonomous prompt was 261/8,192 tokens. No logged JSON-RPC exception explains these rows. There is little support for context exhaustion. Model capability, prompting, message roles and loop policy are still confounded. Test a scripted client first, then vary descriptions, tool order, message representation and duplicate handling separately while holding the model and tasks fixed.

### Audit overhead and break-even

Three forced audits succeeded. The separate audit arm obtained an answer with handle then requested the full audit. It averaged 505.67 uncached tokens and 5,627.29 ms versus 93.60 and 2,304.00 for inline compact. The observed progressive full arm averaged 528.0 and 6,452.56 ms. Autonomous runs did not offer an audit action. **Natural audit demand is unmeasured.**

For a sensitivity calculation only, replace a fraction *p* of compact runs by the forced audit workflow. The mean is 93.6 + 412.07 × *p* tokens and 2,304 + 3,323.29 × *p* ms. Relative to 178.4 tokens and 3,125.17 ms, parity occurs near **20.6%** and **24.7%** audit use. Retaining the original 40% and 25% savings targets permits only **3.3%** and **1.2%** respectively. These are different prompts, cache histories and small samples. They do not estimate incremental cost after inline evidence, the cost of equivalent native audit evidence or a real agent’s request frequency.

## 9. Missing material and reproduction blockers

All 13 requested onboarding documents are present, including the uppercase handover. The simple local Markdown link scan found no missing file targets. The M0 source, pre-M4.2 backup tarball and separate 120-assignment round data are absent. Historical binaries, original model weights and the portable runtime under `target/ollama-local` are unavailable in this clone. M5.3 metadata lacks an observed runtime version, source SHA and complete tool bodies. Scripts use Windows-specific executable paths. Recreating historical model timing on this machine would require a separately approved environment and would remain a distinct run.

## 10. Environment of all new work

| Item | Observed |
|---|---|
| Date and source | 2027-01-02, Windows local time UTC+05:30, SHA in §2 |
| Host | Windows 11 Home Single Language build 26300, x86-64, Ryzen 5 7235HS, OS reports 2 cores / 4 logical processors |
| RAM and GPU | 23.69 GiB visible, about 16.18 GiB available at inventory. NVIDIA GeForce RTX 3050 6GB Laptop GPU, 6,144 MiB, driver 591.66 |
| Toolchain | Git 2.52.0.windows.1, workspace-local stable Rust 1.101.0 MSVC, VS 2022 Build Tools 14.44.35207, Windows SDK 10.0.26100.0 |
| Python validation | CPython 3.12.6 isolated environment, mcp 2.4.1, jsonschema 4.26.0, blake3 1.0.12. Default system Python 3.14.0 |
| Model environment | Ollama client 0.18.3, no running server, zero manifests found in the default local store. No model download, inference API calls or GPU inference |
| Release MCP SHA-256 | `c7ef432f75cc796f6b8683b8763e8c20c762e0f92988627eae077cafb24b4a11` |

Fresh runs used separate temporary fixtures and new output directories under ignored `target/`. The Rust run used the workspace-local stable toolchain and locked offline builds after fetching dependencies. No cross-host timing comparison was made. The complete historical scale, race, adaptive, M5.1 and concurrency performance matrices were not rerun.

## 11. Proposed M5.3.1 correction plan, pending approval

1. **Close the verifier boundary.** Land the identifier regression before the parser fix. Require Unknown without a value, evidence or handle on collisions. Retest warm DB migration, aliases, Unicode controls and restarts. Change the policy version. Keep the existing schema unless a separate need arises.
2. **Repair routing and grading.** Derive dependencies from a fixture graph and cross-check native results. Retain expected and actual tool responses outside model context. Add tests for wrong-query Unknown, correct number with stale evidence, bad secondary lines, omitted evidence, invalid protocol, budget failure and wrong arithmetic on unchanged files.
3. **Make runs independently recoverable.** Bind a new output directory and immutable ledger to the actual binary, code, fixture, model, runtime, prompt and seed. Record every attempt, errors and cache availability. Check completeness before computing any summary. Add portable binary discovery.
4. **Rerun offline gates.** Repeat CI and these independent probes. Require all supported observations correct, all mandatory abstentions explicit, zero stale verified results, and a full accounting of coverage and capability misses. Retain the old data and a machine-readable change log.
5. **Only then run approved model trials.** Pre-register balanced orders with independently reset or measured KV state. Use matched information and evidence requirements, include an optimized batched native locator and a fresh deterministic evaluator, and keep tool renderers constant when testing persistence. Estimate power from a pilot and report task-clustered intervals, accuracy, fallback, time and actual billed costs separately.

## 12. Recommended sequence

Keep M5.3.1 first. Pull the **design** of M5.6 attribution into that milestone because the current headline has no prior knowledge available. Then proceed to M5.4 with pinned, licensed real Python repositories and approved models, M5.5 with genuine tool discovery, optional audits and fallback, and M5.6 with full controlled attribution across cold/warm L1, L2, scope, rendering, call count and model KV state. M6 should address Windows handles, contention, crash recovery and scaling. M7 should publish reproducible evidence including failed trials, limitations and independent replication. Keep auto experimental and retain the current crate boundaries.

**Approval boundary.** This report proposes changes only. No implementation, commits, pushes or new model experiments were performed.
