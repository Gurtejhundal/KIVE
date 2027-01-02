"""Statistical analyzer and pre-registered acceptance gate evaluator for M5.4.

Preserves all unsuccessful trials, Unknown abstentions, unclassified cache cells,
and negative results. Computes paired cluster-bootstrap 95% CIs by independent seed.
"""

from __future__ import annotations

import argparse
import json
import math
import random
from collections import defaultdict
from pathlib import Path
from typing import Any

LLM_FIELDS = (
    "logical_input_tokens",
    "uncached_input_tokens",
    "cached_input_tokens",
    "generated_tokens",
    "model_calls",
    "end_to_end_latency_ms",
    "monetary_cost_usd",
)

# Pre-registered acceptance targets reconciled with current research objectives
# (frozen before collecting headline live measurements). Note: passing these
# gates reflects *observed* behavior on the evaluated sample, never a universal
# correctness guarantee across unseen repositories or prompts.
ACCEPTANCE_TARGETS = {
    "uncached_input_tokens_reduction_min": 0.40,
    "monetary_cost_reduction_min": 0.25,
    "e2e_latency_reduction_min": 0.25,
    "verified_false_positive_rate_max": 0.0,
    "stale_reuse_rate_max": 0.0,
    "final_accuracy_delta_min": 0.0,
}


def _bootstrap_paired_ci(
    deltas: list[float],
    resamples: int = 10000,
    rng_seed: int = 540999,
) -> dict[str, float | int | None]:
    if not deltas:
        return {"n_clusters": 0, "mean": None, "ci_low": None, "ci_high": None}
    mean_val = sum(deltas) / len(deltas)
    if len(deltas) == 1:
        return {"n_clusters": 1, "mean": round(mean_val, 4), "ci_low": round(mean_val, 4), "ci_high": round(mean_val, 4)}
    rng = random.Random(rng_seed)
    n = len(deltas)
    samples = []
    for _ in range(resamples):
        s = sum(deltas[rng.randrange(n)] for _ in range(n)) / n
        samples.append(s)
    samples.sort()
    lo = samples[int(0.025 * resamples)]
    hi = samples[min(resamples - 1, int(0.975 * resamples))]
    return {"n_clusters": n, "mean": round(mean_val, 4), "ci_low": round(lo, 4), "ci_high": round(hi, 4)}


def analyze_run(run_dir: Path, resamples: int = 10000) -> dict[str, Any]:
    meta_path = run_dir / "meta.json"
    raw_path = run_dir / "rows.jsonl"
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    rows = [json.loads(line) for line in raw_path.read_text(encoding="utf-8").splitlines() if line.strip()]

    expected_cells = {
        (cell, seed, arm, step)
        for cell in meta["cache_cells"]
        for seed in meta["seeds"]
        for arm in meta["arms"]
        for step in range(meta["steps_per_history"])
    }
    seen_cells: set[tuple[Any, ...]] = set()
    statuses = set()
    for row in rows:
        key = (row["cache_cell"], row["seed"], row["arm"], row["step"])
        if key in seen_cells:
            raise ValueError(f"duplicate matrix cell: {key}")
        seen_cells.add(key)
        st = row.get("token_measurement_status")
        statuses.add(st)
        if st != "provider_reported":
            for field in LLM_FIELDS:
                if row.get(field) is not None:
                    raise ValueError(f"non-null LLM metric {field!r} in non-provider row {key}")
        elif meta.get("mode") == "offline_mock_adapter_only":
            raise ValueError("mock run cannot contain provider_reported rows")

    if seen_cells != expected_cells:
        missing = len(expected_cells - seen_cells)
        extra = len(seen_cells - expected_cells)
        raise ValueError(f"incomplete or mismatched matrix (missing={missing}, extra={extra})")
    if len(statuses) != 1:
        raise ValueError(f"mixed token_measurement_status values: {sorted(statuses)}")
    is_mock = next(iter(statuses)) != "provider_reported"

    by_arm: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        by_arm[row["arm"]].append(row)

    arm_summaries: dict[str, dict[str, Any]] = {}
    for arm in meta["arms"]:
        arows = by_arm[arm]
        n = len(arows)
        sup_rows = [r for r in arows if r["expected_status"] == "verified"]
        unk_rows = [r for r in arows if r["expected_status"] == "unknown"]
        verified_ok = sum(1 for r in arows if r["verified_correct"])
        final_ok = sum(1 for r in arows if r["final_answer_correct"])
        unk_ok = sum(1 for r in unk_rows if r["unknown_covered"])
        stale_val = sum(1 for r in arows if r["stale_value_reuse"])
        stale_ev = sum(1 for r in arows if r["stale_evidence_reuse"])
        false_pos = sum(1 for r in arows if r["false_verified"])
        false_unk = sum(1 for r in arows if r["false_unknown"])
        audits = sum(1 for r in arows if r["audit_requested"])
        eng_ms = [r["engine_latency_ms"] for r in arows if r["engine_latency_ms"] is not None]
        eng_sorted = sorted(eng_ms)
        median_eng = eng_sorted[len(eng_sorted) // 2] if eng_sorted else None

        arm_summaries[arm] = {
            "n_rows": n,
            "verified_correct_rate": round(verified_ok / n, 6),
            "final_answer_accuracy": round(final_ok / n, 6),
            "unknown_coverage": round(unk_ok / len(unk_rows), 6) if unk_rows else None,
            "supported_false_unknown": false_unk,
            "false_verified_count": false_pos,
            "stale_value_reuse_count": stale_val,
            "stale_evidence_reuse_count": stale_ev,
            "audit_frequency": round(audits / len(sup_rows), 6) if sup_rows else 0.0,
            "mean_tool_payload_bytes": round(sum(r["tool_payload_bytes"] for r in arows) / n, 2),
            "mean_wire_bytes": round(sum(r["wire_bytes"] for r in arows) / n, 2),
            "mean_engine_latency_ms": round(sum(eng_ms) / len(eng_ms), 4) if eng_ms else None,
            "median_engine_latency_ms": round(median_eng, 4) if median_eng is not None else None,
            "unclassified_worker_states": sum(1 for r in arows if r["worker_cache_state"] == "unclassified"),
            "unclassified_storage_states": sum(1 for r in arows if r["storage_cache_state"] == "unclassified"),
            **{f"mean_{f}": (None if is_mock else round(sum(r[f] for r in arows) / n, 4)) for f in LLM_FIELDS},
        }

    # Paired cluster-bootstrap totals per independent seed vs B_native_opt and vs C_kive_fresh
    cluster_totals: dict[tuple[str, int], dict[str, float]] = defaultdict(lambda: {"engine_ms": 0.0, "payload_bytes": 0.0})
    for row in rows:
        key = (row["arm"], row["seed"])
        cluster_totals[key]["engine_ms"] += row["engine_latency_ms"]
        cluster_totals[key]["payload_bytes"] += row["tool_payload_bytes"]
        if not is_mock:
            for f in ("uncached_input_tokens", "end_to_end_latency_ms", "monetary_cost_usd"):
                cluster_totals[key][f] = cluster_totals[key].get(f, 0.0) + float(row[f])

    paired_vs_b: dict[str, dict[str, Any]] = {}
    paired_vs_c: dict[str, dict[str, Any]] = {}
    seeds = meta["seeds"]
    for arm in meta["arms"]:
        if arm != "B_native_opt":
            paired_vs_b[arm] = {
                "engine_ms_delta": _bootstrap_paired_ci([cluster_totals[(arm, s)]["engine_ms"] - cluster_totals[("B_native_opt", s)]["engine_ms"] for s in seeds], resamples=resamples),
                "payload_bytes_delta": _bootstrap_paired_ci([cluster_totals[(arm, s)]["payload_bytes"] - cluster_totals[("B_native_opt", s)]["payload_bytes"] for s in seeds], resamples=resamples),
            }
            if not is_mock:
                for f in ("uncached_input_tokens", "end_to_end_latency_ms", "monetary_cost_usd"):
                    paired_vs_b[arm][f"{f}_delta"] = _bootstrap_paired_ci([cluster_totals[(arm, s)][f] - cluster_totals[("B_native_opt", s)][f] for s in seeds], resamples=resamples)
        if arm != "C_kive_fresh":
            paired_vs_c[arm] = {
                "engine_ms_delta": _bootstrap_paired_ci([cluster_totals[(arm, s)]["engine_ms"] - cluster_totals[("C_kive_fresh", s)]["engine_ms"] for s in seeds], resamples=resamples),
                "payload_bytes_delta": _bootstrap_paired_ci([cluster_totals[(arm, s)]["payload_bytes"] - cluster_totals[("C_kive_fresh", s)]["payload_bytes"] for s in seeds], resamples=resamples),
            }

    # Evaluate pre-registered acceptance gates without hiding missing live evidence.
    gates: dict[str, Any] = {}
    for arm in ("C_kive_fresh", "D_kive_persistent", "E_kive_memory", "F_kive_tiered"):
        s = arm_summaries[arm]
        b = arm_summaries["B_native_opt"]
        acc_delta = s["final_answer_accuracy"] - b["final_answer_accuracy"]
        stale_rate = (s["stale_value_reuse_count"] + s["stale_evidence_reuse_count"]) / s["n_rows"]
        gates[arm] = {
            "correctness_zero_observed_false_verified": s["false_verified_count"] == 0,
            "stale_reuse_zero_observed": (s["stale_value_reuse_count"] + s["stale_evidence_reuse_count"]) == 0,
            "accuracy_delta_ge_0pp": acc_delta >= ACCEPTANCE_TARGETS["final_accuracy_delta_min"],
            "observed_vs_universal_note": "Observed sample metrics only; not a universal correctness guarantee.",
            "uncached_tokens_ge_40pct_reduction": "NOT_EVALUATED_MOCK_ONLY" if is_mock else (
                (1.0 - s["mean_uncached_input_tokens"] / b["mean_uncached_input_tokens"]) >= ACCEPTANCE_TARGETS["uncached_input_tokens_reduction_min"]
                if b["mean_uncached_input_tokens"] else "UNCLASSIFIED_ZERO_DENOMINATOR"
            ),
            "cost_ge_25pct_reduction": "NOT_EVALUATED_MOCK_ONLY" if is_mock else (
                (1.0 - s["mean_monetary_cost_usd"] / b["mean_monetary_cost_usd"]) >= ACCEPTANCE_TARGETS["monetary_cost_reduction_min"]
                if b["mean_monetary_cost_usd"] else "NOT_BILLED_LOCAL_MODEL"
            ),
            "e2e_latency_ge_25pct_reduction": "NOT_EVALUATED_MOCK_ONLY" if is_mock else (
                (1.0 - s["mean_end_to_end_latency_ms"] / b["mean_end_to_end_latency_ms"]) >= ACCEPTANCE_TARGETS["e2e_latency_reduction_min"]
                if b["mean_end_to_end_latency_ms"] else "UNCLASSIFIED_ZERO_DENOMINATOR"
            ),
        }

    summary = {
        "milestone": meta["milestone"],
        "mode": meta["mode"],
        "is_mock": is_mock,
        "total_rows": len(rows),
        "n_seeds": len(seeds),
        "evidence_mode": meta["evidence_mode"],
        "acceptance_targets": ACCEPTANCE_TARGETS,
        "arms": arm_summaries,
        "paired_vs_B_native_opt": paired_vs_b,
        "paired_vs_C_kive_fresh": paired_vs_c,
        "acceptance_gates": gates,
    }
    (run_dir / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")

    lines = [
        f"# M5.4 Summary ({'OFFLINE MOCK ONLY — NO LLM TOKENS' if is_mock else 'LIVE MODEL RUN'})",
        "",
        f"Seeds: {len(seeds)} | Rows: {len(rows)} | Evidence mode: `{meta['evidence_mode']}`",
        "",
        "| Arm | Verified | Final Acc | Unk Cov | False Pos | Stale (V/E) | Mean Payload B | Median Engine ms | Uncached Tok | E2E ms |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for arm in meta["arms"]:
        s = arm_summaries[arm]
        ut = "null" if s["mean_uncached_input_tokens"] is None else str(s["mean_uncached_input_tokens"])
        e2e = "null" if s["mean_end_to_end_latency_ms"] is None else str(s["mean_end_to_end_latency_ms"])
        lines.append(
            f"| `{arm}` | {s['verified_correct_rate']:.3f} | {s['final_answer_accuracy']:.3f} | "
            f"{s['unknown_coverage']:.3f} | {s['false_verified_count']} | "
            f"{s['stale_value_reuse_count']}/{s['stale_evidence_reuse_count']} | "
            f"{s['mean_tool_payload_bytes']:.1f} | {s['median_engine_latency_ms']:.3f} | {ut} | {e2e} |"
        )
    (run_dir / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="Analyze M5.4 run directory")
    parser.add_argument("run_dir", type=Path)
    parser.add_argument("--resamples", type=int, default=10000)
    args = parser.parse_args()
    summary = analyze_run(args.run_dir, resamples=args.resamples)
    print(json.dumps({"total_rows": summary["total_rows"], "is_mock": summary["is_mock"]}))


if __name__ == "__main__":
    main()
