"""Generate 15 minimalist white/black/gray/dark-crimson research charts for M5.3.

Every chart is derived programmatically from run-local JSON data with
explicit units, sample sizes, and experiment-type labels (LLM vs zero-LLM).
"""

from __future__ import annotations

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
GRAY = "#8A8A8A"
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
        "font.size": 9.1,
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
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("model", type=Path)
    parser.add_argument("zero", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    out_dir = args.out
    out_dir.mkdir(parents=True, exist_ok=False)
    _style()

    ab = json.loads((args.model / "ablation" / "ablation.json").read_text(encoding="utf-8"))
    sw = json.loads((args.zero / "sweep.json").read_text(encoding="utf-8"))
    an = json.loads((args.model / "ollama" / "analysis.json").read_text(encoding="utf-8"))

    c200 = an["suites"]["continuity_200L"]
    ref200 = an["suites"].get("ref_200L", {})
    c_all = {**c200, **ref200}

    arm_order = [a for a in (
        "A_native_full",
        "B2_native_opt_digest",
        "B_native_opt_nodigest",
        "D_kive_prog_full",
        "C_kive_inline_full",
        "G_kive_compact_source",
        "E_kive_compact",
        "E_kive_compact_audit",
        "F_kive_compact_ans",
    ) if a in c_all]
    labels = {
        "A_native_full": "Full File",
        "B2_native_opt_digest": "Locate\n(digest)",
        "B_native_opt_nodigest": "Locate\n(no dig)",
        "D_kive_prog_full": "KIVE Prog\n(full)",
        "C_kive_inline_full": "KIVE Inl\n(full)",
        "G_kive_compact_source": "Compact\n+Source",
        "E_kive_compact": "Compact\n[p,l]",
        "E_kive_compact_audit": "Compact\n+op=a",
        "F_kive_compact_ans": "Compact\nAns-Only",
    }
    colors_map = {
        "A_native_full": BLACK,
        "B2_native_opt_digest": DARK_GRAY,
        "B_native_opt_nodigest": GRAY,
        "D_kive_prog_full": GRAY,
        "C_kive_inline_full": DARK_GRAY,
        "G_kive_compact_source": CRIMSON_SOFT,
        "E_kive_compact": CRIMSON,
        "E_kive_compact_audit": CRIMSON_SOFT,
        "F_kive_compact_ans": BLACK,
    }
    chart_data: dict[str, object] = {}

    # 01. Native vs existing KIVE vs compact KIVE (200L continuity, real Ollama)
    core5 = [a for a in ("B2_native_opt_digest", "B_native_opt_nodigest", "C_kive_inline_full", "G_kive_compact_source", "E_kive_compact") if a in c200]
    fig, axes = plt.subplots(1, 2, figsize=(11.4, 4.2))
    xi = np.arange(len(core5))
    u_vals = [c200[a]["uncached_mean"] for a in core5]
    l_vals = [c200[a]["e2e_ms_mean"] / 1000.0 for a in core5]
    cols = [colors_map[a] for a in core5]
    axes[0].bar(xi, u_vals, color=cols, width=0.62)
    axes[0].set_xticks(xi, [labels[a] for a in core5])
    axes[0].set_ylabel("Mean uncached prompt tokens")
    axes[0].set_title("200L Continuity (n=5/arm): Uncached Tokens")
    for i, v in enumerate(u_vals):
        axes[0].text(i, v + max(u_vals) * 0.025, f"{v:.0f}", ha="center", va="bottom", fontsize=8)
    axes[1].bar(xi, l_vals, color=cols, width=0.62)
    axes[1].set_xticks(xi, [labels[a] for a in core5])
    axes[1].set_ylabel("Mean E2E latency (seconds)")
    axes[1].set_title("200L Continuity (n=5/arm): End-to-End Latency")
    for i, v in enumerate(l_vals):
        axes[1].text(i, v + max(l_vals) * 0.025, f"{v:.2f}s", ha="center", va="bottom", fontsize=8)
    _save(fig, out_dir, "01_native_vs_existing_vs_compact")
    chart_data["01"] = {a: c200[a] for a in core5}

    # 02. Logical vs uncached prompt tokens (all 200L arms)
    fig, ax = plt.subplots(figsize=(10.2, 4.3))
    xi = np.arange(len(arm_order))
    w = 0.36
    p_m = [c_all[a]["ptok_mean"] for a in arm_order]
    u_m = [c_all[a]["uncached_mean"] for a in arm_order]
    ax.bar(xi - w / 2, p_m, width=w, color=GRAY, label="Logical prompt tokens")
    ax.bar(xi + w / 2, u_m, width=w, color=CRIMSON, label="Uncached prompt tokens")
    ax.set_xticks(xi, [labels[a] for a in arm_order], fontsize=8)
    ax.set_ylabel("Mean tokens (Real Ollama 200L)")
    ax.set_title("Logical vs Uncached Prompt Tokens (200L Realistic Fixture)")
    ax.legend(fontsize=8)
    for i, (pv, uv) in enumerate(zip(p_m, u_m)):
        ax.text(i - w / 2, pv + max(p_m) * 0.015, f"{pv:.0f}", ha="center", va="bottom", fontsize=6.7, rotation=45)
        ax.text(i + w / 2, uv + max(p_m) * 0.015, f"{uv:.0f}", ha="center", va="bottom", fontsize=6.7, rotation=45)
    _save(fig, out_dir, "02_logical_vs_uncached_tokens")

    # 03. End-to-end latency (all 200L arms, log scale if Full File dwarfs others)
    fig, ax = plt.subplots(figsize=(10.2, 4.2))
    lv = [c_all[a]["e2e_ms_mean"] / 1000.0 for a in arm_order]
    ax.bar(xi, lv, color=[colors_map[a] for a in arm_order], width=0.6)
    ax.set_xticks(xi, [labels[a] for a in arm_order], fontsize=8)
    ax.set_ylabel("Mean end-to-end latency (seconds)")
    ax.set_title("End-to-End Latency Across All 200L Arms (Real Ollama CPU)")
    for i, v in enumerate(lv):
        ax.text(i, v + max(lv) * 0.02, f"{v:.2f}s", ha="center", va="bottom", fontsize=7.5)
    _save(fig, out_dir, "03_e2e_latency")

    # 04. Individual metadata ablation (A–I2 + baselines, exact Ollama delta tokens)
    ab_rows = ab["rows"]
    fig, ax = plt.subplots(figsize=(9.8, 5.0))
    yr = np.arange(len(ab_rows))
    dv = [r["delta_tokens_over_base"] for r in ab_rows]
    bc = [CRIMSON if r["id"].startswith(("H_", "I_", "I2_", "G_")) else (BLACK if r["id"].startswith("N_") else GRAY) for r in ab_rows]
    ax.barh(yr, dv, color=bc, height=0.64)
    ax.set_yticks(yr, [r["label"] for r in ab_rows], fontsize=8)
    ax.invert_yaxis()
    ax.set_xlabel("Prompt tokens above measured baseline (Ollama 1.5B)")
    ax.set_title(f"Payload variants ({sum(r['correct'] for r in ab_rows)}/{len(ab_rows)} correct)")
    ax.set_xlim(min(0, min(dv) * 1.16), max(1, max(dv) * 1.16))
    for i, v in enumerate(dv):
        ax.text(v + max(dv) * 0.012, i, f"+{v} tok ({ab_rows[i]['payload_bytes']}B)", va="center", ha="left", fontsize=7.2)
    _save(fig, out_dir, "04_metadata_ablation")
    chart_data["04_ablation"] = ab_rows

    # 05. Evidence serialization overhead (bytes -> exact delta tokens)
    ev_sel = [r for r in ab_rows if r["id"] in ("G_answer_ref_only", "G0_answer_full_ref", "I2_compact_long_keys_loc", "H_combined_compact_src", "N_locate_no_digest", "N_locate_with_digest", "B_no_fingerprints", "A_full_inline")]
    fig, ax = plt.subplots(figsize=(8.6, 4.3))
    for r in ev_sel:
        col = CRIMSON if r["id"] in ("H_combined_compact_src", "I2_compact_long_keys_loc", "G_answer_ref_only") else (BLACK if r["id"].startswith("N_") else DARK_GRAY)
        ax.scatter(r["payload_bytes"], r["delta_tokens_over_base"], color=col, s=75, zorder=4)
        ax.annotate(r["id"].replace("_combined_", "_"), (r["payload_bytes"], r["delta_tokens_over_base"]), xytext=(6, 4), textcoords="offset points", fontsize=7.2)
    ax.set_xlabel("Serialized payload bytes")
    ax.set_ylabel("Measured delta tokens (Ollama 1.5B)")
    ax.set_title("Payload bytes and measured prompt tokens")
    _save(fig, out_dir, "05_evidence_serialization_overhead")

    # 06. Response bytes vs source length (zero-LLM 10..5000 lines)
    sz = sw["sizes"]
    xs = [r["lines"] for r in sz]
    fig, ax = plt.subplots(figsize=(8.6, 4.3))
    for k, lbl, col, ls, mk in [
        ("A_native_full_bytes", "Native Full File", BLACK, "-", "o"),
        ("full_ev_initial_bytes", "KIVE Inline Full", DARK_GRAY, ":", "^"),
        ("B2_native_opt_digest_bytes", "Locate Sym (digest)", GRAY, "--", "s"),
        ("B_native_opt_nodigest_bytes", "Locate Sym (no dig)", DARK_GRAY, "-.", "d"),
        ("compact_src_ev_initial_bytes", "KIVE Compact+Src", CRIMSON_SOFT, "--", "P"),
        ("compact_ev_initial_bytes", "KIVE Compact [p,l]", CRIMSON, "-", "s"),
        ("compact_ans_bytes", "KIVE Compact Ans", BLACK, ":", "v"),
    ]:
        ax.plot(xs, [r[k] for r in sz], label=lbl, color=col, linestyle=ls, marker=mk, linewidth=1.8, markersize=5)
    ax.set_xscale("log")
    ax.set_yscale("log")
    ax.set_xticks(xs, [str(x) for x in xs])
    ax.set_xlabel("Source file length (lines, realistic config)")
    ax.set_ylabel("Response payload bytes (NOT tokens)")
    ax.set_title("Response Bytes vs Source Length (Zero-LLM, 10..5000 Lines)")
    ax.legend(fontsize=7.4, ncol=2)
    _save(fig, out_dir, "06_response_bytes_vs_lines")
    chart_data["06_sizes"] = sz

    # 07. Dependency depth vs tool calls (zero-LLM 1..20)
    dp = sw["depths"]
    xd = [r["depth"] for r in dp]
    fig, ax = plt.subplots(figsize=(7.8, 4.1))
    ax.plot(xd, [r["locate_calls"] for r in dp], label="Native Locate Symbol", color=BLACK, marker="o", linewidth=2.0)
    ax.plot(xd, [r["compact_calls"] for r in dp], label="KIVE Compact (1 call; d=20 unknown)", color=CRIMSON, marker="s", linewidth=2.1)
    ax.set_xticks(xd, [str(x) for x in xd])
    ax.set_xlabel("Dependency chain depth (hops)")
    ax.set_ylabel("Tool calls (zero-LLM)")
    ax.set_title("Dependency Depth vs Tool Calls (d=20 Hits MAX_DEPTH=48)")
    ax.legend(fontsize=8)
    _save(fig, out_dir, "07_depth_vs_tool_calls")

    # 08. Dependency depth vs response size (zero-LLM 1..10 supported)
    dp_sup = [r for r in dp if r["compact_status"] == "verified"]
    xds = [r["depth"] for r in dp_sup]
    fig, ax = plt.subplots(figsize=(8.0, 4.2))
    ax.plot(xds, [r["full_ev_bytes"] for r in dp_sup], label="KIVE Inline Full", color=GRAY, linestyle=":", marker="^", linewidth=1.8)
    ax.plot(xds, [r["locate_digest_bytes"] for r in dp_sup], label="Locate Sym (digest)", color=DARK_GRAY, linestyle="--", marker="o", linewidth=1.8)
    ax.plot(xds, [r["locate_nodigest_bytes"] for r in dp_sup], label="Locate Sym (no dig)", color=BLACK, marker="o", linewidth=2.0)
    ax.plot(xds, [r["compact_src_ev_bytes"] for r in dp_sup], label="KIVE Compact+Src", color=CRIMSON_SOFT, linestyle="--", marker="P", linewidth=1.9)
    ax.plot(xds, [r["compact_ev_bytes"] for r in dp_sup], label="KIVE Compact [p,l]", color=CRIMSON, marker="s", linewidth=2.1)
    ax.set_xticks(xds, [str(x) for x in xds])
    ax.set_xlabel("Dependency chain depth (supported hops 1..10)")
    ax.set_ylabel("Cumulative response bytes (NOT tokens)")
    ax.set_title("Dependency Depth vs Payload Size (Zero-LLM)")
    ax.legend(fontsize=7.8)
    _save(fig, out_dir, "08_depth_vs_response_size")

    # 09. Initial vs repeat cache performance (repeat_session, real Ollama)
    rs = an["repeat_by_step"]
    if rs.get("initial") and rs.get("repeat"):
        steps = ["initial", "repeat", "edit_45", "restart"]
        fig, axes = plt.subplots(1, 2, figsize=(11.2, 4.1))
        for arm, lbl, col, ls, mk in [
            ("B_native_opt_nodigest", "Locate (no dig)", BLACK, "-", "o"),
            ("C_kive_inline_full", "KIVE Inline Full", GRAY, "--", "^"),
            ("E_kive_compact", "KIVE Compact [p,l]", CRIMSON, "-", "s"),
        ]:
            if arm not in rs["initial"]:
                continue
            ys_u = [rs[s][arm]["uncached_mean"] for s in steps]
            ys_t = [rs[s][arm]["e2e_ms_mean"] / 1000.0 for s in steps]
            axes[0].plot(range(4), ys_u, label=lbl, color=col, linestyle=ls, marker=mk, linewidth=1.9)
            axes[1].plot(range(4), ys_t, label=lbl, color=col, linestyle=ls, marker=mk, linewidth=1.9)
        for ax in axes:
            ax.set_xticks(range(4), ["Cold", "Warm", "Edit=45", "Restart*"])
            ax.legend(fontsize=8)
        axes[0].set_ylabel("Mean uncached prompt tokens")
        axes[0].set_title("Session Steps (n=2/arm): Uncached Tokens")
        axes[1].set_ylabel("Mean E2E latency (seconds)")
        axes[1].set_title("Session Steps: Latency")
        _save(fig, out_dir, "09_initial_vs_repeat_cache")

        # 10. Repeated-session cumulative uncached tokens
        fig, ax = plt.subplots(figsize=(8.0, 4.1))
        for arm, lbl, col, ls, mk in [
            ("B_native_opt_nodigest", "Locate (no dig)", BLACK, "-", "o"),
            ("C_kive_inline_full", "KIVE Inline Full", GRAY, "--", "^"),
            ("E_kive_compact", "KIVE Compact [p,l]", CRIMSON, "-", "s"),
        ]:
            if arm not in rs["initial"]:
                continue
            cum = np.cumsum([rs[s][arm]["uncached_mean"] for s in steps])
            ax.plot(range(4), cum, label=lbl, color=col, linestyle=ls, marker=mk, linewidth=2.0)
        ax.set_xticks(range(4), ["Cold", "Warm", "Edit=45", "Restart*"])
        ax.set_ylabel("Cumulative mean uncached tokens")
        ax.set_title("Cumulative Uncached Tokens Across 4-Step Session (n=2/arm)")
        ax.legend(fontsize=8)
        _save(fig, out_dir, "10_repeated_session_cumulative_tokens")

    # 11. Accuracy & abstention across controlled vs autonomous
    auto = an["autonomous"]
    fig, axes = plt.subplots(1, 2, figsize=(10.6, 4.1))
    ctrl_arms = [a for a in ("B_native_opt_nodigest", "C_kive_inline_full", "E_kive_compact", "G_kive_compact_source") if a in c200]
    axes[0].bar(range(len(ctrl_arms)), [100 * c200[a]["accuracy"] for a in ctrl_arms], color=[colors_map[a] for a in ctrl_arms], width=0.58)
    axes[0].set_xticks(range(len(ctrl_arms)), [labels[a] for a in ctrl_arms], fontsize=8)
    axes[0].set_ylim(0, 118)
    axes[0].set_ylabel("Task accuracy (%)")
    axes[0].set_title("Controlled 200L Accuracy (n=5/arm)")
    for i, a_ in enumerate(ctrl_arms):
        axes[0].text(i, 100 * c200[a_]["accuracy"] + 2, f"{100*c200[a_]['accuracy']:.0f}%", ha="center", fontsize=8)
    if auto:
        aa = list(auto.keys())
        axes[1].bar(range(len(aa)), [100 * auto[a]["accuracy"] for a in aa], color=[colors_map.get(a, BLACK) for a in aa], width=0.58)
        axes[1].set_xticks(range(len(aa)), [labels.get(a, a) for a in aa], fontsize=8)
        axes[1].set_ylim(0, 118)
        axes[1].set_ylabel("Task accuracy (%)")
        axes[1].set_title("Autonomous Free-Form Accuracy (4 scenarios/arm)")
        for i, a_ in enumerate(aa):
            axes[1].text(i, 100 * auto[a_]["accuracy"] + 2, f"{100*auto[a_]['accuracy']:.0f}%", ha="center", fontsize=8)
    _save(fig, out_dir, "11_accuracy_and_abstention")

    # 12. Failure classification (autonomous experiment)
    if auto:
        aa = list(auto.keys())
        mkeys = [("ok", "Correct"), ("wrong", "Incorrect"), ("loop_fail", "Loop abort"), ("tool_fail", "Error"), ("limit", "Turn limit")]
        fig, ax = plt.subplots(figsize=(8.2, 4.1))
        xi = np.arange(len(mkeys))
        w = 0.25
        for idx, arm in enumerate(aa):
            vals = [auto[arm][k] for k, _ in mkeys]
            ax.bar(xi + (idx - 1) * w, vals, width=w, color=colors_map.get(arm, BLACK), label=labels.get(arm, arm).replace("\n", " "))
        ax.set_xticks(xi, [lbl for _, lbl in mkeys])
        ax.set_ylabel("Count (out of 4 scenarios/arm)")
        ax.set_title("Autonomous Free-Form Outcome Classification (1.5B)")
        ax.legend(fontsize=8)
        _save(fig, out_dir, "12_failure_classification")

    # 13. Break-even analysis: dep_depth real Ollama uncached tokens (d=1, 3, 5)
    bd = an["by_depth"]
    if bd:
        dxs = sorted(int(k) for k in bd)
        fig, axes = plt.subplots(1, 2, figsize=(11.4, 4.2))
        for arm, lbl, col, ls, mk in [
            ("B_native_opt_nodigest", "Locate (no dig)", BLACK, "-", "o"),
            ("C_kive_inline_full", "KIVE Inline Full", GRAY, "--", "^"),
            ("G_kive_compact_source", "Compact+Src", CRIMSON_SOFT, "--", "P"),
            ("E_kive_compact", "Compact [p,l]", CRIMSON, "-", "s"),
        ]:
            if any(arm in bd[str(d)] for d in dxs):
                axes[0].plot(dxs, [bd[str(d)][arm]["uncached_mean"] for d in dxs], label=lbl, color=col, linestyle=ls, marker=mk, linewidth=1.9)
                axes[1].plot(dxs, [bd[str(d)][arm]["e2e_ms_mean"] / 1000.0 for d in dxs], label=lbl, color=col, linestyle=ls, marker=mk, linewidth=1.9)
        for ax in axes:
            ax.set_xticks(dxs, [str(x) for x in dxs])
            ax.set_xlabel("Dependency depth (hops)")
            ax.legend(fontsize=7.8)
        axes[0].set_ylabel("Mean uncached prompt tokens")
        axes[0].set_title("Real Ollama Break-Even by Depth: Uncached Tokens")
        axes[1].set_ylabel("Mean E2E latency (seconds)")
        axes[1].set_title("Real Ollama Break-Even by Depth: Latency")
        _save(fig, out_dir, "13_breakeven_by_depth")

    # 14. Engine time vs model time (200L continuity)
    fig, ax = plt.subplots(figsize=(9.2, 4.2))
    xi = np.arange(len(core5))
    eng_s = [c200[a]["engine_ms_mean"] / 1000.0 for a in core5]
    pe_s = [c200[a]["prompt_eval_ms_mean"] / 1000.0 for a in core5]
    ev_s = [c200[a]["eval_ms_mean"] / 1000.0 for a in core5]
    ax.bar(xi, pe_s, color=CRIMSON, width=0.58, label="Model prompt_eval")
    ax.bar(xi, ev_s, bottom=pe_s, color=BLACK, width=0.58, label="Model token generation")
    ax.bar(xi, eng_s, bottom=[a_ + b_ for a_, b_ in zip(pe_s, ev_s)], color=GRAY, width=0.58, label="Client tool time")
    ax.set_xticks(xi, [labels[a] for a in core5])
    ax.set_ylabel("Mean time (seconds)")
    ax.set_title("Time Breakdown: Prompt Eval vs Generation vs Engine (200L)")
    ax.legend(fontsize=8)
    _save(fig, out_dir, "14_engine_vs_model_time")

    # 15. Performance per correct task (uncached tokens & seconds per correct task, 200L)
    fig, axes = plt.subplots(1, 2, figsize=(11.2, 4.2))
    upc = [c200[a]["uncached_per_correct"] for a in core5]
    spc = [c200[a]["sec_per_correct"] for a in core5]
    # Leave zero-success arms undefined and label them explicitly.
    upc = [np.nan if v is None else v for v in upc]
    spc = [np.nan if v is None else v for v in spc]
    axes[0].bar(xi, upc, color=cols, width=0.58)
    axes[0].set_xticks(xi, [labels[a] for a in core5])
    axes[0].set_ylabel("Uncached prompt tokens / correct task")
    axes[0].set_title("Uncached Tokens per Correct Task (200L)")
    for i, v in enumerate(upc):
        axes[0].text(i, v * 1.025 if np.isfinite(v) else 0, f"{v:.0f}" if np.isfinite(v) else "N/A", ha="center", va="bottom", fontsize=8)
    axes[1].bar(xi, spc, color=cols, width=0.58)
    axes[1].set_xticks(xi, [labels[a] for a in core5])
    axes[1].set_ylabel("Seconds / correct task (no monetary cost)")
    axes[1].set_title("Seconds per Correct Task (200L)")
    for i, v in enumerate(spc):
        axes[1].text(i, v * 1.025 if np.isfinite(v) else 0, f"{v:.2f}s" if np.isfinite(v) else "N/A", ha="center", va="bottom", fontsize=8)
    _save(fig, out_dir, "15_performance_per_correct_task")

    (out_dir / "chart_data.json").write_text(json.dumps(chart_data, indent=2) + "\n", encoding="utf-8")
    print(f"Generated 15 M5.3 charts in {out_dir}")


if __name__ == "__main__":
    main()
