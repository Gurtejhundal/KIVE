"""M4.3 Communication, Tiered Execution, Break-Even & Held-Out Benchmark Suite.

Writes raw JSON/CSV artifacts to --out (use a directory under target/).
Zero paid API calls; Layer 3 provider token/cost fields are strictly null.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import os
import platform
import random
import shutil
import tempfile
import time
from pathlib import Path
from statistics import mean, median

from m5.stdio_client import KiveMcpSession

REPO_ROOT = Path(__file__).resolve().parents[1]
FIXTURES = REPO_ROOT / "fixtures" / "m1"
EXE_SUFFIX = ".exe" if os.name == "nt" else ""


def jbytes(obj: object) -> int:
    return len(json.dumps(obj, separators=(",", ":"), ensure_ascii=False).encode("utf-8"))


def make_fixture(root: Path, assignments: int = 1, total_files: int = 2) -> None:
    root.mkdir(parents=True, exist_ok=True)
    if total_files <= 2:
        lines = [f"C{i} = {i}\n" for i in range(assignments)]
        lines.append("MINUTES = 30\n")
        (root / "settings.py").write_text("".join(lines), encoding="utf-8")
        (root / "session.py").write_text(
            "from settings import MINUTES\nTTL_SECONDS = MINUTES * 60\n",
            encoding="utf-8",
        )
        return
    # Sparse graph: only m0 and m9 participate; remaining files are unrelated.
    (root / "m0.py").write_text("V = 1\n", encoding="utf-8")
    (root / "m9.py").write_text("from m0 import V\nV9 = V\n", encoding="utf-8")
    for i in range(total_files):
        if i in (0, 9):
            continue
        (root / f"m{i}.py").write_text(f"N = {i}\n", encoding="utf-8")


def make_dense10(root: Path) -> None:
    root.mkdir(parents=True, exist_ok=True)
    (root / "m0.py").write_text("V0 = 1\n", encoding="utf-8")
    for i in range(1, 10):
        imps = "".join(f"from m{j} import V{j}\n" for j in range(i))
        expr = " + ".join(f"V{j}" for j in range(i))
        (root / f"m{i}.py").write_text(f"{imps}V{i} = {expr}\n", encoding="utf-8")


def bench_communication(binary: Path) -> dict:
    """Measure Layer 1 wire, Layer 2 model-facing, Layer 2b char/4 estimates, Layer 3 null."""
    native_schema = [
        {"name": "search_files", "description": "Search workspace Python files for an identifier substring.",
         "inputSchema": {"type": "object", "required": ["query"], "properties": {"query": {"type": "string"}}}},
        {"name": "read_file", "description": "Read a UTF-8 Python file from the workspace root.",
         "inputSchema": {"type": "object", "required": ["path"], "properties": {"path": {"type": "string"}}}},
    ]
    native_bytes = jbytes(native_schema)
    profiles = [
        ("default", ["--scoped"]),
        ("compact", ["--scoped", "--compact"]),
        ("minimal", ["--scoped", "--minimal", "--strategy", "tiered"]),
    ]
    out: dict = {"native_baseline_tool_def_bytes": native_bytes, "profiles": {}, "break_even_evidence_fetch": []}
    with tempfile.TemporaryDirectory(dir=REPO_ROOT / "target") as tmp:
        root = Path(tmp) / "src"
        shutil.copytree(FIXTURES, root)
        for label, extra in profiles:
            with KiveMcpSession(binary, ["--root", str(root), *extra]) as mcp:
                list_wire = mcp.tools_schema_bytes
                tools = mcp.tools
                stripped = [{k: t[k] for k in ("name", "description", "inputSchema") if k in t} for t in tools]
                output_schemas = [t.get("outputSchema") for t in tools if "outputSchema" in t]
                model_def = jbytes(stripped)
                out_schema_b = jbytes(output_schemas) if output_schemas else 0

                if label == "minimal":
                    args_f = {"q": "session.TTL_SECONDS"}
                    body_f, wire_f, pay_f, _ = mcp.call_tool("kive", args_f)
                    assert body_f["value"] == 1800
                    args_e = {"op": "e", "q": body_f["ref"]}
                    body_e, wire_e, pay_e, _ = mcp.call_tool("kive", args_e)
                    assert body_e["status"] == "evidence" and len(body_e["evidence"]) == 3
                    args_i = {"op": "f", "q": "session.TTL_SECONDS", "e": True}
                    body_i, wire_i, pay_i, _ = mcp.call_tool("kive", args_i)
                    assert body_i["value"] == 1800 and len(body_i["evidence"]) == 3
                    out["profiles"][label] = {
                        "tools_list_wire_bytes": list_wire,
                        "output_schema_bytes": out_schema_b,
                        "model_facing_tool_def_bytes": model_def,
                        "instructions_bytes": mcp.instructions_bytes,
                        "fact_call_args_bytes": jbytes(args_f),
                        "fact_wire_bytes": wire_f,
                        "fact_model_payload_bytes": pay_f,
                        "evidence_call_args_bytes": jbytes(args_e),
                        "evidence_wire_bytes": wire_e,
                        "evidence_model_payload_bytes": pay_e,
                        "inline_call_args_bytes": jbytes(args_i),
                        "inline_wire_bytes": wire_i,
                        "inline_model_payload_bytes": pay_i,
                        "combined_2turn_payload_bytes": pay_f + pay_e,
                        "combined_2turn_wire_bytes": wire_f + wire_e,
                        "est_model_def_tokens_div4": round(model_def / 4.0, 1),
                        "est_fact_tokens_div4": round(pay_f / 4.0, 1),
                        "est_evidence_tokens_div4": round(pay_e / 4.0, 1),
                        "est_inline_tokens_div4": round(pay_i / 4.0, 1),
                        "provider_reported_tokens": None,
                        "provider_cost_usd": None,
                    }
                else:
                    args_f = {"symbol": "session.TTL_SECONDS"}
                    body_f, wire_f, pay_f, _ = mcp.call_tool("inspect_fact", args_f)
                    assert body_f["value"] == 1800
                    out["profiles"][label] = {
                        "tools_list_wire_bytes": list_wire,
                        "output_schema_bytes": out_schema_b,
                        "model_facing_tool_def_bytes": model_def,
                        "instructions_bytes": mcp.instructions_bytes,
                        "fact_call_args_bytes": jbytes(args_f),
                        "fact_wire_bytes": wire_f,
                        "fact_model_payload_bytes": pay_f,
                        "est_model_def_tokens_div4": round(model_def / 4.0, 1),
                        "est_fact_tokens_div4": round(pay_f / 4.0, 1),
                        "provider_reported_tokens": None,
                        "provider_cost_usd": None,
                    }

    # Amortization table: total model-facing bytes over T fact turns (no provider caching vs cached).
    d_def = out["profiles"]["default"]["model_facing_tool_def_bytes"] + out["profiles"]["default"]["instructions_bytes"]
    d_resp = out["profiles"]["default"]["fact_model_payload_bytes"]
    c_def = out["profiles"]["compact"]["model_facing_tool_def_bytes"] + out["profiles"]["compact"]["instructions_bytes"]
    c_resp = out["profiles"]["compact"]["fact_model_payload_bytes"]
    m_def = out["profiles"]["minimal"]["model_facing_tool_def_bytes"] + out["profiles"]["minimal"]["instructions_bytes"]
    m_resp = out["profiles"]["minimal"]["fact_model_payload_bytes"]
    m_ev = out["profiles"]["minimal"]["evidence_model_payload_bytes"]
    amort = []
    for turns in (1, 5, 10, 20):
        for ev_rate in (0.0, 0.25, 0.5, 1.0):
            amort.append({
                "turns": turns,
                "evidence_fetch_rate": ev_rate,
                "compact_bytes_cached_schema": c_def + turns * c_resp,
                "minimal_bytes_cached_schema": round(m_def + turns * (m_resp + ev_rate * m_ev), 1),
                "default_bytes_cached_schema": d_def + turns * d_resp,
                "minimal_extra_turns": round(turns * ev_rate, 2),
            })
    out["break_even_evidence_fetch"] = amort
    return out


def bench_execution_breakeven(binary: Path) -> list[dict]:
    """Compare fresh, persistent, auto, memory, tiered across assignment counts."""
    rows = []
    configs = [
        ("fresh_scoped", False, ["--scoped", "--strategy", "fresh"]),
        ("persistent_scoped", True, ["--scoped", "--strategy", "persistent"]),
        ("auto_scoped", True, ["--scoped", "--strategy", "auto"]),
        ("memory_scoped", False, ["--scoped", "--strategy", "memory"]),
        ("tiered_scoped", True, ["--scoped", "--strategy", "tiered"]),
        ("minimal_tiered", True, ["--scoped", "--minimal", "--strategy", "tiered"]),
    ]
    with tempfile.TemporaryDirectory(dir=REPO_ROOT / "target") as tmp:
        tp = Path(tmp)
        for assign in (1, 50, 100, 200, 350, 500, 1000, 2000):
            root = tp / f"s{assign}"
            make_fixture(root, assignments=assign)
            for label, use_db, extra in configs:
                db = tp / f"db_{assign}_{label}.sqlite"
                args = ["--root", str(root), *extra] + (["--db", str(db)] if use_db else [])
                tool = "kive" if label == "minimal_tiered" else "inspect_fact"
                params = {"q": "session.TTL_SECONDS"} if label == "minimal_tiered" else {"symbol": "session.TTL_SECONDS"}
                with KiveMcpSession(binary, args) as mcp:
                    # Cold call + warm calls
                    _, _, _, cold_ms = mcp.call_tool(tool, params)
                    warm_ms = []
                    for _ in range(15):
                        body, _, _, dt_ms = mcp.call_tool(tool, params)
                        assert body["value"] == 1800
                        warm_ms.append(dt_ms)
                db_bytes = db.stat().st_size if db.exists() else 0
                warm_sorted = sorted(warm_ms)
                rows.append({
                    "assignments": assign,
                    "mode": label,
                    "cold_ms": round(cold_ms, 3),
                    "warm_median_ms": round(median(warm_sorted), 3),
                    "warm_p95_ms": round(warm_sorted[math.ceil(0.95 * len(warm_sorted)) - 1], 3),
                    "warm_p99_ms": round(warm_sorted[-1], 3),
                    "db_bytes": db_bytes,
                })
    return rows


def bench_scaling(binary: Path) -> list[dict]:
    """Sparse 10..10000 files and dense 10-file DAG."""
    rows = []
    configs = [
        ("fresh_scoped", False, ["--scoped", "--strategy", "fresh"]),
        ("persistent_scoped", True, ["--scoped", "--strategy", "persistent"]),
        ("memory_scoped", False, ["--scoped", "--strategy", "memory"]),
        ("tiered_scoped", True, ["--scoped", "--strategy", "tiered"]),
    ]
    with tempfile.TemporaryDirectory(dir=REPO_ROOT / "target") as tmp:
        tp = Path(tmp)
        cases = [(f"sparse_{n}", n, n > 100) for n in (10, 100, 1000, 10000)]
        for name, n, large in cases:
            root = tp / name
            make_fixture(root, total_files=n)
            for label, use_db, extra in configs:
                db = tp / f"{name}_{label}.sqlite"
                args = ["--root", str(root), *extra] + (["--large-workspace"] if large else []) + (["--db", str(db)] if use_db else [])
                with KiveMcpSession(binary, args) as mcp:
                    mcp.call_tool("inspect_fact", {"symbol": "m9.V9"})
                    times = []
                    for _ in range(7 if n <= 1000 else 5):
                        body, _, _, dt = mcp.call_tool("inspect_fact", {"symbol": "m9.V9"})
                        assert body["value"] == 1
                        times.append(dt)
                rows.append({
                    "workload": name,
                    "files": n,
                    "mode": label,
                    "median_ms": round(median(times), 3),
                    "p95_ms": round(sorted(times)[-1], 3),
                })
        # Dense 10-file complete DAG
        root = tp / "dense_10"
        make_dense10(root)
        for label, use_db, extra in configs:
            db = tp / f"dense10_{label}.sqlite"
            args = ["--root", str(root), *extra] + (["--db", str(db)] if use_db else [])
            with KiveMcpSession(binary, args) as mcp:
                mcp.call_tool("inspect_fact", {"symbol": "m9.V9"})
                times = []
                for _ in range(11):
                    body, _, _, dt = mcp.call_tool("inspect_fact", {"symbol": "m9.V9"})
                    assert body["value"] == 256
                    times.append(dt)
            rows.append({
                "workload": "dense_10",
                "files": 10,
                "mode": label,
                "median_ms": round(median(times), 3),
                "p95_ms": round(sorted(times)[-1], 3),
            })
    return rows


def bench_edit_frequency_and_heldout(binary: Path) -> dict:
    """New held-out seeds (741293, 319547) — never M4.1's 156139/864197."""
    seeds = (741293, 319547)
    configs = [
        ("fresh_scoped", False, ["--scoped", "--strategy", "fresh"]),
        ("persistent_scoped", True, ["--scoped", "--strategy", "persistent"]),
        ("memory_scoped", False, ["--scoped", "--strategy", "memory"]),
        ("tiered_scoped", True, ["--scoped", "--strategy", "tiered"]),
    ]
    results = []
    with tempfile.TemporaryDirectory(dir=REPO_ROOT / "target") as tmp:
        tp = Path(tmp)
        for edit_prob, label_rate in ((0.0, "no_edit"), (0.1, "infrequent_10pct"), (1.0, "every_query_100pct")):
            for seed in seeds:
                rng = random.Random(seed)
                # Mix of light (1) and heavy (600) assignments
                assign = 600 if seed == 741293 else 100
                ops = []
                val = 30
                for step in range(40):
                    if rng.random() < edit_prob:
                        val = rng.randint(10, 90)
                        ops.append(("edit", val))
                    else:
                        ops.append(("same", val))
                for mode, use_db, extra in configs:
                    root = tp / f"h_{label_rate}_{seed}_{mode}"
                    make_fixture(root, assignments=assign)
                    db = tp / f"h_{label_rate}_{seed}_{mode}.sqlite"
                    args = ["--root", str(root), *extra] + (["--db", str(db)] if use_db else [])
                    times = []
                    stale = 0
                    with KiveMcpSession(binary, args) as mcp:
                        for kind, expected_min in ops:
                            if kind == "edit":
                                lines = [f"C{i} = {i}\n" for i in range(assign)]
                                lines.append(f"MINUTES = {expected_min}\n")
                                (root / "settings.py").write_text("".join(lines), encoding="utf-8")
                            body, _, _, dt = mcp.call_tool("inspect_fact", {"symbol": "session.TTL_SECONDS"})
                            if body.get("value") != expected_min * 60:
                                stale += 1
                            times.append(dt)
                    results.append({
                        "edit_regime": label_rate,
                        "seed": seed,
                        "assignments": assign,
                        "mode": mode,
                        "queries": len(ops),
                        "stale_count": stale,
                        "median_ms": round(median(times), 3),
                        "total_ms": round(sum(times), 2),
                        "db_bytes": db.stat().st_size if db.exists() else 0,
                    })
    return {"heldout_seeds": list(seeds), "rows": results}


def bench_concurrency(binary: Path) -> list[dict]:
    rows = []
    configs = [
        ("fresh_scoped", False, ["--scoped", "--strategy", "fresh"]),
        ("memory_scoped", False, ["--scoped", "--strategy", "memory"]),
        ("tiered_scoped", True, ["--scoped", "--strategy", "tiered"]),
        ("persistent_scoped", True, ["--scoped", "--strategy", "persistent"]),
    ]
    with tempfile.TemporaryDirectory(dir=REPO_ROOT / "target") as tmp:
        tp = Path(tmp)
        root = tp / "src"
        make_fixture(root, assignments=350)
        for mode, use_db, extra in configs:
            db = tp / f"conc_{mode}.sqlite"
            args = ["--root", str(root), *extra] + (["--db", str(db)] if use_db else [])
            with KiveMcpSession(binary, args) as mcp:
                # Warm twice so tiered persists once and returns to L1
                for _ in range(3):
                    mcp.call_tool("inspect_fact", {"symbol": "session.TTL_SECONDS"})
                for c in (1, 4, 8, 16):
                    batches = []
                    for _ in range(7):
                        replies, dt = mcp.pipeline([("inspect_fact", {"symbol": "session.TTL_SECONDS"})] * c)
                        for r in replies:
                            assert r["result"]["structuredContent"]["value"] == 1800
                        batches.append(dt)
                    med = median(batches)
                    rows.append({
                        "mode": mode,
                        "concurrency": c,
                        "median_batch_ms": round(med, 3),
                        "median_req_per_sec": round(c / (med / 1000.0), 1),
                    })
    return rows


def bench_real_python_repo(binary: Path) -> dict:
    """Copy benchmarks/m5/*.py read-only into temp dir to verify safe conservative abstention."""
    with tempfile.TemporaryDirectory(dir=REPO_ROOT / "target") as tmp:
        root = Path(tmp) / "real_py"
        root.mkdir()
        copied = []
        for p in sorted((REPO_ROOT / "benchmarks" / "m5").glob("*.py")):
            if p.name == "__init__.py":
                continue
            shutil.copy2(p, root / p.name)
            copied.append(p.name)
        with KiveMcpSession(binary, ["--root", str(root), "--minimal", "--scoped", "--strategy", "tiered"]) as mcp:
            s_body, s_wire, _, s_ms = mcp.call_tool("kive", {"op": "s", "q": "bootstrap", "d": 0})
            f_body, f_wire, _, f_ms = mcp.call_tool("kive", {"op": "f", "q": "analyze.analyze"})
        return {
            "files": copied,
            "search_status": s_body.get("status"),
            "search_wire_bytes": s_wire,
            "search_ms": round(s_ms, 3),
            "fact_status": f_body.get("status"),
            "fact_reason": f_body.get("reason"),
            "fact_wire_bytes": f_wire,
            "fact_ms": round(f_ms, 3),
        }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--bin-dir", type=Path, default=REPO_ROOT / "target" / "release")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    binary = args.bin_dir.resolve() / f"kive-mcp{EXE_SUFFIX}"
    if not binary.is_file():
        raise SystemExit(f"Missing binary: {binary}")
    args.out.mkdir(parents=True, exist_ok=True)
    if any(args.out.iterdir()):
        parser.error("choose an empty output directory to preserve previous results")

    summary = {
        "platform": platform.platform(),
        "cpus": os.cpu_count(),
        "binary_bytes": binary.stat().st_size,
        "communication": bench_communication(binary),
        "breakeven": bench_execution_breakeven(binary),
        "scaling": bench_scaling(binary),
        "heldout": bench_edit_frequency_and_heldout(binary),
        "concurrency": bench_concurrency(binary),
        "real_python_repo": bench_real_python_repo(binary),
    }
    (args.out / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    with (args.out / "breakeven.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(summary["breakeven"][0].keys()))
        w.writeheader()
        w.writerows(summary["breakeven"])
    with (args.out / "heldout.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(summary["heldout"]["rows"][0].keys()))
        w.writeheader()
        w.writerows(summary["heldout"]["rows"])
    print(f"Wrote M4.3 benchmark suite to {args.out}")


if __name__ == "__main__":
    main()
