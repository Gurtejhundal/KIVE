# M5.1 — Controlled Real AI-Agent Evaluation and Break-Even Analysis

Isolated benchmark suite comparing eight architectures across controlled real local Ollama inference (`qwen2.5-coder:1.5b`, Q4_K_M, `OLLAMA_NO_CLOUD=1`, loopback `127.0.0.1:11439`) and zero-LLM deterministic engine sweeps.

## Architectures

| Arm | Interface | Strategy | Single-variable isolation |
|---|---|---|---|
| `A_native` | `search_files`, `read_file` | None | Baseline raw file access |
| `B_file_cache` | `search_files`, `read_file` | BLAKE3 file cache | File-level caching vs `A_native` |
| `C_kive_fresh` | Default MCP (`--scoped`) | `fresh` | KIVE retrieval/verification vs `A_native` |
| `D_kive_persistent` | Default MCP (`--scoped`) | `persistent` (SQLite) | L2 persistence vs `C_kive_fresh` |
| `E_kive_memory` | Default MCP (`--scoped`) | `memory` (L1) | L1 in-process cache vs `C_kive_fresh` / `D_kive_persistent` |
| `F_kive_minimal_tiered` | Minimal MCP (`--scoped --minimal`, `e: true`) | `tiered` | Minimal MCP + tiered (matches prior pilot arm `F`) |
| `G_kive_minimal_inline` | Minimal MCP (`--scoped --minimal`, `e: true`) | `fresh` | `fresh` vs `tiered` under minimal inline |
| `H_kive_minimal_progressive` | Minimal MCP (`--scoped --minimal`, `op=f` then `op=e`) | `tiered` | Progressive vs inline evidence under identical `tiered` |

All KIVE arms retain fallback `search_files` and `read_file` tools. Premature numerical guesses in unused tool-call `value` fields are scrubbed uniformly to `null` in assistant history across all arms (raw outputs are preserved in `trace`).

## Reproduction

Requires `target/release/kive-mcp` (locked release build) and the local portable Ollama runtime under `target/ollama-local/` with `qwen2.5-coder:1.5b` (digest `d7372fd828518a4d38b1eb196c673c31a85f2ed302b3d1e406c4c2d1b64a0668`). No weights are downloaded automatically and no cloud/paid APIs are called.

```powershell
# 1. Zero-LLM deterministic staged engine sweep (10..10000 files, 10..10000 lines, depth 1..20, repeats 1..100, mod freq 0..100%)
uv run --no-project --python 3.12 --with blake3==1.0.12 python benchmarks/m51/engine_sweep.py --out target/m51-engine-sweep

# 2. Resumable, budget-capped local Ollama pilot (500 cumulative calls / 60 min cap, incl. prior-pilot reproduction)
uv run --no-project --python 3.12 --with blake3==1.0.12 python benchmarks/m51/runner.py --out target/m51-pilot --budget-file target/m51-budget.json --max-calls 500 --max-minutes 60

# 3. Statistical analysis & break-even summary
uv run --no-project --python 3.12 python benchmarks/m51/analyze.py --out target/m51-analysis.json

# 4. Minimalist white / black / dark-crimson charts
uv run --no-project --python 3.12 --with matplotlib --with numpy python benchmarks/m51/charts.py --analysis target/m51-analysis.json --out docs/benchmarks/charts/m5.1
```

## Notes on Accounting

- Unavailable provider/system fields (`cached_prompt_tokens`, `uncached_input_tokens`, `ttft_ms`, `peak_rss_bytes`, `cpu_percent`, `inference_cost_usd`) are recorded as `null`, never `0` or `bytes / 4`.
- Free local CPU inference does not establish monetary cost savings.
- Engine sweep byte counts are measured transport/payload bytes, not model token counts.
- `matrix_full.json` defines the larger staged matrix prepared for future authorized execution (not executed here).
