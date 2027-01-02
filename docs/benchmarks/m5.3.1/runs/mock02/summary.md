# M5 Offline Benchmark Summary (Mock Adapter Only)

> **Disclaimer:** Infrastructure validation only. Provider token counts and inference costs are `null` (`unavailable_mock_adapter`). `est_*_tokens_div4` values are rough byte/4 estimates, NOT real LLM tokens.

- Binary profile: `release` (`255670DE26690290...`)
- Tasks: `36`, Trials: `3`, Seed: `20270101`, Compact MCP: `False`

| Arm | Gen OK | Prov OK | Stale | Med e2e ms | P95 ms | Def wire B | Def model B | Resp wire B | Resp model B | Src B | Parses | Reused |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `A_native` | 1.000 | 0.000 | 0 | 2.37 | 12.60 | 373 | 373 | 188 | 188 | 19482 | 213 | 0 |
| `B_kive_fresh_scoped` | 1.000 | 0.000 | 0 | 5.28 | 12.82 | 22634 | 2888 | 3368 | 1535 | null | null | null |
| `C_kive_persistent_scoped` | 1.000 | 1.000 | 0 | 12.62 | 24.59 | 22634 | 2888 | 3507 | 1604 | null | null | null |
| `D_kive_adaptive_scoped` | 1.000 | 0.000 | 0 | 5.96 | 12.97 | 22634 | 2888 | 3386 | 1544 | null | null | null |
| `E_file_cache` | 1.000 | 0.000 | 0 | 2.16 | 10.04 | 373 | 373 | 188 | 188 | 19482 | 105 | 108 |
| `F_kive_minimal_tiered` | 1.000 | 0.000 | 0 | 10.30 | 19.81 | 1130 | 966 | 1235 | 978 | null | null | null |

## Paired Comparisons (task-clustered bootstrap 95% CI)

- `B_kive_fresh_scoped_minus_A_native` (`clusters=36`): e2e diff `2.236` ms CI `(0.7457, 3.3308)`; src bytes diff `151.4` CI `(73.8529, 268.8529)`; parses diff `0.294` CI `(0.0588, 0.6176)`
- `C_kive_persistent_scoped_minus_A_native` (`clusters=36`): e2e diff `10.27` ms CI `(8.1426, 11.9024)`; src bytes diff `151.4` CI `(73.6765, 265.8235)`; parses diff `-0.824` CI `(-1.5588, -0.2353)`
- `D_kive_adaptive_scoped_minus_A_native` (`clusters=36`): e2e diff `3.177` ms CI `(1.6246, 4.3726)`; src bytes diff `151.4` CI `(74.1176, 269.0882)`; parses diff `0.294` CI `(0.0588, 0.6176)`
- `F_kive_minimal_tiered_minus_A_native` (`clusters=36`): e2e diff `6.99` ms CI `(5.368, 8.4009)`; src bytes diff `None` CI `None`; parses diff `None` CI `None`
- `F_kive_minimal_tiered_minus_C_kive_persistent_scoped` (`clusters=36`): e2e diff `-3.28` ms CI `(-4.8677, -1.6674)`; src bytes diff `None` CI `None`; parses diff `None` CI `None`
- `C_kive_persistent_scoped_minus_B_kive_fresh_scoped` (`clusters=36`): e2e diff `8.034` ms CI `(6.8784, 9.159)`; src bytes diff `0.0` CI `(0.0, 0.0)`; parses diff `-1.118` CI `(-1.7941, -0.6176)`
- `D_kive_adaptive_scoped_minus_C_kive_persistent_scoped` (`clusters=36`): e2e diff `-7.094` ms CI `(-8.2963, -5.821)`; src bytes diff `0.0` CI `(0.0, 0.0)`; parses diff `1.118` CI `(0.6471, 1.8235)`
- `C_kive_persistent_scoped_minus_E_file_cache` (`clusters=36`): e2e diff `10.629` ms CI `(8.7555, 12.1499)`; src bytes diff `151.4` CI `(74.3235, 268.6765)`; parses diff `0.235` CI `(0.0, 0.5294)`
