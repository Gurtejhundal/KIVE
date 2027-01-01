# M5.2 — Focused Token and Latency Break-Even Evaluation

Isolated 3-arm benchmark comparing an optimized native baseline (`A_native_opt` with `locate_symbol`, `search_text`, `search_files`, `read_lines`, `read_file`) against `B_kive_minimal_inline` and `C_kive_minimal_progressive` on realistic multi-module Python configs (`10..2000` lines, randomized target positions, distractors, dependency chains `1..10`, repeated sessions + restart, 7 selective revalidation edits + unsupported `getenv`, and blind NL discovery).

- All arms share identical ordinary file tools, loop detection (warn on 2nd duplicate `(action, arg)`, abort on 3rd), premature-guess scrubbing, and `num_ctx=8192` local Ollama settings (`qwen2.5-coder:1.5b`, Q4_K_M, `127.0.0.1:11439`, `OLLAMA_NO_CLOUD=1`).
- Uses its own budget ledger (`target/m52-budget.json`, max `500` calls / `90` min), preserving all M5.1 artifacts untouched.

## Reproduction

```powershell
# 1. Pre-flight check all realistic fixtures against kive-mcp (zero LLM calls)
uv run --no-project --python 3.12 --with blake3==1.0.12 python benchmarks/m52/verify_fixtures.py

# 2. Run capped, resumable 3-arm M5.2 Ollama experiment + prompt-cache probe
uv run --no-project --python 3.12 --with blake3==1.0.12 python benchmarks/m52/runner.py --out target/m52-pilot --budget-file target/m52-budget.json --max-calls 500 --max-minutes 90 --num-ctx 8192

# 3. Statistical analysis & break-even summary
uv run --no-project --python 3.12 python benchmarks/m52/analyze.py --results target/m52-pilot/results.jsonl --out target/m52-analysis.json

# 4. Generate 10 minimalist white/black/dark-crimson charts + chart_data.json
uv run --no-project --python 3.12 --with matplotlib --with numpy python benchmarks/m52/charts.py --analysis target/m52-analysis.json --out docs/benchmarks/charts/m5.2
```
