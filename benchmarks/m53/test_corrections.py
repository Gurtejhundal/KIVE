"""Offline regression suite. Stub the entire inference boundary before entering a runner."""
import contextlib
import copy
import io
import json
import sys
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

if os.environ.get("KIVE_TEST_CHARTS") == "1":
    import charts
import analyze
import runs
import reanalyze
import grading as g
import ollama_bench as bench
import ablation
import attribution
import paired
import zero_llm_sweep as zero


def fake_api(route, body=None, **kwargs):
    if route == "version":
        return {"version": "fixture"}
    if route == "tags":
        return {"models": [dict(name=bench.r52.MODEL_NAME, digest=bench.r52.EXPECTED_DIGEST)]}
    if route == "generate":
        return {}
    assert route == "chat"
    schema = body.get("format", {}).get("properties", {})
    choice = {"value": 1800}
    if "action" in schema:
        action = schema["action"]["enum"][0]
        arg = schema["arg"].get("enum", ["session.TTL_SECONDS"])[0]
        choice = dict(action=action, arg=arg, value=1800 if action == "answer" else None)
    return dict(prompt_eval_count=15, prompt_eval_cached_count=4, eval_count=2,
                done_reason="stop", message=dict(content=json.dumps(choice)))


class Corrections(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=runs.ROOT/"target")
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.root = self.folder/"src"
        files, self.sym, self.val, *_ = bench.wl52.gen_realistic_ttl_repo(200, seed=52010)
        bench.wl52.write_files(self.root, files)
        self.ev, _ = g.proof(self.root, self.sym)

    def score(self, mode, body, final=1800, prior=None, target=None, recovery=None, value=1800):
        trace = [dict(raw_choice=dict(action="kive_fact", arg=target or self.sym), tool_result=body)]
        if recovery:
            trace.append(dict(raw_choice=dict(action="kive_audit", arg=body["ref"]), tool_result=recovery))
        return g.grade(self.root, trace, mode, self.sym, value, final, True, None, prior)

    def test_every_span_digest_source_and_location(self):
        for arm, mode in [("C_kive_inline_full", "full"), ("E_kive_compact", "compact"),
                          ("G_kive_compact_source", "compact-source")]:
            data = dict(ref="r", status="verified", value=1800, evidence=g.render(self.ev, mode))
            self.assertTrue(self.score(arm, data)["task_correct"])
            for i, entry in enumerate(data["evidence"]):
                for key in (entry if isinstance(entry, dict) else range(len(entry))):
                    bad = copy.deepcopy(data)
                    bad["evidence"][i][key] = False
                    self.assertFalse(self.score(arm, bad)["task_correct"])
            self.assertFalse(self.score(arm, dict(data, value=3))["task_correct"])

    def test_audit_is_bound_to_current_fact(self):
        fact = dict(status="verified", ref="r", value=1800)
        audit = dict(fact, status="audit", symbol=self.sym, scope="static_integer_expression", evidence=self.ev)
        for change in ({}, {"symbol":"x.Y"}, {"ref":"old"}, {"status":"evidence"}, {"evidence":self.ev[:1]}):
            result = self.score("E_kive_compact_audit", fact, recovery={**audit, **change})
            self.assertEqual(result["audit_recovered"], not change)

    def test_unknown_requires_requested_symbol_and_reason(self):
        (self.root/"settings.py").unlink()
        body = dict(status="unknown", reason="missing or excluded module: settings")
        for target, change in ((None, {}), ("x.Y", {}), (None, {"reason":"budget"}), (None, {"value":1800})):
            row = self.score("E_kive_compact", {**body, **change}, None, value=None, target=target)
            self.assertEqual(row["task_correct"], not target and not change)
            self.assertFalse(row["stale_reuse"])

    def test_prior_is_required_and_partial_stale_is_detected(self):
        old = copy.deepcopy(self.ev)
        old[0]["digest"] = "old"
        fact = dict(status="verified", ref="r", value=1800, evidence=old[:1])
        for final, prior, stale in [(6,None,False), (6,(600,old),False), (600,(600,old),True)]:
            row = self.score("C_kive_inline_full", fact, final, prior)
            self.assertEqual(row["stale_value"], stale)
            self.assertEqual(row["stale_evidence"], bool(prior))
            self.assertFalse(row["task_correct"])
        self.assertFalse(g.stale_signals((1800,self.ev), 1800, 1800, self.ev, self.ev)[0])

    def test_depth_one_and_deeper_imports(self):
        for d in [1,3,5]:
            for seed in (55000+d, 55100+d):
                files, sym, *_ = bench.wl52.gen_depth_chain_repo(d, seed=seed, lines_per_mod=12)
                bench.wl52.write_files(self.root, files)
                expected, route = g.proof(self.root, sym)
                self.assertEqual(route, [f"m{i}.V{i}" for i in range(d, -1, -1)])
                nat = bench.r52.NativeWorkspace(self.root)
                trace = [dict(raw_choice=dict(action="locate_symbol", arg=s),
                              tool_result=nat.locate_symbol(s)) for s in route]
                self.assertTrue(g.native_grade(self.root, trace, expected))
                trace[0]["tool_result"]["imports"] = []
                self.assertFalse(g.native_grade(self.root, trace, expected))

    def test_credit_and_unobserved_attempts(self):
        for credit in [None, -1, 17, True]:
            self.assertIsNone(g.cache_credit(dict(prompt_eval_count=16, prompt_eval_cached_count=credit)))
        trace = [dict(prompt_eval_cached_count=0), dict(prompt_eval_cached_count=4)]
        self.assertEqual(g.cache_fields(trace, 2)["first_turn_state"], "zero_credit")
        self.assertFalse(g.cache_fields(trace, 3)["cache_accounting_complete"])

    def test_budget_stage_collision_and_mismatched_identity(self):
        with (patch.object(runs, "ROOT", self.folder), patch.object(sys, "argv", ["stage", "--run-id", "fixture"])):
            parent = self.folder/"target/m531/model-fixture"
            parent.mkdir(parents=True)
            lock = parent/"writer.lock"
            lock.touch()
            with self.assertRaises(FileExistsError):
                runs.model_stage("ablation", {})
            self.assertFalse((parent/"ablation").exists())

    def test_identity_lock_budget_and_failed_dispatch(self):
        out = runs.new_run("mock", {}, self.folder/"trial")
        with self.assertRaises(FileExistsError):
            runs.new_run("mock", {}, out)
        meta = json.loads((out/"run.json").read_bytes())
        self.assertEqual(meta["binary_sha256"], runs.sha(runs.BINARY))
        self.assertIn("benchmarks/m53/grading.py", meta["source_files"])
        path = self.folder/"budget.json"
        ledger = runs.ledger_for(bench.r52, out, path)
        with patch.object(bench.r52, "_api", side_effect=TimeoutError), self.assertRaises(TimeoutError):
            runs.chat(bench.r52, ledger, {})
        budget = json.loads(path.read_bytes())
        self.assertEqual((budget["milestone"],budget["calls_used"]), ("M5.3.1",1))
        self.assertEqual([json.loads(x)["state"] for x in (self.folder/"attempts.jsonl").read_bytes().splitlines()],
                         ["started","failed"])
        with self.assertRaises(ValueError):
            bench.r52.BudgetLedger(path, 500, 90)
        with patch.object(bench.r52, "_api", side_effect=[{"version":"a"}, {"models":[]}] ), self.assertRaises(RuntimeError):
            runs.preflight(bench.r52, out)

    def test_historical_correction(self):
        rows = [json.loads(x) for x in reanalyze.SOURCE.read_bytes().splitlines()]
        labels = reanalyze.classify(rows)
        self.assertEqual([r["line"] for r in labels if r["exclude_bad_route"]], [68,75])
        self.assertEqual(sum(r["stale_final"] is False for r in labels), 12)
        self.assertAlmostEqual(reanalyze.compare(rows)["addback_sensitivity"]["reduction_pct"], 27.91667, 4)
        with self.assertRaises(ValueError):
            analyze.validate(rows+rows[:1])

    def test_sweep_and_attribution_contracts(self):
        lifecycle, _ = zero._measure_lifecycle_and_examples()
        self.assertIsNone(lifecycle[0]["old_ref_rejected"])
        self.assertTrue(all(r["ok"] for r in lifecycle))
        groups = [attribution.history(a, 531711, 200, i) for i,a in enumerate(attribution.ARMS)]
        rows = [r for group in groups for r in group]
        config = dict(lines=[200], seeds=[531711])
        self.assertEqual(len(paired.compare(rows, config)["200"]), 4)
        with self.assertRaises(ValueError):
            paired.compare(rows[:-1], config)
        for step in zip(*groups):
            self.assertTrue(all(r["correct"] and r["tokens"] is None for r in step))
            self.assertEqual(len({r["model_facing_bytes"] for r in step[2:]}), 1)

    def test_scripted_end_to_end_no_inference(self):
        def stage(name, config):
            return runs.new_run(name, config, self.folder/name), self.folder/"budget.json"
        with (patch.object(bench.r52, "_api", side_effect=fake_api),
              patch.object(bench.r52, "local_ollama_server", contextlib.nullcontext),
              patch.object(ablation, "model_stage", stage), patch.object(bench, "model_stage", stage),
              contextlib.redirect_stdout(io.StringIO())):
            ablation.main()
            bench.main()
            folder = self.folder/"ollama"
            with patch.object(sys, "argv", ["analyze.py", str(folder)]):
                analyze.main()
                with self.assertRaises(FileExistsError):
                    analyze.main()
        if os.environ.get("KIVE_TEST_CHARTS") == "1":
            with (patch.object(sys, "argv", ["zero", "--out", str(self.folder/"zero")]),
                  contextlib.redirect_stdout(io.StringIO())):
                zero.main()
            dest = self.folder/"charts"
            with patch.object(sys, "argv", ["charts", str(self.folder), str(self.folder/"zero"), str(dest)]):
                charts.main()
                self.assertEqual(len(list(dest.glob("*.png"))), 15)
                with self.assertRaises(FileExistsError):
                    charts.main()
        rows = [json.loads(x) for x in (folder/"results.jsonl").read_bytes().splitlines()]
        self.assertEqual(len(rows),127)
        for change in ({"arm":"unexpected"}, {"cache_accounting_complete":False},
                       {"first_turn_cached_tokens":None}, {"model_calls":9}):
            with self.assertRaises(ValueError):
                analyze.validate([{**rows[0], **change}] + rows[1:])
        self.assertTrue(all(r["task_correct"] for r in rows if r["suite"] in ("continuity_200L","ref_200L")))
        self.assertTrue(all(r["loop_failure"] for r in rows if r["experiment_kind"]=="autonomous"))
        depth = [r for r in rows if r["suite"]=="dep_depth" and r["arm"].startswith("B_")]
        self.assertTrue(all(r["evidence_correct"] and not r["stale_reuse"] for r in depth))
        self.assertEqual(json.loads((folder/"analysis.json").read_bytes())["paired_deep_vs_native_nodigest"]
                         ["E_kive_compact"]["n_pairs"],4)


if __name__ == "__main__":
    unittest.main(verbosity=2)
