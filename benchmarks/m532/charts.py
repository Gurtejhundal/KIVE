"""Generate 4 minimalist white/black/gray/dark-crimson M5.3.2 charts from raw data."""
from __future__ import annotations

import json
from pathlib import Path
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "docs" / "benchmarks" / "m5.3.2" / "data"
OUT = ROOT / "docs" / "benchmarks" / "m5.3.2" / "charts"
OUT.mkdir(parents=True, exist_ok=True)

CRIMSON = "#800D30"
ROSE = "#B34B6B"
BLACK = "#111111"
DARK = "#4A4A4A"
GRAY = "#8C8C8C"
LIGHT = "#D4D4D4"

plt.rcParams.update({
    "figure.facecolor": "white",
    "axes.facecolor": "white",
    "axes.edgecolor": BLACK,
    "axes.linewidth": 0.9,
    "axes.grid": True,
    "grid.color": "#E6E6E6",
    "grid.linewidth": 0.7,
    "font.family": "DejaVu Sans",
    "font.size": 9.5,
    "axes.titlesize": 10.5,
    "axes.titleweight": "bold",
    "axes.spines.top": False,
    "axes.spines.right": False,
})


def save(fig: plt.Figure, name: str) -> None:
    fig.savefig(OUT / f"{name}.png", dpi=160, bbox_inches="tight", facecolor="white")
    fig.savefig(OUT / f"{name}.svg", bbox_inches="tight", facecolor="white")
    plt.close(fig)


def chart_01_before_after() -> None:
    b1 = json.loads((DATA / "baseline-attr01" / "paired.json").read_text())["results"]
    b2 = json.loads((DATA / "baseline-attr02" / "paired.json").read_text())["results"]
    a1 = json.loads((DATA / "after-attr01" / "paired.json").read_text())["results"]
    a2 = json.loads((DATA / "after-attr02" / "paired.json").read_text())["results"]

    fig, axes = plt.subplots(1, 2, figsize=(11.2, 4.2), sharey=False)
    for ax, size, title in zip(axes, ["200", "1200"], ["200-Line Histories (12 steps, n=6 seeds)", "1,200-Line Histories (12 steps, n=6 seeds)"]):
        labels = ["D-C\n(SQLite)", "E-C\n(Memory)", "F-C\n(Tiered)"]
        keys = ["D-C", "E-C", "F-C"]
        x = np.arange(len(keys))
        w = 0.2
        series = [
            ("Before R1", [b1[size][k]["mean_ms"] for k in keys], GRAY),
            ("Before R2", [b2[size][k]["mean_ms"] for k in keys], "#B0B0B0"),
            ("After R1", [a1[size][k]["mean_ms"] for k in keys], CRIMSON),
            ("After R2", [a2[size][k]["mean_ms"] for k in keys], ROSE),
        ]
        for i, (lbl, vals, col) in enumerate(series):
            bars = ax.bar(x + (i - 1.5) * w, vals, w, label=lbl, color=col, edgecolor=BLACK, linewidth=0.4)
            for bar, v in zip(bars, vals):
                ax.text(bar.get_x() + bar.get_width() / 2, v + (2.0 if v >= 0 else -2.5),
                        f"{v:+.0f}", ha="center", va="bottom" if v >= 0 else "top", fontsize=7.0, color=BLACK)
        ax.axhline(0, color=BLACK, linewidth=1.0)
        ax.set_xticks(x)
        ax.set_xticklabels(labels)
        ax.set_ylabel("Mean paired delta vs C (ms, <0 faster)")
        ax.set_title(title)
    axes[1].legend(frameon=False, ncol=4, loc="upper center", bbox_to_anchor=(-0.1, -0.18), fontsize=8.5)
    fig.suptitle("M5.3.2 Before vs After: Whole-History Engine Time Relative to Compact Fresh (C)", fontsize=11.5, fontweight="bold", y=1.02)
    save(fig, "01_before_after_paired_deltas")


def chart_02_stage_profile() -> None:
    # Exact measured release medians (us -> ms) from profile_m532 before optimizations
    stages = [
        "Tree-sitter parse",
        "Commit DELETE+FULL\n(steady edit)",
        "Commit WAL+FULL\n(diag only)",
        "JSON deserialize\n(231 KB / 38 KB)",
        "store.analysis\n(SQLite+cksum+JSON)",
        "store.invalidate\n(1 edited module)",
        "store.open_cold",
        "store.begin (new)",
        "store.invalidate\n(cold empty DB)",
        "preflight (1x)",
        "branch (1x)",
    ]
    bef_200 = [4.384, 4.234, 3.930, 0.772, 0.641, 1.902, 1.155, 1.524, 0.789, 0.596, 0.354]
    bef_1200 = [22.961, 4.779, 5.097, 4.396, 3.339, 1.696, 1.086, 1.177, 0.529, 0.473, 0.363]

    y = np.arange(len(stages))[::-1]
    h = 0.36
    fig, ax = plt.subplots(figsize=(9.8, 5.0))
    ax.barh(y + h / 2, bef_1200, h, label="1,200L (27.5 KB py)", color=CRIMSON, edgecolor=BLACK, linewidth=0.4)
    ax.barh(y - h / 2, bef_200, h, label="200L (4.5 KB py)", color=DARK, edgecolor=BLACK, linewidth=0.4)
    for yi, v1, v2 in zip(y, bef_1200, bef_200):
        ax.text(v1 + 0.3, yi + h / 2, f"{v1:.2f} ms", va="center", fontsize=7.5, color=BLACK)
        ax.text(v2 + 0.3, yi - h / 2, f"{v2:.2f} ms", va="center", fontsize=7.5, color=DARK)
    ax.set_yticks(y)
    ax.set_yticklabels(stages, fontsize=8.5)
    ax.set_xlabel("Median stage duration (ms, release build, n=15 reps)")
    ax.set_title("M5.3.2 Baseline Stage-by-Stage Persistence Profile (AMD Ryzen 7 5800HS, NVMe SSD)")
    ax.legend(frameon=False, loc="lower right")
    ax.set_xlim(0, 27.5)
    save(fig, "02_stage_profile_breakdown")


def chart_03_breakeven() -> None:
    rows = [json.loads(l) for l in (DATA / "breakeven" / "rows.jsonl").read_text().splitlines() if l.strip()]
    styles = [
        ("fresh", BLACK, "-", "o", "Fresh"),
        ("persistent", CRIMSON, "-", "s", "Persistent SQLite"),
        ("memory", GRAY, "--", "^", "Memory (L1)"),
        ("tiered", ROSE, "-.", "D", "Tiered (L1+sel. L2)"),
        ("auto", DARK, ":", "v", "Auto (exp.)"),
    ]
    fig, axes = plt.subplots(1, 2, figsize=(11.2, 4.2))
    # Left: in-process 25 repeats across lines
    ax = axes[0]
    sizes = [10, 50, 100, 200, 500, 1000, 1200, 2000]
    for strat, col, ls, mk, lbl in styles:
        ys = [next(r["total_ms"] for r in rows if r["experiment"] == "size_x_repeats" and r["lines"] == sz and r["repeats"] == 25 and r["strategy"] == strat) for sz in sizes]
        ax.plot(sizes, ys, color=col, linestyle=ls, marker=mk, markersize=4.5, linewidth=1.6, label=lbl)
    ax.set_xlabel("Source file length (lines)")
    ax.set_ylabel("Total engine time (ms)")
    ax.set_title("In-Process: 25 Identical Queries")
    ax.legend(frameon=False, fontsize=8, loc="upper left")

    # Right: cross-process 10 restarts across lines
    ax = axes[1]
    rsizes = [100, 200, 500, 1200, 2000]
    for strat, col, ls, mk, lbl in styles:
        ys = [next(r["total_ms"] for r in rows if r["experiment"] == "cross_process_restarts" and r["lines"] == sz and r["restarts"] == 10 and r["strategy"] == strat) for sz in rsizes]
        ax.plot(rsizes, ys, color=col, linestyle=ls, marker=mk, markersize=4.5, linewidth=1.6, label=lbl)
    ax.set_xlabel("Source file length (lines)")
    ax.set_ylabel("Total engine time (ms)")
    ax.set_title("Cross-Process: 10 Restarts on Retained DB")
    fig.suptitle("M5.3.2 Break-Even Curves: In-Process Reuse vs Cross-Process Persistence (Post-Opt)", fontsize=11.5, fontweight="bold", y=1.02)
    save(fig, "03_breakeven_inprocess_and_restart")


def chart_04_edit_freq() -> None:
    rows = [json.loads(l) for l in (DATA / "breakeven" / "rows.jsonl").read_text().splitlines() if l.strip()]
    rates = [0, 10, 50, 100]
    styles = [
        ("fresh", BLACK, "-", "o", "Fresh"),
        ("persistent", CRIMSON, "-", "s", "Persistent SQLite"),
        ("memory", GRAY, "--", "^", "Memory (L1)"),
        ("tiered", ROSE, "-.", "D", "Tiered (L1+sel. L2)"),
        ("auto", DARK, ":", "v", "Auto (exp.)"),
    ]
    fig, axes = plt.subplots(1, 2, figsize=(11.2, 4.1))
    for ax, lines, title in zip(axes, [200, 1200], ["200 Lines (20-query stream)", "1,200 Lines (20-query stream)"]):
        for strat, col, ls, mk, lbl in styles:
            ys = [next(r["total_ms"] for r in rows if r["experiment"] == "edit_frequency" and r["lines"] == lines and r["edit_rate_pct"] == rt and r["strategy"] == strat) for rt in rates]
            ax.plot(rates, ys, color=col, linestyle=ls, marker=mk, markersize=5, linewidth=1.6, label=lbl)
        ax.set_xticks(rates)
        ax.set_xticklabels([f"{r}%" for r in rates])
        ax.set_xlabel("Relevant dependency edit frequency")
        ax.set_ylabel("Total engine time (ms)")
        ax.set_title(title)
    axes[0].legend(frameon=False, fontsize=8, loc="upper left")
    fig.suptitle("M5.3.2 Engine Time vs Edit Churn Across All Five Strategies (Post-Opt)", fontsize=11.5, fontweight="bold", y=1.02)
    save(fig, "04_edit_frequency_breakeven")


def main() -> None:
    chart_01_before_after()
    chart_02_stage_profile()
    chart_03_breakeven()
    chart_04_edit_freq()
    print("CHARTS_OK", sorted(p.name for p in OUT.iterdir()))


if __name__ == "__main__":
    main()
