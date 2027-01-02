# KIVE M5.3.1 corrective implementation and validation

**Local Phase 1 report · 2 January 2027 · base `e6105ab82733374652b9f99e58aff403e57ae941`**

**Decision.** The verifier now abstains on the Kelvin-sign collision across all ten configurations. The offline harness is ready for independent review and M5.4 study preparation. Hold live evaluation until the repository oracles, cache controls and model authorization are in place. Keep the current storage defaults. SQLite saved parsing and evaluation work but increased average whole-history engine time in both runs at both sizes.

No model download, inference, paid API, commit, push or Phase 2/3 work occurred. All results below are Windows-local unless explicitly identified as historical. Paths under `audit/`, `runs/` and `checks/` are relative to `docs/benchmarks/m5.3.1/` in the source tree and to the root of the extracted research folder.

## 1. Evidence boundaries

| Evidence | What it establishes |
|---|---|
| Original research at the base commit | All 162 entries still match the original archive manifest. Earlier implementation and negative findings remain recoverable. |
| Independent pre-fix audit | `audit/KIVE-M5.3.1-audit.md` and the 50-entry `audit/KIVE-M5.3.1-evidence.zip` are unchanged copies, including initial failures and successful reruns. |
| Historical reclassification | `runs/regrade02/` links each original JSONL line to a separate record. It preserves the source SHA-256 and reproduces the first reclassification. No new responses were inferred. |
| Corrected verification | `checks/`, `runs/validation/`, `runs/mixed02/`, `runs/zero03/` and the other replay directories contain local measurements on the new binary. |
| Attribution | `runs/attribution01/` and `runs/attribution02/` are two executions of the same six seeds. They provide a repeatability check, not 12 independent seeds. |

The export includes a separate `MANIFEST.json` for this directory, excluding itself. `verification.json` records the original hashes. `changes.json` lists the 39 changed source, documentation and CI paths outside the new archive with hashes. Intermediate run metadata records the source tree at measurement time. Benchmark scripts evolved during validation. The final mixed replay adds role and scope checks, and the second attribution summary adds explicit coverage fields. The release MCP SHA-256 is `255670de26690290586e28878d4d4ccb085902549bfbe788f6b881e771ba27bc`. Logs have local path redactions, the M5.1 binary path is relative, and JSONL replaces duplicate raw CSV in the export. No databases or executables are included.

## 2. Verifier correctness and migration

The valid Python fixture is

```python
K = 30
K = 45
V = K * 60
```

Python normalizes identifiers with NFKC. The second target is U+212A and denotes the same name as ASCII K. Ordinary execution would therefore yield 2700. KIVE's duplicate-binding policy requires **Unknown**. The old reader retained raw spellings for assignment targets and local aliases, although the public query already required ASCII. The verifier saw one binding for K. Its audit faithfully described the wrong proof, including valid digests. This was a semantic admission error even on fresh execution.

The new reader checks identifier nodes throughout admitted right-hand sides, assignment targets, import modules, imported names and local aliases. It also disallows binding Python's reserved `__debug__`. Unsupported identifiers prevent fact proof in that participating module. Raw lookup can still return source hints. Dependency discovery and resolution respect module admission before proving a fact. Full and scoped modes share the gate. Comments, literal text and unrelated modules with Unicode remain usable. Valid ASCII imports and aliases recover after repair.

Full Python normalization would require a compatible Unicode version, identifier classes, normalized definitions and lookups, import semantics, collision handling and preservation of original evidence spans. The documented subset already promises ASCII identifiers. Conservative admission is the smaller sound change. A module with a harmless non-ASCII identifier outside the requested expression may still abstain. This is an explicit coverage boundary. The engine verifies static expressions and does not emulate general Python execution.

| Reproduction | Before | After |
|---|---|---|
| Fresh, persistent, memory, tiered and auto, each full and scoped | 10/10 falsely Verified 1800 | 10/10 Unknown, no value, handle or evidence. Five seed setups per configuration also rejected the previous handle. |
| Same database, old binary first | v2 wrote two fact rows | Tiered and persistent returned Unknown. Two v2 rows retained and zero v3 facts for the fixture. |
| Poisoned legacy scope on valid `V = 1 + 2` | Legacy stored value forced to 1800 in the regression | Both paths parsed afresh and returned 3 with zero reuse. Subsequent v3 persistence reused the valid fact. |
| Safe source | ASCII arithmetic | Unicode comments and strings passed. ASCII alias restoration verified 2700. |

The policy is `python-flat-v3/ts-0.27.3/python-0.25.0/i64-v1`. L1 analysis keys and SQLite scopes use this identity. Old analyses, facts and edges are outside the new namespace. No schema rewrite, purge or data loss is required. An old executable can still read its own v2 data. Retire it for normal verification. `runs/mixed02/migration.json` identifies the actual legacy release binary. `checks/red.log` and `checks/green.log` show the fail-before and pass-after tests.

## 3. Benchmark defects and corrections

| Root cause | Correction and regression |
|---|---|
| Wrong answers and refusals were labeled stale. Autonomous grading used a hardcoded 1800 proxy. The mock denominator included unedited answers. | Separate final accuracy, engine accuracy, evidence, abstention, prior-value matches, evidence matches, loops, turn limits and errors. Match only an eligible earlier state on the same history. Mock disclosure is a separate failure. The rate is unavailable without eligible answers. A prior-value match is a signal, not proof of causal cache use. |
| Grading often inspected the first line or files visited. The autonomous grader could credit a guess. | Retain tool bodies, arguments and MCP error flags. Derive ordered evidence from a separate AST oracle for generated linear fixtures. Check all locations, sources, roles, symbols, byte spans and BLAKE3 digests as applicable. Check audit scope, reference, value and symbol. A deleted dependency requires the requested symbol and missing-module reason. Compact locations alone cannot detect changed text on the same line. |
| The depth-one branch substituted the TTL dependency in unrelated chains. | Follow real fixture imports at every depth. Both affected seeds now retrieve `m1.V1` and `m0.V0`. Scripted checks cover depths 1, 3 and 5. The historical model outcomes remain missing. |
| Fixed output files were truncated while a ledger accumulated prior calls. M5.2 was hardcoded. Runtime identity relied on constants. | Exclusive directories and outputs, stage lock, UUID, source hashes, Git state, platform, binary and fixture identities. Model preflight checks the installed digest and records runtime metadata. A shared M5.3.1 ledger rejects incompatible identities and saves atomically. Record attempts before dispatch, including failed attempts. The model path was exercised only with stubs. |
| Missing cache credit became zero. Repeats and restarts were labeled as known model cache states. Only jointly successful pairs entered some analyses. | Preserve missing credit, record first-turn credit, distinguish first/repeat/edit/restart, randomize order and reject incomplete accounting or schedules. Compare all attempted pairs alongside success counts. Synthetic tests exercise missing credit, duplicate blocks, overwritten paths and failure accounting. |
| The ablation also reordered fields. The sweep claimed unchecked handles were rejected. Some charts hardcoded success. | Preserve key order for the digest and short-reference interventions. Report null for untested handles. Generate charts in a new directory from measured outcomes. The optional chart test caught an import of the wrong milestone's chart module. The fixed test rendered all 15 PNG/SVG pairs with stubs. |

The original M5.3 budget still says M5.2. Historical accounting remains 331/500 calls. The old benchmark's missing response bodies cannot be recovered by rerunning an engine or measuring equal lengths.

## 4. Historical model evidence

The immutable 127-row input has SHA-256 `a51ebfd79653c9d01eac0cc31b10533c52beb42913c3a800a0f474755afa4f4e`. Of six raw stale flags, lines 68 and 75 are quarantined invalid routes. Lines 78, 80, 85 and 91 are genuine unedited deeper answer errors, with 6 returned instead of 20 or 48. **Zero of 12 eligible post-edit final values** matched an obsolete answer. Evidence freshness remains unknown. Autonomous trials scored **0/4 per arm**, with 11 loop aborts and one wrong answer. These findings survive the correction.

Five paired controlled repetitions used one 200-line fixture, a prescribed route and a local 1.5B model. All KIVE continuity queries started with new storage. The earlier forced audit path recorded 3/3 successful recoveries under its old grader. Neither the pricing nor the autonomy of a production workflow was measured.

| Historical quantity | Digest-free native | Compact | Relative reduction |
|---|---:|---:|---:|
| Logical prompt tokens | 408.0 | 194.4 | 52.35% |
| Reported uncached prompt tokens | 178.4 | 93.6 | 47.53% |
| First-turn cache credit | 13.6 | 44.8 | — |
| Uncached plus first-turn credit | 192.0 | 138.4 | 27.92% |
| End-to-end elapsed ms | 3,125.17 | 2,304.00 | 26.28% |

Adding first-turn credit back is an accounting sensitivity only. It cannot simulate a cold worker or recompute latency. Enumerating all 3,125 ordered paired resamples gives descriptive 95% intervals of 35.34–54.48% uncached and 18.61–31.17% elapsed. Both cross the original targets. The data support a communication observation on one controlled task. They do not establish persistent-memory savings, equivalent audit utility, general accuracy or billed cost.

## 5. Offline attribution

Each run comprises two sizes, six independent fixture seeds per size, six arms and 12 observations per history. Seeds were 531711, 531713, 531719, 531721, 531731 and 531739. A seeded permutation and cyclic rotations balance arm positions at each size. Every arm gets its own source copy and storage. The sequence covers initial access, two repeats, restart on the same workspace, unrelated edit, changed dependency, equal-value rewrite, deletion, restoration, another restart, repeat and a fresh independent workspace.

A uses a cached AST locator following imports and returns digest-free excerpts. Its endpoint is retrieval and missing-symbol detection. B–F all use the same scoped metrics-enabled Rust fact operation, with full responses checked before local projection. B retains full evidence, C–F retain the same status, value and ordered path/line tuples. The projections omit diagnostics and handles. The separate zero-model sweep measures actual minimal MCP payloads. This isolates rendering from storage without attributing client rendering to Rust engine time.

### Results per run

Counts and bytes were identical across runs except tiered parse counts. Medians are shown in run order. Native time is in-process lookup time and Rust time comes from engine diagnostics. Client and setup time are separate fields. Native does less work and computes no certified integer.

| Arm | Median ms, runs 1 / 2 | Payload bytes | Reads | Parses | Evaluated | Reused | Revalidated |
|---|---:|---:|---:|---:|---:|---:|---:|
| A Optimized native | 3.17 / 3.72 | 39,654 | 276 | 132 | — | — | — |
| B Full fresh | 7.94 / 11.14 | 103,810 | 552 | 276 | 396 | 0 | 396 |
| C Compact fresh | 7.84 / 10.28 | 14,233 | 552 | 276 | 396 | 0 | 396 |
| D Compact SQLite | 9.53 / 9.93 | 14,233 | 552 | 84 | 156 | 240 | 396 |
| E Compact memory | 5.01 / 6.17 | 14,233 | 552 | 132 | 396 | 0 | 396 |
| F Compact tiered | 8.04 / 8.40 | 14,233 | 552 | 101 / 103 | 396 | 0 | 396 |

Each run passed 864/864 arm-specific checks. A retrieved 132 supported chains and identified 12 deletions. Each of B–F verified 132/132 supported values, correctly abstained on 12/12 deletions and had zero unexpected abstentions. Each verifier arm had 0/48 stale post-edit answers and 0/48 stale evidence matches among answered edits. A had 0/48 stale retrievals. All verifier arms read 5,630,676 source bytes versus 2,815,338 for A. F selected persistent execution 11 times per run. Promotion alone did not generate a fact reuse hit.

### Difference in total engine time for one history

Each cell reports the mean paired difference in milliseconds against C, with a descriptive 95% percentile interval from 10,000 resamples of the six complete seed histories. Positive means slower. These are small synthetic samples. Rows from a single history are dependent.

| Arm minus C | 200 lines, run 1 | 200 lines, run 2 | 1,200 lines, run 1 | 1,200 lines, run 2 |
|---|---:|---:|---:|---:|
| B | −0.6 [−19.9, 17.4] | +21.0 [−22.7, 84.6] | −5.8 [−31.6, 10.9] | −9.3 [−19.9, 1.4] |
| D | +56.8 [35.6, 76.2] | +69.2 [46.1, 96.2] | +27.6 [21.2, 33.1] | +23.8 [16.6, 30.7] |
| E | −9.9 [−32.2, 12.2] | −13.4 [−34.0, 7.9] | −58.4 [−82.2, −44.6] | −48.9 [−60.6, −30.5] |
| F | +5.3 [−11.7, 20.1] | +3.2 [−13.8, 20.0] | −48.6 [−80.1, −28.3] | −35.6 [−43.3, −26.7] |

SQLite reduced parses by 69.6% and binding evaluations by 60.6% versus C. At 1,200 lines, first-repeat median engine time fell from 14.75 to 7.13 ms and from 14.61 to 7.84 ms. Initial access, rewrites and restoration cost enough to erase that gain over the whole schedule. The pooled query median even changes direction between runs. Use the paired history totals for the workload decision. Memory and tiered reuse helped the larger histories. No storage arm reduced the matched compact payload. Payload bytes cannot establish token, inference-time or monetary savings.

## 6. Engineering reliability

- Eight base62 digits could truncate the old six-byte random space. A 22-digit prefix now encodes all 128 random bits. The checked counter, 256-entry FIFO, workspace binding, live reproof, digest comparison and fail-closed randomness remain. Uniqueness across sessions is probabilistic. Clients must discard references on disconnect.
- The actual 200-line minimal compact response rose from 120 to 134 bytes, compact-source from 195 to 209, answer-only from 53 to 67 and full audit recovery from 859 to 873. Full inline remained 818. This 14-byte tradeoff has no new token measurement.
- A cached Windows SQLite handle could pin the file after a query. The owner can call `Session::release_connection(&mut self)` before maintenance. A rename and subsequent reopen passed without destroying the session. Other processes still require coordination.
- On Windows the old per-module case-insensitive shadow search rescanned the inventory. A per-observation lazy index retains all exact candidates. Both independent observations, exact-name checks and link safeguards remain. The 10,000-module runs exercised this path. The change does not eliminate enumeration, and this study did not isolate its speedup.

## 7. Validation ledger

Host was Windows 11 build 26300, x86-64, AMD Ryzen 5 7235HS with four exposed logical CPUs and 23.69 GiB RAM. Stable Rust 1.101.0 MSVC, Python 3.12.6, MCP 2.4.1, jsonschema 4.26.0 and blake3 1.0.12 were used. Matplotlib 3.11.2 and NumPy 2.6.0 were installed only in the isolated validation environment. No new Rust dependency was added.

| Check | Result |
|---|---|
| Formatting, dependency licenses, build and lint | Rustfmt clean, 128 registry packages reviewed, debug and release locked offline workspace builds passed, all-target Clippy with warnings denied passed. |
| Rust suites | 64 passed per profile including doctest. Four new tests cover identifier admission, legacy namespace isolation, connection release and reference encoding/exhaustion. Existing MCP coverage includes the 1,200-edit compact audit suite. |
| Original M2, seed 5368945 | 100 edits, 60 verified and 40 expected Unknown. Warm versus fresh reads 980/980, parses 110/490, reused bindings 113/0, evaluated 67/180, arithmetic 30/70. Direct and MCP runs agreed. |
| Additional mixed edits | 531031, 531127, 531203, 531353 and 531401 × 200 edits × five strategies × two observation modes. Each run produced 5,000 verified and 5,000 expected Unknown, 4,980 invalidated prior handles and 50 separate collision checks. The second replay reproduced all 10,000 decision records byte-for-byte. It adds no independent seeds. |
| M4 | 4,488 rows, 3,048 Verified and 1,440 Unknown. Original 100 and 1,000 streams share their first 100 edits. Scenarios, 599 successful race replacements, and independent, sparse and dense fixtures at 10, 100, 1,000 and 10,000 modules passed. Some validation jobs overlapped, so use M4 here as correctness evidence. |
| Release MCP clients | All eight commands passed. Full and scoped independent clients, four audit configurations including persistent metrics and compact, demo and adaptive. Windows junction fixtures used authorized local execution. |
| M5 | Budget, redaction, retry, authorization, resume and null-token tests passed. Nine review tests passed after the new denominator regression. Across 648 mock rows, each arm passed 102/102 general tasks with 0/42 eligible stale responses. Only persistent scoped passed 6/6 provenance requests. Other arms each scored 0/6. |
| M5.1 | 5,992 rows, zero legacy stale flags, 12 depth-20 Unknown misses. One oversized fixture was excluded. Historical phase labels describe the legacy engine schedule only. |
| M5.2 and M5.3 | 30 fixture checks and realistic sweep passed. Eight source sizes, six depths and nine lifecycle steps passed. Depth 20 remained Unknown. Unchecked old references are null. |
| M5.3.1 | 11 offline regression tests passed, including a full 127-row scripted schedule, synthetic ablation, analysis, chart rendering, failed dispatch, invalid provenance, overwrite protection and coverage checks. No model was contacted. Two attribution runs each passed 864 checks. |

The earlier eight-test review log and the initial chart import failure are retained separately. Use `checks/review.log` and `checks/final-tests.log` for the final suite. The legacy M4.1–M4.3 performance studies were preserved, not rerun as new performance experiments. No cross-platform CI ran on this uncommitted tree.

## 8. Reproduction, file map and next decision

From the checkout, see `benchmarks/m53/README.md` for exact offline commands. The full Rust commands were `cargo fmt --all -- --check`, `python .github/check_licenses.py`, `cargo build --workspace --locked --offline`, the corresponding release build, `cargo clippy --workspace --all-targets --locked --offline -- -D warnings` and `cargo test --workspace --locked --offline -- --nocapture` in both profiles. `runs/validation/validation.json` maps the additional Python commands to exit codes and logs. Use fresh output paths.

| Area | Changed files |
|---|---|
| Engine and MCP | `crates/engine/src/{reader,store,strategy,workspace}.rs`, `crates/engine/tests/identifier_policy.rs`, `crates/mcp/src/server.rs`, `crates/mcp/tests/m3.rs` |
| Older benchmark helpers | `benchmarks/m5/{analyze,runner,stdio_client,test_review}.py`, `benchmarks/m52/{realistic_sweep,runner,verify_fixtures}.py` |
| M5.3 study | `benchmarks/m53/README.md`, `ablation.py`, `analyze.py`, `attribution.py`, `charts.py`, `grading.py`, `mixed_edits.py`, `ollama_bench.py`, `paired.py`, `reanalyze.py`, `runs.py`, `test_corrections.py`, `zero_llm_sweep.py` |
| Repository | `.github/workflows/rust.yml`, `CHANGELOG.md`, `PROJECT_CONTEXT.md`, `README.md`, `ROADMAP.md`, `STATUS.md` |
| Architecture and history | `docs/HANDOVER.md`, `docs/KNOWN_ISSUES.md`, `docs/RESEARCH_HISTORY.md`, `docs/architecture.md`, `docs/decisions.md`, `docs/m5.3-architecture.md` and this new research directory |

**M5.4 preparation can proceed.** Before live trials, independently validate pinned, licensed repositories and their oracles. Confirm Linux and macOS behavior. Freeze a matched task and audit contract, balance order by repository, and cross isolated reset and deliberately primed model workers with empty KIVE storage, same-process repeats, restarts on a retained DB and independent workspaces. Validate resets on matched workers and require zero first-turn credit for the reset condition. Require an identical priming prefix and measured positive credit for the primed condition. Preserve failed priming and missing telemetry as unclassified. Report setup, first turn, subsequent credit, generation, tool work and fallback separately. An MCP restart or a nonce cannot prove a cold model. The revised runner measures credit but does not orchestrate a validated reset.

Remaining risks include unsupported Python semantics, non-atomic filesystem observations, cross-process cache contention, time-sensitive tier promotion, missing historical tool bodies and uncontrolled model cache effects. No live stronger-model, repository-scale generalization or monetary conclusion is justified. Maintain zero false verification, zero observed stale reuse and no final-accuracy regression as gates. Publish abstentions and coverage alongside those gates.
