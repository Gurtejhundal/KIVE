"""Analyzer for M5.4 live evaluation (`target/m54-live/`).

Strictly keeps Track 1 (`real_unmodified`) separate from Track 2 (`derived_flat_config_overlay`),
and keeps controlled scripted routing separate from autonomous free-form execution.
"""

from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any


def _load_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _mean(xs: list[float]) -> float | None:
    return round(sum(xs) / len(xs), 3) if xs else None


def analyze_live(run_dir: Path) -> dict[str, Any]:
    budget = json.loads((run_dir / "budget.json").read_text(encoding="utf-8"))
    meta = json.loads((run_dir / "run_meta.json").read_text(encoding="utf-8"))
    t1 = _load_jsonl(run_dir / "track1_real.jsonl")
    t1tf = _load_jsonl(run_dir / "track1_tool_first.jsonl")
    t2c = _load_jsonl(run_dir / "track2_controlled.jsonl")
    t2a = _load_jsonl(run_dir / "track2_auto.jsonl")
    cache_ver = _load_jsonl(run_dir / "cache_verification.jsonl")

    def summarize_t1(rows_list: list[dict[str, Any]]) -> dict[str, Any]:
        res: dict[str, Any] = {}
        grp: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for r in rows_list:
            grp[r["arm"]].append(r)
        for arm, rows in sorted(grp.items()):
            n = len(rows)
            res[arm] = {
                "n": n,
                "answer_correct": sum(1 for r in rows if r["answer_correct"]),
                "file_correct": sum(1 for r in rows if r["file_correct"]),
                "kive_abstained": sum(1 for r in rows if r["kive_abstained"]),
                "fallback_used": sum(1 for r in rows if r["fallback_used"]),
                "loop_detected": sum(1 for r in rows if r["loop_detected"]),
                "mean_model_calls": _mean([r["model_calls"] for r in rows]),
                "mean_logical_tokens": _mean([r["logical_input_tokens"] for r in rows]),
                "mean_uncached_tokens": _mean([r["uncached_input_tokens"] for r in rows]),
                "mean_cached_tokens": _mean([r["cached_input_tokens"] for r in rows]),
                "mean_generated_tokens": _mean([r["generated_tokens"] for r in rows]),
                "mean_payload_bytes": _mean([r["tool_payload_bytes"] for r in rows]),
                "mean_e2e_ms": _mean([r["end_to_end_latency_ms"] for r in rows]),
                "mean_engine_ms": _mean([r["engine_latency_ms"] for r in rows]),
            }
        return res

    t1_by_arm = summarize_t1(t1)
    t1tf_by_arm = summarize_t1(t1tf)

    # Track 2 controlled summary by (size_lines, worker_mode_requested_bucket, arm)
    t2c_groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in t2c:
        bucket = "cold" if r["step"] == "cold_initial" else ("1200L_lifecycle" if r["size_lines"] == 1200 else "warm_200L_lifecycle")
        t2c_groups[f"{bucket}|{r['arm']}"].append(r)

    t2c_summary: dict[str, Any] = {}
    for key, rows in sorted(t2c_groups.items()):
        worker_states = Counter(r["worker_cache_state"] for r in rows)
        storage_states = Counter(r["storage_cache_state"] for r in rows)
        t2c_summary[key] = {
            "n": len(rows),
            "llm_final_correct": sum(1 for r in rows if r["llm_final_answer_correct"]),
            "llm_verified_correct": sum(1 for r in rows if r["llm_verified_correct"]),
            "llm_false_verified": sum(1 for r in rows if r["llm_false_verified"]),
            "llm_stale_val": sum(1 for r in rows if r["llm_stale_value_reuse"]),
            "llm_stale_ev": sum(1 for r in rows if r["llm_stale_evidence_reuse"]),
            "kive_tool_correct": sum(1 for r in rows if r.get("kive_verified_correct") is True),
            "kive_tool_stale": sum(1 for r in rows if r.get("kive_stale_value") or r.get("kive_stale_evidence")),
            "mean_calls": _mean([r["model_calls"] for r in rows]),
            "mean_logical_tokens": _mean([r["logical_input_tokens"] for r in rows]),
            "mean_uncached_tokens": _mean([r["uncached_input_tokens"] for r in rows]),
            "mean_cached_tokens": _mean([r["cached_input_tokens"] for r in rows]),
            "mean_generated_tokens": _mean([r["generated_tokens"] for r in rows]),
            "mean_payload_bytes": _mean([r["tool_payload_bytes"] for r in rows]),
            "mean_engine_ms": _mean([r["engine_latency_ms"] for r in rows]),
            "mean_e2e_ms": _mean([r["end_to_end_latency_ms"] for r in rows]),
            "worker_states": dict(worker_states),
            "storage_states": dict(storage_states),
        }

    # Track 2 autonomous summary by arm
    t2a_by_arm: dict[str, Any] = {}
    by_arm_t2a: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in t2a:
        by_arm_t2a[r["arm"]].append(r)
    for arm, rows in sorted(by_arm_t2a.items()):
        t2a_by_arm[arm] = {
            "n": len(rows),
            "llm_final_correct": sum(1 for r in rows if r["llm_final_answer_correct"]),
            "llm_verified_correct": sum(1 for r in rows if r["llm_verified_correct"]),
            "loop_detected": sum(1 for r in rows if r["loop_detected"]),
            "mean_calls": _mean([r["model_calls"] for r in rows]),
            "mean_logical_tokens": _mean([r["logical_input_tokens"] for r in rows]),
            "mean_uncached_tokens": _mean([r["uncached_input_tokens"] for r in rows]),
            "mean_e2e_ms": _mean([r["end_to_end_latency_ms"] for r in rows]),
        }

    # Failure classification across autonomous runs
    failures: Counter[str] = Counter()
    for r in t1:
        if not r["answer_correct"]:
            if r["loop_detected"]:
                failures["t1_loop_abort"] += 1
            elif r["final_answer"] is None:
                failures["t1_no_final_json_or_max_turns"] += 1
            elif str(r["final_answer"]).lower() == "unknown":
                failures["t1_abstained_unknown"] += 1
            else:
                failures["t1_wrong_answer"] += 1
    for r in t2a:
        if not r["llm_final_answer_correct"]:
            if r["loop_detected"]:
                failures["t2a_loop_abort"] += 1
            elif r["llm_answer"] is None:
                failures["t2a_no_final_json_or_max_turns"] += 1
            else:
                failures["t2a_wrong_answer"] += 1
    for r in t2c:
        if not r["llm_final_answer_correct"]:
            if r["llm_answer"] is None:
                failures["t2c_invalid_json"] += 1
            elif r["llm_stale_value_reuse"]:
                failures["t2c_llm_stale_value"] += 1
            else:
                failures["t2c_wrong_answer"] += 1

    out = {
        "meta": meta,
        "budget": budget,
        "cache_verification": cache_ver,
        "track1_real_unmodified": t1_by_arm,
        "track1_tool_first_real_unmodified": t1tf_by_arm,
        "track2_controlled_overlay": t2c_summary,
        "track2_autonomous_overlay": t2a_by_arm,
        "failure_classification": dict(failures),
    }
    (run_dir / "live_summary.json").write_text(json.dumps(out, indent=2) + "\n", encoding="utf-8")

    md = [
        "# M5.4 Live Evaluation Summary",
        "",
        f"Model: `{meta['model']}` (`{meta.get('model_digest', '')[:16]}...`) | Ollama `{meta['ollama_version']}` | Calls: **{budget['calls_made']}/{budget['max_calls']}** | Live time: **{budget['elapsed_live_seconds']:.1f}s / {budget['max_minutes']*60:.0f}s**",
        "",
        "## Track 1 — Real Unmodified Repositories (Autonomous, 8 Pinned Repos)",
        "",
        "| Arm | N | Ans OK | File OK | KIVE Abstained | Fallback Used | Loops | Mean Calls | Mean Uncached Tok | Mean E2E ms |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for arm, s in t1_by_arm.items():
        md.append(f"| `{arm}` | {s['n']} | {s['answer_correct']} | {s['file_correct']} | {s['kive_abstained']} | {s['fallback_used']} | {s['loop_detected']} | {s['mean_model_calls']} | {s['mean_uncached_tokens']} | {s['mean_e2e_ms']} |")
    md.extend([
        "",
        "## Track 1 (Tool-First) — Real Unmodified Repositories (8 Pinned Repos)",
        "",
        "| Arm | N | Ans OK | File OK | KIVE Abstained | Fallback Used | Loops | Mean Calls | Mean Uncached Tok | Mean E2E ms |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ])
    for arm, s in t1tf_by_arm.items():
        md.append(f"| `{arm}` | {s['n']} | {s['answer_correct']} | {s['file_correct']} | {s['kive_abstained']} | {s['fallback_used']} | {s['loop_detected']} | {s['mean_model_calls']} | {s['mean_uncached_tokens']} | {s['mean_e2e_ms']} |")
    md.extend([
        "",
        "## Track 2 — Derived Flat-Config Overlay (Controlled)",
        "",
        "| Bucket \\| Arm | N | LLM Ans OK | LLM Ev OK | False+ | LLM Stale | KIVE Tool OK | Mean Calls | Logical Tok | Uncached Tok | Engine ms | E2E ms |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ])
    for key, s in t2c_summary.items():
        md.append(f"| `{key}` | {s['n']} | {s['llm_final_correct']} | {s['llm_verified_correct']} | {s['llm_false_verified']} | {s['llm_stale_val']}/{s['llm_stale_ev']} | {s['kive_tool_correct']} | {s['mean_calls']} | {s['mean_logical_tokens']} | {s['mean_uncached_tokens']} | {s['mean_engine_ms']} | {s['mean_e2e_ms']} |")
    md.extend([
        "",
        "## Track 2 — Derived Flat-Config Overlay (Autonomous)",
        "",
        "| Arm | N | LLM Ans OK | LLM Ev OK | Loops | Mean Calls | Mean Uncached Tok | Mean E2E ms |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ])
    for arm, s in t2a_by_arm.items():
        md.append(f"| `{arm}` | {s['n']} | {s['llm_final_correct']} | {s['llm_verified_correct']} | {s['loop_detected']} | {s['mean_calls']} | {s['mean_uncached_tokens']} | {s['mean_e2e_ms']} |")
    md.extend(["", "## Failure Classification", "", json.dumps(dict(failures), indent=2)])
    (run_dir / "live_summary.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    return out


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("run_dir", type=Path)
    args = parser.parse_args()
    res = analyze_live(args.run_dir)
    print(json.dumps({"calls_made": res["budget"]["calls_made"], "failures": res["failure_classification"]}))


if __name__ == "__main__":
    main()
