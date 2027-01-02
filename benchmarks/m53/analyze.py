"""Statistical analysis for M5.3 ablation, zero-LLM sweep, and Ollama benchmarks."""

from __future__ import annotations

import json
import math
import random
import statistics
from collections import defaultdict
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]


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
    pt = sum(diffs) / len(diffs)
    if len(diffs) == 1:
        return [round(pt, 3), round(pt, 3), round(pt, 3)]
    rng = random.Random(seed)
    n = len(diffs)
    boots = sorted(sum(diffs[rng.randrange(n)] for _ in range(n)) / n for _ in range(n_boot))
    return [round(pt, 3), round(boots[int(0.025 * n_boot)], 3), round(boots[int(0.975 * n_boot)], 3)]


def _agg(items: list[dict[str, Any]]) -> dict[str, Any]:
    by_arm: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in items:
        by_arm[r["arm"]].append(r)
    out = {}
    for arm, sub in sorted(by_arm.items()):
        n = len(sub)
        ok = sum(1 for r in sub if r["task_correct"])
        pt = [r["prompt_tokens"] for r in sub]
        ca = [r["cached_prompt_tokens"] for r in sub]
        un = [r["uncached_prompt_tokens"] for r in sub]
        gt = [r["generated_tokens"] for r in sub]
        tt = [r["total_tokens"] for r in sub]
        ms = [r["e2e_ms"] for r in sub]
        em = [r["engine_ms"] for r in sub]
        pm = [r["prompt_eval_ms"] for r in sub]
        ev = [r["eval_ms"] for r in sub]
        rb = [r["tool_response_bytes"] for r in sub]
        out[arm] = {
            "n": n,
            "ok": ok,
            "accuracy": round(ok / n, 4),
            "stale": sum(1 for r in sub if r["stale_reuse"]),
            "loop_fail": sum(1 for r in sub if r["loop_failure"]),
            "tool_fail": sum(1 for r in sub if r["tool_failure"]),
            "audit_recovered": sum(1 for r in sub if r["audit_recovered"]),
            "calls_mean": round(statistics.mean(r["model_calls"] for r in sub), 2),
            "ptok_mean": round(statistics.mean(pt), 1),
            "ptok_median": round(statistics.median(pt), 1),
            "ptok_min": min(pt),
            "ptok_max": max(pt),
            "cached_mean": round(statistics.mean(ca), 1),
            "uncached_mean": round(statistics.mean(un), 1),
            "uncached_median": round(statistics.median(un), 1),
            "uncached_min": min(un),
            "uncached_max": max(un),
            "gtok_mean": round(statistics.mean(gt), 1),
            "ttok_mean": round(statistics.mean(tt), 1),
            "resp_bytes_mean": round(statistics.mean(rb), 1),
            "e2e_ms_mean": round(statistics.mean(ms), 1),
            "e2e_ms_median": round(statistics.median(ms), 1),
            "e2e_ms_min": round(min(ms), 1),
            "e2e_ms_max": round(max(ms), 1),
            "e2e_ms_p95": round(_pct(ms, 0.95) or 0.0, 1) if n >= 5 else None,
            "engine_ms_mean": round(statistics.mean(em), 2),
            "prompt_eval_ms_mean": round(statistics.mean(pm), 1),
            "eval_ms_mean": round(statistics.mean(ev), 1),
            "uncached_per_correct": round(sum(un) / ok, 1) if ok else None,
            "sec_per_correct": round((sum(ms) / 1000.0) / ok, 3) if ok else None,
        }
    return out


def main() -> None:
    rows = [json.loads(ln) for ln in (REPO_ROOT / "target" / "m53-ollama" / "results.jsonl").read_text(encoding="utf-8").splitlines() if ln.strip()]
    ctrl = [r for r in rows if r["experiment_kind"] == "controlled"]
    auto = [r for r in rows if r["experiment_kind"] == "autonomous"]

    suites = {s: _agg([r for r in ctrl if r["suite"] == s]) for s in sorted({r["suite"] for r in ctrl})}
    by_depth = {str(d): _agg([r for r in ctrl if r["suite"] == "dep_depth" and r["dep_depth"] == d]) for d in sorted({r["dep_depth"] for r in ctrl if r["suite"] == "dep_depth"})}
    by_step = {st: _agg([r for r in ctrl if r["suite"] == "repeat_session" and r["step_label"] == st]) for st in ("cold", "warm", "edit_45", "restart")}

    # Paired bootstrap CIs vs B_native_opt_nodigest across continuity_200L + multi_size (all d=1 controlled blocks)
    by_blk: dict[str, dict[str, dict[str, Any]]] = defaultdict(dict)
    for r in ctrl:
        if r["suite"] in ("continuity_200L", "multi_size"):
            by_blk[r["block_id"]][r["arm"]] = r
    paired_d1: dict[str, Any] = {}
    for arm in ("C_kive_inline_full", "E_kive_compact", "G_kive_compact_source"):
        ud, pd, td, md = [], [], [], []
        for bid, d in sorted(by_blk.items()):
            a, b = d.get("B_native_opt_nodigest"), d.get(arm)
            if a and b and a["task_correct"] and b["task_correct"]:
                ud.append(b["uncached_prompt_tokens"] - a["uncached_prompt_tokens"])
                pd.append(b["prompt_tokens"] - a["prompt_tokens"])
                td.append(b["total_tokens"] - a["total_tokens"])
                md.append(b["e2e_ms"] - a["e2e_ms"])
        paired_d1[arm] = {
            "n_pairs": len(ud),
            "uncached_diff_ci95": _boot_ci(ud),
            "ptok_diff_ci95": _boot_ci(pd),
            "ttok_diff_ci95": _boot_ci(td),
            "e2e_ms_diff_ci95": _boot_ci(md),
        }

    # Same on depth >= 3
    by_dp: dict[str, dict[str, dict[str, Any]]] = defaultdict(dict)
    for r in ctrl:
        if r["suite"] == "dep_depth" and r["dep_depth"] >= 3:
            by_dp[r["block_id"]][r["arm"]] = r
    paired_deep: dict[str, Any] = {}
    for arm in ("C_kive_inline_full", "E_kive_compact", "G_kive_compact_source"):
        ud, md, cd = [], [], []
        for bid, d in sorted(by_dp.items()):
            a, b = d.get("B_native_opt_nodigest"), d.get(arm)
            if a and b and a["task_correct"] and b["task_correct"]:
                ud.append(b["uncached_prompt_tokens"] - a["uncached_prompt_tokens"])
                md.append(b["e2e_ms"] - a["e2e_ms"])
                cd.append(b["model_calls"] - a["model_calls"])
        paired_deep[arm] = {
            "n_pairs": len(ud),
            "uncached_diff_ci95": _boot_ci(ud),
            "e2e_ms_diff_ci95": _boot_ci(md),
            "calls_diff_ci95": _boot_ci(cd),
        }

    out = {
        "total_rows": len(rows),
        "controlled_rows": len(ctrl),
        "autonomous_rows": len(auto),
        "suites": suites,
        "by_depth": by_depth,
        "repeat_by_step": by_step,
        "autonomous": _agg(auto),
        "paired_d1_vs_native_nodigest": paired_d1,
        "paired_deep_vs_native_nodigest": paired_deep,
    }
    out_path = REPO_ROOT / "target" / "m53-analysis.json"
    out_path.write_text(json.dumps(out, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {out_path}: {len(ctrl)} controlled, {len(auto)} autonomous")


if __name__ == "__main__":
    main()
