# Research plan

**Question** — Across repeated tasks on changing repositories, when does selective revalidation reduce total cost per correct task without increasing stale answers?

## Strongest counterexample to novelty

[True Memory Fragments](https://github.com/kyle641320/true-memory-fragments/blob/v0.1.0rc18/docs/releases/0.1.0rc18.md) already describes the unchanged-function, changed-constant case. [Limpet](https://github.com/KSym04/limpet) tracks source anchors. [Loom](https://github.com/ClickHouse/loom/blob/main/docs/use-cases/memory-linked-to-code.md) links code and memory. Basic stale detection is insufficient as a novelty claim.

Investigate automatic recomputation of precisely scoped answers, propagation that stops at equal values while evidence stays current, and the cost of selecting facts versus exact source. Check whether other work already provides each mechanism. Study incremental build systems and materialized views as well as coding agents. Treat novelty as unresolved.

## Comparison arms

| Arm | Retrieval | Reuse |
|---|---|---|
| A | Ordinary search and whole-file reads | None beyond native agent cache |
| B | Selected source and compact verified facts | Fresh evaluation |
| C | Same output as B | File-level invalidation |
| D | Same output as B | Claim-level revalidation |

Compare B with A for retrieval, D with C for granularity and D with B for persistence. Use identical answer rendering for B–D. If prompts are identical, caching alone cannot explain a token difference. Run a separate comparison against an existing tool where the task is genuinely supported.

Start with reproducible offline edits, then use held-out repository histories. In later model experiments hold model, tools, task order within a history and budgets fixed. Randomize arm order across trials. Use independent test oracles. Record cost of setup, indexing and all failed attempts. Measure actual cached and uncached input tokens, output tokens, elapsed time, coverage, stale answers, correct tasks and fallback reads. Report cost per correct task and the session where cumulative savings first exceed setup costs. A run with no correct tasks has undefined cost per correct task.

## Reading list for the paper

- [Semantic file systems for AIOS](https://arxiv.org/abs/2410.11843) for semantic file access.
- [Whole-file selection versus compression](https://arxiv.org/abs/2610.21073) for a strong retrieval baseline.
- [Context costs under prefix caching](https://arxiv.org/abs/2611.22238) for cost accounting.

Verify publication status and read full methods before citing results. Credit reused software separately from the research contribution. This plan reports no measured savings or claim of publishability.

## M4 offline protocol

Keep the three [M4 engine configurations](../docs/benchmarks/m4-results.md) separate from the agent arms above. Rotate configuration order, exclude labeled warm-ups and seeding from mixed-edit totals, preserve raw rows and record abstentions and setup costs separately. Verify returned spans, bytes, digests and expected values before comparing times. Record directory, metadata and CPU costs alongside logical reads. Client process timings and live stdio round trips answer different questions. No physical disk or token inference follows from those counts.

## M4.1 paired comparisons

For each immutable-between-calls step, randomize arm order within a fixed scope, isolate databases and check independent fixture expectations plus full result parity. Preserve raw rows, warm-up labels, seed, order, failures and transition costs. Compute the per-step minimum of the two measured fixed arms only after recording auto. Report slower choices, actual wall regret, cumulative time, median gaps by held-out group, tails, switching, setup and abstentions. The oracle cannot account for a different cache history and benefits from timing noise. [M4.1 results](../docs/benchmarks/m4.1-results.md) document those limits. Keep agent evaluation separate.
