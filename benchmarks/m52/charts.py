"""Generate 10 minimalist white/black/dark-crimson research charts for M5.2.

Clearly separates:
- Real Ollama measurements (Run 1: 120 rows, Run 2: 32 rows, 200L probe: 4 rows,
  cache probe: 4 calls)
- Zero-LLM deterministic realistic sweeps (10..2000 lines, depth 1..10)
Saves exact underlying plot arrays to `chart_data.json`.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[2]
WHITE = "#FFFFFF"
BLACK = "#111111"
DARK_GRAY = "#444444"
GRAY = "#888888"
LIGHT_GRAY = "#E2E2E2"
CRIMSON = "#800D30"
CRIMSON_SOFT = "#B84A69"


def _style() -> None:
    plt.rcParams.update({
        "figure.facecolor": WHITE,
        "axes.facecolor": WHITE,
        "axes.edgecolor": BLACK,
        "axes.linewidth": 0.9,
        "axes.labelcolor": BLACK,
        "axes.titlecolor": BLACK,
        "axes.grid": True,
        "grid.color": LIGHT_GRAY,
        "grid.linewidth": 0.6,
        "xtick.color": BLACK,
        "ytick.color": BLACK,
        "text.color": BLACK,
        "font.family": "DejaVu Sans",
        "font.size": 9.3,
        "legend.frameon": True,
        "legend.facecolor": WHITE,
        "legend.edgecolor": LIGHT_GRAY,
        "axes.spines.top": False,
        "axes.spines.right": False,
    })


def _save(fig: plt.Figure, out_dir: Path, name: str) -> None:
    fig.tight_layout()
    fig.savefig(out_dir / f"{name}.png", dpi=180, facecolor=WHITE)
    fig.savefig(out_dir / f"{name}.svg", facecolor=WHITE)
    plt.close(fig)


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--analysis", type=Path, default=REPO_ROOT / "target" / "m52-analysis.json")
    p.add_argument("--sweep", type=Path, default=REPO_ROOT / "target" / "m52-realistic-sweep.json")
    p.add_argument("--probe", type=Path, default=REPO_ROOT / "target" / "m52-probe200" / "results.json")
    p.add_argument("--cache-probe", type=Path, default=REPO_ROOT / "target" / "m52-pilot" / "cache_probe.json")
    p.add_argument("--targeted", type=Path, default=REPO_ROOT / "target" / "m52-targeted" / "results.jsonl")
    p.add_argument("--out", type=Path, default=REPO_ROOT / "docs" / "benchmarks" / "charts" / "m5.2")
    args = p.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    _style()

    a = json.loads(args.analysis.read_text(encoding="utf-8"))
    sw = json.loads(args.sweep.read_text(encoding="utf-8"))
    probe = json.loads(args.probe.read_text(encoding="utf-8"))
    cprobe = json.loads(args.cache_probe.read_text(encoding="utf-8"))
    targeted_rows = [json.loads(l) for l in args.targeted.read_text(encoding="utf-8").splitlines() if l.strip()]

    chart_data: dict[str, object] = {}
    sizes = sw["sizes"]
    xs = [r["lines"] for r in sizes]

    # 1. Payload bytes vs source lines (zero-LLM realistic sweep)
    fig, ax = plt.subplots(figsize=(8.2, 4.3))
    series = [
        ("full_file_bytes", "Native Full File (cap 32KB)", BLACK, "-", "o"),
        ("locate_symbol_bytes", "Native Locate Symbol", DARK_GRAY, "--", "s"),
        ("kive_inline_ev_bytes", "KIVE Min Inline (ev)", CRIMSON, "-", "^"),
        ("kive_prog_ev_bytes", "KIVE Min Prog (op=f+e)", CRIMSON_SOFT, ":", "D"),
        ("kive_ans_only_bytes", "KIVE Answer-Only", GRAY, "-.", "v"),
    ]
    for k, lbl, col, ls, mk in series:
        ys = [r[k] for r in sizes]
        ax.plot(xs, ys, label=lbl, color=col, linestyle=ls, marker=mk, linewidth=1.9, markersize=5.5)
    ax.set_xscale("log")
    ax.set_yscale("log")
    ax.set_xticks(xs, [str(x) for x in xs])
    ax.set_xlabel("Source file length (lines, realistic config)")
    ax.set_ylabel("Model-facing response bytes (NOT tokens)")
    ax.set_title("Payload Bytes vs Source Lines (Zero-LLM Realistic Sweep)")
    ax.legend(fontsize=8)
    _save(fig, args.out, "01_prompt_tokens_vs_lines")
    chart_data["01_payload_bytes_vs_lines_zero_llm"] = sizes

    # 2. Real Ollama 200L token breakdown across all 4 arms (probe200)
    labels_p = ["Native\nFull File", "Native\nLocate Sym", "KIVE Min\nInline", "KIVE Min\nProg"]
    x_p = np.arange(len(probe))
    w = 0.27
    pt_vals = [r["prompt_tokens"] for r in probe]
    unc_vals = [r["uncached_prompt_tokens"] for r in probe]
    tot_vals = [r["total_tokens"] for r in probe]
    fig, ax = plt.subplots(figsize=(8.6, 4.4))
    ax.bar(x_p - w, pt_vals, width=w, color=GRAY, label="Logical prompt tokens")
    ax.bar(x_p, unc_vals, width=w, color=CRIMSON, label="Uncached prompt tokens")
    ax.bar(x_p + w, tot_vals, width=w, color=BLACK, label="Total tokens (incl. gen)")
    for i in range(len(probe)):
        ax.text(i - w, pt_vals[i] + 55, f"{pt_vals[i]}", ha="center", va="bottom", fontsize=7.5)
        ax.text(i, unc_vals[i] + 55, f"{unc_vals[i]}", ha="center", va="bottom", fontsize=7.5)
        ax.text(i + w, tot_vals[i] + 55, f"{tot_vals[i]}", ha="center", va="bottom", fontsize=7.5)
    ax.set_xticks(x_p, labels_p)
    ax.set_ylabel("Ollama measured tokens (num_ctx=8192)")
    ax.set_title("200-Line Realistic Fixture: Real Ollama Token Breakdown (All 4/4 Correct)")
    ax.legend(fontsize=8)
    _save(fig, args.out, "02_total_tokens_vs_lines")
    chart_data["02_probe200_real_ollama_tokens"] = probe

    # 3. Engine latency vs source lines (zero-LLM) + Ollama KV cache probe
    fig, axes = plt.subplots(1, 2, figsize=(12.0, 4.3))
    for k, lbl, col, ls, mk in [
        ("full_file_ms", "Native Full File", BLACK, "-", "o"),
        ("locate_symbol_ms", "Native Locate Sym", DARK_GRAY, "--", "s"),
        ("kive_inline_ev_ms", "KIVE Min Inline", CRIMSON, "-", "^"),
        ("kive_prog_ev_ms", "KIVE Min Prog", CRIMSON_SOFT, ":", "D"),
    ]:
        axes[0].plot(xs, [r[k] for r in sizes], label=lbl, color=col, linestyle=ls, marker=mk, linewidth=1.8, markersize=5)
    axes[0].set_xscale("log")
    axes[0].set_xticks(xs, [str(x) for x in xs])
    axes[0].set_xlabel("Source file length (lines)")
    axes[0].set_ylabel("Engine / tool wall time (ms, no LLM)")
    axes[0].set_title("Tool Latency vs Source Lines (Zero LLM)")
    axes[0].legend(fontsize=7.8)

    cp_cases = cprobe["cases"]
    cp_lbls = ["Cold A\n(609 tok)", "Repeat A\n(609 tok)", "Prefix A +\nNew Suffix", "Cold B\n(626 tok)"]
    cp_ms = [c["prompt_eval_duration_ms"] for c in cp_cases]
    cp_cols = [BLACK, CRIMSON, CRIMSON_SOFT, DARK_GRAY]
    axes[1].bar(np.arange(len(cp_ms)), cp_ms, color=cp_cols, width=0.6)
    for i, v in enumerate(cp_ms):
        axes[1].text(i, v + 90, f"{v:.0f} ms", ha="center", va="bottom", fontsize=8)
    axes[1].set_xticks(np.arange(len(cp_ms)), cp_lbls)
    axes[1].set_ylabel("prompt_eval_duration (ms)")
    axes[1].set_title("Ollama 0.40.26 KV Prefix Cache Probe (Same 609 Logical Tok)")
    _save(fig, args.out, "03_latency_vs_lines")
    chart_data["03_engine_latency_and_cache_probe"] = {"sizes": sizes, "cache_probe": cp_cases}

    # 4. Correctness across M5.2 execution regimes (honest comparison!)
    regimes = ["Run 1: Free 6-8\nTools (120 rows)", "Run 2: Canonical\n'module.NAME' (32)", "200L Controlled\nProbe (4/4)"]
    r1_acc = [
        100.0 * a["supported_overall"]["A_native_opt"]["accuracy"],
        100.0 * a["supported_overall"]["B_kive_minimal_inline"]["accuracy"],
        100.0 * a["supported_overall"]["C_kive_minimal_progressive"]["accuracy"],
    ]
    t_by = {arm: [r for r in targeted_rows if r["arm"] == arm] for arm in ("A_native_opt", "B_kive_minimal_inline", "C_kive_minimal_progressive")}
    r2_acc = [100.0 * sum(1 for r in t_by[arm] if r["task_correct"]) / max(1, len(t_by[arm])) for arm in ("A_native_opt", "B_kive_minimal_inline", "C_kive_minimal_progressive")]
    r3_acc = [100.0, 100.0, 100.0]
    fig, ax = plt.subplots(figsize=(8.6, 4.3))
    xi = np.arange(3)
    w = 0.25
    ax.bar(xi - w, [r1_acc[0], r2_acc[0], r3_acc[0]], width=w, color=BLACK, label="Native Opt")
    ax.bar(xi, [r1_acc[1], r2_acc[1], r3_acc[1]], width=w, color=CRIMSON, label="KIVE Min Inline")
    ax.bar(xi + w, [r1_acc[2], r2_acc[2], r3_acc[2]], width=w, color=CRIMSON_SOFT, label="KIVE Min Prog")
    for idx, grp in enumerate([r1_acc, r2_acc, r3_acc]):
        for j, v in enumerate(grp):
            ax.text(idx + (j - 1) * w, v + 2, f"{v:.0f}%", ha="center", va="bottom", fontsize=7.5)
    ax.set_xticks(xi, regimes)
    ax.set_ylim(0, 118)
    ax.set_ylabel("Task accuracy (%)")
    ax.set_title("Accuracy Across M5.2 Tool-Schema Regimes (Qwen2.5-Coder 1.5B)")
    ax.legend(fontsize=8)
    _save(fig, args.out, "04_correctness_vs_lines")
    chart_data["04_correctness_by_regime"] = {"run1": r1_acc, "run2": r2_acc, "probe200": r3_acc}

    # 5. Tool calls & payload bytes vs dependency depth (zero-LLM realistic sweep)
    depths = sw["depths"]
    xd = [r["depth"] for r in depths]
    fig, axes = plt.subplots(1, 2, figsize=(11.6, 4.2))
    axes[0].plot(xd, [r["locate_symbol_calls"] for r in depths], label="Native Locate Sym", color=BLACK, marker="o", linewidth=2.0)
    axes[0].plot(xd, [r["kive_inline_ev_calls"] for r in depths], label="KIVE Min Inline", color=CRIMSON, marker="s", linewidth=2.2)
    axes[0].set_xticks(xd, [str(x) for x in xd])
    axes[0].set_xlabel("Dependency chain depth (hops)")
    axes[0].set_ylabel("Required tool calls (1 LLM turn each)")
    axes[0].set_title("Tool Round-Trips vs Dependency Depth")
    axes[0].legend(fontsize=8)
    axes[1].plot(xd, [r["locate_symbol_bytes"] for r in depths], label="Native Locate Sym", color=BLACK, marker="o", linewidth=2.0)
    axes[1].plot(xd, [r["kive_inline_ev_bytes"] for r in depths], label="KIVE Min Inline (ev)", color=CRIMSON, marker="s", linewidth=2.2)
    axes[1].plot(xd, [r["kive_ans_only_bytes"] for r in depths], label="KIVE Answer-Only", color=GRAY, linestyle="--", marker="v", linewidth=1.8)
    axes[1].set_xticks(xd, [str(x) for x in xd])
    axes[1].set_xlabel("Dependency chain depth (hops)")
    axes[1].set_ylabel("Cumulative response bytes (NOT tokens)")
    axes[1].set_title("Response Bytes vs Dependency Depth")
    axes[1].legend(fontsize=8)
    _save(fig, args.out, "05_calls_vs_depth")
    chart_data["05_calls_and_bytes_vs_depth"] = depths

    # 6. Cumulative Run 1 prompt tokens across repeated session + restart (loop-aborted)
    rc = a["repeat_curve"]
    fig, ax = plt.subplots(figsize=(8.0, 4.2))
    r_lbls = ["Cold", "Warm 1", "Warm 2\n(ans-only)", "Restart"]
    xi = np.arange(len(r_lbls))
    for arm, lbl, col, ls, mk in [
        ("A_native_opt", "Native Opt (looped)", BLACK, "-", "o"),
        ("B_kive_minimal_inline", "KIVE Min Inline (looped)", CRIMSON, "-", "s"),
        ("C_kive_minimal_progressive", "KIVE Min Prog (looped)", CRIMSON_SOFT, "--", "^"),
    ]:
        ys = [x["cum_prompt_tokens"] for x in rc[arm]]
        ax.plot(xi, ys, label=lbl, color=col, linestyle=ls, marker=mk, linewidth=1.9, markersize=5.5)
    ax.set_xticks(xi, r_lbls)
    ax.set_ylabel("Cumulative logical prompt tokens")
    ax.set_title("Run 1 Repeated-Session Curve (200L, All Arms Loop-Aborted)")
    ax.legend(fontsize=8)
    _save(fig, args.out, "06_cumulative_tokens_repeats")
    chart_data["06_run1_repeat_curve"] = rc

    # 7. Evidence overhead: uncached token delta added by each tool payload (200L probe)
    fig, ax = plt.subplots(figsize=(8.4, 4.2))
    ev_items = [
        ("kive_fact\n(ans+ref, 76B)", 140 - 61, GRAY),
        ("locate_symbol\n(174B, 1 hash)", 327 - 206, DARK_GRAY),
        ("locate_symbol\n(256B, 1 hash)", 206 - 59, BLACK),
        ("kive_evidence\n(818B, 3 hashes)", 575 - 140, CRIMSON_SOFT),
        ("kive_fact inline\n(818B, 3 hashes)", 461 - 54, CRIMSON),
        ("read_file 200L\n(6,127B)", 3491 - 399, BLACK),
    ]
    y_pos = np.arange(len(ev_items))
    vals = [v for _, v, _ in ev_items]
    cols = [c for _, _, c in ev_items]
    ax.barh(y_pos, vals, color=cols, height=0.62)
    for i, v in enumerate(vals):
        ax.text(v + 40, i, f"+{v} tok", va="center", ha="left", fontsize=8)
    ax.set_yticks(y_pos, [l for l, _, _ in ev_items])
    ax.invert_yaxis()
    ax.set_xlabel("Actual prompt_eval_count increase on next turn (Qwen2.5-Coder 1.5B)")
    ax.set_title("Per-Tool Uncached Context Cost (200L Realistic Fixture)")
    ax.set_xlim(0, 3550)
    _save(fig, args.out, "07_evidence_overhead")
    chart_data["07_per_tool_token_delta"] = [{"label": l.replace("\n", " "), "tokens": v} for l, v, _ in ev_items]

    # 8. Payload break-even delta vs Full File AND vs Locate Symbol (zero-LLM realistic sweep)
    fig, axes = plt.subplots(1, 2, figsize=(12.0, 4.2))
    d_full_in = [r["kive_inline_ev_bytes"] - r["full_file_bytes"] for r in sizes]
    d_full_ans = [r["kive_ans_only_bytes"] - r["full_file_bytes"] for r in sizes]
    axes[0].plot(xs, d_full_in, label="KIVE Inline − Full File", color=CRIMSON, marker="s", linewidth=2.0)
    axes[0].plot(xs, d_full_ans, label="KIVE Ans-Only − Full File", color=BLACK, linestyle="--", marker="o", linewidth=1.8)
    axes[0].axhline(0, color=BLACK, linewidth=1.0)
    axes[0].set_xscale("log")
    axes[0].set_xticks(xs, [str(x) for x in xs])
    axes[0].set_xlabel("Source file length (lines)")
    axes[0].set_ylabel("Bytes delta (< 0 = KIVE smaller)")
    axes[0].set_title("Break-Even vs Naive Full-File Read")
    axes[0].legend(fontsize=8)

    d_loc_in = [r["kive_inline_ev_bytes"] - r["locate_symbol_bytes"] for r in sizes]
    d_loc_ans = [r["kive_ans_only_bytes"] - r["locate_symbol_bytes"] for r in sizes]
    axes[1].plot(xs, d_loc_in, label="KIVE Inline − Locate Sym", color=CRIMSON, marker="s", linewidth=2.0)
    axes[1].plot(xs, d_loc_ans, label="KIVE Ans-Only − Locate Sym", color=BLACK, linestyle="--", marker="o", linewidth=1.8)
    axes[1].axhline(0, color=BLACK, linewidth=1.0)
    axes[1].set_xscale("log")
    axes[1].set_xticks(xs, [str(x) for x in xs])
    axes[1].set_xlabel("Source file length (lines)")
    axes[1].set_ylabel("Bytes delta (< 0 = KIVE smaller)")
    axes[1].set_title("Break-Even vs Optimized Locate Symbol")
    axes[1].legend(fontsize=8)
    _save(fig, args.out, "08_breakeven_curve")
    chart_data["08_breakeven_deltas_zero_llm"] = {"lines": xs, "vs_full_inline": d_full_in, "vs_full_ans": d_full_ans, "vs_loc_inline": d_loc_in, "vs_loc_ans": d_loc_ans}

    # 9. Run 1 Outcome & Failure Classification (117 supported complete rows)
    sup = a["supported_overall"]
    metrics = [
        ("task_correct", "Correct"),
        ("stale_reuse", "Stale Reuse"),
        ("incorrect_guess", "Wrong Guess"),
        ("tool_failure", "Loop/Tool Fail"),
        ("context_overflow", "Overflow"),
    ]
    fig, ax = plt.subplots(figsize=(8.4, 4.2))
    xi = np.arange(len(metrics))
    w = 0.25
    for idx, (arm, col, lbl) in enumerate([
        ("A_native_opt", BLACK, "Native Opt"),
        ("B_kive_minimal_inline", CRIMSON, "KIVE Min Inline"),
        ("C_kive_minimal_progressive", CRIMSON_SOFT, "KIVE Min Prog"),
    ]):
        vals = [sup[arm][k] for k, _ in metrics]
        ax.bar(xi + (idx - 1) * w, vals, width=w, color=col, label=lbl)
        for j, v in enumerate(vals):
            if v > 0:
                ax.text(j + (idx - 1) * w, v + 0.8, str(v), ha="center", va="bottom", fontsize=7.5)
    ax.set_xticks(xi, [lbl for _, lbl in metrics])
    ax.set_ylabel("Count (39 supported blocks per arm)")
    ax.set_title("Run 1 Outcome Classification (120/120 Started With search_text)")
    ax.legend(fontsize=8)
    _save(fig, args.out, "09_failure_classification")
    chart_data["09_run1_failures"] = {arm: {k: sup[arm][k] for k, _ in metrics} for arm in sup}

    # 10. 200L Controlled Real-Ollama Dashboard (E2E seconds + Uncached tokens + Calls)
    fig, axes = plt.subplots(1, 3, figsize=(12.6, 4.1))
    cols_p = [BLACK, DARK_GRAY, CRIMSON, CRIMSON_SOFT]
    short_p = ["Full File", "Locate Sym", "Min Inline", "Min Prog"]
    for i, (vals, title, ylabel, fmt) in enumerate([
        ([r["uncached_prompt_tokens"] for r in probe], "Uncached Prompt Tokens", "tokens", "{:.0f}"),
        ([r["e2e_ms"] / 1000.0 for r in probe], "End-to-End Latency", "seconds", "{:.2f}s"),
        ([r["model_calls"] for r in probe], "Model Invocations", "calls", "{:.0f}"),
    ]):
        axes[i].bar(x_p, vals, color=cols_p, width=0.62)
        axes[i].set_xticks(x_p, short_p, rotation=16, ha="right")
        axes[i].set_title(title)
        axes[i].set_ylabel(ylabel)
        for j, v in enumerate(vals):
            axes[i].text(j, v + max(vals) * 0.03, fmt.format(v), ha="center", va="bottom", fontsize=8)
    _save(fig, args.out, "10_native_vs_kive_overview")
    chart_data["10_probe200_dashboard"] = probe

    (args.out / "chart_data.json").write_text(json.dumps(chart_data, indent=2), encoding="utf-8")
    print(f"Generated 10 M5.2 charts + chart_data.json in {args.out}")


if __name__ == "__main__":
    main()
