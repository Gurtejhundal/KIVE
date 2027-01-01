"""Measure M4.2 MCP concurrency (1/2/4/8/16) and response/schema byte overhead.

Writes all raw JSON/CSV artifacts to the directory given by --out (use a path under target/).
"""

from __future__ import annotations

import argparse
import contextlib
import csv
import itertools
import json
import math
import os
import platform
import shutil
import sqlite3
import subprocess as sp
import tempfile
import time
from pathlib import Path
from statistics import median

REPO_ROOT = Path(__file__).resolve().parents[1]
FIXTURES = REPO_ROOT / "fixtures" / "m1"
EXE_SUFFIX = ".exe" if os.name == "nt" else ""
LEVELS = (1, 2, 4, 8, 16)


class RawMcp:
    def __init__(self, binary: Path, args: list[str]) -> None:
        self.proc = sp.Popen(
            [str(binary), *args],
            stdin=sp.PIPE,
            stdout=sp.PIPE,
            stderr=sp.PIPE,
        )
        self.ids = itertools.count(1)

    def __enter__(self) -> RawMcp:
        self.send(
            "initialize",
            {
                "protocolVersion": "2025-11-25",
                "capabilities": {},
                "clientInfo": {"name": "kive-m42-measure", "version": "1"},
            },
            0,
        )
        line = self.proc.stdout.readline()
        msg = json.loads(line)
        assert msg["result"]["protocolVersion"] == "2025-11-25", msg
        self.send("notifications/initialized", {})
        return self

    def __exit__(self, *exc) -> None:
        assert self.proc.stdin is not None
        self.proc.stdin.close()
        rc = self.proc.wait(timeout=20)
        stderr = self.proc.stderr.read().decode("utf-8", errors="replace") if self.proc.stderr else ""
        if rc != 0:
            raise RuntimeError(f"kive-mcp exited {rc}: {stderr}")

    def send(self, method: str, params: dict | None = None, seq: int | None = None) -> None:
        msg: dict = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            msg["params"] = params
        if seq is not None:
            msg["id"] = seq
        assert self.proc.stdin is not None
        self.proc.stdin.write((json.dumps(msg) + "\n").encode("utf-8"))
        self.proc.stdin.flush()

    def request(self, method: str, params: dict | None = None) -> tuple[dict, int]:
        seq = next(self.ids)
        self.send(method, params, seq)
        assert self.proc.stdout is not None
        line = self.proc.stdout.readline()
        if not line:
            raise RuntimeError("unexpected EOF from kive-mcp")
        msg = json.loads(line)
        assert msg["id"] == seq, msg
        return msg, len(line)

    def pipeline(self, calls: list[tuple[str, dict]]) -> tuple[list[tuple[dict, int]], int]:
        start = time.perf_counter_ns()
        expected = {}
        for tool, arguments in calls:
            seq = next(self.ids)
            expected[seq] = None
            self.send("tools/call", {"name": tool, "arguments": arguments}, seq)
        assert self.proc.stdout is not None
        replies = []
        for _ in range(len(calls)):
            line = self.proc.stdout.readline()
            if not line:
                raise RuntimeError("unexpected EOF during pipeline")
            msg = json.loads(line)
            assert msg["id"] in expected, msg
            replies.append((msg, len(line)))
        elapsed = time.perf_counter_ns() - start
        return replies, elapsed


def make_heavy_fixture(root: Path, assignments: int = 1200) -> None:
    """Create a realistic flat fixture where parsing takes a few ms per call."""
    shutil.copytree(FIXTURES, root)
    lines = [f"C{i} = {i}\n" for i in range(assignments)]
    lines.append("MINUTES = 30\n")
    (root / "settings.py").write_text("".join(lines), encoding="utf-8")


def measure_concurrency(binary: Path, rounds: int) -> list[dict]:
    rows = []
    configs = [
        ("fresh_scoped", False, ["--scoped", "--strategy", "fresh"]),
        ("auto_fresh_db", True, ["--scoped", "--strategy", "auto"]),
        ("persistent_scoped", True, ["--scoped", "--strategy", "persistent"]),
    ]
    for mode, use_db, extra in configs:
        with tempfile.TemporaryDirectory(dir=REPO_ROOT / "target") as tmp:
            tmp_path = Path(tmp)
            root = tmp_path / "src"
            # auto_fresh_db uses 200 assignments so parse_ns stays below the entry
            # threshold and auto consistently selects fresh while --db is configured;
            # wait: use 1200 for fresh_scoped vs persistent_scoped, and 350 for auto_fresh_db?
            # Even better: measure all 3 on the SAME 1200-assignment fixture after editing settings.py
            #? No, use 300 assignments across ALL 3 configs so every comparison is apples-to-apples!
            make_heavy_fixture(root, assignments=350)
            db = tmp_path / "facts.sqlite"
            args = ["--root", str(root), *extra]
            if use_db:
                args += ["--db", str(db)]
            with RawMcp(binary, args) as mcp:
                warm_calls = 2
                for _ in range(warm_calls):
                    rep, _ = mcp.request("tools/call", {"name": "inspect_fact", "arguments": {"symbol": "session.TTL_SECONDS"}})
                    assert rep["result"]["structuredContent"]["value"] == 1800

                for level in LEVELS:
                    batch_ms = []
                    per_req_tput = []
                    selected_modes = set()
                    for r in range(rounds):
                        # Reset auto history only indirectly? Actually after 2 identical calls on 1200-assign file,
                        # auto may enter persistent; measure what auto actually chose in each batch!
                        calls = [("inspect_fact", {"symbol": "session.TTL_SECONDS"}) for _ in range(level)]
                        replies, elapsed_ns = mcp.pipeline(calls)
                        for msg, _ in replies:
                            body = msg["result"]["structuredContent"]
                            assert body["status"] == "verified" and body["value"] == 1800, body
                            selected_modes.add(body["diagnostics"]["mode"])
                        ms = elapsed_ns / 1e6
                        batch_ms.append(ms)
                        per_req_tput.append(level / (elapsed_ns / 1e9))
                        rows.append({
                            "mode": mode,
                            "concurrency": level,
                            "round": r,
                            "batch_ms": round(ms, 3),
                            "req_per_sec": round(level / (elapsed_ns / 1e9), 2),
                            "selected_modes": ",".join(sorted(selected_modes)),
                        })
    return rows


def measure_fresh_under_lock(binary: Path) -> dict:
    """Test whether auto (choosing fresh) blocks behind an external SQLite writer lock."""
    with tempfile.TemporaryDirectory(dir=REPO_ROOT / "target") as tmp:
        tmp_path = Path(tmp)
        root = tmp_path / "src"
        shutil.copytree(FIXTURES, root)
        db = tmp_path / "facts.sqlite"
        # Initialize DB schema first via a persistent call.
        with RawMcp(binary, ["--root", str(root), "--db", str(db), "--scoped", "--strategy", "persistent"]) as seed:
            r, _ = seed.request("tools/call", {"name": "inspect_fact", "arguments": {"symbol": "session.TTL_SECONDS"}})
            assert r["result"]["structuredContent"]["value"] == 1800
        # Open auto server (cold -> selects fresh) while external connection holds IMMEDIATE lock for 0.6s.
        with contextlib.closing(sqlite3.connect(db)) as lock:
            lock.execute("BEGIN IMMEDIATE")
            with RawMcp(binary, ["--root", str(root), "--db", str(db), "--scoped", "--strategy", "auto"]) as mcp:
                t0 = time.perf_counter_ns()
                r, _ = mcp.request("tools/call", {"name": "inspect_fact", "arguments": {"symbol": "session.TTL_SECONDS"}})
                dt_ms = (time.perf_counter_ns() - t0) / 1e6
                body = r["result"]["structuredContent"]
                assert body["status"] == "verified" and body["value"] == 1800
                mode = body["diagnostics"]["mode"]
            lock.rollback()
        return {"selected_mode": mode, "elapsed_ms_under_external_lock": round(dt_ms, 2)}


def json_bytes(obj: object) -> int:
    return len(json.dumps(obj, separators=(",", ":"), ensure_ascii=False).encode("utf-8"))


def measure_sizes(binary: Path, include_compact: bool) -> dict:
    cases = [
        ("default_fresh_full", [], "inspect_fact", {"symbol": "session.TTL_SECONDS"}, False),
        ("scoped_fresh", ["--scoped"], "inspect_fact", {"symbol": "session.TTL_SECONDS"}, False),
        ("persistent_full", ["--strategy", "persistent"], "inspect_fact", {"symbol": "session.TTL_SECONDS"}, True),
        ("persistent_scoped", ["--scoped", "--strategy", "persistent"], "inspect_fact", {"symbol": "session.TTL_SECONDS"}, True),
        ("adaptive_scoped_metrics", ["--scoped", "--strategy", "auto", "--metrics"], "inspect_fact", {"symbol": "session.TTL_SECONDS"}, True),
        ("default_metrics", ["--metrics"], "inspect_fact", {"symbol": "session.TTL_SECONDS"}, False),
        ("provenance_workspace", ["--strategy", "persistent"], "inspect_provenance", {}, True),
        ("provenance_symbol", ["--strategy", "persistent"], "inspect_provenance", {"symbol": "session.TTL_SECONDS"}, True),
    ]
    if include_compact:
        cases.extend([
            ("compact_default_fresh", ["--compact"], "inspect_fact", {"symbol": "session.TTL_SECONDS"}, False),
            ("compact_scoped_persistent", ["--scoped", "--strategy", "persistent", "--compact"], "inspect_fact", {"symbol": "session.TTL_SECONDS"}, True),
            ("compact_adaptive_metrics", ["--scoped", "--strategy", "auto", "--metrics", "--compact"], "inspect_fact", {"symbol": "session.TTL_SECONDS"}, True),
            ("compact_provenance_symbol", ["--strategy", "persistent", "--compact"], "inspect_provenance", {"symbol": "session.TTL_SECONDS"}, True),
        ])

    results = []
    with tempfile.TemporaryDirectory(dir=REPO_ROOT / "target") as tmp:
        tmp_path = Path(tmp)
        root = tmp_path / "src"
        shutil.copytree(FIXTURES, root)
        db = tmp_path / "facts.sqlite"

        # Seed DB once for provenance/persistent cases.
        with RawMcp(binary, ["--root", str(root), "--db", str(db)]) as seed:
            seed.request("tools/call", {"name": "inspect_fact", "arguments": {"symbol": "session.TTL_SECONDS"}})

        for label, extra, tool, arguments, use_db in cases:
            args = ["--root", str(root), *extra]
            if use_db:
                args += ["--db", str(db)]
            with RawMcp(binary, args) as mcp:
                list_msg, list_wire = mcp.request("tools/list", {})
                tools = list_msg["result"]["tools"]
                schema_by_tool = {t["name"]: json_bytes(t) for t in tools}
                tools_total_bytes = json_bytes(tools)

                msg, wire_bytes = mcp.request("tools/call", {"name": tool, "arguments": arguments})
                result = msg["result"]
                content = result.get("content", [])
                structured = result.get("structuredContent")
                body = structured if structured is not None else json.loads(content[0]["text"])
                text_mirror_bytes = len(content[0]["text"].encode("utf-8")) if content else 0
                structured_bytes = json_bytes(structured) if structured is not None else 0
                evidence_bytes = json_bytes(body["evidence"]) if "evidence" in body else 0
                diag = body.get("diagnostics", {})
                diagnostics_bytes = json_bytes(diag) if diag else 0
                stats = diag.get("stats", {})
                io_bytes = json_bytes(stats["io"]) if "io" in stats else 0
                execution_bytes = json_bytes(stats["execution"]) if "execution" in stats else 0
                metadata_bytes = wire_bytes - structured_bytes - text_mirror_bytes

                results.append({
                    "case": label,
                    "tool": tool,
                    "status": body.get("status"),
                    "wire_frame_bytes": wire_bytes,
                    "structured_payload_bytes": structured_bytes,
                    "text_mirror_bytes": text_mirror_bytes,
                    "evidence_bytes": evidence_bytes,
                    "diagnostics_bytes": diagnostics_bytes,
                    "io_bytes": io_bytes,
                    "execution_bytes": execution_bytes,
                    "metadata_and_escape_bytes": metadata_bytes,
                    "tools_list_wire_bytes": list_wire,
                    "tools_schema_total_bytes": tools_total_bytes,
                    "called_tool_schema_bytes": schema_by_tool.get(tool, 0),
                    "has_structured_content": structured is not None,
                    "has_text_content": bool(content),
                })
    return {"cases": results}


def summarize_concurrency(rows: list[dict]) -> dict:
    grouped: dict[tuple[str, int], list[dict]] = {}
    for r in rows:
        grouped.setdefault((r["mode"], r["concurrency"]), []).append(r)
    summary = {}
    for (mode, level), items in sorted(grouped.items()):
        batches = sorted(x["batch_ms"] for x in items)
        tputs = [x["req_per_sec"] for x in items]
        p95 = batches[math.ceil(0.95 * len(batches)) - 1]
        summary[f"{mode}_c{level}"] = {
            "n": len(items),
            "median_batch_ms": round(median(batches), 3),
            "p95_batch_ms": round(p95, 3),
            "median_req_per_sec": round(median(tputs), 2),
            "selected_modes": sorted({m for x in items for m in x["selected_modes"].split(",") if m}),
        }
    return summary


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--bin-dir", type=Path, default=REPO_ROOT / "target" / "release")
    parser.add_argument("--profile", default="release", choices=["release", "debug", "backup"])
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--rounds", type=int, default=7)
    parser.add_argument("--compact", action="store_true")
    args = parser.parse_args()

    binary = args.bin_dir.resolve() / f"kive-mcp{EXE_SUFFIX}"
    if not binary.is_file():
        raise SystemExit(f"Missing binary: {binary}")

    args.out.mkdir(parents=True, exist_ok=True)
    conc_rows = measure_concurrency(binary, args.rounds)
    lock_probe = measure_fresh_under_lock(binary)
    sizes = measure_sizes(binary, args.compact)

    with (args.out / "concurrency.csv").open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(conc_rows[0].keys()))
        writer.writeheader()
        writer.writerows(conc_rows)

    summary = {
        "profile": args.profile,
        "binary": str(binary.name),
        "binary_bytes": binary.stat().st_size,
        "platform": platform.platform(),
        "cpus": os.cpu_count(),
        "rounds_per_level": args.rounds,
        "concurrency": summarize_concurrency(conc_rows),
        "fresh_under_external_lock": lock_probe,
        "response_sizes": sizes["cases"],
    }
    (args.out / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
