# M5.3 — Model-Facing Context Optimization Benchmarks

Isolated suite evaluating KIVE's opt-in `--evidence-mode compact` (`[path, line]`), `--evidence-mode compact-source` (`[path, line, source]`), and `op: "a"` full audit recovery against both full-file and optimized digest-free `locate_symbol` baselines.

## Reproduction

```powershell
# 1. Build locked release binaries
cargo build --release --workspace --locked --offline

# 2. Isolated single-variable payload ablation (15 Ollama calls, ≤500 budget)
uv run --no-project --python 3.12 --with blake3==1.0.12 python benchmarks/m53/ablation.py

# 3. Zero-LLM sweep (10..5000 lines, depth 1..20, lifecycle & JSON examples)
uv run --no-project --python 3.12 --with blake3==1.0.12 python benchmarks/m53/zero_llm_sweep.py

# 4. Capped counterbalanced Ollama benchmark (shares target/m53-budget.json, ≤500 total)
uv run --no-project --python 3.12 --with blake3==1.0.12 python benchmarks/m53/ollama_bench.py

# 5. Statistical analysis and 15 minimalist white/black/dark-crimson charts
uv run --no-project --python 3.12 python benchmarks/m53/analyze.py
uv run --no-project --python 3.12 --with matplotlib --with numpy python benchmarks/m53/charts.py
```
