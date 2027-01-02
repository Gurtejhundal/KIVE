# KIVE Handover Guide

**Start with the [M5.3.1 corrective report](benchmarks/m5.3.1/README.md) and [offline reproduction guide](../benchmarks/m53/README.md).** The local tree is based on `e6105ab`. Older timing and model tables describe the archived binary. The v3 verifier rejects unsupported identifiers in participating modules, including aliases, before admitting facts. Do not deploy a v2 reader for these proofs.

Primary onboarding document for any new engineer or AI coding agent taking over **KIVE (Knowledge Indexing and Verification Engine)** without access to prior conversation history.

---

## 1. What KIVE Is

**KIVE — Knowledge Indexing and Verification Engine** (*Read less. Understand more. Stay accurate.*) is an experimental Rust infrastructure system for coding agents. It reads source files, persists evidence-linked facts in SQLite, reuses verified arithmetic across sessions, and selectively revalidates dependent knowledge when source files change.

- **Official engineering repository:** `https://github.com/Gurtejhundal/KIVE` (work here exclusively)
- **Separate promotional repository (DO NOT modify):** `https://github.com/Gurtejhundal/we-will-name-it`
- **Primary language:** Stable Rust (zero Python execution of target repositories; Python is used only for independent validation clients and benchmark orchestration)
- **License:** `MIT OR Apache-2.0` ([LICENSE-MIT](../LICENSE-MIT), [LICENSE-APACHE](../LICENSE-APACHE), [THIRD_PARTY.md](../THIRD_PARTY.md), [licenses/THIRD-PARTY.txt](../licenses/THIRD-PARTY.txt))
- **Phase boundary:** Phase 1 (KIVE) is active. Future Phase 2 (AI-native filesystem) and Phase 3 (file manager) are explicitly out of scope.

## 2. Why KIVE Exists

Traditional AI coding agents repeatedly search repositories, read files, rediscover imports, and recompute unchanged facts across tasks and sessions. Conventional caches save answers, yet keeping a cached answer does not prove it remains valid: changing `settings.py` (`MINUTES = 30 -> 45`) leaves `session.py` (`TTL_SECONDS = MINUTES * 60`) byte-for-byte identical while changing the true value from `1800` to `2700`.

KIVE separates **value reuse** from **evidence validation**:
- Value change (`30 -> 45`): detects changed dependency, recomputes `2700`, refreshes evidence.
- Equal-value rewrite (`30 -> 15 + 15`): revalidates edited binding, reuses eligible downstream multiplication, refreshes digests and spans.
- Comment/line shift: preserves value while updating 1-based lines and byte spans.
- Import switch, deletion, ambiguity, or unsupported dynamic syntax: updates edges or abstains with `unknown` rather than serving stale knowledge.

## 3. Original Research Objectives

Working paper: *KIVE: Separating Value Reuse from Evidence Validation in Coding Agents*.
Targets (aspirational objectives, **not** universal guarantees — see Section 10 for current evidence):
- `>= 40%` reduction in uncached input tokens
- `>= 25%` reduction in total execution cost
- `>= 25%` reduction in repeated-task latency
- Zero false verification in scope and no regression in final accuracy. Track coverage and unexpected abstention separately.
- Zero observed stale reuse. Report the eligible denominator.

Five evidence streams are kept strictly separate: (1) theory, (2) pre-migration finite Python model (144 transitions — **experiment source missing**), (3) deterministic Rust engine benchmarks, (4) synthetic MCP / mock-adapter harnesses, and (5) real AI-agent trials (currently limited to local `qwen2.5-coder:1.5b` CPU Ollama; no frontier API or real open-source Python repo trials yet). See [research.md](research.md) and [research/protocol.md](../research/protocol.md).

## 4. Current Architecture

Three interconnected engines inside `kive-core`:

1. **Read Engine** (`crates/engine/src/reader.rs`, `search.rs`, `workspace.rs`, `scoped.rs`): Tree-sitter Python parser (`ts-0.27.3` / `python-0.25.0`), exact-name enumeration, `.gitignore`/`.ignore` filtering, credential heuristics, link/reparse/hard-link rejection, BLAKE3 full-file digests, bounded call-hint search (`depth 0..8`), and opt-in dependency-closure scoping (`--scoped`).
2. **Knowledge Engine** (`crates/engine/src/store.rs`, `schema.sql`): bundled SQLite (`rusqlite`, `APPLICATION_ID = 0x4b453032`), partitioned by `(canonical root, OS user SID/euid, Git HEAD/branch, verifier policy)`. Stores normalized expressions, spans, BLAKE3 digests, dependency edges, and verified values. Adds safe L2 optimizations (`OnceLock` SID, `FILE_READ_ATTRIBUTES` preflight, `SELECT`-before-`INSERT`, skip empty commits, `FileId`-verified connection reuse) and bounded in-process L1 `MemoryCache` (`256` entries / `8 MiB`).
3. **Revalidation Engine** (`crates/engine/src/verifier.rs`, `strategy.rs`): re-resolves live bindings before consulting cached operation signatures, recomputes only changed/dirty nodes, slices excerpts fresh from current source bytes, performs an independent second observation, and returns `unknown` whenever proof fails.

Front ends:
- **CLI** (`crates/cli`, binary `kive`): `find-source`, `inspect-fact`, `cache-reset`.
- **MCP Server** (`crates/mcp`, binary `kive-mcp`): read-only stdio server built on official `rmcp 3.17.1` (`default-features = false`, `server`, `transport-io`), Tokio, and Schemars. Exposes:
  - Default 3-tool mode (`find_source`, `inspect_fact`, `inspect_provenance`)
  - Opt-in `--compact` (drops `diagnostics.stats` unless `--metrics`; shrinks schemas)
  - Opt-in `--minimal` single-tool mode (`kive`: `op=f|s|e|p|a`, optional inline `e: true`)
  - Opt-in `--evidence-mode full|compact|compact-source` (requires `--minimal` for non-`full`; `compact` emits `[path, line]` tuples, `compact-source` emits `[path, line, source]` tuples, `<22 base62>-<seq>` session/workspace-bound handles, and live-revalidated `op="a"` full BLAKE3 audit recovery).

See [architecture.md](architecture.md), [m4-architecture.md](m4-architecture.md), [m4.1-architecture.md](m4.1-architecture.md), and [m5.3-architecture.md](m5.3-architecture.md).

## 5. Repository Structure

| Path | Contents |
|---|---|
| `crates/contracts/` | Dependency-free shared types and traits (`kive-contracts`) |
| `crates/engine/` | Read, Knowledge, Revalidation engines, `scoped.rs`, `strategy.rs`, `schema.sql` (`kive-core`) |
| `crates/cli/` | Clap CLI (`kive`) + M1/M2/M4/M4.1 integration tests |
| `crates/mcp/` | Read-only stdio MCP server (`kive-mcp`) + M3/minimal/compact/M5.3 tests (`tests/m3.rs`) |
| `fixtures/m1/` | Synthetic flat Python fixtures (`billing.py`, `rates.py`, `session.py`, `settings.py`) |
| `tests/mcp/` | Portable Python MCP SDK, JSON Schema wire-audit, demo, and adaptive validation clients |
| `benchmarks/` | Suites: `m4.py`, `m41.py`, `m42_measure.py`, `m43_bench.py`, `m5/`, `m51/`, `m52/`, `m53/` |
| `docs/` | Architecture, consistency models, handover, research history, known issues, decisions |
| `docs/benchmarks/` | All milestone reports, sanitized raw archives (`m4/`..`m5.3/`), charts, `ARCHIVE_MANIFEST.json` |
| `research/` | Research protocol (`protocol.md`) |
| `licenses/` | Full third-party license texts (`THIRD-PARTY.txt`) |
| `.github/` | Cross-platform CI (`workflows/rust.yml`) and license checker (`check_licenses.py`) |

## 6. Complete Milestone History

See [RESEARCH_HISTORY.md](RESEARCH_HISTORY.md) for full chronological evidence classification.

| Milestone | Scope | Status | Key Artifact |
|---|---|---|---|
| **M0** | Initial proof of concept / 144-transition finite Python model | Historical (source absent) | Mentioned in [migration.md](benchmarks/migration.md) |
| **M1** | Read Engine & fresh deterministic integer verification | Complete & pushed | [m1.md](m1.md) |
| **M2** | SQLite persistence & selective revalidation (seed `5368945`) | Complete & pushed | [m2.md](m2.md) · [migration.md](benchmarks/migration.md) |
| **M3 + Audit** | Read-only stdio MCP server + 7 security/identity/link audit fixes | Complete & merged (PR #1) | [m3.md](m3.md) · [m3-audit.md](m3-audit.md) |
| **M4** | Opt-in dependency-scoped fact reads (`--scoped`) | Complete & merged (PR #1) | [m4-results.md](benchmarks/m4-results.md) · [m4-consistency-model.md](m4-consistency-model.md) |
| **M4.1** | Opt-in adaptive selector (`--strategy auto`) | Experimental (negative held-out) | [m4.1-results.md](benchmarks/m4.1-results.md) |
| **Takeover Audit** | Independent read-only audit & held-out rerun | Complete | [takeover-audit.md](benchmarks/takeover-audit.md) · [audit ADR](decisions/takeover-audit-2027-01-01.md) |
| **M4.2** | Writer-permit fix, `scoped.rs` dedup, strict `outputSchema`, `--compact`, CI | Complete & merged (PR #1) | [m4.2-results.md](benchmarks/m4.2-results.md) · [data](benchmarks/m4.2/data/) |
| **M4.3** | `--minimal` MCP, L1 `MemoryCache`, L2 opts, `memory`/`tiered` | Complete & merged (PR #2) | [m4.3-results.md](benchmarks/m4.3-results.md) · [data](benchmarks/m4.3/data/) |
| **Review `699b6b1`** | 128-bit random refs, native byte accounting & provenance grading fixes | Complete & merged (PR #2) | [review-699b6b1.md](benchmarks/review-699b6b1.md) · [data](benchmarks/review-699b6b1/) |
| **M5 Offline** | Provider-independent mock harness, budget gates, 36 tasks | Complete & merged | [benchmarks/m5/README.md](../benchmarks/m5/README.md) · [data](benchmarks/m5-offline/data/) |
| **M5 Ollama Pilot** | First real local CPU LLM feasibility run (`qwen2.5-coder:1.5b`) | Complete | [REPORT.md](benchmarks/m5-ollama-pilot/REPORT.md) |
| **M5.1** | 8-arm free-form pilot (`500/500` calls) + `5,992`-row engine sweep | Complete (initial eval) | [m5.1-results.md](benchmarks/m5.1-results.md) · [charts](benchmarks/charts/m5.1/) |
| **M5.2** | Focused `200L` break-even (`499/500` calls), KV cache discovery | Complete (initial eval) | [m5.2-results.md](benchmarks/m5.2-results.md) · [charts](benchmarks/charts/m5.2/) |
| **M5.3** | Ablation, `--evidence-mode compact\|compact-source`, `op="a"` audit | Complete (historical eval archived) | [m5.3-architecture.md](m5.3-architecture.md) · [m5.3-results.md](benchmarks/m5.3-results.md) · [charts](benchmarks/charts/m5.3/) |
| **M5.3.1** | Unicode identifier policy v3, 128-bit refs, grading/routing/ledger fixes, offline attribution | Complete & merged (PR #3, `69b5a0a`) | [m5.3.1 report](benchmarks/m5.3.1/README.md) · [audit](benchmarks/m5.3.1/audit/KIVE-M5.3.1-audit.md) |
| **M5.3.2** | Persistence profiling, verified L1 read-through, cold-scope skip, `Tiered` seed, 5-strategy break-even (engine-level only) | Merged (PR #4, `25889cc`) | [m5.3.2 report](benchmarks/m5.3.2/README.md) · [charts](benchmarks/m5.3.2/charts/) |
| **M5.4** | Live `qwen2.5-coder:3b` eval (`282/400` calls, `16.0 min`), 8-repo capability audit, `KI-21` discovery | Merged (PR #5, `076d457`) | [m5.4 report](benchmarks/m5.4/README.md) · [protocol](m5.4-protocol.md) |
| **M5.5** | `KI-21` security policy, `python-flat-v4`, `src/` packages/relative imports, `KI-22` harness | Merged (PR #6, `3e50d83`) | [m5.5 design](m5.5-capability-expansion.md) · [security](security-policy.md) · [eval](benchmarks/m5.5/README.md) |
| **M5.6** | `python-flat-v5` selective verification, 3 `v4` soundness fixes, `sensitive.rs` hardening, live-eval prep | Complete locally (`m5.6-selective-verification`, **unpushed/unmerged**) | [m5.6 design](m5.6-selective-verification.md) · [eval](benchmarks/m5.6/README.md) |

## 7. Current Implementation Status

- Windows passed 64 Rust tests in each of debug and release, including the original seeded tests and four new regressions.
- Eight independent MCP configurations passed, plus budget, review and scripted benchmark regressions.
- **Verifier policy:** `python-flat-v3/ts-0.27.3/python-0.25.0/i64-v1` (v2 scopes retained and ignored).
- **SQLite schema:** `APPLICATION_ID = 0x4b453032` (unchanged since M2).
- **Defaults preserved:** full scan, fresh when `--db` omitted or `--fresh` set, 3-tool MCP, `--evidence-mode full`.
- **Dependencies:** 128 locked registry packages verified by `.github/check_licenses.py`; zero new crates added in M5.3.

## 8. Key Architectural Decisions and Reasoning

See [decisions.md](decisions.md) and [decisions/README.md](decisions/README.md):
- Single `kive-core` library with `kive-mcp` in a separate crate (avoids bloating `kive-cli` with Tokio/`rmcp`).
- Official `rmcp 3.17.1` without proc macros for explicit schemas, `readOnlyHint`, and payload budgets.
- Windows process-token SID partition (`\0windows-token-sid-v1\0`) instead of mutable environment variables.
- Plan-bound SQLite writer permits (`Session::plan` / `execute_plan`) so `fresh` / `memory` calls execute concurrently up to 8 permits.
- Separate engine cryptographic metadata from model-facing payloads in M5.3 (`--evidence-mode compact|compact-source`): the historical digest-free variant reduced the prompt delta by `47.0%` relative to `A_full_inline` with key order also changed, while readable keys (`status`, `value`, `ref`, `evidence`) cost only 1 token more than single-letter keys.
- Compact handles (`<22 base62>-<seq>`) use 128-bit OS randomness + monotonic counter + workspace binding + FIFO eviction (`256`) and are **never** trusted as proof (`op="e"` and `op="a"` always revalidate live bytes and full BLAKE3 digests).

## 9. Previous Approaches That Failed

1. **M4.1 adaptive selector (`--strategy auto`):** Trailed fixed `persistent` on held-out seeds (`4.27 ms` vs `3.84 ms`; takeover rerun `5.14 ms` vs `3.61 ms`, `74.07%` accuracy, `+8.0%` cumulative). Kept opt-in and untuned.
2. **Verbose default MCP tool schemas (`22,081 B`) & compact (`9,514 B`):** Too large compared to minimal (`757–769 B` wire / `593–605 B` model-facing).
3. **Full BLAKE3 digests inside LLM-facing inline evidence (M5.2):** Tokenized near ~1 token/char in Qwen2.5 BPE, making `KIVE Min Inline` **50.8% worse** in uncached tokens (`448` vs `297`) and **19.0% slower** (`6.78 s` vs `5.70 s`) than `locate_symbol`. Fixed in M5.3.
4. **Old offline M5 native byte accounting & provenance grading (fixed at `699b6b1`):** Grader-constructed evidence inflated `A_native` to `6,581.7 B` (actual `187.5 B`), and symbol-only responses falsely scored provenance credit.
5. **Unconstrained `qwen2.5-coder:1.5b` tool selection (M5.1, M5.2, M5.3):** Repeated `search_text` loops (`120/120` in M5.2 Run 1), literal `'module.NAME'` copying (M5.2 Run 2), and `0/4` across all arms in M5.3 `autonomous_freeform`.
6. **Continuous small-file edits under persistence/tiered:** `persistent` is `2.41×` slower than `fresh` at `100%` edits (`assign=600`), and `tiered` is `+54.3%` slower than `fresh` at `100%` edits (`assign=100`, post-audit `branch()` check).

## 10. Historical M5.3 controlled results

First-turn credit averaged 44.8 compact and 13.6 native tokens. The 47.53% uncached observation becomes 27.9% under simple credit addback. Both figures describe the old run. No model cache reset was established. Each continuity task started with empty KIVE storage. The ablation also changed key ordering. Historical evidence was graded incompletely.

**Environment:** `qwen2.5-coder:1.5b` Q4_K_M, `Ollama 0.40.26` (reported, runtime version absent from the raw M5.3 metadata), `num_ctx=8192`, `temperature=0`, `seed=20270503`, Windows 11 CPU (`331/500` budget calls, `499.9 s`). **Preliminary controlled synthetic results, NOT universal guarantees.**

| Arm (`continuity_200L`, `n=5/arm`) | Calls | Logical ptok | Cached | Uncached ptok | Total tok | Mean E2E (ms) | Correct | Stale |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `B2_native_opt_digest` | 3.0 | 583.0 | 312.0 | 271.0 | 640.0 | 3,927.5 | 5/5 | 0 |
| `B_native_opt_nodigest` (AST retrieval) | 3.0 | 408.0 | 229.6 | 178.4 | 465.0 | 3,125.2 | 5/5 | 0 |
| `C_kive_inline_full` | 2.0 | 520.2 | 85.2 | 435.0 | 565.2 | 4,452.9 | 5/5 | 0 |
| `G_kive_compact_source` | 2.0 | 216.6 | 92.2 | 124.4 (`-30.3%`) | 261.6 | 2,548.9 (`-18.4%`) | 5/5 | 0 |
| **`E_kive_compact`** | **2.0** | **194.4 (`-52.4%`)** | **100.8** | **93.6 (`-47.5%`)** | **239.4** | **2,304.0 (`-26.3%`)** | **5/5** | **0** |

Paired `d=1` 95% bootstrap CIs (`n=13` pairs across `continuity_200L` + `multi_size`):
- `E_kive_compact - B_native_opt_nodigest`: uncached **`-83.8 [-96.0, -70.1]` tok**, E2E **`-825.0 [-918.6, -719.9] ms`**.
- `G_kive_compact_source - B_native_opt_nodigest`: uncached **`-51.0 [-64.5, -36.1]` tok**, E2E **`-585.7 [-663.5, -507.2] ms`**.
- Full audit recovery (`E_kive_compact_audit`, `op="f"` + `op="a"`): `3/3` recovered full BLAKE3 audits (`505.7` uncached tok, `5.63 s` vs `D_kive_prog_full` `528.0` tok, `6.45 s`).
- Payload ablation (`14/14` correct): the variant removing digests and changing key order reduced the delta by `47.0%` (`+372 -> +197`).
- **Negative result:** `autonomous_freeform` scored **`0/4` on every tested arm** (11 loop aborts and one wrong answer, no eligible prior edit history).

Full tables, `dep_depth`, `repeat_session`, and all 15 charts: [m5.3-results.md](benchmarks/m5.3-results.md).

## 11. Outstanding Engineering Problems

Full tracker: [KNOWN_ISSUES.md](KNOWN_ISSUES.md). Key items:
- Directory enumeration runs twice per query even under `--scoped` (~`9–12 ms` at `10,000` files).
- Call `Session::release_connection(&mut self)` before moving the SQLite file on Windows. Other owners may still pin it.
- Compact handles use 22 base62 prefix characters and a decimal counter. After restart obtain a new handle. Cross-session separation is probabilistic. The token effect is unmeasured.
- `dep_depth=20` returns `unknown` due to `MAX_DEPTH=48` (counts bindings + expression nodes).
- `realistic_10000` exceeds `256 KiB` per-file cap.
- M4.1 `auto` selector remains experimental and loses to fixed persistence on held-out seeds.

## 12. Outstanding Research Questions

1. Do M5.3's controlled token and latency wins hold on **stronger models** (`7B+` local or frontier APIs) and **real open-source Python repositories**?
2. Does compact evidence improve or stay neutral on **autonomous** tool selection with capable models?
3. What is the real monetary cost per correct task under **provider prefix caching** and real billing?
4. Can KIVE support a broader Python subset (package imports, simple immutable structures) without eroding deterministic soundness?
5. Literature novelty review against *True Memory Fragments*, *Limpet*, *Loom*, and incremental build systems remains open ([research/protocol.md](../research/protocol.md)).

## 13. Historical benchmark defects

M5.3.1 repairs routing, grading and ledger labels prospectively. Rows 68 and 75 remain quarantined. The four deeper native misses remain failures. See the linked report for the cache controls.

**Do NOT silently alter historical raw files.** Documented in [KNOWN_ISSUES.md](KNOWN_ISSUES.md):
- **M5.3 `dep_depth` `d=1` `chain_syms` bug (`benchmarks/m53/ollama_bench.py:66`):** gated on `dep_depth > 1`, so `B_native_opt_nodigest` received `"settings.MINUTES"` instead of `"m0.V0"` at `d=1` (`ev_ok=false`, `0/2`). Excluded from paired `d=1` CIs (`n=13` uses clean `continuity_200L` + `multi_size` only); `d=3` and `d=5` were unaffected.
- **M5.3 `budget.json` milestone label:** reused M5.2 `BudgetLedger` helper wrote `"milestone": "M5.2"` while tracking M5.3's `331/500` calls.
- **Ollama KV prefix cache across `kive-mcp` restarts:** restarting `kive-mcp` in `repeat_session` did not clear Ollama's KV slot.
- **M5.2 Run 1 `prompt_eval_cached_count`:** omitted (`null`) before discovery during the `200L` probe.
- **M5.2 Run 2 `T10 B` spurious match:** literal `'module.NAME'` returned `unknown`, matching the deleted-file expectation coincidentally.

## 14. Exact Reproduction Instructions

From a fresh clone (stable Rust, C compiler, Python 3.12, `uv` or `pip`):

```sh
git clone https://github.com/Gurtejhundal/KIVE.git
cd KIVE
cargo fetch --locked
cargo fmt --all -- --check
cargo build --workspace --locked --offline
cargo build --workspace --release --locked --offline
cargo clippy --workspace --all-targets --locked --offline -- -D warnings
cargo test --workspace --locked --offline
python3 .github/check_licenses.py

# Independent MCP checks (install mcp==2.4.1, jsonschema==4.26.0, blake3==1.0.12)
python3 tests/mcp/independent_client.py --bin-dir target/release
python3 tests/mcp/independent_client.py --scoped --bin-dir target/release
python3 tests/mcp/audit_client.py --bin-dir target/release
python3 tests/mcp/audit_client.py --bin-dir target/release --scoped --metrics
python3 tests/mcp/audit_client.py --bin-dir target/release --scoped --strategy persistent --metrics
python3 tests/mcp/audit_client.py --bin-dir target/release --compact
python3 tests/mcp/demo.py --bin-dir target/release
python3 tests/mcp/adaptive.py --bin-dir target/release

# Python benchmark regression tests & zero-LLM replays
python3 benchmarks/m5/test_budget_safety.py
python3 benchmarks/m5/test_review.py
python3 benchmarks/m53/test_corrections.py
python3 benchmarks/m53/mixed_edits.py
python3 benchmarks/m53/attribution.py
python3 benchmarks/m53/zero_llm_sweep.py
```

Local Ollama reproduction (`qwen2.5-coder:1.5b` Q4_K_M, digest `d7372fd828518a4d38b1eb196c673c31a85f2ed302b3d1e406c4c2d1b64a0668`, `127.0.0.1:11439`, `OLLAMA_NO_CLOUD=1`): see [benchmarks/m51/README.md](../benchmarks/m51/README.md), [benchmarks/m52/README.md](../benchmarks/m52/README.md), and [benchmarks/m53/README.md](../benchmarks/m53/README.md).

## 15. Next Recommended Milestone

**M5.4 — Stronger Models & Pinned Real Python Repositories (NOT started):**
1. Review the v3 policy and reproduce the new suites on Linux and macOS.
2. Freeze repository hashes, oracle labels, storage histories, cache protocol and budget before model testing.
3. Evaluate a stronger local model (`7B+`, requires owner approval before downloading weights) or an authorized API model with explicit budget cap on pinned, appropriately licensed real Python repositories.
4. Measure autonomous tool-selection reliability separately from payload serialization.

## 16. Supported and Unsupported Functionality

- **Supported:** flat UTF-8 Python modules, ASCII identifiers, top-level single-name assignments, explicit local `from module import NAME [as ALIAS]`, earlier bindings, decimal integers, parentheses, checked `i64` `+` and `*`. Default limits: `4,096` entries / `128` modules (`20,000` / `10,000` via `--large-workspace`), `256 KiB`/file, `4 MiB` total, `MAX_DEPTH=48`, `MAX_VISITS=4096`.
- **Unsupported (returns `unknown`):** package/relative imports, calls, booleans, floats, strings, division, dynamic rebinding, duplicate names, forward references, cycles, `i64` overflow, excluded/credential files, symlinks/junctions, hard-linked files, linked Git worktrees (require `--fresh`).

## 17. Security and Correctness Invariants

- Never execute or import target repository code.
- Never infer freshness from mtimes, silence, or `HEAD` alone; always check live bytes and BLAKE3 digests.
- Preserve full-scan default, fresh mode default, exact source spans, version isolation, and independent final observation.
- Reject symlinks, Windows reparse points, and multi-hard-link inputs/caches/sidecars.
- Return `unknown` whenever proof fails; never return cached unverified integer values.
- Bump verifier policy ID on incompatible parser/verifier changes; handle SQLite schema compatibility separately.
- Never pass strategy-selection hints or compact handles as proof inputs.
- Never commit secrets, local `.sqlite` DBs, binaries, weights, recovery tarballs, or unpublished manuscripts.

## 18. Key Links

- **Central research index & manifest:** [benchmarks/README.md](benchmarks/README.md) · [ARCHIVE_MANIFEST.json](benchmarks/ARCHIVE_MANIFEST.json)
- **Research history & known issues:** [RESEARCH_HISTORY.md](RESEARCH_HISTORY.md) · [KNOWN_ISSUES.md](KNOWN_ISSUES.md)
- **Architecture & specs:** [architecture.md](architecture.md) · [m4-consistency-model.md](m4-consistency-model.md) · [m4.1-consistency-model.md](m4.1-consistency-model.md) · [m4.1-cost-model.md](m4.1-cost-model.md) · [m5.3-architecture.md](m5.3-architecture.md)
- **Decisions & audits:** [decisions.md](decisions.md) · [m3-audit.md](m3-audit.md) · [takeover-audit-2027-01-01.md](decisions/takeover-audit-2027-01-01.md) · [m4.2-stabilization.md](decisions/m4.2-stabilization.md) · [m4.3-communication-and-tiers.md](decisions/m4.3-communication-and-tiers.md)
- **Reports:** [migration.md](benchmarks/migration.md) · [m4](benchmarks/m4-results.md) · [m4.1](benchmarks/m4.1-results.md) · [takeover-audit](benchmarks/takeover-audit.md) · [m4.2](benchmarks/m4.2-results.md) · [m4.3](benchmarks/m4.3-results.md) · [review-699b6b1](benchmarks/review-699b6b1.md) · [m5-ollama-pilot](benchmarks/m5-ollama-pilot/REPORT.md) · [m5.1](benchmarks/m5.1-results.md) · [m5.2](benchmarks/m5.2-results.md) · [m5.3](benchmarks/m5.3-results.md)
