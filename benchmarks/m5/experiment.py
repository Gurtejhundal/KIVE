"""Budget-gated, resumable M5 experiment runner (dry-run & mock provider only).

Only mock execution is implemented. Live execution is always refused. Zero API keys are stored in logs or JSONL artifacts.
"""

from __future__ import annotations

import argparse
import hashlib
import math
import json
import os
import random
import re
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from adapters import ArmContext, EXE_SUFFIX, KiveMcpSession, _native_schema_bytes, _run_native_or_cached, progressive_evidence
from runner import REPO_ROOT, grade, seed_workspace, apply_edits
from tasks import TaskSpec, build_tasks

SECRET_PATTERNS = (
    re.compile(r"(sk-[A-Za-z0-9_\-]{16,})"),
    re.compile(r"(gh[pousr]_[A-Za-z0-9]{20,})"),
    re.compile(r"(AIza[0-9A-Za-z_\-]{20,})"),
    re.compile(r"(Bearer\s+[A-Za-z0-9._\-]{16,})", re.I),
    re.compile(r"(api[_-]?key\s*[:=]\s*['\"]?[A-Za-z0-9_\-]{12,}['\"]?)", re.I),
)


class BudgetExceeded(RuntimeError):
    pass


class AuthorizationRequired(RuntimeError):
    pass


def redact_secrets(text: str, env_secret: str | None = None) -> str:
    out = text
    if env_secret and len(env_secret) >= 8:
        out = out.replace(env_secret, "[REDACTED]")
    for pat in SECRET_PATTERNS:
        out = pat.sub("[REDACTED]", out)
    return out


@dataclass
class BudgetGuard:
    max_budget_usd: float
    max_requests: int
    max_tokens_per_task: int
    requests_made: int = 0
    spent_usd: float = 0.0

    def __post_init__(self) -> None:
        if (type(self.max_budget_usd) not in (int, float) or not 0 <= self.max_budget_usd < math.inf
                or any(type(n) is not int or n < 0 for n in (self.max_requests, self.max_tokens_per_task))):
            raise ValueError("invalid budget limits")

    def check_before_request(self, projected_usd: float = 0.0, projected_tokens: int = 0) -> None:
        if (type(projected_usd) not in (int, float) or not 0 <= projected_usd < math.inf
                or type(projected_tokens) is not int or projected_tokens < 0):
            raise ValueError("invalid usage estimate")
        if self.requests_made + 1 > self.max_requests:
            raise BudgetExceeded(f"max_requests ({self.max_requests}) reached")
        if self.spent_usd + projected_usd > self.max_budget_usd:
            raise BudgetExceeded(
                f"max_budget_usd (${self.max_budget_usd:.4f}) would be exceeded "
                f"(spent=${self.spent_usd:.4f}, next=${projected_usd:.4f})"
            )
        if projected_tokens > self.max_tokens_per_task:
            raise BudgetExceeded(
                f"max_tokens_per_task ({self.max_tokens_per_task}) exceeded ({projected_tokens})"
            )

    def record(self, actual_usd: float | None = None) -> None:
        if actual_usd is not None and (type(actual_usd) not in (int, float) or not 0 <= actual_usd < math.inf):
            raise ValueError("invalid recorded cost")
        self.requests_made += 1
        if actual_usd is not None:
            self.spent_usd += actual_usd


def call_with_rate_limit_retry(
    fn: Callable[[], Any],
    max_retries: int = 2,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> Any:
    for attempt in range(max_retries + 1):
        try:
            return fn()
        except Exception as exc:
            msg = str(exc).lower()
            is_rate_limit = "429" in msg or "rate limit" in msg or "rate_limit" in msg
            if not is_rate_limit or attempt >= max_retries:
                raise
            sleep_fn(0.25 * (2**attempt))


def make_arm_args(arm: str, root: Path, db: Path, budget_bytes: int) -> list[str] | None:
    if arm in ("A_native", "B_file_cache"):
        return None
    base = ["--root", str(root), "--scoped", "--max-bytes", str(budget_bytes)]
    if arm == "C_kive_fresh_compact":
        return base + ["--compact", "--strategy", "fresh"]
    if arm == "D_kive_minimal_fresh":
        return base + ["--minimal", "--strategy", "fresh"]
    if arm == "E_kive_minimal_tiered":
        return base + ["--minimal", "--strategy", "tiered", "--db", str(db)]
    if arm == "F_kive_minimal_inline":
        return base + ["--minimal", "--strategy", "tiered", "--db", str(db)]
    raise ValueError(f"unknown arm: {arm}")


def run_arm_mock(arm: str, task: TaskSpec, root: Path, mcp: KiveMcpSession | None, file_cache: dict | None) -> dict[str, Any]:
    """Execute one task under mock orchestration (Layer 3 provider tokens strictly null)."""
    t0 = time.perf_counter_ns()
    native_bytes = _native_schema_bytes()
    if mcp is None:
        out = _run_native_or_cached(root, task.to_agent_view(), file_cache)
        return {
            "status": out.status,
            "value": out.value,
            "evidence": out.evidence,
            "raw_response": out.raw_response,
            "tool_def_wire_bytes": out.tool_definition_bytes,
            "tool_def_model_bytes": out.model_facing_tool_def_bytes,
            "tool_arg_bytes": out.argument_bytes,
            "tool_resp_wire_bytes": out.tool_response_bytes,
            "tool_resp_model_bytes": out.model_facing_tool_resp_bytes,
            "conversation_history_bytes": out.model_facing_tool_def_bytes + out.argument_bytes + out.model_facing_tool_resp_bytes,
            "llm_requests": 1,
            "tool_call_count": sum(out.tool_calls.values()),
            "evidence_fetches": 0,
            "end_to_end_ms": round((time.perf_counter_ns() - t0) / 1e6, 3),
        }

    tk = task.tool_kind
    target = task.target
    ev_fetches = 0
    llm_reqs = 1
    tool_calls = 1
    arg_bytes = 0
    if arm == "C_kive_fresh_compact":
        name = tk
        args = {"query": target, "depth": task.depth} if tk == "find_source" else {"symbol": target}
        arg_bytes = len(json.dumps(args, separators=(",", ":")).encode("utf-8"))
        body, wire, payload, _ = mcp.call_tool(name, args)
        ev = body.get("evidence", body.get("excerpts", []))
    elif arm in ("D_kive_minimal_fresh", "E_kive_minimal_tiered"):
        if tk == "find_source":
            args = {"op": "s", "q": target, "d": task.depth}
            arg_bytes = len(json.dumps(args, separators=(",", ":")).encode("utf-8"))
            body, wire, payload, _ = mcp.call_tool("kive", args)
            ev = body.get("excerpts", [])
        elif tk == "inspect_provenance":
            args = {"op": "p", "q": target}
            arg_bytes = len(json.dumps(args, separators=(",", ":")).encode("utf-8"))
            body, wire, payload, _ = mcp.call_tool("kive", args)
            ev = []
        else:
            args = {"op": "f", "q": target}
            arg_bytes = len(json.dumps(args, separators=(",", ":")).encode("utf-8"))
            body, wire, payload, _ = mcp.call_tool("kive", args)
            ev = []
            if body.get("status") == "verified" and "ref" in body:
                ev_args = {"op": "e", "q": body["ref"]}
                arg_bytes += len(json.dumps(ev_args, separators=(",", ":")).encode("utf-8"))
                eb, ew, ep, _ = mcp.call_tool("kive", ev_args)
                wire += ew
                payload += ep
                ev = progressive_evidence(body, eb)
                ev_fetches = 1
                tool_calls += 1
                llm_reqs += 1
    elif arm == "F_kive_minimal_inline":
        if tk == "find_source":
            args = {"op": "s", "q": target, "d": task.depth}
            arg_bytes = len(json.dumps(args, separators=(",", ":")).encode("utf-8"))
            body, wire, payload, _ = mcp.call_tool("kive", args)
            ev = body.get("excerpts", [])
        elif tk == "inspect_provenance":
            args = {"op": "p", "q": target}
            arg_bytes = len(json.dumps(args, separators=(",", ":")).encode("utf-8"))
            body, wire, payload, _ = mcp.call_tool("kive", args)
            ev = []
        else:
            args = {"op": "f", "q": target, "e": True}
            arg_bytes = len(json.dumps(args, separators=(",", ":")).encode("utf-8"))
            body, wire, payload, _ = mcp.call_tool("kive", args)
            ev = body.get("evidence", [])
    else:
        raise ValueError(f"unknown arm: {arm}")

    return {
        "status": body.get("status", "unknown"),
        "value": body.get("value"),
        "evidence": ev,
        "raw_response": body,
        "tool_def_wire_bytes": mcp.tools_schema_bytes + native_bytes,
        "tool_def_model_bytes": mcp.model_facing_schema_bytes + native_bytes,
        "tool_arg_bytes": arg_bytes,
        "tool_resp_wire_bytes": wire,
        "tool_resp_model_bytes": payload,
        "conversation_history_bytes": (mcp.model_facing_schema_bytes + native_bytes) + arg_bytes + payload,
        "llm_requests": llm_reqs,
        "tool_call_count": tool_calls,
        "evidence_fetches": ev_fetches,
        "end_to_end_ms": round((time.perf_counter_ns() - t0) / 1e6, 3),
    }


def load_completed_keys(jsonl_path: Path) -> set[tuple[int, str, str]]:
    done: set[tuple[int, str, str]] = set()
    if not jsonl_path.is_file():
        return done
    for line in jsonl_path.read_text(encoding="utf-8").splitlines():
        r = json.loads(line)
        if type(r.get("trial")) is not int or type(r.get("task_correct")) is not bool or "error" not in r:
            raise ValueError("invalid completed attempt")
        key = (r["trial"], r["task_id"], r["arm"])
        if key in done:
            raise ValueError("duplicate completed run")
        done.add(key)
    return done


def run_experiment(
    config: dict[str, Any],
    out_dir: Path,
    binary: Path,
    allow_paid_api: bool = False,
    limit_tasks: int | None = None,
) -> dict[str, Any]:
    provider = config["provider"]
    if provider != "mock" and not allow_paid_api:
        raise AuthorizationRequired(
            f"provider={provider!r} requires explicit --allow-paid-api authorization"
        )
    if provider != "mock" and not config.get("dry_run", False):
        raise AuthorizationRequired("Live adapters are unavailable. Refusing mock substitution.")
    env_secret = os.environ.get(config.get("api_key_env", "KIVE_BENCH_API_KEY"))
    tasks = build_tasks()
    if limit_tasks is not None:
        if type(limit_tasks) is not int or limit_tasks <= 0:
            raise ValueError("expected a positive task limit")
        tasks = tasks[:limit_tasks]
    arms = list(config["arms"])
    if not arms or len(set(arms)) != len(arms):
        raise ValueError("expected distinct experiment arms")
    trials = config["trials"]
    if any(type(n) is not int or n <= 0 for n in (trials, config["budget_bytes"])):
        raise ValueError("expected positive integer trials and response budget")
    if not 0 < config["timeout_sec"] < math.inf:
        raise ValueError("expected a positive finite timeout")
    guard = BudgetGuard(config["max_budget_usd"], config["max_requests"], config["max_tokens_per_task"])
    out_dir.mkdir(parents=True, exist_ok=True)
    jsonl_path = out_dir / "raw.jsonl"
    needs_mcp = [make_arm_args(arm, out_dir, out_dir / "cache.sqlite", config["budget_bytes"]) is not None
                 for arm in arms]

    if config.get("dry_run", False):
        plan = {
            "dry_run": True,
            "provider": provider,
            "model": config["model"],
            "planned_runs": len(tasks) * trials * len(arms),
            "arms": arms,
            "max_budget_usd": config["max_budget_usd"],
            "max_requests": config["max_requests"],
            "credentials_present": bool(env_secret),  # never log the value
        }
        (out_dir / "dry_run_plan.json").write_text(json.dumps(plan, indent=2) + "\n", encoding="utf-8")
        return plan

    if not binary.is_file() and any(needs_mcp):
        raise ValueError("missing MCP binary")
    # A resumed experiment may raise its cap, but must keep its inputs and
    # completed attempts. Never silently append to legacy or unrelated runs.
    identity = {
        "config": {k: v for k, v in config.items() if k not in {"max_requests", "max_budget_usd"}},
        "binary": hashlib.sha256(binary.read_bytes()).hexdigest() if binary.is_file() else None,
        "limit_tasks": limit_tasks,
        "sources": {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                    for p in sorted(Path(__file__).parent.glob("*.py"))},
        "fixtures": {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                     for p in sorted((REPO_ROOT / "fixtures/m1").glob("*.py"))},
    }
    fingerprint = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()
    manifest = out_dir / "run.sha256"
    summary_path = out_dir / "run_meta.json"
    if manifest.exists():
        if manifest.read_text().strip() != fingerprint:
            raise ValueError("experiment inputs changed, choose a new output directory")
        if not jsonl_path.is_file():
            raise ValueError("missing experiment records")
    elif jsonl_path.exists() or summary_path.exists() or (out_dir / "meta.json").exists():
        raise ValueError("cannot resume an unversioned run")
    else:
        with manifest.open("x", encoding="ascii") as stamp:
            stamp.write(fingerprint + "\n")
        jsonl_path.touch(exist_ok=False)
    completed = load_completed_keys(jsonl_path)
    task_ids = {task.task_id for task in tasks}
    if any(not 0 <= t < trials or task not in task_ids or arm not in arms for t, task, arm in completed):
        raise ValueError("attempt outside experiment design")
    if summary_path.exists() and json.loads(summary_path.read_text(encoding="utf-8"))["requests_made"] > len(completed):
        raise ValueError("experiment records lost since previous run")
    guard.requests_made = len(completed)
    if jsonl_path.exists() and jsonl_path.stat().st_size:
        with jsonl_path.open("rb") as f:
            f.seek(-1, 2)
            if f.read(1) != b"\n":
                raise ValueError("incomplete JSONL record, recover before resuming")
    rng = random.Random(int(config["seed"]))
    written = 0
    skipped = 0
    stopped_reason = None

    with jsonl_path.open("a", encoding="utf-8") as fh:
        for trial in range(trials):
            for task in tasks:
                order = list(arms)
                rng.shuffle(order)
                for arm in order:
                    key = (trial, task.task_id, arm)
                    if key in completed:
                        skipped += 1
                        continue
                    try:
                        guard.check_before_request()
                    except BudgetExceeded as exc:
                        stopped_reason = redact_secrets(str(exc), env_secret)
                        break
                    with tempfile.TemporaryDirectory(dir=REPO_ROOT / "target") as tmp:
                        tp = Path(tmp)
                        root = tp / "src"
                        seed_workspace(root, task.fixture)
                        db = tp / "cache.sqlite"
                        args = make_arm_args(arm, root, db, int(config["budget_bytes"]))
                        mcp = None
                        file_cache: dict | None = {} if arm == "B_file_cache" else None
                        try:
                            if args is not None:
                                mcp = KiveMcpSession(binary, args, float(config["timeout_sec"]))
                            if task.pre_query:
                                seed_t = TaskSpec(
                                    task_id=f"{task.task_id}_seed",
                                    category="seed",
                                    session_phase="cold",
                                    prompt="seed",
                                    tool_kind=task.tool_kind if task.tool_kind != "inspect_provenance" else "inspect_fact",
                                    target=task.target if task.tool_kind != "inspect_provenance" else "session.TTL_SECONDS",
                                    depth=task.depth,
                                )
                                run_arm_mock(arm, seed_t, root, mcp, file_cache)
                            if task.edits:
                                apply_edits(root, task.edits)
                            if task.restart_before and mcp is not None:
                                mcp.close()
                                mcp = KiveMcpSession(binary, args, float(config["timeout_sec"]))
                            res = call_with_rate_limit_retry(
                                lambda: run_arm_mock(arm, task, root, mcp, file_cache),
                                max_retries=int(config.get("max_retries", 2)),
                            )
                            grades = grade(task, root, res["status"], res["value"], res["evidence"], res["raw_response"])
                            err_text = None
                        except Exception as exc:
                            res = {}
                            grades = {"task_correct": False, "evidence_correct": False, "stale_reuse": False, "abstained": False}
                            err_text = redact_secrets(str(exc), env_secret)
                        finally:
                            if mcp is not None:
                                try:
                                    mcp.close()
                                except Exception:
                                    pass
                    guard.record(actual_usd=None)
                    row = {
                        "trial": trial,
                        "task_id": task.task_id,
                        "category": task.category,
                        "arm": arm,
                        "task_correct": grades["task_correct"],
                        "evidence_correct": grades["evidence_correct"],
                        "stale_reuse": grades["stale_reuse"],
                        "abstained": grades["abstained"],
                        "error": err_text,
                        "tool_def_wire_bytes": res.get("tool_def_wire_bytes"),
                        "tool_def_model_bytes": res.get("tool_def_model_bytes"),
                        "tool_arg_bytes": res.get("tool_arg_bytes"),
                        "tool_resp_wire_bytes": res.get("tool_resp_wire_bytes"),
                        "tool_resp_model_bytes": res.get("tool_resp_model_bytes"),
                        "conversation_history_bytes": res.get("conversation_history_bytes"),
                        "llm_requests": res.get("llm_requests"),
                        "tool_call_count": res.get("tool_call_count"),
                        "evidence_fetches": res.get("evidence_fetches"),
                        "end_to_end_ms": res.get("end_to_end_ms"),
                        # Strictly null until real provider usage is reported:
                        "provider_input_tokens": None,
                        "provider_output_tokens": None,
                        "cached_input_tokens": None,
                        "uncached_input_tokens": None,
                        "reasoning_tokens": None,
                        "ttft_ms": None,
                        "inference_cost_usd": None,
                        "cost_per_correct_task_usd": None,
                        "token_measurement_status": "unavailable_mock_adapter",
                    }
                    fh.write(json.dumps(row) + "\n")
                    fh.flush()
                    completed.add(key)
                    written += 1
                if stopped_reason:
                    break
            if stopped_reason:
                break

    summary = {
        "written": written,
        "skipped_resumed": skipped,
        "stopped_reason": stopped_reason,
        "requests_made": guard.requests_made,
        "spent_usd": None if provider == "mock" else guard.spent_usd,
    }
    summary_path.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="Budget-gated resumable M5 experiment runner.")
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--bin-dir", type=Path, default=REPO_ROOT / "target" / "release")
    parser.add_argument("--execute-mock", action="store_true", help="Override dry_run=true for mock execution.")
    parser.add_argument("--allow-paid-api", action="store_true")
    parser.add_argument("--limit-tasks", type=int, default=None)
    args = parser.parse_args()
    cfg = json.loads(args.config.read_text(encoding="utf-8"))
    if args.execute_mock and cfg.get("provider") == "mock":
        cfg["dry_run"] = False
    binary = args.bin_dir.resolve() / f"kive-mcp{EXE_SUFFIX}"
    res = run_experiment(cfg, args.out, binary, allow_paid_api=args.allow_paid_api, limit_tasks=args.limit_tasks)
    print(json.dumps(res, indent=2))


if __name__ == "__main__":
    main()
