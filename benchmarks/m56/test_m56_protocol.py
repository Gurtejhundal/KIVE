"""Offline tests for the M5.6 unconfounded live-evaluation protocol."""

from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import live_protocol as lp


def main() -> None:
    inv = lp.verify_protocol_invariants()
    assert inv["prompt_leak_check"] == "passed"
    assert inv["matched_reasoning_and_schema"] is True
    assert inv["live_guard"] == "enforced"
    plan = lp.build_dry_run_plan([560101, 560103, 560107, 560109, 560113])
    assert plan["budget_cap"]["authorized_live"] is False
    assert plan["budget_cap"]["max_paid_api_usd"] == 0.0
    assert plan["model"]["download_required"] is False
    # Verify Latin-square rotation covers every arm in position 0 across 5 seeds
    cold_firsts = {
        b["arm_order"][0]
        for b in plan["schedule"]
        if b["cache_cell"] == "cold_worker_cold_storage"
    }
    assert cold_firsts == set(lp.ARMS.keys()), cold_firsts
    print("M5.6 protocol offline tests PASSED (zero leaks, matched schema, Latin-square, live guard)")


if __name__ == "__main__":
    main()
