# M5.4 Offline Evaluation Preparation

**Status:** Offline preparation and mock-adapter validation only. **Zero** model downloads, **zero** live LLM inference calls, and **zero** paid API calls occur in this directory.

See [docs/m5.4-protocol.md](../../docs/m5.4-protocol.md) for the complete pre-registered experimental protocol, hardware inspection, model recommendations, time/memory/cost budget, and readiness verdict.

## Files

- `repos.json` — 8 pinned open-source Python repositories (`bottlepy/bottle`, `benjaminp/six`, `pytest-dev/iniconfig`, `hukkin/tomli`, `pallets/itsdangerous`, `theskumar/python-dotenv`, `psf/requests`, `pallets/click`) with exact 40-char SHAs, SPDX licenses, sizes, layouts, and honest compatibility notes (separating `real_unmodified` Unknown/hint evaluation from `derived_flat_config_overlay`).
- `oracle.py` — independent Python AST + `tokenize` + `blake3` correctness oracle (never imports `kive-core`, never executes/imports target Python). Covers all 10 lifecycle scenarios (constants, imports, arithmetic, dependency change, equal-value rewrite, unrelated edit, delete, restore, unsupported hex/Unicode semantics, cross-session reuse).
- `cache_controls.py` — validated worker/storage cache-state receipts (`unclassified` unless reset/priming/reuse criteria actually hold), first-turn KV-credit helper, and Latin-square counterbalanced scheduling.
- `harness.py` — 6-arm comparison harness (`A_native_full`, `B_native_opt`, `C_kive_fresh`, `D_kive_persistent`, `E_kive_memory`, `F_kive_tiered`) with a hard `LiveExecutionBlocked` guard for any non-mock provider or download flag. Keeps all LLM-only token/cost/E2E metrics strictly `null` under mock runs.
- `analyze.py` — matrix integrity validator, paired seed-cluster bootstrap 95% CIs, and pre-registered acceptance-gate evaluator (`NOT_EVALUATED_MOCK_ONLY` for LLM-dependent gates on mock runs).
- `test_m54.py` — offline unit and end-to-end validation suite against the compiled release `kive-mcp`.

## Offline Reproduction

```powershell
cargo build --workspace --release --locked --offline
uv run --no-project --python 3.12 --with blake3==1.0.12 python benchmarks/m54/test_m54.py
uv run --no-project --python 3.12 --with blake3==1.0.12 python benchmarks/m54/harness.py --out target/m54-mock-demo --seeds 540101 540103 540107 --audit-every-verified
uv run --no-project --python 3.12 --with blake3==1.0.12 python benchmarks/m54/analyze.py target/m54-mock-demo
```

Write all outputs strictly under `target/`. Do **not** run live inference until owner authorization locks model digest, cache-reset workflow, budget, and output directory.
