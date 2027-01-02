# KIVE research plan

## Question
Can dependency-aware, executable knowledge representations reduce cumulative inference cost across evolving software workspaces while maintaining task correctness?

## Baselines
- Standard search and source reading.
- Vector retrieval / RAG.
- Structural dependency-aware retrieval.
- Persistent source-linked memory without selective revalidation.
- Where supported, provider caching and existing incremental indexing.

## Protocol
Use reproducible repository snapshots and repeated tasks across controlled edits. Include unrelated edits, changed constants, dependency changes, deletions and ambiguous changes. Hold model, task set and evaluation criteria constant where possible. Record cold and warm runs separately.

## Metrics
Task correctness, input and uncached input tokens, output tokens, total cost, latency, stale-claim reuse, indexing overhead, verification overhead and storage overhead.

## Proposed targets (not results)
Target at least 40% lower uncached input tokens, 25% lower total cost and 25% lower repeated-task latency. Aim for 100% correctness within the supported scope, zero stale reuse and zero accuracy degradation. Track coverage and abstentions independently. These are aspirational and subject to experimental revision.

## Threats to validity
Incomplete dependency graphs, false verification, model variance, caching differences, benchmark leakage and workload selection. Report failures and negative results. Establish novelty through a literature and related-system review before making publication claims.

## Reporting rules

Compare identical task sequences with fresh search, fresh fact extraction, file-level invalidation and selective revalidation. Keep the fact renderer identical in the last three runs. Measure time across repeated tasks including verification, and include indexing and retries in total costs. Use actual provider usage to separate cached and uncached tokens. Stale reuse is the fraction of answered post-edit tasks that use outdated information. Report abstentions separately. See the [synthetic Rust replay](benchmarks/migration.md). Real agent trials remain pending.

## M4 application measurements

The [release report](benchmarks/m4-results.md) compares fresh full observation, persistent full observation and scoped persistence under equivalent supported fact queries. It records deterministic edits, repeated trials, failures, independent evidence checks and limitations. The [consistency model](m4-consistency-model.md) documents where these policies differ. Agent token, task cost and model latency remain unmeasured.

## Adaptive selection

Can a selector reduce cumulative verification costs across heterogeneous repositories at equivalent scope? Separate fixed-path changes from policy changes. Present the held-out failures alongside aggregate results. See [cost model](m4.1-cost-model.md) and [paired data](benchmarks/m4.1-results.md).

## M5 agent evaluation and M5.1–M5.3 empirical findings

The offline protocol is documented in [m5-plan.md](m5-plan.md). Subsequent local CPU experiments (`qwen2.5-coder:1.5b` Q4_K_M, `Ollama 0.40.26`, zero paid APIs) established three key preliminary findings (chronological record in [RESEARCH_HISTORY.md](RESEARCH_HISTORY.md)):

- **M5.1 (`500/500` calls, `5,992`-row sweep):** minimal inline saved `63.1%` prompt tokens vs default MCP on `S05`, and zero-LLM payload crossover occurred at `50–100` compact lines, while `1.5B` native arms stopped early (`0/12`). [m5.1-results.md](benchmarks/m5.1-results.md)
- **M5.2 (`499/500` calls):** discovered `prompt_eval_cached_count` (`35.6 ms` KV cache hit vs `4,179 ms` cold). On `200L`, `KIVE Min Inline` beat `read_file` (`-87.1%` uncached, `-85.2%` E2E) but **lost** to `locate_symbol` (`+50.8%` uncached, `+19.0%` E2E) due to 64-hex BLAKE3 digest tokenization. [m5.2-results.md](benchmarks/m5.2-results.md)
- **M5.3 (`331/500` calls):** isolated ablation showed BLAKE3 digests accounted for `47.0%` of `A_full_inline`'s token delta. Opt-in `--evidence-mode compact` beat the fair digest-free `locate_symbol` baseline on controlled `200L` (`n=5/arm`, `0` stale): **`-52.4%` logical** (`194.4` vs `408.0`), **`-47.5%` uncached** (`93.6` vs `178.4`), and **`-26.3%` mean E2E** (`2,304.0` vs `3,125.2 ms`), while preserving `op="a"` full BLAKE3 audit recovery (`3/3`). **Negative result:** `autonomous_freeform` scored `0/4` across all arms (`1.5B` tool-selection loops). [m5.3-results.md](benchmarks/m5.3-results.md)

Stronger models (`7B+` local or authorized APIs), pinned real open-source Python repositories, and billed provider costs remain **open** for M5.4. Known limitations and defects are tracked in [KNOWN_ISSUES.md](KNOWN_ISSUES.md).
