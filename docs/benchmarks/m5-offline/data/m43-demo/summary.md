# M5 Offline Benchmark Summary (Mock Adapter Only)

> **Disclaimer:** Infrastructure validation only. Provider token counts and inference costs are `null` (`unavailable_mock_adapter`). `est_*_tokens_div4` values are rough byte/4 estimates, NOT real LLM tokens.

- Binary profile: `release` (`BCE0587E95B27B3C...`)
- Tasks: `36`, Trials: `3`, Seed: `20270101`, Compact MCP: `False`

| Arm | Gen OK | Prov OK | Stale | Med e2e ms | P95 ms | Def wire B | Def model B | Resp wire B | Resp model B | Src B | Parses | Reused |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `A_native` | 1.000 | 0.000 | 0 | 0.65 | 1.89 | 373 | 373 | 6582 | 6582 | 17736 | 213 | 0 |
| `B_kive_fresh_scoped` | 1.000 | 1.000 | 0 | 2.39 | 3.95 | 22634 | 2888 | 3368 | 1535 | null | null | null |
| `C_kive_persistent_scoped` | 1.000 | 1.000 | 0 | 8.15 | 23.20 | 22634 | 2888 | 3507 | 1604 | null | null | null |
| `D_kive_adaptive_scoped` | 1.000 | 1.000 | 0 | 2.35 | 4.68 | 22634 | 2888 | 3386 | 1544 | null | null | null |
| `E_file_cache` | 1.000 | 0.000 | 0 | 0.62 | 1.38 | 373 | 373 | 6582 | 6582 | 17736 | 108 | 105 |
| `F_kive_minimal_tiered` | 1.000 | 1.000 | 0 | 4.05 | 6.71 | 1049 | 885 | 1199 | 942 | null | null | null |

## Paired Comparisons (task-clustered bootstrap 95% CI)

- `B_kive_fresh_scoped_minus_A_native` (`clusters=36`): e2e diff `1.288` ms CI `(0.134, 1.9299)`; src bytes diff `168.5` CI `(84.0882, 285.2647)`; parses diff `0.294` CI `(0.0588, 0.6176)`
- `C_kive_persistent_scoped_minus_A_native` (`clusters=36`): e2e diff `8.176` ms CI `(6.1034, 9.9827)`; src bytes diff `168.5` CI `(84.0, 282.1471)`; parses diff `-0.824` CI `(-1.5588, -0.2353)`
- `D_kive_adaptive_scoped_minus_A_native` (`clusters=36`): e2e diff `1.337` ms CI `(0.0695, 2.0909)`; src bytes diff `168.5` CI `(85.4118, 286.7647)`; parses diff `0.294` CI `(0.0588, 0.6176)`
- `F_kive_minimal_tiered_minus_A_native` (`clusters=36`): e2e diff `2.824` ms CI `(1.6664, 3.5878)`; src bytes diff `None` CI `None`; parses diff `None` CI `None`
- `F_kive_minimal_tiered_minus_C_kive_persistent_scoped` (`clusters=36`): e2e diff `-5.351` ms CI `(-6.9223, -3.7931)`; src bytes diff `None` CI `None`; parses diff `None` CI `None`
- `C_kive_persistent_scoped_minus_B_kive_fresh_scoped` (`clusters=36`): e2e diff `6.887` ms CI `(5.5268, 8.3272)`; src bytes diff `0.0` CI `(0.0, 0.0)`; parses diff `-1.118` CI `(-1.7941, -0.6176)`
- `D_kive_adaptive_scoped_minus_C_kive_persistent_scoped` (`clusters=36`): e2e diff `-6.838` ms CI `(-8.3354, -5.454)`; src bytes diff `0.0` CI `(0.0, 0.0)`; parses diff `1.118` CI `(0.6471, 1.8235)`
- `C_kive_persistent_scoped_minus_E_file_cache` (`clusters=36`): e2e diff `8.293` ms CI `(6.4045, 10.1325)`; src bytes diff `168.5` CI `(86.3529, 282.0882)`; parses diff `0.206` CI `(-0.0294, 0.5)`
