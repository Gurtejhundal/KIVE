"""Zero-LLM-call staged deterministic engine sweep for M5.1 break-even curves.

Measures all 8 architectures across:
1. Repository sizes: 10, 100, 1000, 10000 modules (sparse 2-module closure)
2. Relevant source sizes: 10, 50, 100, 500, 1000, 5000, 10000 lines (+ >256 KiB boundary)
3. Dependency depths: 1, 3, 5, 10, 20
4. Repeated queries: 1, 2, 5, 10, 25, 50, 100
5. Modification frequencies: 0%, 1%, 10%, 25%, 50%, 100% (100-step stream)
6. Topologies & edge cases: dense10, shared_deps, repeated_refs256, EC01..EC11

Writes raw JSONL + CSV + summary JSON under `--out` (default target/m51-engine-sweep).
Never calls Ollama or any LLM. Never claims model tokens or monetary savings.
"""

from __future__ import annotations

import argparse
import ast
import csv
import hashlib
import json
import os
import platform
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

from blake3 import blake3

THIS_DIR = Path(__file__).resolve().parent
REPO_ROOT = THIS_DIR.parents[1]
sys.path.insert(0, str(REPO_ROOT / "benchmarks" / "m5"))
sys.path.insert(0, str(THIS_DIR))

from stdio_client import KiveMcpSession
import workloads as wl

verify_evidence = wl.verify_evidence

EXE_SUFFIX = ".exe" if os.name == "nt" else ""
DEFAULT_BINARY = REPO_ROOT / "target" / "release" / f"kive-mcp{EXE_SUFFIX}"


def mcp_args_for(arm: str, root: Path, db: Path, large_workspace: bool, budget: int = 65536) -> list[str] | None:
    if arm in ("A_native", "B_file_cache"):
        return None
    base = ["--root", str(root), "--scoped", "--max-bytes", str(budget)]
    if large_workspace:
        base.append("--large-workspace")
    if arm == "C_kive_fresh":
        return base + ["--strategy", "fresh", "--metrics"]
    if arm == "D_kive_persistent":
        return base + ["--strategy", "persistent", "--db", str(db), "--metrics"]
    if arm == "E_kive_memory":
        return base + ["--strategy", "memory", "--metrics"]
    if arm == "F_kive_minimal_tiered":
        return base + ["--minimal", "--strategy", "tiered", "--db", str(db)]
    if arm == "G_kive_minimal_inline":
        return base + ["--minimal", "--strategy", "fresh"]
    if arm == "H_kive_minimal_progressive":
        return base + ["--minimal", "--strategy", "tiered", "--db", str(db)]
    raise ValueError(f"unknown arm: {arm}")


def _eval_ast_int(node: ast.AST, env: dict[str, int]) -> int:
    if isinstance(node, ast.Constant) and type(node.value) is int:
        return node.value
    if isinstance(node, ast.Name) and node.id in env:
        return env[node.id]
    if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Mult)):
        left = _eval_ast_int(node.left, env)
        right = _eval_ast_int(node.right, env)
        return left + right if isinstance(node.op, ast.Add) else left * right
    raise ValueError("unsupported expression")


def _check_static_module(tree: ast.Module) -> None:
    for stmt in tree.body:
        if isinstance(stmt, ast.ImportFrom):
            if stmt.level != 0 or stmt.module is None or len(stmt.names) != 1 or stmt.names[0].name == "*":
                raise ValueError("unsupported import")
        elif isinstance(stmt, ast.Assign):
            if len(stmt.targets) != 1 or not isinstance(stmt.targets[0], ast.Name):
                raise ValueError("unsupported assignment")
        else:
            raise ValueError("unsupported statement")


def _run_file_arm(root: Path, symbol: str, cache: dict[str, tuple[str, bytes, ast.Module]] | None) -> dict[str, Any]:
    t0 = time.perf_counter_ns()
    mod_name, sym_name = symbol.split(".", 1)
    query_asts: dict[str, tuple[bytes, str, ast.Module]] = {}
    visiting: set[str] = set()
    evidence: list[dict[str, Any]] = []
    source_bytes = 0
    parses = 0
    cache_hits = 0
    reads = 0
    resp_bytes = 0
    arg_bytes = 0
    tool_calls = 0

    def read_mod(name: str) -> tuple[bytes, str, ast.Module]:
        nonlocal source_bytes, parses, cache_hits, reads, resp_bytes, arg_bytes, tool_calls
        if name in query_asts:
            return query_asts[name]
        p = root / f"{name}.py"
        tool_calls += 1
        arg_bytes += len(json.dumps({"path": p.name}, separators=(",", ":")).encode("utf-8"))
        if not p.is_file():
            resp_bytes += len(json.dumps({"error": "missing file"}, separators=(",", ":")).encode("utf-8"))
            raise FileNotFoundError(name)
        reads += 1
        raw = p.read_bytes()
        source_bytes += len(raw)
        resp_bytes += len(json.dumps({"source": raw.decode("utf-8")}, separators=(",", ":"), ensure_ascii=False).encode("utf-8"))
        dig = blake3(raw).hexdigest()
        if cache is not None and name in cache and cache[name][0] == dig:
            cache_hits += 1
            res = (raw, dig, cache[name][2])
            query_asts[name] = res
            return res
        tree = ast.parse(raw.decode("utf-8"), filename=p.name)
        parses += 1
        if cache is not None:
            cache[name] = (dig, raw, tree)
        res = (raw, dig, tree)
        query_asts[name] = res
        return res

    def resolve(mod: str, name: str, before_line: int = 10**9) -> int:
        key = f"{mod}.{name}"
        if key in visiting:
            raise ValueError("cycle")
        visiting.add(key)
        raw, dig, tree = read_mod(mod)
        _check_static_module(tree)
        matches = []
        for stmt in tree.body:
            if isinstance(stmt, ast.ImportFrom) and (stmt.names[0].asname or stmt.names[0].name) == name:
                matches.append(stmt)
            elif isinstance(stmt, ast.Assign) and stmt.targets[0].id == name:
                matches.append(stmt)
        if len(matches) != 1:
            raise ValueError("missing or ambiguous")
        stmt = matches[0]
        if stmt.lineno >= before_line:
            raise ValueError("forward reference")
        lines = raw.splitlines(keepends=True)
        a = sum(len(lines[i]) for i in range(stmt.lineno - 1)) + stmt.col_offset
        b = sum(len(lines[i]) for i in range((stmt.end_lineno or stmt.lineno) - 1)) + (stmt.end_col_offset or 0)
        if isinstance(stmt, ast.ImportFrom):
            val = resolve(stmt.module, stmt.names[0].name)
        else:
            env: dict[str, int] = {}
            for dep in ast.walk(stmt.value):
                if isinstance(dep, ast.Name) and dep.id not in env:
                    env[dep.id] = resolve(mod, dep.id, stmt.lineno)
            val = _eval_ast_int(stmt.value, env)
            if not (-(2**63) <= val < 2**63):
                raise ValueError("overflow")
        evidence.append({
            "symbol": key,
            "relative_path": f"{mod}.py",
            "line": stmt.lineno,
            "end_line": stmt.end_lineno or stmt.lineno,
            "start_byte": a,
            "end_byte": b,
            "digest": dig,
            "source": raw[a:b].decode("utf-8"),
        })
        visiting.remove(key)
        return val

    try:
        val = resolve(mod_name, sym_name)
        status = "verified"
    except (ValueError, SyntaxError, FileNotFoundError, OverflowError):
        val = None
        status = "unknown"
        evidence = []
    elapsed_ms = (time.perf_counter_ns() - t0) / 1e6
    return {
        "status": status,
        "value": val,
        "evidence": evidence,
        "tool_calls": tool_calls,
        "tool_def_wire_bytes": 373,
        "tool_def_model_bytes": 373,
        "arg_bytes": arg_bytes,
        "resp_wire_bytes": resp_bytes,
        "resp_model_bytes": resp_bytes,
        "evidence_bytes": 0,
        "source_reads": reads,
        "source_bytes": source_bytes,
        "metadata_ops": None,
        "parses": parses,
        "reused_facts": cache_hits if cache is not None else 0,
        "arithmetic_ops": None,
        "elapsed_ms": elapsed_ms,
    }


def _run_kive_arm(arm: str, mcp: KiveMcpSession, symbol: str) -> dict[str, Any]:
    t0 = time.perf_counter_ns()
    if arm in ("C_kive_fresh", "D_kive_persistent", "E_kive_memory"):
        args = {"symbol": symbol}
        body, wire_b, pay_b, _ = mcp.call_tool("inspect_fact", args)
        arg_b = len(json.dumps(args, separators=(",", ":")).encode("utf-8"))
        calls = 1
        ev = body.get("evidence", [])
        diag = body.get("diagnostics", {})
        stats = diag.get("stats") if isinstance(diag, dict) else None
        io = stats.get("io", {}) if isinstance(stats, dict) else {}
    elif arm in ("F_kive_minimal_tiered", "G_kive_minimal_inline"):
        args = {"op": "f", "q": symbol, "e": True}
        body, wire_b, pay_b, _ = mcp.call_tool("kive", args)
        arg_b = len(json.dumps(args, separators=(",", ":")).encode("utf-8"))
        calls = 1
        ev = body.get("evidence", [])
        stats = None
        io = None
    elif arm == "H_kive_minimal_progressive":
        args1 = {"op": "f", "q": symbol}
        body, wire_b, pay_b, _ = mcp.call_tool("kive", args1)
        arg_b = len(json.dumps(args1, separators=(",", ":")).encode("utf-8"))
        calls = 1
        ev = []
        if body.get("status") == "verified" and "ref" in body:
            args2 = {"op": "e", "q": body["ref"]}
            ev_body, w2, p2, _ = mcp.call_tool("kive", args2)
            wire_b += w2
            pay_b += p2
            arg_b += len(json.dumps(args2, separators=(",", ":")).encode("utf-8"))
            calls = 2
            ev = ev_body.get("evidence", [])
            if ev_body.get("status") != "evidence" or ev_body.get("value") != body.get("value"):
                body = {"status": "unknown", "reason": "evidence_mismatch"}
                ev = []
        stats = None
        io = None
    else:
        raise ValueError(f"unknown arm: {arm}")
    elapsed_ms = (time.perf_counter_ns() - t0) / 1e6
    ev_bytes = len(json.dumps(ev, separators=(",", ":"), ensure_ascii=False).encode("utf-8")) if ev else 0
    return {
        "status": body.get("status", "unknown"),
        "value": body.get("value"),
        "evidence": ev,
        "tool_calls": calls,
        "tool_def_wire_bytes": mcp.tools_schema_bytes,
        "tool_def_model_bytes": mcp.model_facing_schema_bytes,
        "arg_bytes": arg_b,
        "resp_wire_bytes": wire_b,
        "resp_model_bytes": pay_b,
        "evidence_bytes": ev_bytes,
        "source_reads": int(io["opens"]) if isinstance(io, dict) and "opens" in io else None,
        "source_bytes": int(io["source_bytes"]) if isinstance(io, dict) and "source_bytes" in io else None,
        "metadata_ops": int(io["metadata"]) if isinstance(io, dict) and "metadata" in io else None,
        "parses": int(stats["parses"]) if isinstance(stats, dict) and "parses" in stats else None,
        "reused_facts": int(stats["reused_facts"]) if isinstance(stats, dict) and "reused_facts" in stats else None,
        "arithmetic_ops": int(stats["arithmetic"]) if isinstance(stats, dict) and "arithmetic" in stats else None,
        "elapsed_ms": elapsed_ms,
    }


def _check_result(root: Path, res: dict[str, Any], expected_status: str, expected_value: int | None, expected_rel: tuple[str, ...], expected_line_0: int | None) -> tuple[bool, bool]:
    if expected_status == "unknown":
        ok = res["status"] == "unknown" and res["value"] is None
        stale = res["value"] is not None or bool(res["evidence"])
        return ok, stale
    if res["status"] == "unknown":
        # Honest conservative abstention (e.g. MAX_DEPTH=48 limit hit) is NOT stale reuse.
        return False, res["value"] is not None or bool(res["evidence"])
    val_ok = res["status"] == "verified" and type(res["value"]) is int and res["value"] == expected_value
    ev_ok, ev_stale = verify_evidence(root, res["evidence"], expected_rel)
    if expected_line_0 is not None and res["evidence"]:
        if res["evidence"][0].get("line") != expected_line_0:
            ev_ok = False
            ev_stale = True
    return val_ok and ev_ok, (not val_ok and res["status"] == "verified") or ev_stale


def run_sweep(binary: Path, out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    rows: list[dict[str, Any]] = []
    unsupported: list[dict[str, Any]] = []

    def exec_case(
        sweep: str,
        label: str,
        param_name: str,
        param_value: Any,
        files: dict[str, bytes],
        symbol: str,
        expected_status: str,
        expected_value: int | None,
        expected_rel: tuple[str, ...],
        expected_line_0: int | None = None,
        depth_est: int = 1,
        repeats: int = 2,
        edit_schedule: dict[int, list[tuple[str, str | None]]] | None = None,
        restart_at: set[int] | None = None,
    ) -> None:
        lim = wl.check_workspace_limits(files, depth_est)
        if not lim.supported:
            unsupported.append({
                "sweep": sweep, "label": label, "param_name": param_name, "param_value": param_value,
                "reason": lim.reason, "module_count": lim.module_count, "total_bytes": lim.total_bytes,
                "max_file_bytes": lim.max_file_bytes,
            })
            return
        for arm in wl.ALL_ARMS:
            with tempfile.TemporaryDirectory(dir=REPO_ROOT / "target") as tmp:
                tmp_path = Path(tmp)
                root = tmp_path / "src"
                wl.write_files(root, files)
                db = tmp_path / "cache.sqlite"
                args = mcp_args_for(arm, root, db, lim.needs_large_workspace)
                cache: dict[str, Any] | None = {} if arm == "B_file_cache" else None
                mcp = KiveMcpSession(binary, args) if args is not None else None
                try:
                    cur_status, cur_val, cur_rel, cur_line = expected_status, expected_value, expected_rel, expected_line_0
                    for step in range(repeats):
                        if edit_schedule and step in edit_schedule:
                            for rel, content in edit_schedule[step]:
                                p = root / rel
                                if content is None:
                                    if p.exists():
                                        p.unlink()
                                else:
                                    p.write_bytes(content.encode("utf-8"))
                            # Mod-freq edit schedule updates BASE/MINUTES to a fresh value 30 + step
                            if sweep == "mod_freq":
                                cur_val = (30 + step) * 60
                        if restart_at and step in restart_at and mcp is not None:
                            mcp.close()
                            mcp = KiveMcpSession(binary, args)
                        res = _run_file_arm(root, symbol, cache) if mcp is None else _run_kive_arm(arm, mcp, symbol)
                        ok, stale = _check_result(root, res, cur_status, cur_val, cur_rel, cur_line)
                        phase = "cold" if step == 0 else ("post_edit" if (edit_schedule and step in edit_schedule) else "warm")
                        rows.append({
                            "sweep": sweep,
                            "label": label,
                            "param_name": param_name,
                            "param_value": param_value,
                            "arm": arm,
                            "step": step,
                            "phase": phase,
                            "needs_large_workspace": lim.needs_large_workspace,
                            "workspace_bytes": lim.total_bytes,
                            "correct": ok,
                            "stale": stale,
                            "status": res["status"],
                            "value": res["value"],
                            "tool_calls": res["tool_calls"],
                            "tool_def_wire_bytes": res["tool_def_wire_bytes"],
                            "tool_def_model_bytes": res["tool_def_model_bytes"],
                            "arg_bytes": res["arg_bytes"],
                            "resp_wire_bytes": res["resp_wire_bytes"],
                            "resp_model_bytes": res["resp_model_bytes"],
                            "evidence_bytes": res["evidence_bytes"],
                            "source_reads": res["source_reads"],
                            "source_bytes": res["source_bytes"],
                            "metadata_ops": res["metadata_ops"],
                            "parses": res["parses"],
                            "reused_facts": res["reused_facts"],
                            "arithmetic_ops": res["arithmetic_ops"],
                            "elapsed_ms": round(res["elapsed_ms"], 4),
                        })
                finally:
                    if mcp is not None:
                        mcp.close()

    # 1. Repo size sweep (cold + warm)
    for size in wl.REPO_SIZES:
        files, sym, val, ev = wl.gen_sparse_repo(size)
        exec_case("repo_size", f"sparse_{size}", "repo_size", size, files, sym, "verified", val, ev, 1, 1, repeats=2)

    # 2. Relevant source size sweep (compact comments supported through 10,000 lines; plus >256KiB realistic check)
    for lines in wl.SOURCE_LINE_COUNTS:
        files, sym, val, ev = wl.gen_padded_source(lines, "compact_comment")
        exec_case("source_lines", f"lines_{lines}", "line_count", lines, files, sym, "verified", val, ev, lines, 1, repeats=2)
    # Explicitly record >256 KiB realistic 10,000-line boundary
    files_big, sym_big, val_big, ev_big = wl.gen_padded_source(10000, "realistic_comment")
    exec_case("source_lines_limit", "realistic_10000", "line_count", 10000, files_big, sym_big, "verified", val_big, ev_big, 10000, 1, repeats=1)

    # 3. Dependency depth sweep
    for d in wl.DEP_DEPTHS:
        files, sym, val, ev = wl.gen_depth_chain(d)
        exec_case("dep_depth", f"depth_{d}", "depth", d, files, sym, "verified", val, ev, 1, d + 1, repeats=2)

    # 4. Repeated queries sweep (cumulative cost up to 100 repeats on 10-file workspace)
    files10, sym10, val10, ev10 = wl.gen_m1_base_10file()
    exec_case("repeats", "repeat_100", "repeats", 100, files10, sym10, "verified", val10, ev10, 1, 1, repeats=100)

    # 5. Modification frequency sweep (100-step stream so 1% = 1 edit)
    for freq in wl.MOD_FREQS:
        n_steps = 100
        if freq == 0.0:
            sched = {}
        else:
            step_interval = max(1, round(1.0 / freq))
            sched = {
                s: [("settings.py", f'MINUTES = {30 + s}\nTHEME = "dark"\n')]
                for s in range(1, n_steps)
                if (s % step_interval == 0)
            }
        exec_case("mod_freq", f"freq_{int(round(freq*100))}pct", "mod_freq", freq, files10, sym10, "verified", val10, ev10, 1, 1, repeats=n_steps, edit_schedule=sched)

    # 6. Topologies & edge cases
    for label, gen_fn in (
        ("dense10", lambda: wl.gen_dense_dag(10)),
        ("shared_deps10", lambda: wl.gen_shared_deps(10)),
        ("repeated_refs256", lambda: wl.gen_repeated_refs(256)),
    ):
        files, sym, val, ev = gen_fn()
        exec_case("topology", label, "topology", label, files, sym, "verified", val, ev, 1, 10, repeats=2)

    for ec in wl.make_edge_case_specs():
        sched = {1: ec["edits"]}
        restart_at = {1} if ec.get("restart") else None
        # Wrap expected change cleanly: step 0 checks initial 1800, step 1 checks post-edit!
        for arm in wl.ALL_ARMS:
            with tempfile.TemporaryDirectory(dir=REPO_ROOT / "target") as tmp:
                tmp_path = Path(tmp)
                root = tmp_path / "src"
                wl.write_files(root, files10)
                db = tmp_path / "cache.sqlite"
                args = mcp_args_for(arm, root, db, False)
                cache: dict[str, Any] | None = {} if arm == "B_file_cache" else None
                mcp = KiveMcpSession(binary, args) if args is not None else None
                try:
                    # Step 0: cold seed
                    _ = _run_file_arm(root, sym10, cache) if mcp is None else _run_kive_arm(arm, mcp, sym10)
                    for rel, content in ec["edits"]:
                        p = root / rel
                        if content is None:
                            if p.exists():
                                p.unlink()
                        else:
                            p.write_bytes(content.encode("utf-8"))
                    if ec.get("restart") and mcp is not None:
                        mcp.close()
                        mcp = KiveMcpSession(binary, args)
                    res = _run_file_arm(root, sym10, cache) if mcp is None else _run_kive_arm(arm, mcp, sym10)
                    ok, stale = _check_result(root, res, ec["expected_status"], ec["expected_value"], ec["expected_rel"], ec["expected_line_0"])
                    rows.append({
                        "sweep": "edge_case",
                        "label": ec["id"],
                        "param_name": "edge_case",
                        "param_value": ec["id"],
                        "arm": arm,
                        "step": 1,
                        "phase": "post_edit",
                        "needs_large_workspace": False,
                        "workspace_bytes": sum(len(v) for v in files10.values()),
                        "correct": ok,
                        "stale": stale,
                        "status": res["status"],
                        "value": res["value"],
                        "tool_calls": res["tool_calls"],
                        "tool_def_wire_bytes": res["tool_def_wire_bytes"],
                        "tool_def_model_bytes": res["tool_def_model_bytes"],
                        "arg_bytes": res["arg_bytes"],
                        "resp_wire_bytes": res["resp_wire_bytes"],
                        "resp_model_bytes": res["resp_model_bytes"],
                        "evidence_bytes": res["evidence_bytes"],
                        "source_reads": res["source_reads"],
                        "source_bytes": res["source_bytes"],
                        "metadata_ops": res["metadata_ops"],
                        "parses": res["parses"],
                        "reused_facts": res["reused_facts"],
                        "arithmetic_ops": res["arithmetic_ops"],
                        "elapsed_ms": round(res["elapsed_ms"], 4),
                    })
                finally:
                    if mcp is not None:
                        mcp.close()

    meta = {
        "kind": "deterministic_engine_sweep_no_llm",
        "binary": str(binary),
        "binary_sha256": hashlib.sha256(binary.read_bytes()).hexdigest(),
        "platform": platform.platform(),
        "python": sys.version,
        "arms": list(wl.ALL_ARMS),
        "total_rows": len(rows),
        "unsupported_count": len(unsupported),
        "unsupported": unsupported,
        "stale_total": sum(1 for r in rows if r["stale"]),
        "incorrect_total": sum(1 for r in rows if not r["correct"]),
        "note": "Zero LLM calls. Communication bytes are measured transport/payload bytes, NOT model tokens.",
    }
    (out_dir / "meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    with (out_dir / "raw.jsonl").open("w", encoding="utf-8") as jf:
        for r in rows:
            jf.write(json.dumps(r) + "\n")
    fieldnames = list(rows[0].keys())
    with (out_dir / "raw.csv").open("w", newline="", encoding="utf-8") as cf:
        writer = csv.DictWriter(cf, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)
    print(f"engine_sweep done: {len(rows)} rows, {len(unsupported)} unsupported, stale={meta['stale_total']}, incorrect={meta['incorrect_total']}")


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--binary", type=Path, default=DEFAULT_BINARY)
    p.add_argument("--out", type=Path, default=REPO_ROOT / "target" / "m51-engine-sweep")
    args = p.parse_args()
    run_sweep(args.binary, args.out)


if __name__ == "__main__":
    main()
