"""Zero-LLM M5.3 deterministic sweep across 10..5000 lines, depth 1..20, and edge cases.

Compares 8 arms/variants:
- A_native_full (read_file)
- B_native_opt_nodigest (locate_symbol digest omitted from the returned payload)
- B2_native_opt_digest (locate_symbol with digest — M5.2 baseline)
- C_kive_minimal_inline (--evidence-mode full, e=true)
- D_kive_minimal_progressive (--evidence-mode full, op=f then op=e)
- E_kive_compact_ev (--evidence-mode compact, e=true -> [path,line])
- F_kive_compact_ans (--evidence-mode compact, e=false -> value + short handle)
- G_kive_compact_source (--evidence-mode compact-source, e=true -> [path,line,src])
Also captures live JSON examples (full vs compact vs compact-source vs op=a audit)
and tests initial/repeat/edit/unrelated/restart/equal-value/evidence/unsupported/missing.
"""

from __future__ import annotations

import hashlib
import json
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

THIS_DIR = Path(__file__).resolve().parent
REPO_ROOT = THIS_DIR.parents[1]
sys.path.insert(0, str(REPO_ROOT / "benchmarks" / "m5"))
sys.path.insert(0, str(REPO_ROOT / "benchmarks" / "m52"))

from stdio_client import KiveMcpSession
import runner as r52
import workloads as wl52

from grading import proof, identical, render
from runs import BINARY, arguments, new_run, write

SOURCE_SIZES = (10, 50, 100, 200, 500, 1000, 2000, 5000)
DEP_DEPTHS = (1, 2, 3, 5, 10, 20)


def _minimal_args(root: Path, db: Path, mode: str) -> list[str]:
    return [
        "--root", str(root),
        "--scoped",
        "--minimal",
        "--evidence-mode", mode,
        "--strategy", "tiered",
        "--db", str(db),
        "--max-bytes", "65536",
    ]


def _measure_size(lines: int) -> dict[str, Any]:
    files, sym, val, rel, line0 = wl52.gen_realistic_ttl_repo(lines, seed=52010)
    lim = wl52.check_limits(files)
    row: dict[str, Any] = {
        "lines": lines,
        "settings_bytes": len(files["settings.py"]),
        "total_bytes": lim.total_bytes,
        "limit_ok": lim.supported,
        "limit_reason": lim.reason,
    }
    if not lim.supported:
        return row

    with tempfile.TemporaryDirectory(dir=REPO_ROOT / "target") as td:
        root = Path(td) / "src"
        wl52.write_files(root, files)

        # Native full-file (note: no 32KB cap here so true size is visible, plus flag >32KB)
        nf = r52.NativeWorkspace(root)
        t0 = time.perf_counter_ns()
        rs = nf.read_file("session.py", max_bytes=262144)
        rt = nf.read_file("settings.py", max_bytes=262144)
        row["A_native_full_ms"] = round((time.perf_counter_ns() - t0) / 1e6, 3)
        row["A_native_full_bytes"] = len(json.dumps(rs, separators=(",", ":")).encode()) + len(json.dumps(rt, separators=(",", ":")).encode())

        # Native locate_symbol (with and without digest)
        no = r52.NativeWorkspace(root)
        t0 = time.perf_counter_ns()
        l1 = no.locate_symbol("session.TTL_SECONDS")
        l2 = no.locate_symbol("settings.MINUTES")
        row["B2_native_opt_digest_ms"] = round((time.perf_counter_ns() - t0) / 1e6, 3)
        row["B2_native_opt_digest_bytes"] = len(json.dumps(l1, separators=(",", ":")).encode()) + len(json.dumps(l2, separators=(",", ":")).encode())
        l1_nd = {k: v for k, v in l1.items() if k != "digest"}
        l2_nd = {k: v for k, v in l2.items() if k != "digest"}
        row["B_native_opt_nodigest_bytes"] = len(json.dumps(l1_nd, separators=(",", ":")).encode()) + len(json.dumps(l2_nd, separators=(",", ":")).encode())
        row["B_native_opt_nodigest_ms"] = row["B2_native_opt_digest_ms"]

        expected, _ = proof(root, sym)
        # KIVE modes (initial + repeat)
        for mode, prefix in (("full", "full"), ("compact", "compact"), ("compact-source", "compact_src")):
            db = Path(td) / f"{mode}.sqlite"
            with KiveMcpSession(BINARY, _minimal_args(root, db, mode)) as mcp:
                row[f"{prefix}_tools_list_wire_bytes"] = mcp.tools_schema_bytes
                row[f"{prefix}_model_def_bytes"] = mcp.model_facing_schema_bytes
                b_ev, _, p_ev, ms_ev = mcp.call_tool("kive", {"op": "f", "q": sym, "e": True})
                b_ans, _, p_ans, ms_ans = mcp.call_tool("kive", {"op": "f", "q": sym})
                repeated, _, p_repeat, ms_repeat = mcp.call_tool("kive", {"op": "f", "q": sym, "e": True})
                recovered, _, p_e, ms_e = mcp.call_tool("kive", {"op": "e", "q": b_ans["ref"]})
                b_a, _, p_a, ms_a = mcp.call_tool("kive", {"op": "a", "q": b_ans["ref"]})
                assert b_ev["value"] == val and b_ans["value"] == val and b_a["value"] == val
                assert b_a["status"] == "audit" and b_a["symbol"] == sym and b_a["ref"] == b_ans["ref"]
                assert identical(b_a["evidence"], expected)
                assert recovered["status"] == "evidence" and recovered["ref"] == b_ans["ref"]
                for response in (b_ev, repeated, recovered):
                    assert identical(response["evidence"], render(expected, mode))
                row[f"{prefix}_ev_initial_bytes"] = p_ev
                row[f"{prefix}_ev_initial_ms"] = round(ms_ev, 3)
                row[f"{prefix}_ev_repeat_ms"] = round(ms_repeat, 3)
                row[f"{prefix}_ans_bytes"] = p_ans
                row[f"{prefix}_ans_ms"] = round(ms_ans, 3)
                row[f"{prefix}_prog_bytes"] = p_ans + p_e
                row[f"{prefix}_prog_ms"] = round(ms_ans + ms_e, 3)
                row[f"{prefix}_audit_bytes"] = p_a
                row[f"{prefix}_audit_ms"] = round(ms_a, 3)
    return row


def _measure_depth(depth: int) -> dict[str, Any]:
    files, sym, val, rel, line0 = wl52.gen_depth_chain_repo(depth, seed=52100 + depth, lines_per_mod=12)
    row: dict[str, Any] = {"depth": depth, "expected_value": val}
    with tempfile.TemporaryDirectory(dir=REPO_ROOT / "target") as td:
        root = Path(td) / "src"
        wl52.write_files(root, files)

        no = r52.NativeWorkspace(root)
        t0 = time.perf_counter_ns()
        b_dig = 0
        b_nd = 0
        expected, route = proof(root, sym)
        for symbol in route:
            res = no.locate_symbol(symbol)
            assert res["symbol"] == symbol
            b_dig += len(json.dumps(res, separators=(",", ":")).encode())
            res_nd = {k: v for k, v in res.items() if k != "digest"}
            b_nd += len(json.dumps(res_nd, separators=(",", ":")).encode())
        row["locate_calls"] = depth + 1
        row["locate_digest_bytes"] = b_dig
        row["locate_nodigest_bytes"] = b_nd
        row["locate_ms"] = round((time.perf_counter_ns() - t0) / 1e6, 3)

        for mode, prefix in (("full", "full"), ("compact", "compact"), ("compact-source", "compact_src")):
            db = Path(td) / f"{mode}.sqlite"
            with KiveMcpSession(BINARY, _minimal_args(root, db, mode)) as mcp:
                body, _, p_ev, ms_ev = mcp.call_tool("kive", {"op": "f", "q": sym, "e": True})
                row[f"{prefix}_status"] = body["status"]
                row[f"{prefix}_calls"] = 1
                row[f"{prefix}_ev_bytes"] = p_ev
                row[f"{prefix}_ev_ms"] = round(ms_ev, 3)
                if body["status"] == "verified":
                    assert body["value"] == val and identical(body["evidence"], render(expected, mode))
                    _, _, p_ans, _ = mcp.call_tool("kive", {"op": "f", "q": sym})
                    row[f"{prefix}_ans_bytes"] = p_ans
                else:
                    row[f"{prefix}_reason"] = body.get("reason")
    return row


def _measure_lifecycle_and_examples() -> tuple[list[dict[str, Any]], dict[str, Any]]:
    files, sym, val, rel, line0 = wl52.gen_realistic_ttl_repo(200, seed=52010)
    lifecycle = []
    examples: dict[str, Any] = {}
    with tempfile.TemporaryDirectory(dir=REPO_ROOT / "target") as td:
        root = Path(td) / "src"
        wl52.write_files(root, files)
        # Capture exact side-by-side JSON examples
        for mode, key in (("full", "full_inline"), ("compact", "compact_ev"), ("compact-source", "compact_source_ev")):
            db = Path(td) / f"ex_{mode}.sqlite"
            with KiveMcpSession(BINARY, _minimal_args(root, db, mode)) as mcp:
                b_ev, _, _, _ = mcp.call_tool("kive", {"op": "f", "q": sym, "e": True})
                b_ans, _, _, _ = mcp.call_tool("kive", {"op": "f", "q": sym})
                examples[key] = b_ev
                if mode == "compact":
                    examples["compact_ans_only"] = b_ans
                    b_audit, _, _, _ = mcp.call_tool("kive", {"op": "a", "q": b_ev["ref"]})
                    examples["compact_audit_recovery"] = b_audit
                elif mode == "full":
                    examples["full_ans_only"] = b_ans

        # Lifecycle edge cases (initial, repeat, repeat, changed, unrelated, restart, equal_expr, unsupported, missing)
        db = Path(td) / "life.sqlite"
        scenarios = [
            ("initial", None, "verified", 1800),
            ("repeat", None, "verified", 1800),
            ("repeat_identical", None, "verified", 1800),
            ("unrelated_edit", ("rates.py", b"def discount(a):\n    return a // 5\n"), "verified", 1800),
            ("changed_dep", ("settings.py", wl52.replace_target_line(files["settings.py"], "MINUTES =", "MINUTES = 45\n")), "verified", 2700),
            ("equal_value_expr", ("settings.py", wl52.replace_target_line(files["settings.py"], "MINUTES =", "MINUTES = 20 + 25\n")), "verified", 2700),
            ("unsupported_getenv", ("settings.py", wl52.replace_target_line(files["settings.py"], "MINUTES =", "MINUTES = getenv('MINUTES')\n")), "unknown", None),
            ("missing_dep", ("settings.py", None), "unknown", None),
        ]
        mcp = KiveMcpSession(BINARY, _minimal_args(root, db, "compact"))
        prev_ref = None
        try:
            for name, edit, exp_st, exp_val in scenarios:
                if edit is not None:
                    p = root / edit[0]
                    if edit[1] is None:
                        if p.exists():
                            p.unlink()
                    else:
                        p.write_bytes(edit[1])
                b, _, pb, ms = mcp.call_tool("kive", {"op": "f", "q": sym, "e": True})
                ok = b["status"] == exp_st and b.get("value") == exp_val
                stale = None
                if prev_ref and name in ("changed_dep", "equal_value_expr", "unsupported_getenv", "missing_dep"):
                    old_check, _, _, _ = mcp.call_tool("kive", {"op": "e", "q": prev_ref})
                    stale = old_check["status"] != "unknown"
                if b["status"] == "verified":
                    prev_ref = b["ref"]
                lifecycle.append({"scenario": name, "status": b["status"], "value": b.get("value"), "bytes": pb, "ms": round(ms, 3), "ok": ok and not stale, "old_ref_rejected": None if stale is None else not stale})
        finally:
            mcp.close()

        # Restart test: old handle rejected by fresh server
        root.joinpath("settings.py").write_bytes(files["settings.py"])
        with KiveMcpSession(BINARY, _minimal_args(root, db, "compact")) as mcp2:
            old_r, _, _, _ = mcp2.call_tool("kive", {"op": "e", "q": prev_ref})
            b_new, _, pb_new, ms_new = mcp2.call_tool("kive", {"op": "f", "q": sym, "e": True})
            lifecycle.append({"scenario": "server_restart", "status": b_new["status"], "value": b_new.get("value"), "bytes": pb_new, "ms": round(ms_new, 3), "ok": old_r["status"] == "unknown" and b_new["value"] == 1800, "old_ref_rejected": old_r["status"] == "unknown"})
    return lifecycle, examples


def main() -> None:
    if not __debug__:
        raise RuntimeError("assertions must be enabled")
    args = arguments(__doc__).parse_args()
    OUT_DIR = new_run("zero", dict(sizes=SOURCE_SIZES, depths=DEP_DEPTHS, model_calls=0), args.out)
    print(OUT_DIR)
    sizes = [_measure_size(s) for s in SOURCE_SIZES]
    depths = [_measure_depth(d) for d in DEP_DEPTHS]
    lifecycle, examples = _measure_lifecycle_and_examples()
    out = {
        "binary_sha256": hashlib.sha256(BINARY.read_bytes()).hexdigest(),
        "note": "Zero LLM calls. Bytes are measured model-facing JSON payload bytes, NOT tokens.",
        "sizes": sizes,
        "depths": depths,
        "lifecycle": lifecycle,
        "examples": examples,
    }
    write(OUT_DIR / "sweep.json", out)
    if not all(r["ok"] for r in lifecycle):
        raise RuntimeError("lifecycle mismatch")
    print("=== M5.3 ZERO-LLM SIZE SWEEP ===")
    for r in sizes:
        if not r["limit_ok"]:
            print(f"  L={r['lines']:4d} UNSUPPORTED: {r['limit_reason']}")
        else:
            print(f"  L={r['lines']:4d} | full={r['A_native_full_bytes']:6d}B | loc_nd={r['B_native_opt_nodigest_bytes']:3d}B | loc_d={r['B2_native_opt_digest_bytes']:3d}B | kive_full={r['full_ev_initial_bytes']:3d}B | cmp_src={r['compact_src_ev_initial_bytes']:3d}B | cmp={r['compact_ev_initial_bytes']:3d}B | cmp_ans={r['compact_ans_bytes']:2d}B | audit={r['compact_audit_bytes']:3d}B")
    print("=== M5.3 ZERO-LLM DEPTH SWEEP ===")
    for r in depths:
        print(f"  d={r['depth']:2d} | loc={r['locate_calls']:2d} calls {r['locate_nodigest_bytes']:4d}B(nd)/{r['locate_digest_bytes']:4d}B(d) | full={r['full_status']:8s} {r['full_ev_bytes']:4d}B | cmp_src={r['compact_src_ev_bytes']:4d}B | cmp={r['compact_ev_bytes']:3d}B")
    print("=== LIFECYCLE ===")
    print("  all_ok:", all(x["ok"] for x in lifecycle), "count:", len(lifecycle))


if __name__ == "__main__":
    main()
