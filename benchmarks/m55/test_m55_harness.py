"""Offline unit tests for M5.5 KI-22 unconfounded autonomous harness."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import autonomous_harness as ah


def main() -> None:
    ah.verify_no_cross_arm_leak()

    # Loop guard catches repeated identical calls and consecutive empty results
    lg = ah.LoopGuard(max_empty_streak=2)
    assert lg.check_call("search_files", {"query": "foo"}) is None
    assert lg.check_call("search_files", {"query": "foo"}) == "repeated_identical_call"
    assert lg.observe_result({"files": []}) is None
    assert lg.observe_result({"matches": []}) == "unproductive_empty_streak"
    assert lg.observe_result({"file": "a.py", "line": 3}) is None
    assert lg.empty_streak == 0

    # Attribution separates KIVE vs model failures cleanly
    assert ah.classify_failure(
        expected_status="verified", expected_value=1800,
        kive_status="verified", kive_value=1799, kive_stale=False,
        llm_answer=1799, llm_evidence_ok=True,
        parse_error=False, loop_reason=None, called_any_tool=True,
    ) == "kive_failure:false_or_stale_verified"

    assert ah.classify_failure(
        expected_status="verified", expected_value=1800,
        kive_status="verified", kive_value=1800, kive_stale=False,
        llm_answer=1800, llm_evidence_ok=False,
        parse_error=False, loop_reason=None, called_any_tool=True,
    ) == "model_failure:dropped_or_wrong_evidence"

    assert ah.classify_failure(
        expected_status="verified", expected_value=1800,
        kive_status=None, kive_value=None, kive_stale=False,
        llm_answer=3600, llm_evidence_ok=False,
        parse_error=False, loop_reason=None, called_any_tool=False,
    ) == "model_failure:premature_guess_without_tool"

    assert ah.classify_failure(
        expected_status="verified", expected_value=1800,
        kive_status="unknown", kive_value=None, kive_stale=False,
        llm_answer=1, llm_evidence_ok=False,
        parse_error=False, loop_reason=None, called_any_tool=True,
    ) == "model_failure:failed_fallback_after_abstention"

    assert ah.classify_failure(
        expected_status="verified", expected_value=1800,
        kive_status="verified", kive_value=1800, kive_stale=False,
        llm_answer=1800, llm_evidence_ok=True,
        parse_error=False, loop_reason=None, called_any_tool=True,
    ) == "none"

    print("M5.5 KI-22 unconfounded autonomous harness tests PASSED")


if __name__ == "__main__":
    main()
