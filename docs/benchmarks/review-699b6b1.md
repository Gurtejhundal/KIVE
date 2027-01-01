# Independent review rerun of 699b6b1

Measured on Windows 11 build 26300, 16 logical CPUs, Rust 1.101.0, locked release workspace, Python 3.12. The [old M4.3 report](m4.3-results.md) remains a historical record. Use the data below for the corrected protocol. The host also handled other work during these runs. Timings describe this run only.

## What changed

The old native simulation counted an evidence object constructed by the grader after reading source. Repeated dependencies amplified this object even when the same file was read once. The earlier Windows M4.3 demo averaged **6,581.7 bytes** for native responses. The corrected mean was **187.5 bytes** for compact JSON containing search hits, file contents or a missing-file error. This is a change in accounting. There is no corresponding speedup or token-saving claim. The independent Linux review reported about 184 bytes. The Windows checkout includes different source byte lengths.

Raw MCP frames include JSON-RPC and, in some profiles, both structured and text outputs. Simulated native tools have no transport framing. The response column below counts one model-facing payload per tool call and sums calls per task, including progressive evidence. It excludes requests, schemas, instructions and conversation history. Neither these sizes nor byte/4 estimates establish model usage. The file cache reuses parsed trees after checking live bytes, so its modeled file traffic matches native.

## M4.3

[Suite data](review-699b6b1/m43.json) · [Held-out observations](review-699b6b1/heldout.csv) · [Warm queries](review-699b6b1/breakeven.csv)

No stale answers in 960 held-out queries across seeds 741293 and 319547. Total milliseconds over 240 queries per strategy were 815.62 fresh, 1,306.25 persistent, 501.23 memory and 621.74 tiered. These strategies have different durability guarantees. Defaults remain unchanged.

For the TTL query, minimal discovery was 739 bytes on the wire. The random 128-bit reference increased the minimal fact payload from 45 to 76 bytes. Fetching evidence separately brought the two payloads to 885 bytes combined. Inline evidence took 809 bytes in one call. The reference expires at eviction or restart and the server still revalidates live evidence. The SQLite format and verification policy are unchanged.

## M5 offline

[Configuration](review-699b6b1/meta.json) · [Raw observations](review-699b6b1/raw.jsonl) · [Analysis and paired comparisons](review-699b6b1/summary.json)

Seed 20270101, 36 tasks, three trials, six arms, 648 observations. Every arm passed 102/102 general checks. Zero stale answers, errors or timeouts. Each provenance denominator is six. Missing graph capabilities score as unsuccessful provenance retrieval. A symbol-only response used to receive full credit. T31 now requires clean change information and the exact transitive dependents. T32 requires the changed flag and direct input. Candidate data cannot substantiate a verified value.

| Offline arm | Provenance | Mean response bytes | Median ms | p95 ms |
|---|---:|---:|---:|---:|
| Native | 0/6 | 187.5 | 0.49 | 1.42 |
| Fresh scoped | 0/6 | 1535.3 | 1.89 | 3.03 |
| Persistent scoped | 6/6 | 1605.3 | 6.12 | 10.35 |
| Adaptive scoped | 0/6 | 1543.5 | 2.13 | 3.40 |
| File cache | 0/6 | 187.5 | 0.46 | 1.19 |
| Minimal tiered | 0/6 | 978.4 | 3.49 | 5.03 |

The mock times include Python orchestration and omit startup and seed work for successful requests. All provider metrics remain null. The fixtures exercise a restricted Python subset and two live observations cannot guarantee an atomic filesystem snapshot.

The separate resumable mock uses a different arm list. A 500-attempt cap wrote 500 rows, then zero on resume with the same cap. The small safety run raised the cap after four attempts, skipped four and wrote eight more. Use one writer per directory. A manifest binds inputs, binary, sources and fixtures. The accounting covers recorded attempts only. A crash before a row is flushed, retries and live model spending need separate handling before any paid use.

## Reproduction

Run the [locked checks](../../CONTRIBUTING.md) and [MCP checks](../../tests/mcp/README.md) first. Windows passed 58 Rust tests including the doctest. Both 100-edit replays at seed 5368945 returned 60 verified and 40 Unknown. The two SDK modes, four independent wire modes, demo, adaptive client, eight regressions, budget tests, formatting, Clippy with warnings denied, release build and 128-package license check passed.

Use fresh directories for the two suites and reuse the last directory only for the resume check. Python needs the versions pinned in the CI workflow.

```sh
python benchmarks/m5/test_review.py
python benchmarks/m5/test_budget_safety.py
python benchmarks/m43_bench.py --out target/replay-m43
python benchmarks/m5/runner.py --out target/replay-m5 --trials 3
python benchmarks/m5/analyze.py target/replay-m5
python benchmarks/m5/experiment.py --config benchmarks/m5/config.example.json --execute-mock --out target/replay-limit
python benchmarks/m5/experiment.py --config benchmarks/m5/config.example.json --execute-mock --out target/replay-limit
```
