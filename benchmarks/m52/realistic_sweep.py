"""Zero-LLM realistic M5.2 payload & engine sweep across 10..2000 lines and depth 1..10.

Compares naive full-file read, optimized native `locate_symbol`, KIVE Minimal
Inline, and KIVE Minimal Progressive on the EXACT M5.2 realistic config fixtures.
Bytes are measured transport/payload bytes, NOT model token counts.
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
import time
from pathlib import Path

THIS_DIR = Path(__file__).resolve().parent
REPO_ROOT = THIS_DIR.parents[1]
sys.path.insert(0, str(REPO_ROOT / "benchmarks" / "m5"))
sys.path.insert(0, str(THIS_DIR))

from stdio_client import KiveMcpSession
import runner as r52
import workloads as wl


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path)
    out = parser.parse_args().out or REPO_ROOT / "target" / "m52-realistic-sweep.json"
    sizes = (10, 50, 100, 200, 500, 1000, 2000)
    size_rows = []
    for lines in sizes:
        files, sym, val, rel, line0 = wl.gen_realistic_ttl_repo(lines, seed=52010)
        with tempfile.TemporaryDirectory(dir=REPO_ROOT / "target") as td:
            root = Path(td) / "src"
            db = Path(td) / "cache.sqlite"
            wl.write_files(root, files)
            nat_full = r52.NativeWorkspace(root)
            t0 = time.perf_counter_ns()
            r_s = nat_full.read_file("session.py")
            r_t = nat_full.read_file("settings.py")
            ms_full = (time.perf_counter_ns() - t0) / 1e6
            b_full = len(json.dumps(r_s, separators=(",", ":")).encode()) + len(json.dumps(r_t, separators=(",", ":")).encode())

            nat_opt = r52.NativeWorkspace(root)
            t0 = time.perf_counter_ns()
            l1 = nat_opt.locate_symbol("session.TTL_SECONDS")
            l2 = nat_opt.locate_symbol("settings.MINUTES")
            ms_opt = (time.perf_counter_ns() - t0) / 1e6
            b_opt = len(json.dumps(l1, separators=(",", ":")).encode()) + len(json.dumps(l2, separators=(",", ":")).encode())

            with KiveMcpSession(r52.DEFAULT_BINARY, r52._mcp_args("B_kive_minimal_inline", root, db)) as mcp:
                _, w_in, p_in, ms_in = mcp.call_tool("kive", {"op": "f", "q": sym, "e": True})
                _, w_in_ans, p_in_ans, ms_in_ans = mcp.call_tool("kive", {"op": "f", "q": sym})
                d_f, w_pf, p_pf, ms_pf = mcp.call_tool("kive", {"op": "f", "q": sym})
                _, w_pe, p_pe, ms_pe = mcp.call_tool("kive", {"op": "e", "q": d_f["ref"]})

        size_rows.append({
            "lines": lines,
            "settings_bytes": len(files["settings.py"]),
            "session_bytes": len(files["session.py"]),
            "full_file_bytes": b_full,
            "full_file_truncated": bool(r_t.get("truncated")),
            "full_file_ms": round(ms_full, 3),
            "locate_symbol_bytes": b_opt,
            "locate_symbol_ms": round(ms_opt, 3),
            "kive_inline_ev_bytes": p_in,
            "kive_inline_ev_ms": round(ms_in, 3),
            "kive_ans_only_bytes": p_in_ans,
            "kive_ans_only_ms": round(ms_in_ans, 3),
            "kive_prog_ev_bytes": p_pf + p_pe,
            "kive_prog_ev_ms": round(ms_pf + ms_pe, 3),
        })

    depth_rows = []
    for d in (1, 3, 5, 10):
        files, sym, val, rel, line0 = wl.gen_depth_chain_repo(d, seed=52100 + d)
        with tempfile.TemporaryDirectory(dir=REPO_ROOT / "target") as td:
            root = Path(td) / "src"
            db = Path(td) / "cache.sqlite"
            wl.write_files(root, files)
            nat_opt = r52.NativeWorkspace(root)
            t0 = time.perf_counter_ns()
            b_opt = 0
            for i in range(d, -1, -1):
                res = nat_opt.locate_symbol(f"m{i}.V{i}")
                b_opt += len(json.dumps(res, separators=(",", ":")).encode())
            ms_opt = (time.perf_counter_ns() - t0) / 1e6
            with KiveMcpSession(r52.DEFAULT_BINARY, r52._mcp_args("B_kive_minimal_inline", root, db)) as mcp:
                _, _, p_in, ms_in = mcp.call_tool("kive", {"op": "f", "q": sym, "e": True})
                _, _, p_ans, ms_ans = mcp.call_tool("kive", {"op": "f", "q": sym})
        depth_rows.append({
            "depth": d,
            "locate_symbol_calls": d + 1,
            "locate_symbol_bytes": b_opt,
            "locate_symbol_ms": round(ms_opt, 3),
            "kive_inline_ev_calls": 1,
            "kive_inline_ev_bytes": p_in,
            "kive_inline_ev_ms": round(ms_in, 3),
            "kive_ans_only_bytes": p_ans,
            "kive_ans_only_ms": round(ms_ans, 3),
        })

    with out.open("x", encoding="utf-8") as sink:
        sink.write(json.dumps({"note": "Zero LLM calls. Payload bytes are NOT model tokens.", "sizes": size_rows, "depths": depth_rows}, indent=2))
    print("=== REALISTIC SIZE SWEEP (NO LLM) ===")
    for r in size_rows:
        print(f"  L={r['lines']:4d} | full={r['full_file_bytes']:6d}B (tr={r['full_file_truncated']}) | locate={r['locate_symbol_bytes']:4d}B ({r['locate_symbol_ms']:.2f}ms) | kive_in={r['kive_inline_ev_bytes']:4d}B ({r['kive_inline_ev_ms']:.2f}ms) | kive_ans={r['kive_ans_only_bytes']:3d}B | kive_prog={r['kive_prog_ev_bytes']:4d}B")
    print("=== REALISTIC DEPTH SWEEP (NO LLM) ===")
    for r in depth_rows:
        print(f"  d={r['depth']:2d} | locate={r['locate_symbol_calls']:2d} calls {r['locate_symbol_bytes']:5d}B ({r['locate_symbol_ms']:.2f}ms) | kive_in=1 call {r['kive_inline_ev_bytes']:4d}B ({r['kive_inline_ev_ms']:.2f}ms) | kive_ans={r['kive_ans_only_bytes']:3d}B")


if __name__ == "__main__":
    main()
