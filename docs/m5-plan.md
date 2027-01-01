# M5 experimental plan — Real AI-agent benchmarking

**Status:** Design only. No M5 runner, agent integration, paid API call, or external repository upload has been executed or authorized.

## Research question and falsifiability

Does KIVE reduce total cost and elapsed time per **correctly verified task** in real coding-agent sessions over evolving Python repositories—without increasing stale answers or degrading task accuracy—relative to strong native baselines?

This design is explicitly structured to **detect if KIVE loses**. Potential failure modes include MCP tool-schema/context overhead exceeding saved file reads, low task coverage inside KIVE's flat static-integer subset forcing fallback reads, provider prefix-cache invalidation canceling token savings, and SQLite/scoped overhead dominating short sessions.

## Experimental arms

All KIVE arms expose identical read-only tools (`find_source`, `inspect_fact`, `inspect_provenance`) over stdio MCP with identical `max_bytes`, tool descriptions, and output rendering. Native tools remain available in all arms when a task falls outside KIVE's supported scope (fallback reads must be logged and charged).

| Arm | Agent tools | KIVE policy | Isolates |
|---|---|---|---|
| A (baseline) | Standard repo search + file read tools only | None | Native agent baseline (with provider caching recorded) |
| B | Standard tools + KIVE MCP (fresh) | `--strategy fresh` (full or scoped, matched to C/D) | Retrieval + structured verification vs raw file reading |
| C | Standard tools + KIVE MCP (persistent) | `--strategy persistent --db <arm_db>` (matched scope) | Persistent reuse + selective revalidation vs fresh B |
| D (optional) | Standard tools + KIVE MCP (adaptive) | `--strategy auto --db <arm_db>` (matched scope) | Adaptive selection vs fixed B and C |

Never compare Arms A/B/C/D across mismatched scopes (`full` vs `scoped`) without labeling scope as a separate factor. Run **paired scope ablations** (`full` vs `scoped`) explicitly on the supported workloads, and run a separate **file-level invalidation** control (Arm C0) or external memory-tool comparison (e.g., anchor-linked memory where genuinely supported) so selective claim revalidation is tested against a strong non-KIVE persistence baseline.

## Controlled variables

Hold fixed within every paired task block:
- Exact model identifier, snapshot/version string, and decoding parameters (temperature, top-p, max output tokens, reasoning/thinking effort if applicable).
- System prompt and task prompt wording (differing only in the documented tool-availability clause).
- Pinned repository commit/snapshot bytes and identical post-edit diffs.
- Context window, tool budget, step/turn limit, and wall-clock timeout.
- Per-arm isolated working copy and private cache directory outside the repo root.
- Provider prompt/prefix caching policy (recorded explicitly from API usage fields—never assumed identical across arms).
- Host hardware, OS, binary release build SHA, and MCP SDK version (`mcp==2.4.1` or recorded version).
- Trial-level randomized arm ordering (Latin square or seeded permutation) and fixed task order within each edit history.

## Workload taxonomy

Separate results by stratum; never pool synthetic fixtures with real repositories.

1. **Synthetic evolution histories (held-out seeds, outside M2/M4/M4.1 seeds):**
   - First-time exploration vs repeated identical questions vs cross-session restarts.
   - Relevant constant modification (`MINUTES = 30 -> 45`).
   - Unrelated modification (`rates.py` or `THEME`).
   - Comment-only / line-shift change (`# comment\nMINUTES = 30`).
   - Equal-value expression rewrite (`MINUTES = 15 + 15`).
   - Import replacement / rename (`settings.py -> defaults.py`).
   - Dependency deletion and missing-candidate creation (expect `Unknown` / honest abstention).
   - Unsupported dynamic expressions (`getenv`, calls, booleans, floats, decorators).
   - Explicit provenance & evidence-citation requests (`path:line` + digest).
   - Sparse vs dense dependency closures (10, 100, 1,000, and 10,000 files, plus realistic high-fan-in coverage).
2. **Real open-source Python repositories (read-only snapshots, permissive licenses, archived commits):**
   - Curate a small held-out set containing genuine flat constant/config modules alongside ordinary non-flat packages so **supported-task coverage and fallback rate** are measured honestly, not inflated by cherry-picking.
   - Pre-register tasks before running any arm. Never edit prompts or selector thresholds after viewing held-out outcomes.

## Independent oracle and evaluation criteria

Evaluate answers outside the agent and outside KIVE using a deterministic grader checking:
- **Task correctness:** exact expected value, or exact required abstention (`Unknown` / "cannot be determined statically").
- **Evidence correctness:** cited relative path, 1-based line range, exact source substring, and full BLAKE3 digest of the post-edit file (a right integer with stale evidence counts as **wrong and stale**).
- **Stale reuse rate:** fraction of answered post-edit tasks citing pre-edit values, lines, paths, or digests.
- **Abstention & coverage:** report `verified_correct`, `abstained_expected`, `abstained_unexpected`, `wrong_answer`, `stale_evidence`, and `fallback_to_native_tools` separately.

## Machine-readable raw data schema

Write every trial row to `target/m5-<run-id>/raw.jsonl` (archived separately from summaries in `docs/benchmarks/m5/` after review). Required fields per task step:
- Experiment metadata: `run_id`, `arm`, `scope`, `strategy`, `model_id`, `decoding_params`, `binary_sha256`, `host_id`, `stratum`, `repo_id`, `history_id`, `seed`, `arm_order`, `task_id`, `step`, `edit_class`, `session_phase` (`cold` | `warm` | `restart` | `post_edit`).
- Outcome fields: `expected_status`, `agent_status`, `task_correct`, `evidence_correct`, `stale_reuse`, `fallback_reads`, `tool_calls` (by tool name), `retries`, `error`.
- Cost and usage fields (from provider API response, never approximated): `input_tokens`, `cached_input_tokens`, `uncached_input_tokens`, `output_tokens`, `cache_write_tokens`, `usd_cost`, `pricing_snapshot_date`, `wall_ms`, `kive_engine_ms`, `kive_stats` (including `execution` and `io` when enabled).

## Statistical analysis plan

- Run at least `n = 5` independent trials per `(history, arm)` pair for stochastic LLM runs (start with a tiny authorized pilot to estimate variance and cost before scaling).
- Report cold-start, warm-repeat, restart, and post-edit phases separately.
- Compute paired per-history differences (`arm - baseline`) with non-parametric bootstrap 95% confidence intervals over histories (not treating dependent steps within one history as independent samples).
- Report **cost per correct task** (undefined if 0 correct tasks), **uncached input tokens**, **total cost including setup/indexing/retries/fallbacks**, **break-even session count**, and **stale reuse count**.
- Pre-register evaluation targets as hypotheses (not promises): ≥40% uncached input token reduction, ≥25% total cost reduction, ≥25% repeated-task latency reduction, 0 stale reuse, and no accuracy drop vs Arm A.

## Contamination, safety, and authorization gates

- Keep ground-truth expected values and oracle scripts inaccessible to the agent sandbox.
- Never allow analyzed target repositories to be executed or imported by the runner or KIVE.
- Strip credentials and excluded paths from prompts, logs, and archived artifacts.
- Do **not** tune M4.1 selector parameters on M5 held-out results and claim independent validation.
- **Hard gate before any paid run:** explicit written owner authorization specifying provider, model ID, maximum USD budget, repo list (confirming no private research material leaves the machine), and output directory. Local deterministic harness unit tests (mocked model adapter) may be developed without API keys or external traffic.

## Implementation steps (after takeover review approval)

1. Build a local, provider-agnostic runner skeleton under `benchmarks/m5/` with a deterministic mock-agent adapter to test isolation, diff application, oracle grading, JSONL logging, and summary statistics offline.
2. Verify Arm A/B/C/D plumbing end-to-end against `target/release/kive-mcp` with zero external calls.
3. Freeze task manifests, repo commits, and analysis scripts before requesting pilot API authorization.
4. Run a capped pilot, inspect token/cache accounting and failure modes, report costs verbatim (including negative results), then decide whether to expand.
