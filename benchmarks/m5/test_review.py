"""Run with python benchmarks/m5/test_review.py after the release build."""
import sys
import tempfile
import unittest
from pathlib import Path

from blake3 import blake3

from adapters import _run_native_or_cached, EXE_SUFFIX, KiveMcpSession, progressive_evidence
from experiment import BudgetGuard
from runner import FIXTURES_M1, REPO_ROOT, grade, verify_evidence
from tasks import build_tasks
from analyze import post_edit_stats
from runner import post_edit_stale
from types import SimpleNamespace


class ReviewTests(unittest.TestCase):
    def client(self):
        binary = REPO_ROOT / "target" / "release" / ("kive-mcp" + EXE_SUFFIX)
        session = KiveMcpSession(binary, ["--root", str(FIXTURES_M1), "--minimal"], 10)
        self.addCleanup(session.close)
        return session

    def test_restart_expires_ref_after_next_allocation(self):
        first = self.client()
        fact = first.call_tool("kive", {"q": "session.TTL_SECONDS"})[0]
        self.assertEqual(fact["value"], 1800)
        first.close()
        second = self.client()
        other = second.call_tool("kive", {"q": "settings.MINUTES"})[0]
        self.assertEqual(other["value"], 30)
        stale = second.call_tool("kive", {"op": "e", "q": fact["ref"]})[0]
        self.assertEqual(stale["status"], "unknown")
        self.assertNotIn("evidence", stale)

    def test_protocol_failure_is_not_an_abstention(self):
        client = self.client()
        with self.assertRaisesRegex(RuntimeError, "protocol error"):
            client.call_tool("missing_tool", {})
        self.assertEqual(client.call_tool("kive", {"q": "missing.INPUT"})[0]["status"], "unknown")

    def test_hung_initialization_is_bounded(self):
        for timeout in (0, float("inf"), float("nan")):
            with self.assertRaises(ValueError):
                KiveMcpSession(Path(sys.executable), [], timeout)
        with self.assertRaises(TimeoutError):
            KiveMcpSession(Path(sys.executable), ["-c", "import time; time.sleep(10)"], 0.2)

    def test_bad_progressive_reply(self):
        fact = {"ref": "a", "value": 1}
        reply = dict(fact, status="evidence", evidence=[{"symbol": "m.X"}])
        with self.assertRaises(RuntimeError):
            progressive_evidence(fact | {"value": True}, reply)
        for change in ({"ref": "b"}, {"value": 2}, {"status": "unknown"}, {"evidence": []}):
            with self.assertRaises(RuntimeError):
                progressive_evidence(fact, reply | change)

    def test_invalid_spans_cannot_match_by_python_slicing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw = b"X = 1"
            (root / "m.py").write_bytes(raw)
            for a, b in [(-5, 5), (0, 6), (2, 2), (3, 1), (False, 5)]:
                item = dict(relative_path="m.py", start_byte=a, end_byte=b,
                            digest=blake3(raw).hexdigest(), line=1, end_line=1,
                            source=raw[a:b].decode())
                self.assertFalse(verify_evidence(root, [item], ("m.py",))[0])
            self.assertFalse(verify_evidence(root, [item | {"start_byte": 0, "line": True}], ("m.py",))[0])

    def test_post_edit_classification_and_denominator(self):
        old = SimpleNamespace(status="verified", value=1800, evidence=[])
        wrong = SimpleNamespace(status="verified", value=6, evidence=[])
        self.assertEqual(post_edit_stale(FIXTURES_M1, 2700, old, wrong), (False, False))
        self.assertEqual(post_edit_stale(FIXTURES_M1, 2700, old, old), (True, False))
        row = dict(post_edit=True, prior_observed=True, actual_status="verified", stale_reuse=True)
        excluded = [dict(row, post_edit=False), dict(row, prior_observed=False), dict(row, actual_status="unknown")]
        self.assertIsNone(post_edit_stats(excluded)["stale_answer_rate"])
        self.assertEqual(post_edit_stats(excluded+[row, dict(row, stale_reuse=False)])["stale_answer_rate"], .5)

    def test_provenance_requires_requested_information(self):
        for task in build_tasks():
            if task.expected_status != "provenance":
                continue
            missing = grade(task, FIXTURES_M1, "unknown", None, [], {"value": None})
            self.assertFalse(missing["task_correct"] or missing["stale_reuse"])
            leak = grade(task, FIXTURES_M1, "unknown", None, [], {"value": 0})
            self.assertTrue(leak["value_disclosure"])
            self.assertFalse(leak["stale_reuse"])
            sp = dict(symbol=task.target, candidate_state="clean_candidate",
                      unverified_candidate_only=True)
            result = {"symbol_provenance": sp}
            self.assertFalse(grade(task, FIXTURES_M1, "provenance", None, [], result)["task_correct"])
            sp.update(task.extra)
            self.assertTrue(grade(task, FIXTURES_M1, "provenance", None, [], result)["task_correct"])
            sp["affected_by_changes"] = int(sp["affected_by_changes"])
            self.assertFalse(grade(task, FIXTURES_M1, "provenance", None, [], result)["task_correct"])

    def test_native_counts_file_payload_not_generated_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            task = {"tool_kind": "inspect_fact", "target": "m.X"}
            sizes = []
            for n in [0, 200]:
                (root / "m.py").write_bytes(b"X = 1\n#" + b"a" * n)
                result = _run_native_or_cached(root, task, None)
                self.assertEqual(result.value, 1)
                sizes.append(result.tool_response_bytes)
            self.assertEqual(sizes[1] - sizes[0], 200)

    def test_invalid_costs(self):
        for count in (False, 1.5, float("nan")):
            with self.assertRaises(ValueError):
                BudgetGuard(0, count, 10)
        for cost in (-1, float("nan"), float("inf")):
            with self.assertRaises(ValueError):
                BudgetGuard(cost, 10, 10)
            guard = BudgetGuard(1.0, 10, 10)
            with self.assertRaises(ValueError):
                guard.record(cost)
            with self.assertRaises(ValueError):
                guard.check_before_request(cost)
            self.assertEqual(guard.requests_made, 0)


if __name__ == "__main__":
    unittest.main()
