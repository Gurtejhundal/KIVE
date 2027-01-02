# KIVE changelog

## M5.6 selective knowledge verification (`m5.6-selective-verification`, local unpushed/unmerged)

- Bump policy to `python-flat-v5/ts-0.27.3/python-0.25.0/selective-v1` (isolates v2/v3/v4 SQLite scopes, schema unchanged). Close three `v4` soundness holes (`def` default/annotation calls and `global` tracking, `static_rhs` operator checking rejecting `1 / 0`, and unused-import side-effect checking/invalidation across `verifier.rs` and `scoped.rs`). Add conservative selective symbol-level admission for provably pure siblings (`selective_static_*` scope labels).
- Harden `crates/engine/src/sensitive.rs` against annotated, multiline triple-quoted, prefixed, escaped (UTF-8-safe), concatenated, dict-literal, default-arg, and `export` secrets plus `.envrc` and `secrets.{json,yaml,yml,toml}`. Add `crates/engine/tests/v5_selective_and_security.rs` (4 tests covering 32 side-effect + 14 secret-leakage cases).
- Add `benchmarks/m56/{coverage_eval.py,live_protocol.py,test_m56_protocol.py}`, archive sanitized 8-repo results (`docs/benchmarks/m5.6/`), and document [docs/m5.6-selective-verification.md](docs/m5.6-selective-verification.md). Zero new Cargo dependencies, zero live LLM calls, zero downloads, zero paid APIs.

## M5.5 practical capability expansion (merged in PR #6, `3e50d83`)

- Fix `KI-21` with context-aware `crates/engine/src/sensitive.rs`, separated discovery/content/verification/disclosure policies, and explicit `Response::Restricted` across engine, CLI, and MCP schemas ([docs/security-policy.md](docs/security-policy.md)).
- Implement `python-flat-v4/ts-0.27.3/python-0.25.0/values-v1`: `FactValue` (`Int`, `Bool`, `Str`, immutable `Tuple`, tagged SQLite storage, zero coercion), hex/bin/oct literals with `_`, leading docstrings, constant expressions, typed assignments, undecorated `def` coexistence, bounded nested `src/` package roots, and static relative imports.
- Fix `KI-22` in `benchmarks/m55/autonomous_harness.py` (arm-specific prompts, zero cross-arm leakage, unproductive-call loop guard, `model_failure` vs `kive_failure` attribution). Evaluate same 8 pinned repos ([docs/benchmarks/m5.5/README.md](docs/benchmarks/m5.5/README.md)). Zero new Cargo dependencies.

## M5.4 live evaluation & capability audit (merged in PR #5, `076d457`)

- Add `benchmarks/m54/{capability_audit,ollama_worker,live_eval,analyze_live,followup_diag,followup_replicates}.py`, run local `qwen2.5-coder:3b` Q4_K_M (`282/400` calls, `16.0 min`, zero paid APIs), reconcile `analyze.py` targets (`0` false+, `0` stale, `0 pp` delta), archive sanitized records under `docs/benchmarks/m5.4/`, and document `KI-21` (`workspace::sensitive(&text)` drops `11/66` unmodified files).

## M5.4 offline preparation (`m5.4-real-world-evaluation`, local)

- Add `benchmarks/m54/` (`repos.json` with 8 pinned Python repos, non-executing AST/`tokenize`/`blake3` `oracle.py`, validated `cache_controls.py`, hard-guarded mock-only 6-arm `harness.py`, cluster-bootstrap `analyze.py`, `test_m54.py`, `README.md`) and [docs/m5.4-protocol.md](docs/m5.4-protocol.md). Zero model downloads, zero live LLM runs, zero paid APIs.

## M5.3.2 persistence optimization (merged in PR #4, `25889cc`)

- Profile the complete SQLite persistence pipeline (`crates/engine/src/profile_m532.rs`, ignored diagnostic test). Reject `WAL`/`synchronous=NORMAL` to preserve `PRAGMA synchronous=FULL` durability.
- Add BLAKE3-verified L1 `MemoryCache` read-through in `Strategy::Persistent` (`store::Store::verify_analysis_checksum`), skip redundant `invalidate` CTEs on `new_scope`, skip dead `SELECT analysis` on `known_absent` modules, and calibrate `TierCost::default().ewma_l2_write_ns` from `2 ms` to `8 ms` (`10 ms` threshold).
- Add `persistent_l1_hit_still_rejects_corrupt_sqlite_analysis` and strengthen `explicit_release_allows_rename_and_reopen`. Add `benchmarks/m532/` break-even sweep + 4 charts and [docs/benchmarks/m5.3.2/README.md](docs/benchmarks/m5.3.2/README.md). Zero schema, policy (`python-flat-v3`), or dependency changes.

## M5.3.1 (merged in PR #3, `69b5a0a`)

- Enforce the flat identifier policy across participating modules and isolate v2 cache scopes.
- Lengthen compact session identifiers, add explicit connection release and index Windows shadow candidates per observation.
- Correct evidence, stale, routing, run identity and cache accounting. Add offline six-arm comparisons and [archive the independent audit and corrective validation](docs/benchmarks/m5.3.1/README.md).

## Unreleased

- Migrated the existing Rust workspace into the engineering repository. The CLI executable is now `kive`. The original package names were `agent-contracts`, `agent-engine` and `knowledge`.
- M1 provides bounded Python source retrieval and fresh, evidence-linked integer verification.
- M2 adds SQLite persistence, dependency reconciliation, independent proof refresh, fresh bypass, scoped reset and a 100-edit regression replay.
- Added cross-platform checks and license inventory validation. The migration preserves the SQLite schema and verification policy.
- M3 (local, unpublished) adds `kive-mcp`, a read-only stdio MCP server powered by `rmcp 3.17.1` exposing `find_source`, `inspect_fact` and `inspect_provenance` with bounded concurrency (8 permits) and payload-scoped `max_bytes` budgets; adds read-only provenance helpers (`busy` vs `corrupt` states) in `kive-core` without changing the SQLite schema or verification policy; adds the portable `tests/mcp/independent_client.py` check; and consolidates the duplicate root `LICENSE` into `LICENSE-MIT` (preserving both copyright notices) and `LICENSE-APACHE` under `MIT OR Apache-2.0`.
- M3 audit repairs Windows cache partitioning using the process SID. Old partitions stay separate. Added hard-link and root checks, cancellation handling, ordered provenance inputs, drift and conflict checks, bounded error messages and independent wire regressions.
- M4 adds opt-in dependency-scoped fact observation, optional larger inventory limits, logical I/O counters, six Rust regressions and [release measurements](docs/benchmarks/m4-results.md). Full validation remains the default.
- M4.1 adds experimental `--strategy auto|fresh|persistent`, bounded in-process history, separate selection diagnostics and paired same-scope measurements. Fixed paths reuse prepared statements, avoid clean upserts and fresh signature work, sort exact names once per observation and queue MCP writers. The database schema and defaults are unchanged.
- M4.2 (local, unpublished) adds `Plan`, `Session::plan`, and `Session::execute_plan` so `kive-mcp` acquires its SQLite writer permit only for planned `persistent` calls (fixing `auto` `fresh` concurrency serialization), deduplicates queued `(module, name)` pairs in `scoped.rs` before `discovery_visits`, tightens `outputSchema` (`required` + `additionalProperties: false`), adds opt-in `--compact` on `kive-mcp` (preserving all evidence while omitting `diagnostics.stats` unless `--metrics` is passed), adds `--bin-dir` to `audit_client.py`/`demo.py`/`adaptive.py`, and prepares Linux/Windows/macOS CI in `.github/workflows/rust.yml` (unexecuted remotely). M4.1 `auto` remains opt-in and untuned.
- M5 offline preparation adds `benchmarks/m5/` (36 deterministic tasks across 15 categories, 5 arms `A_native`–`E_file_cache`, `MockDeterministicAdapter` with strictly `null` provider token/cost fields, isolated oracle, JSONL/CSV output, paired bootstrap 95% CI analyzer). No paid AI experiments have been run.
- M4.3 (merged in PR #2) adds experimental `--minimal` single-tool MCP mode (`kive`, `op=f|s|e|p`, optional inline `e: true`, text-only JSON, live-revalidated progressive evidence refs), safe L2 SQLite optimizations (`OnceLock` Windows SID, `SELECT`-before-`INSERT`, skip empty commit, `FileId`-verified connection reuse), bounded L1 `MemoryCache` (`Arc<Analysis>`, `256` entries / `8 MiB`), `Strategy::Memory` and `Strategy::Tiered`, branch-prefixed history keys, Windows case-insensitive conflict fix, `-32800` cancellation handling, and budget-gated resumable M5 runner (`benchmarks/m5/experiment.py`).
- Independent review `699b6b1` (merged in PR #2) switched minimal evidence references to random 128-bit CSPRNG hex IDs (`45 -> 76 B` fact-only, `809 B` inline, `885 B` separate), fixed native payload byte accounting (`6,581.7 B -> 187.5 B` grader-object artifact), tightened `T31`/`T32` provenance grading, and added `benchmarks/m5/test_review.py`.
- M5 Ollama feasibility pilot archived at `docs/benchmarks/m5-ollama-pilot/` (`qwen2.5-coder:1.5b` Q4_K_M, local CPU Ollama `0.40.26`).
- M5.1 adds `benchmarks/m51/` (8-arm free-form pilot `500/500` capped calls + `5,992`-row zero-LLM engine sweep), archived data (`docs/benchmarks/m5.1/data/`), 6 PNG+SVG charts (`docs/benchmarks/charts/m5.1/`), and `docs/benchmarks/m5.1-results.md`.
- M5.2 adds `benchmarks/m52/` (focused `200L` break-even `499/500` calls, Ollama `prompt_eval_cached_count` KV cache discovery, Run 1/2 loop-detection failure analyses), archived data (`docs/benchmarks/m5.2/data/`), 10 PNG+SVG charts (`docs/benchmarks/charts/m5.2/`), `docs/benchmarks/m5.2-results.md`, central `docs/benchmarks/README.md`, and redesigned `README.md`.
- M5.3 adds opt-in `--evidence-mode compact` (`[path, line]`) and `--evidence-mode compact-source` (`[path, line, source]`) requiring `--minimal`, `<8 base62>-<seq>` session/workspace-bound handles (48-bit OS CSPRNG prefix via existing `getrandom`, FIFO eviction at 256, fail-closed), live-revalidated `op="a"` full BLAKE3 audit recovery, zero new Cargo dependencies, `benchmarks/m53/` (14-variant ablation, zero-LLM sweeps, `127`-row Ollama benchmark `331/500` calls), 60 Rust tests (incl. 1,200 mixed edits verifying `op="a"` digests), archived data (`docs/benchmarks/m5.3/data/`), 15 PNG+SVG charts (`docs/benchmarks/charts/m5.3/`), `docs/m5.3-architecture.md`, and `docs/benchmarks/m5.3-results.md`.
- Handover publication consolidates remaining raw `target/` archives (`m4.2/data/`, `m4.3/data/`, `m5-offline/data/`, `takeover-audit/data/`), renames `docs/handover.md` to `docs/HANDOVER.md`, adds `docs/RESEARCH_HISTORY.md`, `docs/KNOWN_ISSUES.md`, and `docs/benchmarks/ARCHIVE_MANIFEST.json`, and updates onboarding documentation for independent review.
