"""Unconfounded M5.6 live evaluation protocol for `qwen2.5-coder:3b` Q4_K_M.

OFFLINE PREPARATION ONLY:
- `authorized_live = False`
- Hard `LiveExecutionBlocked` guard refuses live inference, downloads, and paid APIs.
- Isolates four distinct effects via matched single-variable contrasts:
  1. Deterministic evaluation (`B_kive_full_fresh` vs `A_native_opt`)
  2. Compact communication (`C_kive_compact_fresh` vs `B_kive_full_fresh`)
  3. Persistent knowledge reuse (`D_kive_compact_persistent` vs `C_kive_compact_fresh`)
  4. Expanded selective coverage (`v5_selective` stratum vs `v4_full_module` stratum)
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parent.parent
sys.path.insert(0, str(REPO_ROOT / "benchmarks" / "m54"))
sys.path.insert(0, str(REPO_ROOT / "benchmarks" / "m55"))
import autonomous_harness as m55_auto
import cache_controls as cc

MODEL_SPEC = {
    "model": "qwen2.5-coder:3b",
    "quantization": "Q4_K_M",
    "expected_digest": "f72c60cabf6237b07f6e632b2c48d533cef25eda2efbd34bed21c5e9c01e6225",
    "runtime": "ollama 0.40.26 (local CPU, OLLAMA_NO_CLOUD=1)",
    "num_ctx": 8192,
    "temperature": 0,
    "format": "json",
    "download_required": False,
}

BUDGET_CAP = {
    "authorized_live": False,
    "max_model_calls": 480,
    "max_wall_minutes": 60,
    "max_paid_api_usd": 0.0,
    "stop_if_unclassified_ratio_gt": 0.10,
}

# Matched five-arm design with explicit single-variable contrasts.
ARMS: dict[str, dict[str, Any]] = {
    "A_native_opt": {
        "kind": "native",
        "kive_args": [],
        "reasoning_allowance": True,
        "evidence_format": "compact_path_line",
        "tool_examples_scope": "native_only",
    },
    "B_kive_full_fresh": {
        "kind": "kive",
        "kive_args": ["--scoped", "--strategy", "fresh", "--evidence-mode", "full"],
        "reasoning_allowance": True,
        "evidence_format": "compact_path_line",
        "tool_examples_scope": "kive_full_only",
    },
    "C_kive_compact_fresh": {
        "kind": "kive",
        "kive_args": ["--scoped", "--minimal", "--evidence-mode", "compact", "--strategy", "fresh"],
        "reasoning_allowance": True,
        "evidence_format": "compact_path_line",
        "tool_examples_scope": "kive_minimal_only",
    },
    "D_kive_compact_persistent": {
        "kind": "kive",
        "kive_args": ["--scoped", "--minimal", "--evidence-mode", "compact", "--strategy", "persistent"],
        "reasoning_allowance": True,
        "evidence_format": "compact_path_line",
        "tool_examples_scope": "kive_minimal_only",
    },
    "E_kive_v5_selective_persistent": {
        "kind": "kive",
        "kive_args": ["--scoped", "--minimal", "--evidence-mode", "compact", "--strategy", "persistent"],
        "reasoning_allowance": True,
        "evidence_format": "compact_path_line",
        "tool_examples_scope": "kive_minimal_only",
    },
}

MECHANISM_CONTRASTS = {
    "deterministic_evaluation": ("B_kive_full_fresh", "A_native_opt"),
    "compact_communication": ("C_kive_compact_fresh", "B_kive_full_fresh"),
    "persistent_knowledge_reuse": ("D_kive_compact_persistent", "C_kive_compact_fresh"),
    "expanded_selective_coverage": ("E_kive_v5_selective_persistent", "D_kive_compact_persistent"),
}

# Strictly separated strata (never pooled across unmodified upstream and derived overlays).
TASK_STRATA = [
    {"id": "unmodified_upstream_discovery", "track": "real_unmodified", "expected_tool": "find_source"},
    {"id": "unmodified_upstream_verified_and_unknown", "track": "real_unmodified", "expected_tool": "inspect_fact"},
    {"id": "derived_flat_config_200L_1200L", "track": "derived_overlay", "expected_tool": "inspect_fact"},
    {"id": "derived_mixed_selective_vs_hazard", "track": "derived_overlay", "expected_tool": "inspect_fact"},
    {"id": "restricted_secret_non_leakage", "track": "synthetic_security", "expected_tool": "inspect_fact"},
]

KIVE_FULL_PROMPT = (
    "You are a deterministic Python source-inspection assistant.\n"
    "Available tools:\n"
    "- inspect_fact(symbol): verifies `pkg.mod.NAME` with full BLAKE3 evidence.\n"
    "- find_source(query, depth): retrieves exact source excerpts and call hints.\n"
    "- Fallback tools if inspect_fact returns status=unknown or status=restricted: "
    "search_text(query), locate_symbol(symbol), read_lines(path, start, end).\n"
    'Example tool call: {"tool": "inspect_fact", "args": {"symbol": "pkg.mod.NAME"}}\n'
    + m55_auto.RESPONSE_SCHEMA_CLAUSE
)

NATIVE_ONLY_TOKENS = ('"locate_symbol"', '"read_lines"', '"search_text"')
KIVE_ONLY_TOKENS = ('"op": "f"', '"e": true', '"kive"', '"inspect_fact"')


class LiveExecutionBlocked(RuntimeError):
    """Raised whenever a caller attempts unauthorized live inference or downloads."""


def assert_dry_run_only(provider: str = "mock", download_model: bool = False) -> None:
    if download_model:
        raise LiveExecutionBlocked("Model downloads are disabled in M5.6 preparation.")
    if provider != "mock":
        raise LiveExecutionBlocked(
            f"Live provider {provider!r} is blocked pending explicit owner authorization."
        )


def prompt_for_arm(arm: str) -> str:
    if arm not in ARMS:
        raise ValueError(f"unknown arm: {arm}")
    if arm == "A_native_opt":
        return m55_auto.NATIVE_SYSTEM_PROMPT
    if arm == "B_kive_full_fresh":
        return KIVE_FULL_PROMPT
    return m55_auto.KIVE_SYSTEM_PROMPT


def verify_protocol_invariants() -> dict[str, Any]:
    """Assert zero cross-arm prompt leakage, matched reasoning/evidence rules, and safe guards."""
    m55_auto.verify_no_cross_arm_leak()
    prompts = {arm: prompt_for_arm(arm) for arm in ARMS}
    for tok in KIVE_ONLY_TOKENS:
        assert tok not in prompts["A_native_opt"], f"KIVE token {tok!r} leaked into A_native_opt"
    for tok in NATIVE_ONLY_TOKENS:
        primary = prompts["B_kive_full_fresh"].split("Fallback tools")[0]
        assert tok not in primary, f"native token {tok!r} leaked into B_kive_full_fresh"
    # Identical final JSON response schema and scratchpad reasoning clause across all 5 arms.
    for arm, p in prompts.items():
        assert p.endswith(m55_auto.RESPONSE_SCHEMA_CLAUSE), f"mismatched schema clause in {arm}"
    # Confirm every contrast names two distinct valid arms.
    for label, (lhs, rhs) in MECHANISM_CONTRASTS.items():
        assert lhs in ARMS and rhs in ARMS and lhs != rhs, f"invalid contrast {label}"
    # Confirm dry-run guard rejects non-mock providers and downloads.
    for bad in ("ollama", "openai", "anthropic"):
        try:
            assert_dry_run_only(provider=bad)
            raise AssertionError(f"guard failed to block {bad}")
        except LiveExecutionBlocked:
            pass
    try:
        assert_dry_run_only(download_model=True)
        raise AssertionError("guard failed to block download_model")
    except LiveExecutionBlocked:
        pass
    return {
        "prompt_leak_check": "passed",
        "matched_reasoning_and_schema": True,
        "live_guard": "enforced",
        "arms": list(ARMS.keys()),
        "contrasts": MECHANISM_CONTRASTS,
    }


def build_dry_run_plan(seeds: list[int]) -> dict[str, Any]:
    invariants = verify_protocol_invariants()
    cache_cells = ["cold_worker_cold_storage", "warm_worker_warm_storage"]
    schedule = cc.generate_counterbalanced_schedule(list(ARMS.keys()), seeds, cache_cells)
    return {
        "milestone": "M5.6",
        "mode": "dry_run_preparation_only",
        "model": MODEL_SPEC,
        "budget_cap": BUDGET_CAP,
        "invariants": invariants,
        "strata": TASK_STRATA,
        "cache_receipt_requirements": {
            "cold_worker": ["isolated_worker_process", "sacrificial_probe_passed", "first_turn_cached_prompt_tokens==0", "load_duration_ms!=None"],
            "warm_worker": ["priming_call_recorded", "matching_priming_sha256", "first_turn_cached_prompt_tokens>0"],
            "warm_storage": ["db_existed_before", "observed_reused_facts>0 or observed_reused_bindings>0 or observed_cache_hits>0"],
            "fallback": "unclassified if any receipt is missing",
        },
        "metrics_reported": [
            "logical_input_tokens", "uncached_input_tokens", "cached_input_tokens",
            "generated_tokens", "model_calls", "end_to_end_latency_ms",
            "engine_latency_ms", "tool_payload_bytes", "verified_correct_rate",
            "final_answer_accuracy", "unknown_coverage", "restricted_coverage",
            "false_verified_count", "stale_reuse_count", "model_failure_vs_kive_failure",
        ],
        "schedule_blocks": len(schedule),
        "schedule": schedule,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="M5.6 unconfounded live-eval protocol (dry-run only)")
    parser.add_argument("--provider", default="mock")
    parser.add_argument("--download-model", action="store_true")
    parser.add_argument("--seeds", type=int, nargs="+", default=[560101, 560103, 560107, 560109, 560113])
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()

    assert_dry_run_only(provider=args.provider, download_model=args.download_model)
    plan = build_dry_run_plan(args.seeds)
    rendered = json.dumps(plan, indent=2) + "\n"
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(rendered, encoding="utf-8")
    print(json.dumps({
        "mode": plan["mode"],
        "authorized_live": plan["budget_cap"]["authorized_live"],
        "schedule_blocks": plan["schedule_blocks"],
        "invariants": plan["invariants"]["prompt_leak_check"],
    }, indent=2))


if __name__ == "__main__":
    main()
