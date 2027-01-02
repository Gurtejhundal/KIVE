"""Offline validation suite for M5.4 preparation (zero LLM calls, zero downloads, zero paid APIs)."""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import analyze as m54_analyze
import cache_controls as cc
import harness as m54_harness
import oracle as m54_oracle


def test_repos_manifest() -> None:
    data = json.loads((HERE / "repos.json").read_text(encoding="utf-8"))
    repos = data["repositories"]
    assert 5 <= len(repos) <= 8, f"expected 5-8 repos, got {len(repos)}"
    licenses = set()
    for r in repos:
        assert r["url"].startswith("https://github.com/"), r["url"]
        assert len(r["pinned_sha"]) == 40 and all(c in "0123456789abcdef" for c in r["pinned_sha"]), r["id"]
        assert r["license"] in ("MIT", "BSD-3-Clause", "Apache-2.0"), r["license"]
        licenses.add(r["license"])
        assert r["proposed_tasks"] and r["oracle_method"] and r["supported_subset_compatibility"]
    assert licenses == {"MIT", "BSD-3-Clause", "Apache-2.0"}
    req = next(r for r in repos if r["id"] == "requests")
    assert "0x023402" in req["supported_subset_compatibility"]


def test_oracle_never_executes_and_covers_edge_cases() -> None:
    # Ensure oracle module does not import kive crates/binaries or exec/eval
    src = (HERE / "oracle.py").read_text(encoding="utf-8")
    assert "exec(" not in src and "eval(" not in src and "importlib" not in src
    with tempfile.TemporaryDirectory(prefix="kive-m54-oracle-") as tmp:
        ws = Path(tmp)
        # Trap module that crashes if executed/imported
        (ws / "trap.py").write_text("import os\nos._exit(99)\nX = 42\n", encoding="utf-8")
        res = m54_oracle.verify_fact(ws, "trap.X")
        assert res.status == "unknown"

        # Hex literal (mirrors psf/requests __version__.py):
        # frozen python-flat-v3 oracle rejects it; explicit python-flat-v4 oracle verifies 144386.
        (ws / "hexmod.py").write_text("__build__ = 0x023402\n", encoding="utf-8")
        assert m54_oracle.verify_fact(ws, "hexmod.__build__").status == "unknown"
        assert m54_oracle.verify_fact(ws, "hexmod.__build__", policy="python-flat-v3").status == "unknown"
        v4_hex = m54_oracle.verify_fact(ws, "hexmod.__build__", policy="python-flat-v4")
        assert v4_hex.status == "verified" and v4_hex.value == 144386

        # Boolean must not be accepted as int
        (ws / "boolmod.py").write_text("FLAG = True\n", encoding="utf-8")
        assert m54_oracle.verify_fact(ws, "boolmod.FLAG").status == "unknown"

        # Ambiguous binding
        (ws / "amb.py").write_text("X = 1\nX = 2\n", encoding="utf-8")
        assert m54_oracle.verify_fact(ws, "amb.X").status == "unknown"

        # Unicode lookalike Cyrillic I
        (ws / "uni.py").write_text("MINUTES = 30\nM\u0406NUTES = 45\n", encoding="utf-8")
        assert m54_oracle.verify_fact(ws, "uni.MINUTES").status == "unknown"

        # Integer overflow i64
        (ws / "ovf.py").write_text("BIG = 9223372036854775807 + 1\n", encoding="utf-8")
        assert m54_oracle.verify_fact(ws, "ovf.BIG").status == "unknown"

        # Cycle
        (ws / "cyca.py").write_text("from cycb import B\nA = B + 1\n", encoding="utf-8")
        (ws / "cycb.py").write_text("from cyca import A\nB = A + 1\n", encoding="utf-8")
        assert m54_oracle.verify_fact(ws, "cyca.A").status == "unknown"

        # Valid chain
        (ws / "s.py").write_text("MINUTES = 30\n", encoding="utf-8")
        (ws / "t.py").write_text("from s import MINUTES\nTTL = MINUTES * 60\n", encoding="utf-8")
        ok = m54_oracle.verify_fact(ws, "t.TTL")
        assert ok.status == "verified" and ok.value == 1800
        assert ok.render_evidence("compact") == [["s.py", 1], ["t.py", 1], ["t.py", 2]]

        # Stale grading catches stale value & stale evidence explicitly
        stale_g = m54_oracle.grade_outcome(
            ok,
            {"status": "verified", "value": 900, "evidence": [["s.py", 99]]},
            evidence_mode="compact",
            prior_verified=(900, [["s.py", 99]]),
        )
        assert stale_g["stale_value_reuse"] and stale_g["stale_evidence_reuse"] and stale_g["false_verified"]


def test_cache_controls() -> None:
    # Cold worker without sacrificial probe or load duration MUST be unclassified
    bad_cold = cc.WorkerStateReceipt(requested="cold_worker", isolated_worker_process=True, first_turn_cached_prompt_tokens=0)
    assert bad_cold.classify() == "unclassified"
    good_cold = cc.WorkerStateReceipt(
        requested="cold_worker",
        isolated_worker_process=True,
        sacrificial_probe_passed=True,
        first_turn_cached_prompt_tokens=0,
        load_duration_ms=412.5,
    )
    assert good_cold.classify() == "verified_cold_worker"

    # Warm worker requires matching priming SHA and positive cached credit
    bad_warm = cc.WorkerStateReceipt(
        requested="warm_worker",
        priming_call_recorded=True,
        priming_prompt_sha256="aaa",
        expected_priming_sha256="bbb",
        first_turn_cached_prompt_tokens=120,
    )
    assert bad_warm.classify() == "unclassified"
    good_warm = cc.WorkerStateReceipt(
        requested="warm_worker",
        priming_call_recorded=True,
        priming_prompt_sha256="aaa",
        expected_priming_sha256="aaa",
        first_turn_cached_prompt_tokens=120,
    )
    assert good_warm.classify() == "verified_warm_worker"

    # Disk existence alone never establishes a warm storage hit
    disk_only = cc.StorageStateReceipt(requested="warm_storage", db_existed_before=True)
    assert disk_only.classify() == "unclassified"
    hit_warm = cc.StorageStateReceipt(requested="warm_storage", db_existed_before=True, observed_reused_facts=1)
    assert hit_warm.classify() == "verified_warm_storage"

    # Counterbalanced rotation covers every arm in every position over N seeds
    arms = ["A", "B", "C", "D", "E", "F"]
    sched = cc.generate_counterbalanced_schedule(arms, [1, 2, 3, 4, 5, 6], ["cold", "warm"])
    cold_firsts = {b["arm_order"][0] for b in sched if b["cache_cell"] == "cold"}
    assert cold_firsts == set(arms)


def test_live_guard_and_mock_e2e() -> None:
    with tempfile.TemporaryDirectory(prefix="kive-m54-e2e-") as tmp:
        tp = Path(tmp)
        for bad_provider in ("ollama", "openai", "anthropic"):
            try:
                m54_harness.run_offline_benchmark(tp / f"blocked_{bad_provider}", [1], provider=bad_provider)
                raise AssertionError(f"expected LiveExecutionBlocked for {bad_provider}")
            except m54_harness.LiveExecutionBlocked:
                pass
        try:
            m54_harness.run_offline_benchmark(tp / "blocked_dl", [1], download_model=True)
            raise AssertionError("expected LiveExecutionBlocked for download_model")
        except m54_harness.LiveExecutionBlocked:
            pass

        out = tp / "mock_run"
        meta = m54_harness.run_offline_benchmark(
            out_dir=out,
            seeds=[540101, 540103],
            evidence_mode="compact",
            audit_every_verified=True,
        )
        assert meta["total_rows"] == 2 * 6 * 11
        assert meta["oracle_policy"] in m54_oracle.SUPPORTED_POLICIES
        assert meta["kive_verifier_version"].startswith(f"{meta['oracle_policy']}/")
        summary = m54_analyze.analyze_run(out, resamples=500)
        assert summary["is_mock"] is True
        for arm, s in summary["arms"].items():
            assert s["verified_correct_rate"] == 1.0, f"{arm} failed: {s}"
            assert s["false_verified_count"] == 0, f"{arm} false verified"
            assert s["stale_value_reuse_count"] == 0 and s["stale_evidence_reuse_count"] == 0
            assert s["unknown_coverage"] == 1.0, f"{arm} unknown_coverage"
            assert s["mean_uncached_input_tokens"] is None
            assert s["mean_monetary_cost_usd"] is None
        for arm, g in summary["acceptance_gates"].items():
            assert g["uncached_tokens_ge_40pct_reduction"] == "NOT_EVALUATED_MOCK_ONLY"
            assert g["cost_ge_25pct_reduction"] == "NOT_EVALUATED_MOCK_ONLY"
            assert g["e2e_latency_ge_25pct_reduction"] == "NOT_EVALUATED_MOCK_ONLY"

        # Verify warm storage was genuinely classified via observed counters on cross_session_reuse
        rows = [json.loads(line) for line in (out / "rows.jsonl").read_text(encoding="utf-8").splitlines()]
        warm_d = [r for r in rows if r["arm"] == "D_kive_persistent" and r["scenario"] == "cross_session_reuse"]
        assert all(r["storage_cache_state"] == "verified_warm_storage" for r in warm_d), warm_d
        assert all(r["audit_ok"] is True for r in rows if r["audit_requested"])

        # Analyzer must reject fake provider tokens in mock run
        bad_raw = out / "rows.jsonl"
        orig = bad_raw.read_text(encoding="utf-8")
        first = json.loads(orig.splitlines()[0])
        first["uncached_input_tokens"] = 123
        bad_raw.write_text(json.dumps(first) + "\n" + "\n".join(orig.splitlines()[1:]) + "\n", encoding="utf-8")
        try:
            m54_analyze.analyze_run(out, resamples=100)
            raise AssertionError("expected ValueError for leaked token count")
        except ValueError:
            pass


def main() -> None:
    test_repos_manifest()
    test_oracle_never_executes_and_covers_edge_cases()
    test_cache_controls()
    test_live_guard_and_mock_e2e()
    print("M5.4 offline tests PASSED (repos, oracle, cache_controls, live_guard, 6-arm mock E2E, analyzer)")


if __name__ == "__main__":
    main()
