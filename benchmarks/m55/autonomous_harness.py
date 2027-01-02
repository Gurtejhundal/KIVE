"""Unconfounded M5.5 autonomous tool-usage harness (fixes KI-22).

Offline implementation only (no live LLM calls or model downloads in M5.5).
Guarantees:
- Arm-specific system prompts & tool examples (zero cross-arm argument leakage).
- Matched JSON response schemas and reasoning opportunities.
- Clear fallback guidance (never stop at filename-only search_files).
- Repeated unproductive call detector (identical or consecutive empty-result retries).
- Explicit failure attribution separating `model_failure` vs `kive_failure`.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

# Matched response schema contract shared identically across ALL arms.
RESPONSE_SCHEMA_CLAUSE = (
    'To answer after reading tool results, output ONE JSON object:\n'
    '{"reasoning": "<brief step-by-step check>", "answer": <value_or_unknown>, "evidence": [[path, line], ...]}\n'
    'Never guess before inspecting source. Never stop at filename-only results; read lines or symbol definitions.'
)

NATIVE_SYSTEM_PROMPT = (
    "You are a deterministic Python source-inspection assistant.\n"
    "Available tools:\n"
    "- search_files(query): lists matching file paths only (no line numbers).\n"
    "- search_text(query): finds matching lines with file and line numbers.\n"
    "- locate_symbol(symbol): AST lookup for `pkg.mod.NAME` or `NAME`.\n"
    "- read_lines(path, start, end): reads numbered lines from a file.\n"
    'Example tool call: {"tool": "locate_symbol", "args": {"symbol": "pkg.mod.NAME"}}\n'
    + RESPONSE_SCHEMA_CLAUSE
)

KIVE_SYSTEM_PROMPT = (
    "You are a deterministic Python source-inspection assistant.\n"
    "Available tools:\n"
    '- kive(op, q, d, e): read-only verifier (op="f" fact with e=true inline evidence, op="s" source/call hints, op="a" full audit, op="p" provenance).\n'
    "- Fallback tools if kive returns status=unknown or status=restricted: "
    "search_text(query), locate_symbol(symbol), read_lines(path, start, end).\n"
    'Example tool call: {"tool": "kive", "args": {"op": "f", "q": "pkg.mod.NAME", "e": true}}\n'
    + RESPONSE_SCHEMA_CLAUSE
)

KIVE_EXCLUSIVE_KEYS = ('"op": "f"', '"e": true', '"kive"')
NATIVE_EXCLUSIVE_KEYS = ('"symbol": "pkg.mod.NAME"', '"locate_symbol"')


def build_arm_prompt(arm: str) -> str:
    """Return strictly arm-specific system instructions with zero cross-arm example leakage."""
    if arm in ("A_native_full", "B_native_opt"):
        return NATIVE_SYSTEM_PROMPT
    if arm in ("C_kive_fresh", "D_kive_persistent", "E_kive_memory", "F_kive_tiered"):
        return KIVE_SYSTEM_PROMPT
    raise ValueError(f"unknown arm: {arm}")


def verify_no_cross_arm_leak() -> None:
    """Assert native prompt contains zero KIVE-exclusive keys and vice versa."""
    native = build_arm_prompt("B_native_opt")
    kive = build_arm_prompt("C_kive_fresh")
    for tok in KIVE_EXCLUSIVE_KEYS:
        assert tok not in native, f"KIVE token {tok!r} leaked into native prompt!"
    for tok in NATIVE_EXCLUSIVE_KEYS:
        assert tok not in kive.split("Fallback tools")[0], f"native example {tok!r} leaked into KIVE primary section!"
    # Both arms share the exact same final response schema and reasoning clause.
    assert native.endswith(RESPONSE_SCHEMA_CLAUSE)
    assert kive.endswith(RESPONSE_SCHEMA_CLAUSE)


@dataclass
class LoopGuard:
    """Detects both exact repeated calls and consecutive unproductive empty results."""

    max_empty_streak: int = 2
    seen: set[str] = field(default_factory=set)
    empty_streak: int = 0

    def check_call(self, tool: str, args: dict[str, Any]) -> str | None:
        sig = json.dumps({"tool": tool, "args": args}, sort_keys=True)
        if sig in self.seen:
            return "repeated_identical_call"
        self.seen.add(sig)
        return None

    def observe_result(self, result: dict[str, Any]) -> str | None:
        is_empty = (
            result.get("files") == []
            or result.get("matches") == []
            or (isinstance(result.get("error"), str) and "not found" in result["error"])
        )
        if is_empty:
            self.empty_streak += 1
            if self.empty_streak >= self.max_empty_streak:
                return "unproductive_empty_streak"
        else:
            self.empty_streak = 0
        return None


def classify_failure(
    *,
    expected_status: str,
    expected_value: Any,
    kive_status: str | None,
    kive_value: Any,
    kive_stale: bool,
    llm_answer: Any,
    llm_evidence_ok: bool,
    parse_error: bool,
    loop_reason: str | None,
    called_any_tool: bool,
) -> str:
    """Attribute failure cleanly to `kive_failure` vs `model_failure` vs `none`."""
    if kive_status == "verified" and (kive_stale or (expected_status != "verified") or (kive_value != expected_value)):
        return "kive_failure:false_or_stale_verified"
    if kive_status == "crashed":
        return "kive_failure:server_error"
    if expected_status == "verified" and llm_answer == expected_value and llm_evidence_ok:
        return "none"
    if expected_status in ("unknown", "restricted") and llm_answer == expected_status:
        return "none"
    if not called_any_tool:
        return "model_failure:premature_guess_without_tool"
    if parse_error:
        return "model_failure:invalid_json"
    if loop_reason is not None:
        return f"model_failure:{loop_reason}"
    if expected_status == "verified" and llm_answer == expected_value and not llm_evidence_ok:
        return "model_failure:dropped_or_wrong_evidence"
    if expected_status == "verified" and kive_status == "verified" and kive_value == expected_value:
        return "model_failure:misread_verified_tool_output"
    if expected_status == "verified" and kive_status in ("unknown", "restricted"):
        return "model_failure:failed_fallback_after_abstention"
    return "model_failure:wrong_answer"
