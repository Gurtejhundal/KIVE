"""Pre-flight verification of all M5.2 realistic fixtures against kive-mcp (zero LLM calls).

Ensures every generated source size (10..2000 lines), depth chain (1..10), edit
op, and blind fixture satisfies KIVE verifier limits before spending Ollama calls.
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

THIS_DIR = Path(__file__).resolve().parent
REPO_ROOT = THIS_DIR.parents[1]
sys.path.insert(0, str(REPO_ROOT / "benchmarks" / "m5"))
sys.path.insert(0, str(THIS_DIR))

from stdio_client import KiveMcpSession
import tasks as task_mod
import workloads as wl

BINARY = REPO_ROOT / "target" / "release" / ("kive-mcp.exe" if sys.platform == "win32" else "kive-mcp")


def main() -> None:
    blocks = task_mod.build_blocks()
    seen_fixtures: dict[tuple, dict] = {}
    failures: list[dict] = []
    rows: list[dict] = []

    for b in blocks:
        key = (b.fixture_kind, b.line_count, b.seed, b.dep_depth, b.edit_op)
        if key in seen_fixtures:
            continue
        files, sym, val, rel, line0, st = task_mod.build_block_fixture(b)
        lim = wl.check_limits(files)
        rec = {
            "block_id": b.block_id,
            "fixture": b.fixture_kind,
            "lines": b.line_count,
            "settings_bytes": len(files.get("settings.py", files.get("timeout_cfg.py", files.get("retry_cfg.py", files.get("m0.py", b""))))),
            "total_bytes": lim.total_bytes,
            "modules": lim.module_count,
            "limit_ok": lim.supported,
            "limit_reason": lim.reason,
        }
        with tempfile.TemporaryDirectory(dir=REPO_ROOT / "target") as td:
            root = Path(td) / "src"
            db = Path(td) / "cache.sqlite"
            wl.write_files(root, files)
            if b.edit_op:
                st, val, rel, line0 = task_mod.apply_edit_op(root, b.edit_op, line0)
            with KiveMcpSession(BINARY, ["--root", str(root), "--scoped", "--minimal", "--strategy", "tiered", "--db", str(db), "--max-bytes", "32768"]) as mcp:
                body, wire_b, pay_b, ms = mcp.call_tool("kive", {"op": "f", "q": sym, "e": True})
                ok = False
                if st == "unknown":
                    ok = body.get("status") == "unknown" and "value" not in body
                else:
                    ev_ok, _ = wl.verify_evidence(root, body.get("evidence", []), rel)
                    ok = body.get("status") == "verified" and body.get("value") == val and ev_ok and (line0 is None or body["evidence"][0]["line"] == line0)
                rec.update(
                    kive_status=body.get("status"),
                    kive_value=body.get("value"),
                    expected_status=st,
                    expected_value=val,
                    expected_line0=line0,
                    inline_payload_bytes=pay_b,
                    inline_wire_bytes=wire_b,
                    engine_ms=round(ms, 3),
                    verified_ok=ok,
                )
                if not ok:
                    failures.append(rec)
        seen_fixtures[key] = rec
        rows.append(rec)

    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path)
    out_path = parser.parse_args().out or REPO_ROOT / "target" / "m52-fixture-check.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("x", encoding="utf-8") as sink:
        sink.write(json.dumps({"rows": rows, "failures": failures}, indent=2))
    print(f"Checked {len(rows)} distinct M5.2 fixtures; failures={len(failures)}")
    for r in rows:
        print(f"  {r['block_id']:24s} lines={r['lines']:4d} cfgB={r['settings_bytes']:6d} line0={str(r['expected_line0']):4s} kive={r['kive_status']:8s} payB={r['inline_payload_bytes']:5d} ms={r['engine_ms']:6.2f} ok={r['verified_ok']}")
    if failures:
        print("FAILURES:", json.dumps(failures, indent=2))
        sys.exit(1)


if __name__ == "__main__":
    main()
