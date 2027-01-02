# M5.4 Live Evaluation Summary

Model: `qwen2.5-coder:3b` (`f72c60cabf6237b0...`) | Ollama `0.40.26` | Calls: **221/400** | Live time: **585.8s / 3600s**

## Track 1 — Real Unmodified Repositories (Autonomous, 8 Pinned Repos)

| Arm | N | Ans OK | File OK | KIVE Abstained | Fallback Used | Loops | Mean Calls | Mean Uncached Tok | Mean E2E ms |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `B_native_opt` | 8 | 0 | 8 | 0 | 0 | 0 | 1.0 | 149.625 | 4870.875 |
| `C_kive_fresh` | 8 | 0 | 8 | 0 | 0 | 0 | 1.0 | 171.625 | 5134.75 |

## Track 1 (Tool-First) — Real Unmodified Repositories (8 Pinned Repos)

| Arm | N | Ans OK | File OK | KIVE Abstained | Fallback Used | Loops | Mean Calls | Mean Uncached Tok | Mean E2E ms |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `B_native_opt` | 8 | 0 | 8 | 0 | 0 | 0 | 2.875 | 208.0 | 8925.625 |
| `C_kive_fresh` | 8 | 0 | 8 | 1 | 7 | 0 | 3.0 | 227.5 | 7322.375 |

## Track 2 — Derived Flat-Config Overlay (Controlled)

| Bucket \| Arm | N | LLM Ans OK | LLM Ev OK | False+ | LLM Stale | KIVE Tool OK | Mean Calls | Logical Tok | Uncached Tok | Engine ms | E2E ms |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `1200L_lifecycle|B_native_opt` | 3 | 0 | 0 | 3 | 0/0 | 0 | 2.0 | 478.0 | 249.0 | 5.352 | 7099.333 |
| `1200L_lifecycle|C_kive_fresh` | 3 | 3 | 3 | 0 | 0/0 | 3 | 1.0 | 207.667 | 207.667 | 8.115 | 5401.333 |
| `1200L_lifecycle|D_kive_persistent` | 3 | 3 | 3 | 0 | 0/0 | 3 | 1.0 | 209.333 | 209.333 | 22.073 | 5604.333 |
| `1200L_lifecycle|F_kive_tiered` | 3 | 3 | 3 | 0 | 0/0 | 3 | 1.0 | 209.333 | 209.333 | 7.585 | 5432.333 |
| `cold|A_native_full` | 1 | 0 | 0 | 1 | 0/0 | 0 | 2.0 | 2950.0 | 2768.0 | 1.021 | 31562.0 |
| `cold|B_native_opt` | 4 | 0 | 0 | 4 | 0/0 | 0 | 2.0 | 478.0 | 249.0 | 1.43 | 7741.75 |
| `cold|C_kive_fresh` | 4 | 4 | 4 | 0 | 0/0 | 4 | 1.0 | 208.5 | 208.5 | 2.63 | 5679.5 |
| `cold|D_kive_persistent` | 4 | 4 | 4 | 0 | 0/0 | 4 | 1.0 | 208.75 | 208.75 | 12.119 | 5726.5 |
| `cold|E_kive_memory` | 1 | 1 | 1 | 0 | 0/0 | 1 | 1.0 | 208.0 | 208.0 | 2.749 | 6140.0 |
| `cold|F_kive_tiered` | 1 | 1 | 1 | 0 | 0/0 | 1 | 1.0 | 209.0 | 209.0 | 2.944 | 6516.0 |
| `warm_200L_lifecycle|B_native_opt` | 4 | 0 | 0 | 4 | 0/0 | 0 | 2.0 | 477.0 | 67.75 | 1.09 | 4746.0 |
| `warm_200L_lifecycle|C_kive_fresh` | 4 | 4 | 4 | 0 | 0/0 | 4 | 1.0 | 207.0 | 36.75 | 2.962 | 2839.75 |
| `warm_200L_lifecycle|D_kive_persistent` | 4 | 4 | 4 | 0 | 0/0 | 4 | 1.0 | 207.25 | 37.25 | 5.945 | 2582.0 |
| `warm_200L_lifecycle|E_kive_memory` | 4 | 4 | 4 | 0 | 0/0 | 4 | 1.0 | 207.25 | 37.25 | 2.454 | 2648.25 |
| `warm_200L_lifecycle|F_kive_tiered` | 4 | 4 | 4 | 0 | 0/0 | 4 | 1.0 | 207.25 | 37.25 | 2.785 | 2609.25 |

## Track 2 — Derived Flat-Config Overlay (Autonomous)

| Arm | N | LLM Ans OK | LLM Ev OK | Loops | Mean Calls | Mean Uncached Tok | Mean E2E ms |
|---|---:|---:|---:|---:|---:|---:|---:|
| `B_native_opt` | 6 | 0 | 0 | 0 | 5.0 | 205.0 | 4945.333 |
| `C_kive_fresh` | 6 | 0 | 0 | 0 | 5.0 | 211.0 | 4859.333 |
| `D_kive_persistent` | 6 | 0 | 0 | 0 | 5.0 | 211.0 | 4898.5 |

## Failure Classification

{
  "t1_wrong_answer": 16,
  "t2a_no_final_json_or_max_turns": 18,
  "t2c_wrong_answer": 12
}
