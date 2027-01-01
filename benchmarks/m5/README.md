# M5 Offline Benchmark Infrastructure

**Status:** Infrastructure validation only. No paid API calls, external uploads, or real LLM runs are performed here.

## Components

- `tasks.py`: 36 deterministic tasks across 15 workload categories (initial exploration, repeated questions, cross-session reuse, dependency changes, unrelated edits, comment/CRLF shifts, equal-value expressions, import switching/aliasing, file deletion, file restoration, ambiguous imports/ranking, unsupported expressions, provenance retrieval, sparse 100-module graphs, and dense 10-module / duplicate-ref graphs). Expected values and evidence rules stay isolated from `to_agent_view()`.
- `adapters.py`: provider-independent `ModelAdapter` interface plus `MockDeterministicAdapter` driving:
  - `A_native`: standard `search_files` and `read_file` tools only.
  - `B_kive_fresh_scoped`: standard tools + `kive-mcp --scoped --strategy fresh`.
  - `C_kive_persistent_scoped`: standard tools + `kive-mcp --scoped --strategy persistent --db <db>`.
  - `D_kive_adaptive_scoped`: standard tools + `kive-mcp --scoped --strategy auto --db <db>`.
  - `E_file_cache`: conventional file-digest memo baseline (file-level invalidation).
  - `F_kive_minimal_tiered`: standard tools + `kive-mcp --scoped --minimal --strategy tiered --db <db>` (2-turn `op=f` + `op=e` progressive evidence).
- `runner.py`: randomized arm ordering per `(trial, task)`, isolated per-arm working copies/DBs, cold/warm/restart phases, independent evidence/value/abstention oracle, JSONL + CSV output, binary profile + SHA-256 metadata.
- `analyze.py`: summary tables separating `general_correct_rate` from `provenance_correct_rate`, Layer 1 wire bytes vs Layer 2 model-facing bytes vs rough `bytes/4` estimates, `null` preservation for omitted telemetry, and task-clustered paired bootstrap 95% CIs (`summary.json`, `summary.md`). Enforces that provider-dependent fields (`input_tokens`, `cached_input_tokens`, `uncached_input_tokens`, `output_tokens`, `inference_cost_usd`) remain `null` unless `token_measurement_status == "provider_reported"`.

## Run offline demonstration

Write outputs strictly under `target/`:

```sh
cargo build --workspace --release --locked --offline
uv run --no-project --python 3.12 --with blake3==1.0.12 python benchmarks/m5/runner.py --out target/m5-offline-demo --trials 3
uv run --no-project --python 3.12 python benchmarks/m5/analyze.py target/m5-offline-demo
```

Pass `--compact` to evaluate `kive-mcp --compact` byte overhead separately.

## Real API authorization gate

Do not plug in a paid provider adapter until explicit owner authorization specifies provider, model ID, maximum USD budget, approved repositories, and output destination.

## Review changes after 699b6b1

The M4.3 suite and M5 offline runner share a synchronous MCP client with
per-response deadlines. Both require a fresh output directory. Analysis
rejects duplicate or missing cells and any provider usage in mock data.
The resumable experiment uses a different arm catalog. Match strategies
by name and flags across suites. See the [corrected measurements](../../docs/benchmarks/review-699b6b1.md).

Run `python benchmarks/m5/test_review.py` against a release build.
Use a new output directory for each configuration. The mock experiment
counts completed arm/task/trial attempts against max_requests across
sequential resumes, including error rows. Increasing the cap is allowed.
The runner rejects changed inputs and old runs without a manifest. Use
one writer per output directory. This limit does not implement live
provider billing, multi-turn accounting or retries for real model calls.
Execution with a non-mock provider is blocked.

Native responses are simulated compact JSON containing matching paths
or file contents. They exclude the local grader's generated proof. Native
wire numbers describe those simulated payloads without a JSON-RPC frame.
MCP response wire bytes include framing. Model-facing sizes are estimates
of selected fields only. Do not use any of these as billed token counts.

T31 requires the cached transitive dependents and the clean change flag.
T32 requires the direct input and the affected flag after editing.
A correct unavailable response in fresh mode is a capability limitation
for this task. Report it separately from static verification errors.
