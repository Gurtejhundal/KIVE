"""Statistical analysis and break-even evaluator for M5.2."""

from __future__ import annotations

import argparse
import json
import math
import random
import statistics
from collections import defaultdict
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
ARMS = ("A_native_opt", "B_kive_minimal_inline", "C_kive_minimal_progressive")


def _load(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    return [json.loads(ln) for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]


def _pct(vals: list[float], p: float) -> float | None:
    if not vals:
        return None
    s = sorted(vals)
    i = (len(s) - 1) * p
    lo, hi = math.floor(i), math.ceil(i)
    return s[lo] if lo == hi else s[lo] + (s[hi] - s[lo]) * (i - lo)


def _boot_ci(diffs: list[float], n_boot: int = 2000, seed: int = 42) -> list[float] | None:
    if not diffs:
        return None
    point = sum(diffs) / len(diffs)
    if len(diffs) == 1:
        return [round(point, 3), round(point, 3), round(point, 3)]
    rng = random.Random(seed)
    n = len(diffs)
    boots = sorted(sum(diffs[rng.randrange(n)] for _ in range(n)) / n for _ in range(n_boot))
    return [round(point, 3), round(boots[int(0.025 * n_boot)], 3), round(boots[int(0.975 * n_boot)], 3)]


def _agg(items: list[dict[str, Any]]) -> dict[str, Any]:
    out = {}
    for arm in ARMS:
        sub = [r for r in items if r["arm"] == arm]
        if not sub:
            continue
        n = len(sub)
        ok = sum(1 for r in sub if r["task_correct"])
        ans_ok = sum(1 for r in sub if r["answer_only_correct"])
        ev_ok = sum(1 for r in sub if r["evidence_correct"])
        stale = sum(1 for r in sub if r["stale_reuse"])
        guess = sum(1 for r in sub if r["incorrect_guess"])
        tfail = sum(1 for r in sub if r["tool_failure"])
        gunk = sum(1 for r in sub if r["genuine_unknown"])
        ovf = sum(1 for r in sub if r["context_overflow"])
        trunc = sum(1 for r in sub if r["context_truncated"])
        loops = sum(r["loop_detections"] for r in sub)
        ptoks = [r["prompt_tokens"] for r in sub]
        gtoks = [r["generated_tokens"] for r in sub]
        ttoks = [r["total_tokens"] for r in sub]
        ms = [r["e2e_ms"] for r in sub]
        calls = [r["model_calls"] for r in sub]
        out[arm] = {
            "n": n,
            "task_correct": ok,
            "accuracy": round(ok / n, 4),
            "answer_only_correct": ans_ok,
            "evidence_correct": ev_ok,
            "stale_reuse": stale,
            "incorrect_guess": guess,
            "tool_failure": tfail,
            "genuine_unknown": gunk,
            "loop_detections": loops,
            "context_overflow": ovf,
            "context_truncated": trunc,
            "sum_calls": sum(calls),
            "mean_calls": round(statistics.mean(calls), 3),
            "sum_prompt_tokens": sum(ptoks),
            "mean_prompt_tokens": round(statistics.mean(ptoks), 1),
            "median_prompt_tokens": round(statistics.median(ptoks), 1),
            "sum_generated_tokens": sum(gtoks),
            "sum_total_tokens": sum(ttoks),
            "mean_total_tokens": round(statistics.mean(ttoks), 1),
            "median_e2e_ms": round(statistics.median(ms), 2),
            "mean_e2e_ms": round(statistics.mean(ms), 2),
            "p95_e2e_ms": round(_pct(ms, 0.95) or 0.0, 2),
            "sum_e2e_ms": round(sum(ms), 2),
            "prompt_tokens_per_correct": round(sum(ptoks) / ok, 1) if ok else None,
            "total_tokens_per_correct": round(sum(ttoks) / ok, 1) if ok else None,
            "sec_per_correct": round((sum(ms) / 1000.0) / ok, 3) if ok else None,
            "sum_tool_resp_bytes": sum(r["tool_response_bytes"] for r in sub),
            "sum_engine_ms": round(sum(r["engine_ms"] for r in sub), 2),
            "sum_prompt_eval_ms": round(sum(r["prompt_eval_ms"] for r in sub), 1),
            "sum_eval_ms": round(sum(r["eval_ms"] for r in sub), 1),
            "sum_fallback_reads": sum(r["fallback_reads"] for r in sub),
            "cached_prompt_tokens": None,
            "inference_cost_usd": None,
        }
    return out


def _reduction(base: float | None, arm_val: float | None) -> float | None:
    if base is None or arm_val is None or base == 0:
        return None
    return round((base - arm_val) / base, 4)


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--results", type=Path, default=REPO_ROOT / "target" / "m52-pilot" / "results.jsonl")
    p.add_argument("--out", type=Path, default=REPO_ROOT / "target" / "m52-analysis.json")
    args = p.parse_args()

    rows = _load(args.results)
    # Only include complete 3-arm blocks for paired comparisons
    by_block: dict[str, dict[str, dict[str, Any]]] = defaultdict(dict)
    for r in rows:
        by_block[r["block_id"]][r["arm"]] = r
    complete_blocks = {bid: d for bid, d in by_block.items() if all(a in d for a in ARMS)}
    complete_rows = [r for bid in sorted(complete_blocks) for r in complete_blocks[bid].values()]

    supported_rows = [r for r in complete_rows if r["supported"]]
    unsupported_rows = [r for r in complete_rows if not r["supported"]]
    ev_rows = [r for r in supported_rows if r["evidence_required"]]
    ans_rows = [r for r in supported_rows if not r["evidence_required"]]

    # Paired comparisons vs A_native_opt (all attempts AND both-correct subset)
    paired_all: dict[str, Any] = {}
    paired_both_ok: dict[str, Any] = {}
    for arm in ("B_kive_minimal_inline", "C_kive_minimal_progressive"):
        p_d, t_d, m_d, c_d, a_d = [], [], [], [], []
        p_ok, t_ok, m_ok, c_ok = [], [], [], []
        for bid, d in sorted(complete_blocks.items()):
            a, b = d["A_native_opt"], d[arm]
            if not a["supported"]:
                continue
            p_d.append(b["prompt_tokens"] - a["prompt_tokens"])
            t_d.append(b["total_tokens"] - a["total_tokens"])
            m_d.append(b["e2e_ms"] - a["e2e_ms"])
            c_d.append(b["model_calls"] - a["model_calls"])
            a_d.append((1.0 if b["task_correct"] else 0.0) - (1.0 if a["task_correct"] else 0.0))
            if a["task_correct"] and b["task_correct"]:
                p_ok.append(b["prompt_tokens"] - a["prompt_tokens"])
                t_ok.append(b["total_tokens"] - a["total_tokens"])
                m_ok.append(b["e2e_ms"] - a["e2e_ms"])
                c_ok.append(b["model_calls"] - a["model_calls"])
        paired_all[arm] = {
            "n_blocks": len(p_d),
            "ptok_diff_ci95": _boot_ci(p_d),
            "ttok_diff_ci95": _boot_ci(t_d),
            "ms_diff_ci95": _boot_ci(m_d),
            "calls_diff_ci95": _boot_ci(c_d),
            "acc_diff_ci95": _boot_ci(a_d),
        }
        paired_both_ok[arm] = {
            "n_pairs": len(p_ok),
            "ptok_diff_ci95": _boot_ci(p_ok),
            "ttok_diff_ci95": _boot_ci(t_ok),
            "ms_diff_ci95": _boot_ci(m_ok),
            "calls_diff_ci95": _boot_ci(c_ok),
        }

    # Source-size breakdown (categories A_known / F_evidence, TTL realistic repos)
    size_table: dict[str, Any] = {}
    for sz in sorted({r["line_count"] for r in supported_rows if r["category"] in ("A_known", "F_evidence")}):
        sub_ev = [r for r in supported_rows if r["line_count"] == sz and r["category"] == "F_evidence"]
        sub_ans = [r for r in supported_rows if r["line_count"] == sz and r["category"] == "A_known"]
        size_table[str(sz)] = {
            "evidence_required": _agg(sub_ev),
            "answer_only": _agg(sub_ans),
        }

    # Dependency depth breakdown
    depth_table: dict[str, Any] = {}
    for dp in sorted({r["dep_depth"] for r in supported_rows if r["category"] == "C_depth"}):
        depth_table[str(dp)] = _agg([r for r in supported_rows if r["category"] == "C_depth" and r["dep_depth"] == dp])

    # Category breakdown
    cat_table = {cat: _agg([r for r in complete_rows if r["category"] == cat]) for cat in sorted({r["category"] for r in complete_rows})}

    # Repeat session curve
    rep_blocks = ["B19_rep_cold", "B20_rep_warm1", "B21_rep_warm2", "B22_rep_restart"]
    repeat_curve: dict[str, Any] = {a: [] for a in ARMS}
    for arm in ARMS:
        cp, ct, cm = 0, 0, 0.0
        for bid in rep_blocks:
            r = complete_blocks.get(bid, {}).get(arm)
            if not r:
                continue
            cp += r["prompt_tokens"]
            ct += r["total_tokens"]
            cm += r["e2e_ms"]
            repeat_curve[arm].append({
                "block_id": bid,
                "prompt_tokens": r["prompt_tokens"],
                "cum_prompt_tokens": cp,
                "cum_total_tokens": ct,
                "cum_e2e_ms": round(cm, 2),
                "task_correct": r["task_correct"],
            })

    # Per-block reductions table
    per_block: dict[str, Any] = {}
    for bid in sorted(complete_blocks):
        a = complete_blocks[bid]["A_native_opt"]
        b = complete_blocks[bid]["B_kive_minimal_inline"]
        c = complete_blocks[bid]["C_kive_minimal_progressive"]
        per_block[bid] = {
            "category": a["category"],
            "lines": a["line_count"],
            "depth": a["dep_depth"],
            "ev_req": a["evidence_required"],
            "supported": a["supported"],
            "A": {"ok": a["task_correct"], "ans_ok": a["answer_only_correct"], "val": a["final_value"], "calls": a["model_calls"], "ptok": a["prompt_tokens"], "ttok": a["total_tokens"], "ms": a["e2e_ms"], "err": a["error"]},
            "B": {"ok": b["task_correct"], "ans_ok": b["answer_only_correct"], "val": b["final_value"], "calls": b["model_calls"], "ptok": b["prompt_tokens"], "ttok": b["total_tokens"], "ms": b["e2e_ms"], "err": b["error"], "ptok_red": _reduction(a["prompt_tokens"], b["prompt_tokens"]), "ms_red": _reduction(a["e2e_ms"], b["e2e_ms"])},
            "C": {"ok": c["task_correct"], "ans_ok": c["answer_only_correct"], "val": c["final_value"], "calls": c["model_calls"], "ptok": c["prompt_tokens"], "ttok": c["total_tokens"], "ms": c["e2e_ms"], "err": c["error"], "ptok_red": _reduction(a["prompt_tokens"], c["prompt_tokens"]), "ms_red": _reduction(a["e2e_ms"], c["e2e_ms"])},
        }

    # First break-even (where BOTH A and KIVE succeeded!)
    first_be: dict[str, Any] = {}
    for arm_key, arm_name in (("B", "B_kive_minimal_inline"), ("C", "C_kive_minimal_progressive")):
        tok_wins = [bid for bid, d in per_block.items() if d["supported"] and d["A"]["ok"] and d[arm_key]["ok"] and d[arm_key]["ptok"] < d["A"]["ptok"]]
        ttok_wins = [bid for bid, d in per_block.items() if d["supported"] and d["A"]["ok"] and d[arm_key]["ok"] and d[arm_key]["ttok"] < d["A"]["ttok"]]
        ms_wins = [bid for bid, d in per_block.items() if d["supported"] and d["A"]["ok"] and d[arm_key]["ok"] and d[arm_key]["ms"] < d["A"]["ms"]]
        call_wins = [bid for bid, d in per_block.items() if d["supported"] and d["A"]["ok"] and d[arm_key]["ok"] and d[arm_key]["calls"] < d["A"]["calls"]]
        all_tok_wins = [bid for bid, d in per_block.items() if d["supported"] and d[arm_key]["ptok"] < d["A"]["ptok"]]
        all_ms_wins = [bid for bid, d in per_block.items() if d["supported"] and d[arm_key]["ms"] < d["A"]["ms"]]
        first_be[arm_name] = {
            "both_ok_ptok_wins": tok_wins,
            "both_ok_ttok_wins": ttok_wins,
            "both_ok_ms_wins": ms_wins,
            "both_ok_call_wins": call_wins,
            "all_attempt_ptok_wins": all_tok_wins,
            "all_attempt_ms_wins": all_ms_wins,
        }

    # Time breakdown across all complete supported rows
    overhead = {}
    for arm in ARMS:
        sub = [r for r in supported_rows if r["arm"] == arm]
        if not sub:
            continue
        overhead[arm] = {
            "mean_prompt_eval_ms": round(statistics.mean(r["prompt_eval_ms"] for r in sub), 2),
            "mean_eval_ms": round(statistics.mean(r["eval_ms"] for r in sub), 2),
            "mean_load_ms": round(statistics.mean(r["load_ms"] for r in sub), 2),
            "mean_engine_ms": round(statistics.mean(r["engine_ms"] for r in sub), 2),
            "mean_e2e_ms": round(statistics.mean(r["e2e_ms"] for r in sub), 2),
            "mean_sys_prompt_bytes": round(statistics.mean(r["system_prompt_bytes"] for r in sub), 1),
            "mean_schema_bytes": round(statistics.mean(r["ollama_format_schema_bytes"] for r in sub), 1),
            "mean_tool_resp_bytes": round(statistics.mean(r["tool_response_bytes"] for r in sub), 1),
            "mean_ev_bytes": round(statistics.mean(r["evidence_bytes"] for r in sub), 1),
        }

    summary = {
        "complete_blocks": len(complete_blocks),
        "incomplete_blocks": sorted(set(by_block) - set(complete_blocks)),
        "total_rows": len(rows),
        "supported_overall": _agg(supported_rows),
        "unsupported_overall": _agg(unsupported_rows),
        "evidence_required_overall": _agg(ev_rows),
        "answer_only_overall": _agg(ans_rows),
        "paired_all_supported_vs_A": paired_all,
        "paired_both_correct_vs_A": paired_both_ok,
        "by_source_lines": size_table,
        "by_dep_depth": depth_table,
        "by_category": cat_table,
        "repeat_curve": repeat_curve,
        "first_breakeven": first_be,
        "overhead_breakdown": overhead,
        "per_block": per_block,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(f"Wrote M5.2 analysis to {args.out} (complete_blocks={len(complete_blocks)}, incomplete={len(summary['incomplete_blocks'])})")


if __name__ == "__main__":
    main()
