"""Generate minimalist white, black, and dark crimson research charts for M5.1.

Run with:
    uv run --no-project --python 3.12 --with matplotlib --with numpy python benchmarks/m51/charts.py
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

WHITE = "#FFFFFF"
BLACK = "#111111"
GRAY = "#777777"
LIGHT_GRAY = "#E0E0E0"
CRIMSON = "#800D30"
CRIMSON_SOFT = "#B84A69"
REPO_ROOT = Path(__file__).resolve().parents[2]

ARM_SHORT = {
    "A_native": "Native",
    "B_file_cache": "File Cache",
    "C_kive_fresh": "KIVE Fresh",
    "D_kive_persistent": "KIVE Persist",
    "E_kive_memory": "KIVE Mem",
    "F_kive_minimal_tiered": "Min Tiered",
    "G_kive_minimal_inline": "Min Inline",
    "H_kive_minimal_progressive": "Min Prog",
}

STYLE_MAP = {
    "A_native": (BLACK, "-", "o", 1.8),
    "B_file_cache": (GRAY, "--", "s", 1.6),
    "C_kive_fresh": (BLACK, ":", "^", 1.6),
    "D_kive_persistent": (GRAY, "-.", "D", 1.6),
    "E_kive_memory": (CRIMSON_SOFT, "--", "v", 1.7),
    "F_kive_minimal_tiered": (CRIMSON, "-", "o", 2.2),
    "G_kive_minimal_inline": (CRIMSON, ":", "s", 1.8),
    "H_kive_minimal_progressive": (CRIMSON_SOFT, "-.", "P", 1.6),
}


def _apply_style() -> None:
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
        "font.size": 9.5,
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


def plot_pilot_summary(analysis: dict, out_dir: Path) -> None:
    overall = analysis["pilot"]["overall"]
    if not overall:
        return
    arms = [a for a in ARM_SHORT if a in overall]
    labels = [ARM_SHORT[a] for a in arms]
    x = np.arange(len(arms))

    # 1. Real Ollama Prompt Tokens & Latency & Accuracy
    fig, axes = plt.subplots(1, 3, figsize=(13.5, 4.2))
    ptoks = [overall[a]["sum_prompt_tokens"] for a in arms]
    lats = [overall[a]["median_e2e_ms"] / 1000.0 for a in arms]
    accs = [100.0 * (overall[a]["accuracy"] or 0.0) for a in arms]
    colors = [CRIMSON if "minimal" in a else (BLACK if a == "A_native" else GRAY) for a in arms]

    axes[0].bar(x, ptoks, color=colors, width=0.68)
    axes[0].set_title("Real Ollama Prompt Tokens (Sum, 14 Tasks)")
    axes[0].set_ylabel("prompt_eval_count (tokens)")
    axes[0].set_xticks(x, labels, rotation=32, ha="right")
    for i, v in enumerate(ptoks):
        axes[0].text(i, v + max(ptoks) * 0.02, f"{v:,}", ha="center", va="bottom", fontsize=7.5)

    axes[1].bar(x, lats, color=colors, width=0.68)
    axes[1].set_title("Median Task Latency (Real Ollama)")
    axes[1].set_ylabel("seconds / task")
    axes[1].set_xticks(x, labels, rotation=32, ha="right")
    for i, v in enumerate(lats):
        axes[1].text(i, v + max(lats) * 0.02, f"{v:.2f}s", ha="center", va="bottom", fontsize=7.5)

    axes[2].bar(x, accs, color=colors, width=0.68)
    axes[2].set_title("Task Accuracy (Value + Live Evidence)")
    axes[2].set_ylabel("percent correct")
    axes[2].set_ylim(0, 115)
    axes[2].set_xticks(x, labels, rotation=32, ha="right")
    for i, v in enumerate(accs):
        axes[2].text(i, v + 2, f"{v:.0f}%", ha="center", va="bottom", fontsize=7.5)

    _save(fig, out_dir, "01_ollama_pilot_overview")

    # 2. Per-task prompt token delta (F_kive_minimal_tiered vs A_native)
    per_task = analysis["pilot"]["per_task"]
    tids = list(per_task.keys())
    deltas = []
    short_t = []
    for t in tids:
        entry = per_task[t]
        if "F_kive_minimal_tiered" in entry and entry["F_kive_minimal_tiered"]["ptok_vs_native"] is not None:
            deltas.append(entry["F_kive_minimal_tiered"]["ptok_vs_native"])
            short_t.append(t.split("_", 1)[0] + "_" + "_".join(t.split("_")[2:4]))
    if deltas:
        fig, ax = plt.subplots(figsize=(10.5, 4.4))
        y = np.arange(len(deltas))
        c = [BLACK if d < 0 else CRIMSON for d in deltas]
        ax.barh(y, deltas, color=c, height=0.68)
        ax.axvline(0, color=BLACK, linewidth=1.0)
        ax.set_yticks(y, short_t)
        ax.invert_yaxis()
        ax.set_xlabel("Prompt token delta: Min Tiered minus Native (negative = KIVE saves tokens)")
        ax.set_title("Per-Task Prompt Token Difference (Real Ollama Qwen2.5-Coder 1.5B)")
        for i, d in enumerate(deltas):
            offset = -40 if d < 0 else 40
            ha = "right" if d < 0 else "left"
            ax.text(d + offset, i, f"{d:+d}", va="center", ha=ha, fontsize=7.5)
        _save(fig, out_dir, "02_per_task_token_delta")


def plot_engine_sweeps(analysis: dict, out_dir: Path) -> None:
    sw = analysis["engine_sweep"]
    if not sw:
        return

    # 3. Repo size & Dep depth (warm elapsed ms, deterministic engine sweep)
    fig, axes = plt.subplots(1, 2, figsize=(12.0, 4.4))
    rs = sw.get("repo_size", {})
    if rs:
        xs = sorted(int(k) for k in rs)
        for arm in ("A_native", "B_file_cache", "C_kive_fresh", "D_kive_persistent", "E_kive_memory", "F_kive_minimal_tiered"):
            ys = [rs[str(x)].get("warm", {}).get(arm, {}).get("elapsed_ms") for x in xs]
            if any(v is not None for v in ys):
                col, ls, mk, lw = STYLE_MAP[arm]
                axes[0].plot(xs, ys, label=ARM_SHORT[arm], color=col, linestyle=ls, marker=mk, linewidth=lw, markersize=5)
        axes[0].set_xscale("log")
        axes[0].set_yscale("log")
        axes[0].set_xlabel("Repository size (Python modules)")
        axes[0].set_ylabel("Warm query latency (ms, engine only)")
        axes[0].set_title("Engine Latency vs Repository Size (No LLM)")
        axes[0].legend(fontsize=7.5)

    dd = sw.get("dep_depth", {})
    if dd:
        xs = sorted(int(k) for k in dd)
        for arm in ("A_native", "B_file_cache", "C_kive_fresh", "D_kive_persistent", "E_kive_memory", "F_kive_minimal_tiered"):
            ys = [dd[str(x)].get("warm", {}).get(arm, {}).get("elapsed_ms") for x in xs]
            if any(v is not None for v in ys):
                col, ls, mk, lw = STYLE_MAP[arm]
                axes[1].plot(xs, ys, label=ARM_SHORT[arm], color=col, linestyle=ls, marker=mk, linewidth=lw, markersize=5)
        axes[1].set_xlabel("Dependency chain depth (hops)")
        axes[1].set_ylabel("Warm query latency (ms, engine only)")
        axes[1].set_title("Engine Latency vs Dependency Depth (No LLM)")
        axes[1].legend(fontsize=7.5)
    _save(fig, out_dir, "03_engine_scaling_size_depth")

    # 4. Source lines: response payload bytes break-even (no LLM)
    sl = sw.get("source_lines", {})
    if sl:
        fig, ax = plt.subplots(figsize=(8.6, 4.4))
        xs = sorted(int(k) for k in sl)
        for arm in ("A_native", "C_kive_fresh", "F_kive_minimal_tiered", "H_kive_minimal_progressive"):
            ys = [sl[str(x)].get("cold", {}).get(arm, {}).get("resp_model_bytes") for x in xs]
            if any(v is not None for v in ys):
                col, ls, mk, lw = STYLE_MAP[arm]
                ax.plot(xs, ys, label=ARM_SHORT[arm], color=col, linestyle=ls, marker=mk, linewidth=lw, markersize=5)
        ax.set_xscale("log")
        ax.set_yscale("log")
        ax.set_xlabel("Relevant source file length (lines)")
        ax.set_ylabel("Model-facing tool response (bytes, NOT tokens)")
        ax.set_title("Tool Response Bytes vs Source File Length (Deterministic Sweep)")
        ax.legend(fontsize=8)
        _save(fig, out_dir, "04_response_bytes_vs_source_lines")

    # 5. Cumulative repeats (response+def bytes and cumulative ms)
    rep = sw.get("repeats", {})
    if rep:
        fig, axes = plt.subplots(1, 2, figsize=(12.0, 4.4))
        ns = [1, 2, 5, 10, 25, 50, 100]
        for arm in ("A_native", "B_file_cache", "C_kive_fresh", "D_kive_persistent", "E_kive_memory", "F_kive_minimal_tiered"):
            if arm not in rep:
                continue
            col, ls, mk, lw = STYLE_MAP[arm]
            yb = [rep[arm][str(n)]["cum_resp_plus_def_bytes"] for n in ns]
            ym = [rep[arm][str(n)]["cum_ms"] for n in ns]
            axes[0].plot(ns, yb, label=ARM_SHORT[arm], color=col, linestyle=ls, marker=mk, linewidth=lw, markersize=4.5)
            axes[1].plot(ns, ym, label=ARM_SHORT[arm], color=col, linestyle=ls, marker=mk, linewidth=lw, markersize=4.5)
        axes[0].set_xlabel("Repeated queries (10-file workspace)")
        axes[0].set_ylabel("Cumulative def + response bytes")
        axes[0].set_title("Cumulative Communication Bytes vs Repeats")
        axes[0].legend(fontsize=7.5)
        axes[1].set_xlabel("Repeated queries (10-file workspace)")
        axes[1].set_ylabel("Cumulative engine time (ms, no LLM)")
        axes[1].set_title("Cumulative Engine Latency vs Repeats")
        axes[1].legend(fontsize=7.5)
        _save(fig, out_dir, "05_cumulative_breakeven_repeats")

    # 6. Modification frequency (100-step stream)
    mf = sw.get("mod_freq", {})
    if mf:
        fig, ax = plt.subplots(figsize=(8.6, 4.4))
        freqs = sorted(float(k) for k in mf)
        xlabels = [f"{int(round(f*100))}%" for f in freqs]
        xs = np.arange(len(freqs))
        for arm in ("A_native", "B_file_cache", "C_kive_fresh", "D_kive_persistent", "E_kive_memory", "F_kive_minimal_tiered"):
            ys = [mf[str(f)].get(arm, {}).get("total_ms") for f in freqs]
            if any(v is not None for v in ys):
                col, ls, mk, lw = STYLE_MAP[arm]
                ax.plot(xs, ys, label=ARM_SHORT[arm], color=col, linestyle=ls, marker=mk, linewidth=lw, markersize=5)
        ax.set_xticks(xs, xlabels)
        ax.set_xlabel("Edit frequency across 100-step stream")
        ax.set_ylabel("Cumulative engine time (ms, no LLM)")
        ax.set_title("Engine Latency vs Modification Frequency (10-File Repo)")
        ax.legend(fontsize=8)
        _save(fig, out_dir, "06_latency_vs_mod_freq")


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--analysis", type=Path, default=REPO_ROOT / "target" / "m51-analysis.json")
    p.add_argument("--out", type=Path, default=REPO_ROOT / "docs" / "benchmarks" / "charts" / "m5.1")
    args = p.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    _apply_style()
    analysis = json.loads(args.analysis.read_text(encoding="utf-8"))
    plot_pilot_summary(analysis, args.out)
    plot_engine_sweeps(analysis, args.out)
    print(f"Generated M5.1 charts in {args.out}")


if __name__ == "__main__":
    main()
