"""Offline M5 statistical analyzer with task-clustered paired bootstrap 95% CIs."""

from __future__ import annotations

import argparse
import json
import math
import random
from collections import defaultdict
from pathlib import Path
from statistics import mean, median


def cluster_bootstrap_ci(
    by_cluster: dict[str, list[float]], rng: random.Random, iters: int = 2000
) -> tuple[float, float]:
    """Resample task_id clusters (not correlated trials) to form a 95% CI."""
    clusters = [mean(vals) for vals in by_cluster.values() if vals]
    n = len(clusters)
    if n == 0:
        return (0.0, 0.0)
    samples = []
    for _ in range(iters):
        draw = [clusters[rng.randrange(n)] for _ in range(n)]
        samples.append(mean(draw))
    samples.sort()
    lo = samples[int(0.025 * (iters - 1))]
    hi = samples[int(0.975 * (iters - 1))]
    return (round(lo, 4), round(hi, 4))


def _sum_or_none(items: list[dict], key: str) -> int | None:
    vals = [r.get(key) for r in items]
    if any(v is None for v in vals):
        return None
    return sum(int(v) for v in vals)


def post_edit_stats(items):
    eligible = [r for r in items if r.get("post_edit") and r.get("prior_observed")
                and r["actual_status"] in ("verified", "source")]
    stale = sum(r["stale_reuse"] for r in eligible)
    return dict(answered_post_edit=len(eligible),
                stale_answer_count=stale if all("post_edit" in r for r in items) else None,
                stale_answer_rate=round(stale / len(eligible), 4) if eligible else None)


def analyze(folder: Path, seed: int = 99123) -> dict:
    meta = json.loads((folder / "meta.json").read_text(encoding="utf-8"))
    rows = [json.loads(line) for line in (folder / "raw.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]

    # Safety check: refuse fabricated token/cost metrics in mock mode.
    for r in rows:
        if meta["mode"] == "offline_mock_adapter_only" and r["token_measurement_status"] == "provider_reported":
            raise ValueError("mock rows cannot report provider usage")
        if r["token_measurement_status"] != "provider_reported":
            for col in ("input_tokens", "cached_input_tokens", "uncached_input_tokens", "output_tokens", "inference_cost_usd"):
                if r[col] is not None:
                    raise ValueError(f"Unexpected non-null {col} in non-provider row")

    by_arm: dict[str, list[dict]] = defaultdict(list)
    by_task_arm: dict[tuple[int, str], dict[str, dict]] = defaultdict(dict)
    for r in rows:
        if r["arm"] in by_task_arm[(r["trial"], r["task_id"])]:
            raise ValueError("duplicate trial/task/arm row")
        by_arm[r["arm"]].append(r)
        by_task_arm[(r["trial"], r["task_id"])][r["arm"]] = r

    task_ids = set(meta.get("task_ids", [r["task_id"] for r in rows]))
    expected = {(trial, task) for trial in range(meta["trials"]) for task in task_ids}
    if (len(task_ids) != meta["task_count"] or set(by_task_arm) != expected
            or any(set(group) != set(meta["arms"]) for group in by_task_arm.values())):
        raise ValueError("incomplete or mismatched trial/task/arm matrix")

    arms = {}
    for arm, items in sorted(by_arm.items()):
        n = len(items)
        general = [r for r in items if r["category"] != "evidence_retrieval"]
        prov = [r for r in items if r["category"] == "evidence_retrieval"]
        e2e = sorted(float(r["end_to_end_ms"]) for r in items)
        ver = sorted(float(r["verification_ms"]) for r in items if r["verification_ms"] is not None)
        supported_n = sum(1 for r in items if r["supported"])
        stale_stats = post_edit_stats(items)
        mean_def_wire = mean(r["tool_definition_bytes"] for r in items)
        mean_def_model = mean(r.get("model_facing_tool_def_bytes", r["tool_definition_bytes"]) for r in items)
        mean_resp_wire = mean(r["tool_response_bytes"] for r in items)
        mean_resp_model = mean(r.get("model_facing_tool_resp_bytes", r["tool_response_bytes"]) for r in items)
        arms[arm] = {
            "n": n,
            "task_correct_rate": round(sum(1 for r in items if r["task_correct"]) / n, 4),
            "general_correct_rate": round(sum(1 for r in general if r["task_correct"]) / max(len(general), 1), 4),
            "provenance_correct_rate": round(sum(1 for r in prov if r["task_correct"]) / max(len(prov), 1), 4) if prov else None,
            "evidence_correct_rate": round(sum(1 for r in items if r["evidence_correct"]) / n, 4),
            **stale_stats,
            "abstention_rate": round(sum(1 for r in items if r["abstained"]) / n, 4),
            "coverage_supported_ratio": round(supported_n / n, 4),
            "median_e2e_ms": round(median(e2e), 3),
            "p95_e2e_ms": round(e2e[math.ceil(0.95 * n) - 1], 3),
            "p99_e2e_ms": round(e2e[math.ceil(0.99 * n) - 1], 3),
            "median_verification_ms": round(median(ver), 3) if ver else None,
            "mean_tool_calls": round(mean(r["tool_call_count"] for r in items), 3),
            "mean_tool_def_wire_bytes": round(mean_def_wire, 1),
            "mean_tool_def_model_bytes": round(mean_def_model, 1),
            "mean_tool_resp_wire_bytes": round(mean_resp_wire, 1),
            "mean_tool_resp_model_bytes": round(mean_resp_model, 1),
            "est_tool_def_tokens_div4": round(mean_def_model / 4.0, 1),
            "est_tool_resp_tokens_div4": round(mean_resp_model / 4.0, 1),
            "total_source_bytes_read": _sum_or_none(items, "source_bytes_read"),
            "total_parses": _sum_or_none(items, "parses"),
            "total_reused_facts": _sum_or_none(items, "reused_facts"),
            "input_tokens": None,
            "cached_input_tokens": None,
            "uncached_input_tokens": None,
            "output_tokens": None,
            "inference_cost_usd": None,
        }

    rng = random.Random(seed)
    pairs = [
        ("B_kive_fresh_scoped", "A_native"),
        ("C_kive_persistent_scoped", "A_native"),
        ("D_kive_adaptive_scoped", "A_native"),
        ("F_kive_minimal_tiered", "A_native"),
        ("F_kive_minimal_tiered", "C_kive_persistent_scoped"),
        ("C_kive_persistent_scoped", "B_kive_fresh_scoped"),
        ("D_kive_adaptive_scoped", "C_kive_persistent_scoped"),
        ("C_kive_persistent_scoped", "E_file_cache"),
    ]
    comparisons = {}
    for left, right in pairs:
        e2e_by_task: dict[str, list[float]] = defaultdict(list)
        bytes_by_task: dict[str, list[float]] = defaultdict(list)
        parse_by_task: dict[str, list[float]] = defaultdict(list)
        correct_diffs: list[float] = []
        for (_trial, task_id), pair in by_task_arm.items():
            if left in pair and right in pair:
                l, r = pair[left], pair[right]
                e2e_by_task[task_id].append(float(l["end_to_end_ms"]) - float(r["end_to_end_ms"]))
                if l.get("source_bytes_read") is not None and r.get("source_bytes_read") is not None:
                    bytes_by_task[task_id].append(float(l["source_bytes_read"]) - float(r["source_bytes_read"]))
                if l.get("parses") is not None and r.get("parses") is not None:
                    parse_by_task[task_id].append(float(l["parses"]) - float(r["parses"]))
                correct_diffs.append(float(l["task_correct"]) - float(r["task_correct"]))
        if e2e_by_task:
            e2e_means = [mean(v) for v in e2e_by_task.values()]
            entry = {
                "clusters": len(e2e_by_task),
                "mean_e2e_ms_diff": round(mean(e2e_means), 3),
                "e2e_ms_ci95_clustered": cluster_bootstrap_ci(e2e_by_task, rng),
                "mean_source_bytes_diff": round(mean(mean(v) for v in bytes_by_task.values()), 1) if bytes_by_task else None,
                "source_bytes_ci95_clustered": cluster_bootstrap_ci(bytes_by_task, rng) if bytes_by_task else None,
                "mean_parses_diff": round(mean(mean(v) for v in parse_by_task.values()), 3) if parse_by_task else None,
                "parses_ci95_clustered": cluster_bootstrap_ci(parse_by_task, rng) if parse_by_task else None,
                "mean_correct_diff": round(mean(correct_diffs), 4),
            }
            comparisons[f"{left}_minus_{right}"] = entry

    summary = {
        "meta": meta,
        "disclaimer": (
            "OFFLINE MOCK ADAPTER — INFRASTRUCTURE VALIDATION ONLY; NOT REAL AI PERFORMANCE. "
            "est_*_tokens_div4 fields are rough char-ratio estimates, NOT provider-billed tokens."
        ),
        "arms": arms,
        "paired_comparisons": comparisons,
    }
    with (folder / "summary.json").open("x", encoding="utf-8") as stream:
        stream.write(json.dumps(summary, indent=2) + "\n")

    lines = [
        "# M5 Offline Benchmark Summary (Mock Adapter Only)",
        "",
        "> **Disclaimer:** Infrastructure validation only. Provider token counts and inference costs are `null` (`unavailable_mock_adapter`). `est_*_tokens_div4` values are rough byte/4 estimates, NOT real LLM tokens.",
        "",
        f"- Binary profile: `{meta['binary_profile']}` (`{meta['binary_sha256'][:16]}...`)",
        f"- Tasks: `{meta['task_count']}`, Trials: `{meta['trials']}`, Seed: `{meta['seed']}`, Compact MCP: `{meta['compact']}`",
        "",
        "| Arm | Gen OK | Prov OK | Stale | Med e2e ms | P95 ms | Def wire B | Def model B | Resp wire B | Resp model B | Src B | Parses | Reused |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for arm, d in arms.items():
        prov_s = f"{d['provenance_correct_rate']:.3f}" if d["provenance_correct_rate"] is not None else "null"
        sb = str(d["total_source_bytes_read"]) if d["total_source_bytes_read"] is not None else "null"
        ps = str(d["total_parses"]) if d["total_parses"] is not None else "null"
        ru = str(d["total_reused_facts"]) if d["total_reused_facts"] is not None else "null"
        lines.append(
            f"| `{arm}` | {d['general_correct_rate']:.3f} | {prov_s} | {d['stale_answer_count']} | "
            f"{d['median_e2e_ms']:.2f} | {d['p95_e2e_ms']:.2f} | "
            f"{d['mean_tool_def_wire_bytes']:.0f} | {d['mean_tool_def_model_bytes']:.0f} | "
            f"{d['mean_tool_resp_wire_bytes']:.0f} | {d['mean_tool_resp_model_bytes']:.0f} | "
            f"{sb} | {ps} | {ru} |"
        )
    lines.extend(["", "## Paired Comparisons (task-clustered bootstrap 95% CI)", ""])
    for name, c in comparisons.items():
        lines.append(
            f"- `{name}` (`clusters={c['clusters']}`): e2e diff `{c['mean_e2e_ms_diff']}` ms CI `{c['e2e_ms_ci95_clustered']}`; "
            f"src bytes diff `{c['mean_source_bytes_diff']}` CI `{c['source_bytes_ci95_clustered']}`; "
            f"parses diff `{c['mean_parses_diff']}` CI `{c['parses_ci95_clustered']}`"
        )
    with (folder / "summary.md").open("x", encoding="utf-8") as stream:
        stream.write("\n".join(lines) + "\n")
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="Analyze offline M5 JSONL benchmark outputs.")
    parser.add_argument("folder", type=Path)
    args = parser.parse_args()
    summary = analyze(args.folder)
    print(json.dumps(summary["arms"], indent=2))


if __name__ == "__main__":
    main()
