"""Offline M5 statistical analyzer with paired bootstrap 95% confidence intervals."""

from __future__ import annotations

import argparse
import json
import math
import random
from collections import defaultdict
from pathlib import Path
from statistics import mean, median


def bootstrap_ci(diffs: list[float], rng: random.Random, iters: int = 2000) -> tuple[float, float]:
    n = len(diffs)
    if n == 0:
        return (0.0, 0.0)
    samples = []
    for _ in range(iters):
        draw = [diffs[rng.randrange(n)] for _ in range(n)]
        samples.append(mean(draw))
    samples.sort()
    lo = samples[int(0.025 * (iters - 1))]
    hi = samples[int(0.975 * (iters - 1))]
    return (round(lo, 4), round(hi, 4))


def analyze(folder: Path, seed: int = 99123) -> dict:
    meta = json.loads((folder / "meta.json").read_text(encoding="utf-8"))
    rows = [json.loads(line) for line in (folder / "raw.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]

    # Safety check: refuse fabricated token/cost metrics in mock mode.
    for r in rows:
        if r["token_measurement_status"] != "provider_reported":
            for col in ("input_tokens", "cached_input_tokens", "uncached_input_tokens", "output_tokens", "inference_cost_usd"):
                assert r[col] is None, f"Unexpected non-null {col} in non-provider row"

    by_arm: dict[str, list[dict]] = defaultdict(list)
    by_task_arm: dict[tuple[int, str], dict[str, dict]] = defaultdict(dict)
    for r in rows:
        by_arm[r["arm"]].append(r)
        by_task_arm[(r["trial"], r["task_id"])][r["arm"]] = r

    arms = {}
    for arm, items in sorted(by_arm.items()):
        n = len(items)
        e2e = sorted(float(r["end_to_end_ms"]) for r in items)
        ver = sorted(float(r["verification_ms"]) for r in items if r["verification_ms"] is not None)
        supported_n = sum(1 for r in items if r["supported"])
        answered_post = sum(1 for r in items if r["actual_status"] in ("verified", "source"))
        arms[arm] = {
            "n": n,
            "task_correct_rate": round(sum(1 for r in items if r["task_correct"]) / n, 4),
            "evidence_correct_rate": round(sum(1 for r in items if r["evidence_correct"]) / n, 4),
            "stale_answer_count": sum(1 for r in items if r["stale_reuse"]),
            "stale_answer_rate": round(sum(1 for r in items if r["stale_reuse"]) / max(answered_post, 1), 4),
            "abstention_rate": round(sum(1 for r in items if r["abstained"]) / n, 4),
            "coverage_supported_ratio": round(supported_n / n, 4),
            "median_e2e_ms": round(median(e2e), 3),
            "p95_e2e_ms": round(e2e[math.ceil(0.95 * n) - 1], 3),
            "median_verification_ms": round(median(ver), 3) if ver else None,
            "mean_tool_calls": round(mean(r["tool_call_count"] for r in items), 3),
            "mean_tool_def_bytes": round(mean(r["tool_definition_bytes"] for r in items), 1),
            "mean_tool_resp_bytes": round(mean(r["tool_response_bytes"] for r in items), 1),
            "total_source_bytes_read": sum(r["source_bytes_read"] for r in items),
            "total_parses": sum(r["parses"] for r in items),
            "total_reused_facts": sum(r["reused_facts"] for r in items),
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
        ("C_kive_persistent_scoped", "B_kive_fresh_scoped"),
        ("D_kive_adaptive_scoped", "C_kive_persistent_scoped"),
        ("C_kive_persistent_scoped", "E_file_cache"),
    ]
    comparisons = {}
    for left, right in pairs:
        e2e_diffs = []
        bytes_diffs = []
        parse_diffs = []
        correct_diffs = []
        for pair in by_task_arm.values():
            if left in pair and right in pair:
                l, r = pair[left], pair[right]
                e2e_diffs.append(float(l["end_to_end_ms"]) - float(r["end_to_end_ms"]))
                bytes_diffs.append(float(l["source_bytes_read"]) - float(r["source_bytes_read"]))
                parse_diffs.append(float(l["parses"]) - float(r["parses"]))
                correct_diffs.append(float(l["task_correct"]) - float(r["task_correct"]))
        if e2e_diffs:
            comparisons[f"{left}_minus_{right}"] = {
                "pairs": len(e2e_diffs),
                "mean_e2e_ms_diff": round(mean(e2e_diffs), 3),
                "e2e_ms_ci95": bootstrap_ci(e2e_diffs, rng),
                "mean_source_bytes_diff": round(mean(bytes_diffs), 1),
                "source_bytes_ci95": bootstrap_ci(bytes_diffs, rng),
                "mean_parses_diff": round(mean(parse_diffs), 3),
                "parses_ci95": bootstrap_ci(parse_diffs, rng),
                "mean_correct_diff": round(mean(correct_diffs), 4),
            }

    summary = {
        "meta": meta,
        "disclaimer": "OFFLINE MOCK ADAPTER — INFRASTRUCTURE VALIDATION ONLY; NOT REAL AI PERFORMANCE.",
        "arms": arms,
        "paired_comparisons": comparisons,
    }
    (folder / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")

    lines = [
        "# M5 Offline Benchmark Summary (Mock Adapter Only)",
        "",
        "> **Disclaimer:** Infrastructure validation only. Provider token counts and inference costs are `null` (`unavailable_mock_adapter`). These numbers do NOT establish real AI-agent performance.",
        "",
        f"- Binary profile: `{meta['binary_profile']}` (`{meta['binary_sha256'][:16]}...`)",
        f"- Tasks: `{meta['task_count']}`, Trials: `{meta['trials']}`, Seed: `{meta['seed']}`, Compact MCP: `{meta['compact']}`",
        "",
        "| Arm | Correct | Evid. OK | Stale | Abstain | Med e2e ms | Tool def B | Tool resp B | Src bytes | Parses | Reused |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for arm, d in arms.items():
        lines.append(
            f"| `{arm}` | {d['task_correct_rate']:.3f} | {d['evidence_correct_rate']:.3f} | "
            f"{d['stale_answer_count']} | {d['abstention_rate']:.3f} | {d['median_e2e_ms']:.2f} | "
            f"{d['mean_tool_def_bytes']:.0f} | {d['mean_tool_resp_bytes']:.0f} | "
            f"{d['total_source_bytes_read']} | {d['total_parses']} | {d['total_reused_facts']} |"
        )
    lines.extend(["", "## Paired Comparisons (bootstrap 95% CI)", ""])
    for name, c in comparisons.items():
        lines.append(
            f"- `{name}` (`n={c['pairs']}`): e2e diff `{c['mean_e2e_ms_diff']}` ms CI `{c['e2e_ms_ci95']}`; "
            f"src bytes diff `{c['mean_source_bytes_diff']}` CI `{c['source_bytes_ci95']}`; "
            f"parses diff `{c['mean_parses_diff']}` CI `{c['parses_ci95']}`"
        )
    (folder / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="Analyze offline M5 JSONL benchmark outputs.")
    parser.add_argument("folder", type=Path)
    args = parser.parse_args()
    summary = analyze(args.folder)
    print(json.dumps(summary["arms"], indent=2))


if __name__ == "__main__":
    main()
