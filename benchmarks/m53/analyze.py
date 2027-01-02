"""Statistical analysis for M5.3 ablation, zero-LLM sweep, and Ollama benchmarks."""

from __future__ import annotations

import json
import math
import random
import statistics
from collections import defaultdict
from pathlib import Path
from typing import Any

import argparse
from collections import Counter
from runs import write, sha


def validate(rows):
    counts = dict(continuity_200L=25, ref_200L=10, multi_size=32, dep_depth=24,
                  repeat_session=24, autonomous_freeform=12)
    keys = {(r["suite"], r["block_id"], r["step_label"], r["arm"]) for r in rows}
    if len(keys) != len(rows) or Counter(r["suite"] for r in rows) != counts:
        raise ValueError("partial or duplicate run, preserve raw outcomes and withhold aggregate")
    core = {"B_native_opt_nodigest", "C_kive_inline_full", "E_kive_compact", "G_kive_compact_source"}
    session = core - {"G_kive_compact_source"}
    expected = set()

    def block(suite, name, arms, step="single"):
        expected.update((suite, name, step, arm) for arm in arms)

    for i in range(1, 6):
        block("continuity_200L", f"L200_r{i}", core | {"B2_native_opt_digest"})
    for i in range(1, 4):
        arms = {"D_kive_prog_full", "F_kive_compact_ans", "E_kive_compact_audit"}
        block("ref_200L", f"L200_ref_r{i}", arms | ({"A_native_full"} if i == 1 else set()))
    for i in (1, 2):
        for size in (100, 500, 1000, 2000):
            block("multi_size", f"L{size}_s{i}", core)
        for d in (1, 3, 5):
            block("dep_depth", f"d{d}_s{i}", core)
        for step in ("initial", "repeat", "edit_45", "restart"):
            block("repeat_session", f"rep_s{i}", session, step)
    for scenario in ("known_200L", "edit_45", "delete_dep", "blind_timeout"):
        block("autonomous_freeform", scenario, session, scenario)
    if keys != expected:
        raise ValueError("unplanned or missing arm, step or block")
    for r in rows:
        if not r.get("cache_accounting_complete") or r["first_turn_cached_tokens"] is None:
            raise ValueError("attempt or cache telemetry incomplete, cannot compare token counts")
        if (len(r["trace"]) != r["model_calls"] or
                r["first_turn_cached_tokens"] != r["trace"][0]["prompt_eval_cached_count"] or
                sum(t["prompt_eval_cached_count"] for t in r["trace"]) != r["cached_prompt_tokens"] or
                r["uncached_prompt_tokens"] != r["prompt_tokens"] - r["cached_prompt_tokens"]):
            raise ValueError("trace accounting mismatch")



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
            "first_turn_credit_mean": statistics.mean(r["first_turn_cached_tokens"] for r in sub),
            "post_edit_answered": sum(r["post_edit"] and r["answered"] and r["final_value"] is not None for r in sub),
            "stale_values": sum(r["stale_value"] for r in sub),
            "stale_engine": sum(r["stale_engine"] for r in sub),
            "stale_evidence": sum(r["stale_evidence"] for r in sub),
            "abstained": sum(r["abstained"] for r in sub),
            "stale": sum(1 for r in sub if r["stale_reuse"]),
            "wrong": sum(not r["error"] and not r["task_correct"] for r in sub),
            "limit": sum(r["error"] == "turn_limit_exceeded" for r in sub),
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
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    folder = parser.parse_args().folder
    raw = folder / "results.jsonl"
    rows = [json.loads(ln) for ln in raw.read_bytes().splitlines() if ln.strip()]
    validate(rows)
    meta = json.loads((folder / "run.json").read_bytes())
    if meta["kind"] != "ollama" or meta["milestone"] != "M5.3.1":
        raise ValueError("incompatible run identity")
    ctrl = [r for r in rows if r["experiment_kind"] == "controlled"]
    auto = [r for r in rows if r["experiment_kind"] == "autonomous"]

    suites = {s: _agg([r for r in ctrl if r["suite"] == s]) for s in sorted({r["suite"] for r in ctrl})}
    by_depth = {str(d): _agg([r for r in ctrl if r["suite"] == "dep_depth" and r["dep_depth"] == d]) for d in sorted({r["dep_depth"] for r in ctrl if r["suite"] == "dep_depth"})}
    by_step = {st: _agg([r for r in ctrl if r["suite"] == "repeat_session" and r["step_label"] == st]) for st in ("initial", "repeat", "edit_45", "restart")}

    # Paired bootstrap CIs vs B_native_opt_nodigest across continuity_200L + multi_size (all d=1 controlled blocks)
    by_blk: dict[str, dict[str, dict[str, Any]]] = defaultdict(dict)
    for r in ctrl:
        if r["suite"] in ("continuity_200L", "multi_size"):
            by_blk[r["block_id"]][r["arm"]] = r
    paired_d1: dict[str, Any] = {}
    for arm in ("C_kive_inline_full", "E_kive_compact", "G_kive_compact_source"):
        ud, pd, td, md = [], [], [], []
        native_ok = treatment_ok = 0
        for bid, d in sorted(by_blk.items()):
            a, b = d.get("B_native_opt_nodigest"), d.get(arm)
            if not a or not b:
                raise ValueError(f"incomplete pair {bid} {arm}")
            native_ok += int(a["task_correct"])
            treatment_ok += int(b["task_correct"])
            ud.append(b["uncached_prompt_tokens"] - a["uncached_prompt_tokens"])
            pd.append(b["prompt_tokens"] - a["prompt_tokens"])
            td.append(b["total_tokens"] - a["total_tokens"])
            md.append(b["e2e_ms"] - a["e2e_ms"])
        paired_d1[arm] = {
            "n_pairs": len(ud), "native_correct": native_ok, "treatment_correct": treatment_ok,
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
        native_ok = treatment_ok = 0
        for bid, d in sorted(by_dp.items()):
            a, b = d.get("B_native_opt_nodigest"), d.get(arm)
            if not a or not b:
                raise ValueError(f"incomplete pair {bid} {arm}")
            native_ok += int(a["task_correct"])
            treatment_ok += int(b["task_correct"])
            ud.append(b["uncached_prompt_tokens"] - a["uncached_prompt_tokens"])
            md.append(b["e2e_ms"] - a["e2e_ms"])
            cd.append(b["model_calls"] - a["model_calls"])
        paired_deep[arm] = {
            "n_pairs": len(ud), "native_correct": native_ok, "treatment_correct": treatment_ok,
            "uncached_diff_ci95": _boot_ci(ud),
            "e2e_ms_diff_ci95": _boot_ci(md),
            "calls_diff_ci95": _boot_ci(cd),
        }

    out = {
        "results_sha256": sha(raw), "run_id": meta["run_id"],
        "estimand": "All paired attempts, including failures. Compare accuracy before cost.",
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
    out_path = folder / "analysis.json"
    write(out_path, out)
    print(f"Wrote {out_path}: {len(ctrl)} controlled, {len(auto)} autonomous")


if __name__ == "__main__":
    main()
