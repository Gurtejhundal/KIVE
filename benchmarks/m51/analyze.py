"""Statistical analysis and break-even evaluator for M5.1.

Computes:
- Exact reproduction summary vs historical `.cache/m5-ollama-c391c61/`
- Real Ollama pilot summaries split by dev vs held-out, plus blind vs known-symbol
- Paired cluster-level bootstrap 95% confidence intervals (arms vs A_native)
- Separate break-even points for tokens, latency, and correctness
- Deterministic engine sweep summaries across repo size, source lines, depth, repeats, mod freq
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import random
import statistics
from collections import defaultdict
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]


def _load_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    return [json.loads(ln) for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]


def _percentile(vals: list[float], pct: float) -> float | None:
    if not vals:
        return None
    s = sorted(vals)
    idx = (len(s) - 1) * pct
    lo, hi = math.floor(idx), math.ceil(idx)
    if lo == hi:
        return s[lo]
    return s[lo] + (s[hi] - s[lo]) * (idx - lo)


def _bootstrap_mean_ci(diffs: list[float], n_boot: int = 2000, seed: int = 42) -> tuple[float, float, float] | None:
    if not diffs:
        return None
    rng = random.Random(seed)
    n = len(diffs)
    point = sum(diffs) / n
    if n == 1:
        return (point, point, point)
    boots = sorted(sum(diffs[rng.randrange(n)] for _ in range(n)) / n for _ in range(n_boot))
    return (point, boots[int(0.025 * n_boot)], boots[int(0.975 * n_boot)])


def summarize_repro(path: Path) -> dict[str, Any]:
    rows = _load_jsonl(path)
    by_arm: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        by_arm[r["arm"]].append(r)
    out: dict[str, Any] = {}
    for arm, items in by_arm.items():
        calls = sum(len(it.get("trace", [])) for it in items)
        ptok = sum(sum(t.get("prompt", 0) for t in it.get("trace", [])) for it in items)
        gtok = sum(sum(t.get("generated", 0) for t in it.get("trace", [])) for it in items)
        ms = [it["ms"] for it in items if "ms" in it]
        edit_val = next((it.get("value") for it in items if it.get("phase") == "edit"), None)
        ok_grounded = sum(1 for it in items if it.get("correct") and it.get("grounded"))
        out[arm] = {
            "correct_and_grounded": f"{ok_grounded}/{len(items)}",
            "edit_value": edit_val,
            "model_calls": calls,
            "prompt_tokens": ptok,
            "generated_tokens": gtok,
            "median_s": round(statistics.median(ms) / 1000.0, 3) if ms else None,
        }
    return out


def summarize_pilot(rows: list[dict[str, Any]]) -> dict[str, Any]:
    def agg(subset: list[dict[str, Any]]) -> dict[str, Any]:
        by_arm: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for r in subset:
            by_arm[r["arm"]].append(r)
        res = {}
        for arm, items in sorted(by_arm.items()):
            n = len(items)
            ok = sum(1 for r in items if r["task_correct"])
            val_ok = sum(1 for r in items if r["value_correct"])
            ev_ok = sum(1 for r in items if r["evidence_correct"])
            stale = sum(1 for r in items if r["stale_reuse"])
            abst = sum(1 for r in items if r["abstained"])
            terr = sum(r["tool_errors"] for r in items)
            perr = sum(r["protocol_errors"] for r in items)
            ovf = sum(1 for r in items if r["context_overflow"])
            aerr = sum(1 for r in items if r["arith_error"])
            ptoks = [r["prompt_tokens"] for r in items]
            gtoks = [r["generated_tokens"] for r in items]
            ttoks = [r["total_tokens"] for r in items]
            calls = [r["model_calls"] for r in items]
            ms = [r["e2e_ms"] for r in items]
            res[arm] = {
                "n_tasks": n,
                "task_correct": ok,
                "accuracy": round(ok / n, 4) if n else None,
                "value_correct": val_ok,
                "evidence_correct": ev_ok,
                "stale_reuse": stale,
                "abstentions": abst,
                "tool_errors": terr,
                "protocol_errors": perr,
                "context_overflows": ovf,
                "arith_errors": aerr,
                "sum_model_calls": sum(calls),
                "sum_prompt_tokens": sum(ptoks),
                "sum_generated_tokens": sum(gtoks),
                "sum_total_tokens": sum(ttoks),
                "median_prompt_tokens": round(statistics.median(ptoks), 1),
                "median_e2e_ms": round(statistics.median(ms), 2),
                "p95_e2e_ms": round(_percentile(ms, 0.95) or 0.0, 2),
                "sum_e2e_ms": round(sum(ms), 2),
                "tokens_per_correct_task": round(sum(ttoks) / ok, 1) if ok else None,
                "sec_per_correct_task": round((sum(ms) / 1000.0) / ok, 3) if ok else None,
                "cached_prompt_tokens": None,
                "inference_cost_usd": None,
            }
        return res

    # Paired cluster-level bootstrap CIs (arm - A_native) over held-out clusters
    by_cluster_arm: dict[tuple[str, str], dict[str, Any]] = {}
    heldout_clusters = sorted({r["cluster_id"] for r in rows if r["split"] == "heldout"})
    for r in rows:
        if r["split"] == "heldout":
            by_cluster_arm[(r["cluster_id"], r["arm"])] = r
    arms = sorted({r["arm"] for r in rows})
    paired_cis: dict[str, Any] = {}
    for arm in arms:
        if arm == "A_native":
            continue
        p_diffs, t_diffs, ms_diffs, call_diffs, acc_diffs = [], [], [], [], []
        for cid in heldout_clusters:
            a = by_cluster_arm.get((cid, "A_native"))
            b = by_cluster_arm.get((cid, arm))
            if a and b:
                p_diffs.append(b["prompt_tokens"] - a["prompt_tokens"])
                t_diffs.append(b["total_tokens"] - a["total_tokens"])
                ms_diffs.append(b["e2e_ms"] - a["e2e_ms"])
                call_diffs.append(b["model_calls"] - a["model_calls"])
                acc_diffs.append((1.0 if b["task_correct"] else 0.0) - (1.0 if a["task_correct"] else 0.0))
        paired_cis[arm] = {
            "n_clusters": len(p_diffs),
            "prompt_tokens_diff_mean_ci95": _bootstrap_mean_ci(p_diffs),
            "total_tokens_diff_mean_ci95": _bootstrap_mean_ci(t_diffs),
            "e2e_ms_diff_mean_ci95": _bootstrap_mean_ci(ms_diffs),
            "model_calls_diff_mean_ci95": _bootstrap_mean_ci(call_diffs),
            "accuracy_diff_mean_ci95": _bootstrap_mean_ci(acc_diffs),
        }

    # Per-task wins/losses vs A_native
    by_task_arm: dict[tuple[str, str], dict[str, Any]] = {(r["task_id"], r["arm"]): r for r in rows}
    task_ids = sorted({r["task_id"] for r in rows})
    per_task = {}
    for tid in task_ids:
        base = by_task_arm.get((tid, "A_native"))
        entry = {}
        for arm in arms:
            r = by_task_arm.get((tid, arm))
            if not r:
                continue
            entry[arm] = {
                "ok": r["task_correct"],
                "val": r["final_value"],
                "calls": r["model_calls"],
                "ptok": r["prompt_tokens"],
                "ms": r["e2e_ms"],
                "ptok_vs_native": (r["prompt_tokens"] - base["prompt_tokens"]) if base else None,
            }
        per_task[tid] = entry

    # Real-model break-even points (smallest task/category where KIVE arm beats A_native with ok >= native)
    breakeven_llm = {"prompt_tokens": {}, "total_tokens": {}, "latency_ms": {}}
    for arm in arms:
        if arm == "A_native":
            continue
        tok_wins = []
        tot_wins = []
        lat_wins = []
        for tid in task_ids:
            a = by_task_arm.get((tid, "A_native"))
            b = by_task_arm.get((tid, arm))
            if not (a and b):
                continue
            if b["task_correct"] and b["prompt_tokens"] < a["prompt_tokens"]:
                tok_wins.append({"task_id": tid, "diff": b["prompt_tokens"] - a["prompt_tokens"], "arm_ptok": b["prompt_tokens"], "native_ptok": a["prompt_tokens"]})
            if b["task_correct"] and b["total_tokens"] < a["total_tokens"]:
                tot_wins.append({"task_id": tid, "diff": b["total_tokens"] - a["total_tokens"]})
            if b["task_correct"] and b["e2e_ms"] < a["e2e_ms"]:
                lat_wins.append({"task_id": tid, "diff_ms": round(b["e2e_ms"] - a["e2e_ms"], 2)})
        breakeven_llm["prompt_tokens"][arm] = tok_wins
        breakeven_llm["total_tokens"][arm] = tot_wins
        breakeven_llm["latency_ms"][arm] = lat_wins

    return {
        "overall": agg(rows),
        "dev_split": agg([r for r in rows if r["split"] == "dev"]),
        "heldout_split": agg([r for r in rows if r["split"] == "heldout"]),
        "blind_tasks": agg([r for r in rows if r["blind"]]),
        "known_symbol_tasks": agg([r for r in rows if not r["blind"]]),
        "paired_heldout_vs_native_ci95": paired_cis,
        "per_task": per_task,
        "llm_wins_vs_native": breakeven_llm,
    }


def summarize_engine_sweep(path: Path) -> dict[str, Any]:
    rows = _load_jsonl(path)
    sweeps: dict[str, Any] = {}
    for sweep_name in ("repo_size", "source_lines", "dep_depth", "repeats", "mod_freq", "topology", "edge_case"):
        sub = [r for r in rows if r["sweep"] == sweep_name]
        if not sub:
            continue
        if sweep_name in ("repo_size", "source_lines", "dep_depth"):
            grouped: dict[tuple[Any, str, str], list[dict[str, Any]]] = defaultdict(list)
            for r in sub:
                grouped[(r["param_value"], r["arm"], r["phase"])].append(r)
            table = {}
            for (pv, arm, ph), items in sorted(grouped.items(), key=lambda x: (str(x[0][0]), x[0][1], x[0][2])):
                r = items[0]
                table.setdefault(str(pv), {}).setdefault(ph, {})[arm] = {
                    "elapsed_ms": r["elapsed_ms"],
                    "resp_model_bytes": r["resp_model_bytes"],
                    "source_bytes": r["source_bytes"],
                    "parses": r["parses"],
                    "correct": r["correct"],
                }
            sweeps[sweep_name] = table
        elif sweep_name == "repeats":
            by_arm: dict[str, list[dict[str, Any]]] = defaultdict(list)
            for r in sub:
                by_arm[r["arm"]].append(r)
            points = {}
            for arm, items in by_arm.items():
                items.sort(key=lambda x: x["step"])
                cum_ms = 0.0
                cum_bytes = 0
                snap = {}
                for r in items:
                    cum_ms += r["elapsed_ms"]
                    cum_bytes += r["resp_model_bytes"]
                    step1 = r["step"] + 1
                    if step1 in (1, 2, 5, 10, 25, 50, 100):
                        snap[str(step1)] = {
                            "cum_ms": round(cum_ms, 3),
                            "cum_resp_bytes": cum_bytes,
                            "cum_resp_plus_def_bytes": cum_bytes + r["tool_def_model_bytes"],
                            "step_ms": r["elapsed_ms"],
                        }
                points[arm] = snap
            sweeps[sweep_name] = points
        elif sweep_name == "mod_freq":
            grouped_mf: dict[tuple[float, str], list[dict[str, Any]]] = defaultdict(list)
            for r in sub:
                grouped_mf[(r["param_value"], r["arm"])].append(r)
            table = {}
            for (freq, arm), items in sorted(grouped_mf.items()):
                table.setdefault(str(freq), {})[arm] = {
                    "total_ms": round(sum(x["elapsed_ms"] for x in items), 3),
                    "median_ms": round(statistics.median(x["elapsed_ms"] for x in items), 4),
                    "stale": sum(1 for x in items if x["stale"]),
                    "incorrect": sum(1 for x in items if not x["correct"]),
                }
            sweeps[sweep_name] = table
        else:
            grouped_t: dict[tuple[str, str], dict[str, Any]] = {}
            for r in sub:
                grouped_t.setdefault(str(r["label"]), {})[r["arm"]] = {
                    "correct": r["correct"],
                    "stale": r["stale"],
                    "elapsed_ms": r["elapsed_ms"],
                    "resp_model_bytes": r["resp_model_bytes"],
                    "parses": r["parses"],
                }
            sweeps[sweep_name] = grouped_t
    return sweeps


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--pilot", type=Path, default=REPO_ROOT / "target" / "m51-pilot" / "results.jsonl")
    p.add_argument("--sweep", type=Path, default=REPO_ROOT / "target" / "m51-engine-sweep" / "raw.jsonl")
    p.add_argument("--repro-orig", type=Path, default=REPO_ROOT / "target" / "m51-repro-original" / "results.jsonl")
    p.add_argument("--repro-sens", type=Path, default=REPO_ROOT / "target" / "m51-repro-sensitivity" / "results.jsonl")
    p.add_argument("--out", type=Path, default=REPO_ROOT / "target" / "m51-analysis.json")
    args = p.parse_args()

    summary = {
        "repro_original": summarize_repro(args.repro_orig),
        "repro_sensitivity": summarize_repro(args.repro_sens),
        "pilot": summarize_pilot(_load_jsonl(args.pilot)),
        "engine_sweep": summarize_engine_sweep(args.sweep),
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(f"Wrote analysis summary to {args.out}")


if __name__ == "__main__":
    main()
