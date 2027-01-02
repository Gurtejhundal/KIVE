# M5 Offline Benchmark Summary (Mock Adapter Only)

> **Disclaimer:** Infrastructure validation only. Provider token counts and inference costs are `null` (`unavailable_mock_adapter`). These numbers do NOT establish real AI-agent performance.

- Binary profile: `release` (`7A2A27356C7A5A7D...`)
- Tasks: `36`, Trials: `3`, Seed: `20270101`, Compact MCP: `False`

| Arm | Correct | Evid. OK | Stale | Abstain | Med e2e ms | Tool def B | Tool resp B | Src bytes | Parses | Reused |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `A_native` | 0.944 | 0.944 | 0 | 0.306 | 0.59 | 373 | 6582 | 184929 | 3345 | 0 |
| `B_kive_fresh_scoped` | 1.000 | 1.000 | 0 | 0.250 | 1.53 | 22454 | 3368 | 34920 | 243 | 0 |
| `C_kive_persistent_scoped` | 1.000 | 1.000 | 0 | 0.250 | 6.01 | 22454 | 3507 | 34920 | 129 | 264 |
| `D_kive_adaptive_scoped` | 1.000 | 1.000 | 0 | 0.250 | 1.55 | 22454 | 3386 | 34920 | 243 | 0 |
| `E_file_cache` | 0.944 | 0.944 | 0 | 0.306 | 0.56 | 373 | 6582 | 184929 | 108 | 3237 |

## Paired Comparisons (bootstrap 95% CI)

- `B_kive_fresh_scoped_minus_A_native` (`n=108`): e2e diff `-3.879` ms CI `(-10.3269, 0.9833)`; src bytes diff `-1389.0` CI `(-3301.0278, 43.1296)`; parses diff `-28.722` CI `(-66.1759, -0.6667)`
- `C_kive_persistent_scoped_minus_A_native` (`n=108`): e2e diff `0.588` ms CI `(-5.945, 5.5222)`; src bytes diff `-1389.0` CI `(-3293.963, 42.9815)`; parses diff `-29.778` CI `(-67.4907, -1.4074)`
- `D_kive_adaptive_scoped_minus_A_native` (`n=108`): e2e diff `-3.792` ms CI `(-10.237, 1.0659)`; src bytes diff `-1389.0` CI `(-3292.8704, 41.6389)`; parses diff `-28.722` CI `(-66.1852, -0.6667)`
- `C_kive_persistent_scoped_minus_B_kive_fresh_scoped` (`n=108`): e2e diff `4.467` ms CI `(4.0657, 4.8542)`; src bytes diff `0.0` CI `(0.0, 0.0)`; parses diff `-1.056` CI `(-1.4167, -0.7778)`
- `D_kive_adaptive_scoped_minus_C_kive_persistent_scoped` (`n=108`): e2e diff `-4.38` ms CI `(-4.7953, -3.9598)`; src bytes diff `0.0` CI `(0.0, 0.0)`; parses diff `1.056` CI `(0.7685, 1.4074)`
- `C_kive_persistent_scoped_minus_E_file_cache` (`n=108`): e2e diff `1.34` ms CI `(-4.1948, 5.5883)`; src bytes diff `-1389.0` CI `(-3292.2685, 41.7778)`; parses diff `0.194` CI `(0.0556, 0.3519)`
