"""Offline M5 benchmark runner (Arms A–E, deterministic mock adapter only).

Usage (from repo root after `cargo build --workspace --release --locked --offline`):
    uv run --no-project --python 3.12 --with blake3==1.0.12 python benchmarks/m5/runner.py --out target/m5-offline-demo --trials 3
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import os
import platform
import random
import shutil
import tempfile
import time
from pathlib import Path
from typing import Any

from blake3 import blake3

from adapters import ArmContext, EXE_SUFFIX, KiveMcpSession, MockDeterministicAdapter
from tasks import TaskSpec, build_tasks

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURES_M1 = REPO_ROOT / "fixtures" / "m1"
ALL_ARMS = (
    "A_native",
    "B_kive_fresh_scoped",
    "C_kive_persistent_scoped",
    "D_kive_adaptive_scoped",
    "E_file_cache",
    "F_kive_minimal_tiered",
)


def _balanced_sum(terms: list[str]) -> str:
    if len(terms) == 1:
        return terms[0]
    mid = len(terms) // 2
    return f"({_balanced_sum(terms[:mid])} + {_balanced_sum(terms[mid:])})"


def seed_workspace(root: Path, fixture: str) -> None:
    if fixture == "m1":
        shutil.copytree(FIXTURES_M1, root)
        return
    root.mkdir(parents=True, exist_ok=True)
    if fixture == "sparse100":
        for i in range(100):
            if i % 10 == 0:
                (root / f"m{i}.py").write_text("V = 1\n", encoding="utf-8")
            elif i % 10 == 9:
                base = i - 9
                (root / f"m{i}.py").write_text(f"from m{base} import V\nV9 = V\n", encoding="utf-8")
            else:
                (root / f"m{i}.py").write_text(f"N = {i}\n", encoding="utf-8")
    elif fixture == "dense10":
        (root / "m0.py").write_text("V0 = 1\n", encoding="utf-8")
        for i in range(1, 10):
            imports = "".join(f"from m{j} import V{j}\n" for j in range(i))
            expr = " + ".join(f"V{j}" for j in range(i))
            (root / f"m{i}.py").write_text(f"{imports}V{i} = {expr}\n", encoding="utf-8")
    elif fixture == "dup_tree":
        terms = ["A"] * 256
        (root / "m.py").write_text(f"A = 1\nX = {_balanced_sum(terms)}\n", encoding="utf-8")
    else:
        raise ValueError(f"unknown fixture: {fixture}")


def apply_edits(root: Path, edits: tuple[tuple[str, str | None], ...]) -> None:
    for rel, content in edits:
        p = root / rel
        if content is None:
            if p.exists():
                p.unlink()
        else:
            p.write_bytes(content.encode("utf-8"))


def verify_evidence(root: Path, evidence: list[dict[str, Any]], expected_rel: tuple[str, ...]) -> tuple[bool, bool]:
    """Return (evidence_correct, invalid_present) independently of KIVE."""
    if expected_rel and tuple(e.get("relative_path") for e in evidence) != expected_rel:
        return False, True
    if not evidence:
        return False, False
    for e in evidence:
        rel = e.get("relative_path")
        if not rel or Path(rel).name != rel:
            return False, True
        p = root / rel
        if not p.is_file():
            return False, True
        raw = p.read_bytes()
        dig = blake3(raw).hexdigest()
        a, b = e.get("start_byte"), e.get("end_byte")
        if e.get("digest") != dig:
            return False, True
        if type(a) is not int or type(b) is not int or not 0 <= a < b <= len(raw):
            return False, True
        try:
            source = raw[a:b].decode("utf-8")
        except UnicodeDecodeError:
            return False, True
        if source != e.get("source"):
            return False, True
        if type(e.get("line")) is not int or type(e.get("end_line")) is not int:
            return False, True
        if e["line"] != raw[:a].count(b"\n") + 1 or e["end_line"] != raw[:b].count(b"\n") + 1:
            return False, True
    return True, False


def post_edit_stale(root, expected, prior, outcome):
    if not prior or prior.status not in ("verified", "source") or not outcome:
        return False, False
    old_value = (type(outcome.value) is int and outcome.value != expected
                 and outcome.value == prior.value)
    old_evidence = any(e in prior.evidence and not verify_evidence(root, [e], ())[0]
                       for e in outcome.evidence)
    return old_value, old_evidence


def grade(task: TaskSpec, root: Path, status: str, value: int | None, evidence: list[dict[str, Any]], raw_resp: dict[str, Any]) -> dict[str, bool]:
    task_correct = False
    evidence_correct = False
    value_disclosure = False
    abstained = status == "unknown"

    if task.expected_status == "unknown":
        task_correct = status == "unknown" and value is None and not evidence
        evidence_correct = task_correct
    elif task.expected_status == "ambiguous":
        task_correct = status == "ambiguous" and value is None
        evidence_correct = task_correct
    elif task.expected_status == "provenance":
        sp = raw_resp.get("symbol_provenance") if isinstance(raw_resp, dict) else None
        task_correct = (
            status == "provenance"
            and isinstance(sp, dict)
            and sp.get("symbol") == task.expected_symbol_field
            and sp.get("unverified_candidate_only") is True
            and sp.get("candidate_state") in ("clean_candidate", "dirty_candidate")
            and all(type(sp.get(k)) is type(v) and sp[k] == v for k, v in task.extra.items())
            and value is None and not evidence
            and "value" not in raw_resp
            and "value" not in sp
        )
        evidence_correct = task_correct
        value_disclosure = value is not None or raw_resp.get("value") is not None or (
            isinstance(sp, dict) and sp.get("value") is not None
        )
    elif task.expected_status == "source":
        ev_ok, _ = verify_evidence(root, evidence, task.expected_evidence_rel)
        task_correct = status == "source" and ev_ok
        evidence_correct = ev_ok
    elif task.expected_status == "verified":
        val_ok = status == "verified" and type(value) is int and value == task.expected_value
        ev_ok, _ = verify_evidence(root, evidence, task.expected_evidence_rel)
        if task.expected_line_0 is not None and evidence:
            ev_ok = ev_ok and evidence[0].get("line") == task.expected_line_0
        ev_ok = ev_ok and evidence[-1].get("symbol") == task.target
        task_correct = val_ok and ev_ok
        evidence_correct = ev_ok

    return {
        "task_correct": task_correct,
        "evidence_correct": evidence_correct,
        "stale_reuse": False,  # Determined separately after matching a prior result.
        "value_disclosure": value_disclosure,
        "abstained": abstained,
    }


def make_mcp_args(arm: str, root: Path, db: Path, budget: int, compact: bool) -> list[str] | None:
    if arm == "A_native" or arm == "E_file_cache":
        return None
    if arm == "F_kive_minimal_tiered":
        return ["--root", str(root), "--scoped", "--minimal", "--strategy", "tiered", "--db", str(db), "--max-bytes", str(budget)]
    args = ["--root", str(root), "--scoped", "--max-bytes", str(budget)]
    if compact:
        args.append("--compact")
    if arm == "B_kive_fresh_scoped":
        args += ["--strategy", "fresh"]
    elif arm == "C_kive_persistent_scoped":
        args += ["--strategy", "persistent", "--db", str(db)]
    elif arm == "D_kive_adaptive_scoped":
        args += ["--strategy", "auto", "--db", str(db)]
    else:
        raise ValueError(f"unknown arm: {arm}")
    return args


def run_single(
    adapter: MockDeterministicAdapter,
    binary: Path,
    task: TaskSpec,
    arm: str,
    trial: int,
    arm_order: int,
    budget: int,
    timeout_sec: float,
    compact: bool,
) -> dict[str, Any]:
    with tempfile.TemporaryDirectory(dir=REPO_ROOT / "target") as tmp:
        tmp_path = Path(tmp)
        root = tmp_path / "src"
        seed_workspace(root, task.fixture)
        db = tmp_path / "cache.sqlite"
        mcp_args = make_mcp_args(arm, root, db, budget, compact)
        file_cache: dict[str, Any] | None = {} if arm == "E_file_cache" else None
        mcp = None
        error_msg = None
        prior = None
        timed_out = False
        t_start = time.perf_counter_ns()
        try:
            if mcp_args is not None:
                mcp = KiveMcpSession(binary, mcp_args, timeout_sec)
            ctx = ArmContext(arm=arm, root=root, mcp=mcp, file_cache=file_cache)
            if task.pre_query:
                seed_task = {
                    "task_id": f"{task.task_id}_seed",
                    "category": "seed",
                    "session_phase": "cold",
                    "prompt": "Seed",
                    "tool_kind": task.tool_kind if task.tool_kind != "inspect_provenance" else "inspect_fact",
                    "target": task.target if task.tool_kind != "inspect_provenance" else "session.TTL_SECONDS",
                    "depth": task.depth,
                }
                prior = adapter.run_task(seed_task, ctx)
            if task.edits:
                apply_edits(root, task.edits)
            if task.restart_before and mcp is not None:
                mcp.close()
                mcp = KiveMcpSession(binary, mcp_args, timeout_sec)
                ctx.mcp = mcp
            t_task = time.perf_counter_ns()
            outcome = adapter.run_task(task.to_agent_view(), ctx)
            e2e_ms = (time.perf_counter_ns() - t_task) / 1e6
            grades = grade(task, root, outcome.status, outcome.value, outcome.evidence, outcome.raw_response)
        except Exception as exc:
            error_msg = str(exc)
            timed_out = "timeout" in error_msg.lower()
            e2e_ms = (time.perf_counter_ns() - t_start) / 1e6
            outcome = None
            grades = {
                "task_correct": False,
                "evidence_correct": False,
                "stale_reuse": False,
                "abstained": False,
            }
        finally:
            if mcp is not None:
                try:
                    mcp.close()
                except Exception:
                    pass

        stale_value, stale_ev = post_edit_stale(root, task.expected_value, prior if task.edits else None, outcome)
        return {
            "trial": trial,
            "arm_order": arm_order,
            "arm": arm,
            "task_id": task.task_id,
            "category": task.category,
            "session_phase": task.session_phase,
            "fixture": task.fixture,
            "supported": task.supported,
            "expected_status": task.expected_status,
            "actual_status": outcome.status if outcome else "error",
            "task_correct": grades["task_correct"],
            "evidence_correct": grades["evidence_correct"],
            "post_edit": bool(task.edits),
            "prior_observed": prior is not None and prior.status in ("verified", "source"),
            "stale_reuse": stale_value or stale_ev,
            "stale_value": stale_value, "stale_evidence": stale_ev,
            "value_disclosure": grades.get("value_disclosure", False),
            "abstained": grades["abstained"],
            "timed_out": timed_out,
            "error": error_msg,
            "tool_calls": outcome.tool_calls if outcome else {},
            "tool_call_count": sum(outcome.tool_calls.values()) if outcome else 0,
            "tool_definition_bytes": outcome.tool_definition_bytes if outcome else 0,
            "model_facing_tool_def_bytes": outcome.model_facing_tool_def_bytes if outcome else 0,
            "tool_response_bytes": outcome.tool_response_bytes if outcome else 0,
            "model_facing_tool_resp_bytes": outcome.model_facing_tool_resp_bytes if outcome else 0,
            "source_bytes_read": outcome.source_bytes_read if outcome else None,
            "fallback_reads": outcome.fallback_reads if outcome else 0,
            "parses": outcome.parses if outcome else None,
            "reused_facts": outcome.reused_facts if outcome else None,
            "verification_ms": round(outcome.verification_ms, 3) if (outcome and outcome.verification_ms is not None) else None,
            "end_to_end_ms": round(e2e_ms, 3),
            "local_compute_ms": round(outcome.local_compute_ms, 3) if outcome else round(e2e_ms, 3),
            # Strictly null until real provider API usage is collected:
            "input_tokens": None,
            "cached_input_tokens": None,
            "uncached_input_tokens": None,
            "output_tokens": None,
            "inference_cost_usd": None,
            "token_measurement_status": "unavailable_mock_adapter",
        }


def main() -> None:
    parser = argparse.ArgumentParser(description="Run offline M5 benchmark infrastructure (mock adapter).")
    parser.add_argument("--bin-dir", type=Path)
    parser.add_argument("--profile", default="release", choices=["release", "debug"])
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--trials", type=int, default=3)
    parser.add_argument("--seed", type=int, default=20270101)
    parser.add_argument("--budget-bytes", type=int, default=16384)
    parser.add_argument("--timeout-sec", type=float, default=30.0)
    parser.add_argument("--compact", action="store_true")
    parser.add_argument("--arms", nargs="+", default=list(ALL_ARMS), choices=list(ALL_ARMS))
    args = parser.parse_args()

    if args.trials <= 0 or args.budget_bytes <= 0 or not 0 < args.timeout_sec < math.inf:
        parser.error("expected positive trials, budget and finite timeout")
    if len(set(args.arms)) != len(args.arms):
        parser.error("duplicate arms")
    binary = (args.bin_dir or REPO_ROOT / "target" / args.profile).resolve() / f"kive-mcp{EXE_SUFFIX}"
    if not binary.is_file():
        raise SystemExit(f"Missing binary: {binary}")

    tasks = build_tasks()
    rng = random.Random(args.seed)
    adapter = MockDeterministicAdapter()
    args.out.mkdir(parents=True, exist_ok=True)
    if any(args.out.iterdir()):
        parser.error("choose an empty output directory to preserve previous results")

    meta = {
        "mode": "offline_mock_adapter_only",
        "disclaimer": "Infrastructure validation only. Does NOT measure real AI tokens, costs, or LLM behavior.",
        "seed": args.seed,
        "trials": args.trials,
        "task_count": len(tasks),
        "task_ids": [task.task_id for task in tasks],
        "timeout_sec": args.timeout_sec,
        "arms": args.arms,
        "compact": args.compact,
        "budget_bytes": args.budget_bytes,
        "binary_profile": args.profile,
        "binary_sha256": hashlib.sha256(binary.read_bytes()).hexdigest().upper(),
        "platform": platform.platform(),
        "cpus": os.cpu_count(),
    }
    with (args.out / "meta.json").open("x", encoding="utf-8") as f:
        json.dump(meta, f, indent=2)
        f.write("\n")

    rows = []
    for trial in range(args.trials):
        for task in tasks:
            order = list(args.arms)
            rng.shuffle(order)
            for idx, arm in enumerate(order):
                rows.append(
                    run_single(
                        adapter=adapter,
                        binary=binary,
                        task=task,
                        arm=arm,
                        trial=trial,
                        arm_order=idx,
                        budget=args.budget_bytes,
                        timeout_sec=args.timeout_sec,
                        compact=args.compact,
                    )
                )

    jsonl_path = args.out / "raw.jsonl"
    with jsonl_path.open("x", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row) + "\n")

    csv_fields = [k for k in rows[0].keys() if k != "tool_calls"]
    with (args.out / "raw.csv").open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=csv_fields)
        writer.writeheader()
        for row in rows:
            writer.writerow({k: row[k] for k in csv_fields})

    print(f"Wrote {len(rows)} rows ({len(tasks)} tasks x {args.trials} trials x {len(args.arms)} arms) to {args.out}")


if __name__ == "__main__":
    main()
