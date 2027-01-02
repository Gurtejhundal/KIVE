# M5.3.1 reproduction

The [corrective report](../../docs/benchmarks/m5.3.1/README.md) links the original takeover audit, immutable historical reclassification and new measurements. Historical M5.3 commands live at `e6105ab`. Keep the source checkout, build and every measurement directory separate from target fixtures.

## Offline commands

Use stable Rust, a populated locked Cargo cache, Python 3.12 and `blake3==1.0.12`. Run from the repository root with Python assertions enabled. Supply fresh output directories each time, or omit `--out` for automatic unique M5.3.1 paths.

```sh
cargo build --workspace --release --locked --offline
python benchmarks/m53/test_corrections.py
python benchmarks/m53/mixed_edits.py --out target/m531/mixed
python benchmarks/m53/zero_llm_sweep.py --out target/m531/zero
python benchmarks/m53/reanalyze.py --out target/m531/regrade
python benchmarks/m53/attribution.py --out target/m531/attribution
python benchmarks/m53/paired.py target/m531/attribution
```

For the migration demonstration append `--legacy-binary PATH` to the mixed command, pointing to a trusted separate release build of `kive-mcp` at `e6105ab`. The script uses only a disposable synthetic workspace. The integration test also exercises a mislabeled scope with a poisoned value without requiring that executable. Smoke runs accept `--smoke` on the mixed and attribution scripts. Set `KIVE_TEST_CHARTS=1` with Matplotlib and NumPy installed to render the 15 chart pairs in a temporary directory during the scripted test. Stub outputs have no empirical interpretation.

Each run records an independent ID, UTC time, inputs, source and binary hashes, platform and Git state when available. A source export reports unknown Git identity. Inspect the raw JSONL before the summaries. Each row of mixed `checks.jsonl` gives strategy, scoped flag, seed, step, case, expected value and whether a verified response passed all assertions. The six-arm renderer excludes references and diagnostics to compare payloads at a fixed contract. The separate minimal sweep includes real handles. `paired.py` reports whole-history engine-time differences against C with resampling by seed within each size.

## Future inference protocol

No inference is needed for the commands above. The historical model configuration is a reference only. Before any authorized study freeze the model digest, quantization, runtime build, prompt templates, limits, fixtures, repository licenses, independent answers, cache controls and stopping rule. Measure retrieval and autonomous task completion separately. Keep model tool menus, permitted capabilities and evidence requirements explicit.

1. Cross a reset model worker and a deliberately primed model worker with independent knowledge states. Use fresh workspace copies and empty DB paths, same-process repeats, a new MCP process on a recorded existing DB, and a new process with a different workspace and empty DB. Hold source content constant within a block. Include dependency edits, equal-value changes, removal and restoration in matched histories. A file on disk alone does not establish a hit. Require observed hit, reuse or parse counters. Distinguish process, DB, model weights and OS page cache.
2. For a cold-prefix candidate isolate the worker and slot, validate reset with a sacrificial probe on a separate matched worker, start a new worker and require zero credited first-turn tokens. Record load duration separately. A nonce, zero credit alone and an MCP restart cannot prove cold state. For a warm-prefix candidate prime that arm with an identical prefix on its own slot, count that call and require a measured positive first-turn credit. Report inconsistent or missing telemetry as unclassified. Never discard a failed task to improve cost.
3. Rotate arm order across independent fixture seeds within each cache cell. Randomize cells using a recorded seed, keep history order causal, give no arm the expected answer, match prompt information, and account for marker token length. Separate setup, task and cleanup, first-turn credit and subsequent within-task credit. Publish logical input, uncached input, output, model calls, cost if billed, accuracy, coverage and conditional stale rates. Use paired history totals and sample independent repositories for external inference.
4. Current `ollama_bench.py` randomizes order and records first-turn telemetry. It does not orchestrate validated worker resets. Its labels are initial, repeat, edit and restart. The stronger factorial design above remains prospective. Raw responses in this runner are intended only for generated public fixtures. Review redaction and data permissions before broader use.

After separate authorization, the two model scripts accept `--run-id ID` in sequence, ablation then benchmark. Their parent `target/m531/model-ID` owns one 500-chat, 90-minute ledger and a writer lock. A preflight verifies the installed digest and records runtime metadata. Stages are exclusive. Preserve incomplete attempts and investigate a leftover lock before any new work. A new ID is a new experiment and requires its own budget approval. Never reset a cap by relabeling a retry.

For a completed corrected run, `analyze.py MODEL_DIR/ollama` validates the full schedule and accounting. `charts.py MODEL_DIR ZERO_DIR NEW_CHART_DIR` creates new chart files. Both refuse to overwrite. Historical tables have a different schema. Use `reanalyze.py` on those original data.
