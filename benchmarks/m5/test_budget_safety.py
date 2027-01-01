"""Offline validation tests for M5 budget controls, redaction, resume, and retry."""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import experiment as exp
from analyze import analyze


def main() -> None:
    # 1. Secret redaction
    fake = "sk-testSECRET1234567890abcdef"
    red = exp.redact_secrets(f"Bearer {fake} and api_key='{fake}'", env_secret="my-env-secret-999")
    assert fake not in red and "my-env-secret-999" not in exp.redact_secrets("tok=my-env-secret-999", "my-env-secret-999")
    assert "[REDACTED]" in red

    # 2. Budget & request & token caps
    g = exp.BudgetGuard(max_budget_usd=0.05, max_requests=2, max_tokens_per_task=100)
    g.check_before_request(projected_usd=0.03, projected_tokens=80)
    g.record(0.03)
    try:
        g.check_before_request(projected_usd=0.03, projected_tokens=10)
        raise AssertionError("expected BudgetExceeded for USD")
    except exp.BudgetExceeded:
        pass
    try:
        g.check_before_request(projected_usd=0.0, projected_tokens=101)
        raise AssertionError("expected BudgetExceeded for tokens")
    except exp.BudgetExceeded:
        pass
    g.record(0.0)
    try:
        g.check_before_request()
        raise AssertionError("expected BudgetExceeded for max_requests")
    except exp.BudgetExceeded:
        pass

    # 3. Rate-limit retry hook
    calls = {"n": 0}
    waits = []
    def flaky():
        calls["n"] += 1
        if calls["n"] < 3:
            raise RuntimeError("HTTP 429 rate_limit")
        return "ok"
    assert exp.call_with_rate_limit_retry(flaky, max_retries=3, sleep_fn=waits.append) == "ok"
    assert calls["n"] == 3 and len(waits) == 2

    # 4. Paid provider refused without authorization
    cfg = json.loads((Path(__file__).resolve().parent / "config.example.json").read_text(encoding="utf-8"))
    binary = exp.REPO_ROOT / "target" / "release" / f"kive-mcp{exp.EXE_SUFFIX}"
    with tempfile.TemporaryDirectory(dir=exp.REPO_ROOT / "target") as tmp:
        tp = Path(tmp)
        paid = dict(cfg, provider="openai", dry_run=False)
        try:
            exp.run_experiment(paid, tp / "paid", binary, allow_paid_api=False)
            raise AssertionError("expected AuthorizationRequired")
        except exp.AuthorizationRequired:
            pass

        # 5. Dry-run writes plan without running tasks
        dry = exp.run_experiment(cfg, tp / "dry", binary)
        assert dry["dry_run"] is True and dry["planned_runs"] == 36 * 3 * 6

        # 6. Mock run + resume + max_requests stop + strict null provider fields
        limited = dict(cfg, dry_run=False, trials=1, max_requests=4)
        out = tp / "res"
        r1 = exp.run_experiment(limited, out, binary, limit_tasks=2)
        assert r1["written"] == 4 and "max_requests" in r1["stopped_reason"]
        again = exp.run_experiment(limited, out, binary, limit_tasks=2)
        assert again["written"] == 0 and again["requests_made"] == 4
        for changed in (dict(limited, seed=0), dict(limited, model="different")):
            try:
                exp.run_experiment(changed, out, binary, limit_tasks=2)
                raise AssertionError("mixed incompatible runs")
            except ValueError:
                pass
        try:
            exp.run_experiment(paid, tp / "paid", binary, allow_paid_api=True)
            raise AssertionError("real provider silently ran a mock")
        except exp.AuthorizationRequired:
            pass
        full = dict(limited, max_requests=100)
        r2 = exp.run_experiment(full, out, binary, limit_tasks=2)
        assert r2["skipped_resumed"] == 4 and r2["written"] == 8 and r2["stopped_reason"] is None
        rows = [json.loads(line) for line in (out / "raw.jsonl").read_text(encoding="utf-8").splitlines()]
        assert len(rows) == 12 and r2["requests_made"] == 12
        assert all(row["task_correct"] and not row["error"] for row in rows)
        for row in rows:
            for col in ("provider_input_tokens", "provider_output_tokens", "cached_input_tokens", "uncached_input_tokens", "reasoning_tokens", "ttft_ms", "inference_cost_usd", "cost_per_correct_task_usd"):
                assert row[col] is None, f"{col} must be null"

        path = out / "raw.jsonl"
        saved = path.read_bytes()
        for bad in (saved.rstrip(), saved + saved, b"", saved.replace(b'"trial": 0', b'"trial": false'),
                    saved.replace(b'"trial": 0', b'"trial": 9')):
            path.write_bytes(bad)
            try:
                exp.run_experiment(full, out, binary, limit_tasks=2)
                raise AssertionError("accepted damaged experiment records")
            except ValueError:
                assert path.read_bytes() == bad
        path.write_bytes(saved)

        # Offline summaries must match the planned cells and stay provider-free.
        offline = tp / "offline"
        offline.mkdir()
        meta = dict(mode="offline_mock_adapter_only", task_count=1, task_ids=["t"], trials=1, arms=["a", "b"])
        (offline / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
        row = dict(trial=0, task_id="t", arm="a", token_measurement_status="unavailable_mock_adapter",
                   input_tokens=None, cached_input_tokens=None, uncached_input_tokens=None,
                   output_tokens=None, inference_cost_usd=None)
        for invalid in ([row], [row, row], [dict(row, token_measurement_status="provider_reported")]):
            (offline / "raw.jsonl").write_text("".join(json.dumps(r) + "\n" for r in invalid), encoding="utf-8")
            try:
                analyze(offline)
                raise AssertionError("invalid mock matrix accepted")
            except ValueError:
                pass

    print("M5 budget, redaction, retry, auth-gate, dry-run, resume and null-token tests PASSED")


if __name__ == "__main__":
    main()
