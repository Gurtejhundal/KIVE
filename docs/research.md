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
