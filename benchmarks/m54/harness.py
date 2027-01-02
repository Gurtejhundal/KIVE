"""Offline M5.4 six-arm comparison harness with hard live-LLM execution guard.

Exercises the real compiled `kive-mcp` release binary and independent Python AST native tools
under a deterministic mock model adapter. Refuses any non-mock provider, model download, or
paid API call. LLM-dependent token/cost/E2E fields remain strictly `null`.
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import os
import platform
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parent.parent
sys.path.insert(0, str(REPO_ROOT / "benchmarks" / "m5"))
sys.path.insert(0, str(HERE))

from cache_controls import (
    StorageStateReceipt,
    WorkerStateReceipt,
    compute_first_turn_kv_credit,
    generate_counterbalanced_schedule,
    sha256_file,
)
from oracle import build_lifecycle_scenarios, grade_outcome, normalize_policy, verify_fact
from stdio_client import KiveMcpSession

EXE_SUFFIX = ".exe" if os.name == "nt" else ""
DEFAULT_BINARY = REPO_ROOT / "target" / "release" / f"kive-mcp{EXE_SUFFIX}"

ARMS = [
    "A_native_full",
    "B_native_opt",
    "C_kive_fresh",
    "D_kive_persistent",
    "E_kive_memory",
    "F_kive_tiered",
]

# Fields that MUST remain null when token_measurement_status != "provider_reported".
LLM_ONLY_NULL_FIELDS = (
    "logical_input_tokens",
    "uncached_input_tokens",
    "cached_input_tokens",
    "generated_tokens",
    "model_calls",
    "end_to_end_latency_ms",
    "monetary_cost_usd",
)


class LiveExecutionBlocked(RuntimeError):
    """Raised whenever a caller attempts live inference, paid APIs, or model downloads."""


def _assert_offline_mock_only(provider: str, download_model: bool = False) -> None:
    if download_model:
        raise LiveExecutionBlocked("Model downloads are disabled in M5.4 offline preparation.")
    if provider != "mock":
        raise LiveExecutionBlocked(
            f"Provider {provider!r} is blocked in M5.4 offline preparation; only 'mock' is authorized."
        )


def _git_head() -> str:
    try:
        out = subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=REPO_ROOT, text=True, stderr=subprocess.DEVNULL
        ).strip()
        return out
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def _apply_files(workspace: Path, changes: dict[str, str | None]) -> None:
    for rel, content in changes.items():
        path = workspace / rel
        if content is None:
            if path.exists():
                path.unlink()
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content.encode("utf-8"))


def _detect_kive_policy(binary: Path) -> tuple[str, str]:
    """Query `kive-mcp` inspect_provenance on an empty workspace for its explicit policy version."""
    with tempfile.TemporaryDirectory(prefix="kive-m54-policy-") as tmp:
        with KiveMcpSession(binary, ["--root", tmp, "--scoped"]) as sess:
            body, _, _, _ = sess.call_tool("inspect_provenance", {})
            raw_ver = str(body.get("verifier_version", ""))
            return normalize_policy(raw_ver), raw_ver


def _native_full_tool(
    workspace: Path, target_symbol: str, evidence_mode: str, oracle_policy: str = "python-flat-v3"
) -> tuple[dict[str, Any], int, int, float, dict[str, Any]]:
    """Simulate Arm A: reads full source files referenced along import chain (digest-free)."""
    t0 = time.perf_counter_ns()
    mod = target_symbol.split(".")[0]
    visited_files: list[str] = []
    queue = [mod]
    total_payload_bytes = 0
    seen: set[str] = set()
    raw_texts: dict[str, str] = {}
    while queue:
        cur = queue.pop(0)
        if cur in seen:
            continue
        seen.add(cur)
        path = workspace / f"{cur}.py"
        if not path.is_file():
            continue
        text = path.read_bytes().decode("utf-8")
        raw_texts[cur] = text
        visited_files.append(f"{cur}.py")
        resp = {"path": f"{cur}.py", "source": text}
        total_payload_bytes += len(json.dumps(resp, separators=(",", ":"), ensure_ascii=False).encode("utf-8"))
        try:
            tree = ast.parse(text)
        except SyntaxError:
            continue
        for stmt in tree.body:
            if isinstance(stmt, ast.ImportFrom) and stmt.level == 0 and stmt.module:
                queue.append(stmt.module)

    # Independent verification mirrors what an agent extracts after reading full files.
    verdict = verify_fact(workspace, target_symbol, policy=oracle_policy)
    body = {
        "status": verdict.status,
        "files_read": visited_files,
        **({"value": verdict.value, "evidence": verdict.render_evidence(evidence_mode)} if verdict.status == "verified" else {"reason": verdict.reason}),
    }
    elapsed_ms = (time.perf_counter_ns() - t0) / 1e6
    sim_turns = max(1, len(visited_files)) + 1
    meta = {"simulated_turns": sim_turns, "files_read": len(visited_files)}
    return body, total_payload_bytes, total_payload_bytes, elapsed_ms, meta


def _native_opt_tool(
    workspace: Path, target_symbol: str, evidence_mode: str, oracle_policy: str = "python-flat-v3"
) -> tuple[dict[str, Any], int, int, float, dict[str, Any]]:
    """Simulate Arm B: targeted digest-free AST locate_symbol hops (no full-file dump)."""
    t0 = time.perf_counter_ns()
    parts = target_symbol.split(".")
    total_payload_bytes = 0
    hops = 0
    seen: set[str] = set()
    queue = [target_symbol] if len(parts) == 2 else []
    while queue:
        sym = queue.pop(0)
        if sym in seen or len(seen) > 32:
            continue
        seen.add(sym)
        hops += 1
        mod, name = sym.split(".")
        path = workspace / f"{mod}.py"
        if not path.is_file():
            err = {"symbol": sym, "error": f"missing module: {mod}"}
            total_payload_bytes += len(json.dumps(err, separators=(",", ":"), ensure_ascii=False).encode("utf-8"))
            continue
        raw = path.read_bytes()
        text = raw.decode("utf-8")
        try:
            tree = ast.parse(text)
        except SyntaxError:
            err = {"symbol": sym, "error": "invalid syntax"}
            total_payload_bytes += len(json.dumps(err, separators=(",", ":"), ensure_ascii=False).encode("utf-8"))
            continue
        lines = text.splitlines()
        hit: dict[str, Any] = {"symbol": sym, "path": f"{mod}.py"}
        for stmt in tree.body:
            if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name) and stmt.targets[0].id == name:
                hit["line"] = stmt.lineno
                hit["source"] = lines[stmt.lineno - 1] if 1 <= stmt.lineno <= len(lines) else ""
                for sub in ast.walk(stmt.value):
                    if isinstance(sub, ast.Name):
                        for imp in tree.body:
                            if isinstance(imp, ast.ImportFrom) and imp.level == 0 and imp.module and len(imp.names) == 1:
                                local = imp.names[0].asname or imp.names[0].name
                                if local == sub.id:
                                    hit.setdefault("imports", []).append({"name": local, "line": imp.lineno, "from": f"{imp.module}.{imp.names[0].name}"})
                                    queue.append(f"{imp.module}.{imp.names[0].name}")
            elif isinstance(stmt, ast.ImportFrom) and stmt.level == 0 and stmt.module and len(stmt.names) == 1:
                local = stmt.names[0].asname or stmt.names[0].name
                if local == name:
                    hit["line"] = stmt.lineno
                    hit["from"] = f"{stmt.module}.{stmt.names[0].name}"
                    queue.append(f"{stmt.module}.{stmt.names[0].name}")
        total_payload_bytes += len(json.dumps(hit, separators=(",", ":"), ensure_ascii=False).encode("utf-8"))

    verdict = verify_fact(workspace, target_symbol, policy=oracle_policy)
    body = {
        "status": verdict.status,
        **({"value": verdict.value, "evidence": verdict.render_evidence(evidence_mode)} if verdict.status == "verified" else {"reason": verdict.reason}),
    }
    elapsed_ms = (time.perf_counter_ns() - t0) / 1e6
    sim_turns = max(1, hops) + 1
    meta = {"simulated_turns": sim_turns, "hops": hops}
    return body, total_payload_bytes, total_payload_bytes, elapsed_ms, meta


def _kive_args(arm: str, workspace: Path, db_path: Path | None, evidence_mode: str) -> list[str]:
    base = ["--root", str(workspace), "--scoped", "--minimal", "--evidence-mode", evidence_mode]
    if arm == "C_kive_fresh":
        return base + ["--strategy", "fresh"]
    if arm == "D_kive_persistent":
        assert db_path is not None
        return base + ["--strategy", "persistent", "--db", str(db_path)]
    if arm == "E_kive_memory":
        return base + ["--strategy", "memory"]
    if arm == "F_kive_tiered":
        assert db_path is not None
        return base + ["--strategy", "tiered", "--db", str(db_path)]
    raise ValueError(f"not a KIVE arm: {arm}")


def _probe_storage_counters(binary: Path, workspace: Path, db_path: Path | None, arm: str, symbol: str) -> dict[str, int | None]:
    """Run a side-channel --metrics read on a disposable DB clone at the exact same workspace root.

    KIVE partitions SQLite scopes by canonical workspace root; copying `workspace` would force a cold
    scope. Cloning only `db_path` keeps the root identical while leaving the primary DB untouched.
    """
    if arm not in ("D_kive_persistent", "F_kive_tiered") or db_path is None or not db_path.is_file():
        return {"parses": None, "reused_facts": None, "reused_bindings": None}
    with tempfile.TemporaryDirectory(prefix="kive-m54-probe-") as tmp:
        db_copy = Path(tmp) / "probe.sqlite"
        shutil.copy2(db_path, db_copy)
        strat = "persistent" if arm == "D_kive_persistent" else "tiered"
        with KiveMcpSession(binary, ["--root", str(workspace), "--scoped", "--metrics", "--strategy", strat, "--db", str(db_copy)]) as sess:
            body, _, _, _ = sess.call_tool("inspect_fact", {"symbol": symbol})
            stats = body.get("diagnostics", {}).get("stats", {})
            return {
                "parses": stats.get("parses"),
                "reused_facts": stats.get("reused_facts"),
                "reused_bindings": stats.get("reused_bindings"),
            }


def _sqlite_row_count(db_path: Path | None) -> int | None:
    if db_path is None or not db_path.is_file():
        return None
    try:
        conn = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True)
        try:
            row = conn.execute("SELECT COUNT(*) FROM files").fetchone()
            return int(row[0]) if row else 0
        finally:
            conn.close()
    except sqlite3.Error:
        return None


def _run_arm_history(
    arm: str,
    seed: int,
    cache_cell: str,
    binary: Path,
    evidence_mode: str,
    audit_every_verified: bool,
    tmp_root: Path,
    oracle_policy: str = "python-flat-v3",
) -> list[dict[str, Any]]:
    ws = tmp_root / f"ws_{cache_cell}_{seed}_{arm}"
    ws.mkdir(parents=True, exist_ok=True)
    db_path: Path | None = (tmp_root / f"db_{cache_cell}_{seed}_{arm}.sqlite") if arm in ("D_kive_persistent", "F_kive_tiered") else None
    scenarios = build_lifecycle_scenarios(seed, policy=oracle_policy)
    rows: list[dict[str, Any]] = []
    prior_verified_by_sym: dict[str, tuple[int | None, list[Any] | None]] = {}
    session: KiveMcpSession | None = None
    is_kive = arm not in ("A_native_full", "B_native_opt")

    def open_kive() -> KiveMcpSession:
        return KiveMcpSession(binary, _kive_args(arm, ws, db_path, evidence_mode))

    try:
        if is_kive:
            session = open_kive()
        for sc in scenarios:
            if sc["files"]:
                _apply_files(ws, sc["files"])
            restarted = False
            if sc["restart_storage"] and is_kive:
                if session is not None:
                    session.close()
                session = open_kive()
                restarted = True

            db_existed_before = db_path is not None and db_path.is_file()
            db_sha_before = sha256_file(db_path) if db_path is not None else None
            probe_stats = (
                _probe_storage_counters(binary, ws, db_path, arm, sc["symbol"])
                if sc["scenario"] == "cross_session_reuse" and is_kive
                else {"parses": None, "reused_facts": None, "reused_bindings": None}
            )

            oracle = verify_fact(ws, sc["symbol"], policy=oracle_policy)
            audit_requested = False
            audit_ok: bool | None = None

            if not is_kive:
                if arm == "A_native_full":
                    body, wire_bytes, payload_bytes, engine_ms, meta = _native_full_tool(
                        ws, sc["symbol"], evidence_mode, oracle_policy=oracle_policy
                    )
                else:
                    body, wire_bytes, payload_bytes, engine_ms, meta = _native_opt_tool(
                        ws, sc["symbol"], evidence_mode, oracle_policy=oracle_policy
                    )
                simulated_turns = meta["simulated_turns"]
                tools_schema_bytes = 0
                storage_requested = "no_storage"
            else:
                assert session is not None
                tools_schema_bytes = session.model_facing_schema_bytes
                body, wire_bytes, payload_bytes, engine_ms = session.call_tool(
                    "kive", {"op": "f", "q": sc["symbol"], "e": True}
                )
                simulated_turns = 2
                storage_requested = (
                    "cold_storage"
                    if (arm == "C_kive_fresh" or not db_existed_before)
                    else "warm_storage"
                )
                if audit_every_verified and body.get("status") == "verified" and body.get("ref"):
                    audit_requested = True
                    audit_body, audit_wire, audit_pay, audit_ms = session.call_tool(
                        "kive", {"op": "a", "q": body["ref"]}
                    )
                    wire_bytes += audit_wire
                    payload_bytes += audit_pay
                    engine_ms += audit_ms
                    simulated_turns += 1
                    audit_ok = (
                        audit_body.get("status") == "audit"
                        and audit_body.get("value") == oracle.value
                        and audit_body.get("evidence") == oracle.render_evidence("full")
                    )

            db_sha_after = sha256_file(db_path) if db_path is not None else None
            worker_receipt = WorkerStateReceipt(requested="mock_no_worker")
            storage_receipt = StorageStateReceipt(
                requested=storage_requested,
                db_existed_before=db_existed_before,
                db_sha256_before=db_sha_before,
                db_sha256_after=db_sha_after,
                process_restarted=restarted,
                observed_parses=probe_stats["parses"],
                observed_reused_facts=probe_stats["reused_facts"],
                observed_reused_bindings=probe_stats["reused_bindings"],
            )
            prior = prior_verified_by_sym.get(sc["symbol"])
            grades = grade_outcome(oracle, body, evidence_mode=evidence_mode, prior_verified=prior)
            if oracle.status == "verified":
                prior_verified_by_sym[sc["symbol"]] = (oracle.value, oracle.render_evidence(evidence_mode))

            row: dict[str, Any] = {
                "cache_cell": cache_cell,
                "seed": seed,
                "arm": arm,
                "step": sc["step"],
                "scenario": sc["scenario"],
                "symbol": sc["symbol"],
                "evidence_mode": evidence_mode,
                "expected_status": oracle.status,
                "expected_value": oracle.value,
                "observed_status": body.get("status"),
                "observed_value": body.get("value"),
                "token_measurement_status": "unavailable_mock_adapter",
                **{k: None for k in LLM_ONLY_NULL_FIELDS},
                "simulated_turns": simulated_turns,
                "engine_latency_ms": round(engine_ms, 4),
                "tool_payload_bytes": payload_bytes,
                "wire_bytes": wire_bytes,
                "model_facing_schema_bytes": tools_schema_bytes,
                **grades,
                "audit_requested": audit_requested,
                "audit_ok": audit_ok,
                "worker_cache_state": worker_receipt.classify(),
                "storage_cache_state": storage_receipt.classify(),
                "storage_receipt_notes": storage_receipt.notes,
                "db_file_rows_after": _sqlite_row_count(db_path),
                "process_restarted": restarted,
                "first_turn_kv_credit": compute_first_turn_kv_credit(None, None),
                "error": None,
            }
            rows.append(row)
    finally:
        if session is not None:
            session.close()
    return rows


def run_offline_benchmark(
    out_dir: Path,
    seeds: list[int],
    binary: Path = DEFAULT_BINARY,
    evidence_mode: str = "compact",
    provider: str = "mock",
    download_model: bool = False,
    audit_every_verified: bool = False,
    oracle_policy: str | None = None,
) -> dict[str, Any]:
    _assert_offline_mock_only(provider=provider, download_model=download_model)
    if not binary.is_file():
        raise FileNotFoundError(f"kive-mcp binary not found: {binary}")
    if out_dir.exists() and any(out_dir.iterdir()):
        raise FileExistsError(f"refusing to overwrite non-empty output directory: {out_dir}")
    out_dir.mkdir(parents=True, exist_ok=True)
    detected_policy, raw_verifier_version = _detect_kive_policy(binary)
    active_policy = normalize_policy(oracle_policy) if oracle_policy is not None else detected_policy

    # Mock run exercises storage lifecycles only; model KV states require live authorized workers.
    cache_cells = ["mock_no_worker"]
    schedule = generate_counterbalanced_schedule(ARMS, seeds, cache_cells)
    all_rows: list[dict[str, Any]] = []

    with tempfile.TemporaryDirectory(prefix="kive-m54-ws-") as tmp:
        tmp_root = Path(tmp)
        for block in schedule:
            for arm in block["arm_order"]:
                all_rows.extend(
                    _run_arm_history(
                        arm=arm,
                        seed=block["seed"],
                        cache_cell=block["cache_cell"],
                        binary=binary,
                        evidence_mode=evidence_mode,
                        audit_every_verified=audit_every_verified,
                        tmp_root=tmp_root,
                        oracle_policy=active_policy,
                    )
                )

    raw_path = out_dir / "rows.jsonl"
    with raw_path.open("w", encoding="utf-8") as fh:
        for row in all_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")

    meta = {
        "schema_version": 1,
        "milestone": "M5.4",
        "mode": "offline_mock_adapter_only",
        "provider": "mock",
        "evidence_mode": evidence_mode,
        "oracle_policy": active_policy,
        "kive_verifier_version": raw_verifier_version,
        "audit_every_verified": audit_every_verified,
        "git_head": _git_head(),
        "binary_path": binary.name,
        "binary_sha256": sha256_file(binary),
        "platform": platform.platform(),
        "python_version": sys.version.split()[0],
        "seeds": seeds,
        "arms": ARMS,
        "cache_cells": cache_cells,
        "steps_per_history": len(build_lifecycle_scenarios(seeds[0], policy=active_policy)),
        "total_rows": len(all_rows),
        "schedule": schedule,
        "raw_sha256": sha256_file(raw_path),
    }
    (out_dir / "meta.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    return meta


def main() -> None:
    parser = argparse.ArgumentParser(description="M5.4 offline six-arm harness (mock-only)")
    parser.add_argument("--out", type=Path, required=True, help="Fresh output directory (use target/...)")
    parser.add_argument("--binary", type=Path, default=DEFAULT_BINARY)
    parser.add_argument("--seeds", type=int, nargs="+", default=[540101, 540103, 540107])
    parser.add_argument("--evidence-mode", choices=["compact", "compact-source", "full"], default="compact")
    parser.add_argument("--provider", default="mock", help="Only 'mock' is authorized in M5.4 offline prep")
    parser.add_argument("--download-model", action="store_true", help="Blocked in M5.4 offline prep")
    parser.add_argument("--audit-every-verified", action="store_true")
    parser.add_argument(
        "--policy",
        choices=["python-flat-v3", "python-flat-v4", "python-flat-v5"],
        default=None,
        help="Explicit oracle policy override (defaults to detected kive-mcp verifier_version)",
    )
    args = parser.parse_args()

    meta = run_offline_benchmark(
        out_dir=args.out,
        seeds=args.seeds,
        binary=args.binary,
        evidence_mode=args.evidence_mode,
        provider=args.provider,
        download_model=args.download_model,
        audit_every_verified=args.audit_every_verified,
        oracle_policy=args.policy,
    )
    print(json.dumps({"total_rows": meta["total_rows"], "out": str(args.out), "mode": meta["mode"]}))


if __name__ == "__main__":
    main()
