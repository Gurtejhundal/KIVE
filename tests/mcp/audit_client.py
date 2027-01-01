"""Independent wire-level checks. Run using uv run --with jsonschema==4.26.0 python tests/mcp/audit_client.py."""
import argparse
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import time

from jsonschema import validate

ROOT = Path(__file__).resolve().parents[2]
EXE = "kive-mcp.exe" if os.name == "nt" else "kive-mcp"


def check(binary, extra_args, root, db):
    with subprocess.Popen([binary, "--root", root, "--db", db, *extra_args],
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
        def send(method, params, seq=None):
            msg = dict(jsonrpc="2.0", method=method, params=params)
            if seq is not None:
                msg["id"] = seq
            proc.stdin.write(json.dumps(msg).encode()+b"\n")
            proc.stdin.flush()

        def receive(seq):
            line = proc.stdout.readline()
            msg = json.loads(line)
            assert msg["id"] == seq, msg
            return msg, len(line)

        send("initialize", dict(protocolVersion="2025-11-25", capabilities={},
                                clientInfo=dict(name="kive-audit", version="1")), 1)
        assert receive(1)[0]["result"]["protocolVersion"] == "2025-11-25"
        send("notifications/initialized", {})
        send("tools/list", {}, 2)
        tools = {t["name"]: t for t in receive(2)[0]["result"]["tools"]}

        def call(seq, tool, **args):
            validate(args, tools[tool]["inputSchema"])
            send("tools/call", dict(name=tool, arguments=args), seq)
            msg, wire = receive(seq)
            result = msg["result"]
            body = result["structuredContent"]
            validate(body, tools[tool]["outputSchema"])
            text = result["content"][0]["text"]
            assert json.loads(text) == body
            if "diagnostics" in body:
                size = len(text.encode())
                assert size == body["diagnostics"]["payload_bytes"] < wire
                assert size <= body["diagnostics"]["max_bytes"]
            return body

        src = call(3, "find_source", query="payment")
        assert "café" in src["excerpts"][0]["source"]
        symbol = "session.TTL"
        assert call(4, "inspect_fact", symbol=symbol)["value"] == 33
        prov = call(5, "inspect_provenance", symbol=symbol)
        assert prov["symbol_provenance"]["direct_inputs"] == ["session.Z", "session.A"]
        (root / "settings").mkdir()
        assert call(6, "inspect_provenance", symbol=symbol)["symbol_provenance"]["affected_by_changes"]
        assert call(7, "inspect_fact", symbol=symbol)["status"] == "unknown"
        (root / "settings").rmdir()
        with sqlite3.connect(db) as lock:
            lock.execute("BEGIN IMMEDIATE")
            send("tools/call", dict(name="inspect_fact", arguments=dict(symbol=symbol)), 8)
            time.sleep(.1)
            send("notifications/cancelled", dict(requestId=8, reason="test"))
            send("ping", {}, 9)
            reply = json.loads(proc.stdout.readline())
            if reply["id"] == 8:
                assert "error" in reply
                reply = receive(9)[0]
            assert reply["id"] == 9
        lock.close()
        assert call(10, "inspect_fact", symbol=symbol)["value"] == 33
        for seq, name, args in [(11, "bad"*3000, {}), (12, "inspect_fact", {"bad"*3000: 0})]:
            send("tools/call", dict(name=name, arguments=args), seq)
            message, length = receive(seq)
            assert "error" in message and length < 500
        # Replace the registered directory by a junction/symlink after startup.
        original = root.with_name("original")
        root.rename(original)
        outside = root.with_name("other")
        outside.mkdir()
        (outside/"session.py").write_text("TTL = 12345\n")
        if os.name == "nt":
            subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
                            "New-Item -ItemType Junction -Path $env:KIVE_LINK "
                            "-Target $env:KIVE_TARGET -ErrorAction Stop | Out-Null"],
                           env=dict(os.environ, KIVE_LINK=str(root), KIVE_TARGET=str(outside)), check=True)
        else:
            root.symlink_to(outside, target_is_directory=True)
        send("tools/call", dict(name="inspect_fact", arguments=dict(symbol=symbol)), 13)
        assert "error" in receive(13)[0]
        proc.stdin.close()
        assert proc.wait(timeout=15) == 0
        print("schemas, UTF-8 payload, ordered edges, conflict, cancellation, ping, error bounds, root substitution and EOF passed")


parser = argparse.ArgumentParser(description="Independent MCP wire-level checks.")
parser.add_argument("--bin-dir", type=Path, default=ROOT / "target" / "debug",
                    help="Directory containing kive-mcp (default: target/debug).")
opts, extra = parser.parse_known_args()
binary = opts.bin_dir.resolve() / EXE
if not binary.is_file():
    raise SystemExit(f"Missing binary: {binary}")

with tempfile.TemporaryDirectory(dir=ROOT/"target") as work:
    root = Path(work)/"src"
    root.mkdir()
    (root/"session.py").write_text("from settings import Z\nA = 3\nTTL = Z + A\n")
    (root/"settings.py").write_text("Z = 30\n")
    (root/"billing.py").write_text("def payment():\n    return 'café'\n", encoding="utf8")
    check(binary, extra, root, Path(work)/"db.sqlite")
