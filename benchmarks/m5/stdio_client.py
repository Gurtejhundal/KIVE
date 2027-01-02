"""Shared synchronous client for the offline KIVE benchmarks."""
from __future__ import annotations

import itertools
import json
import math
import subprocess as sp
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from pathlib import Path
from typing import Any


class KiveMcpSession:
    """Thin stdio JSON-RPC client around compiled `kive-mcp`."""

    def __init__(self, binary: Path, args: list[str], timeout_sec: float = 30.0) -> None:
        if not 0 < timeout_sec < math.inf:
            raise ValueError("expected a positive finite MCP timeout")
        self.timeout_sec = timeout_sec
        self.proc = sp.Popen(
            [str(binary), *args],
            stdin=sp.PIPE,
            stdout=sp.PIPE,
            stderr=sp.DEVNULL,
        )
        self._reader = ThreadPoolExecutor(max_workers=1)
        try:
            self._initialize()
        except BaseException:
            self.close(abort=True)
            raise

    def __enter__(self) -> KiveMcpSession:
        return self

    def __exit__(self, exc_type, *_):
        self.close(abort=exc_type is not None)

    def _initialize(self) -> None:
        self.ids = itertools.count(1)
        self._send(
            "initialize",
            {
                "protocolVersion": "2025-11-25",
                "capabilities": {},
                "clientInfo": {"name": "kive-benchmark", "version": "0.1.0"},
            },
            0,
        )
        msg, _ = self._recv(0)
        if msg["result"]["protocolVersion"] != "2025-11-25":
            raise RuntimeError("unexpected MCP protocol version")
        self.instructions_bytes = len(msg["result"].get("instructions", "").encode("utf-8"))
        self._send("notifications/initialized", {})
        list_msg, list_wire = self.request("tools/list", {})
        self.tools = list_msg["result"]["tools"]
        self.tools_schema_bytes = list_wire
        stripped = [
            {k: t[k] for k in ("name", "description", "inputSchema") if k in t}
            for t in self.tools
        ]
        self.model_facing_schema_bytes = len(
            json.dumps(stripped, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        )

    def _send(self, method: str, params: dict[str, Any], seq: int | None = None) -> None:
        payload: dict[str, Any] = {"jsonrpc": "2.0", "method": method, "params": params}
        if seq is not None:
            payload["id"] = seq
        assert self.proc.stdin is not None
        self.proc.stdin.write((json.dumps(payload) + "\n").encode("utf-8"))
        self.proc.stdin.flush()

    def _recv(self, seq: int | set[int]) -> tuple[dict[str, Any], int]:
        assert self.proc.stdout is not None
        try:
            line = self._reader.submit(self.proc.stdout.readline).result(timeout=self.timeout_sec)
        except TimeoutError as exc:
            self.close(abort=True)
            raise TimeoutError("MCP response timeout") from exc
        if not line:
            raise RuntimeError("kive-mcp closed stdout unexpectedly")
        msg = json.loads(line)
        if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0":
            raise RuntimeError("invalid JSON-RPC response")
        expected = seq if isinstance(seq, set) else {seq}
        if type(msg.get("id")) is not int or msg["id"] not in expected:
            raise RuntimeError("unexpected JSON-RPC response id")
        if "error" in msg:
            raise RuntimeError(f"MCP protocol error {msg['error'].get('code')}")
        if not isinstance(msg.get("result"), dict):
            raise RuntimeError("missing MCP result")
        return msg, len(line)

    def request(self, method: str, params: dict[str, Any]) -> tuple[dict[str, Any], int]:
        seq = next(self.ids)
        self._send(method, params, seq)
        return self._recv(seq)

    def pipeline(self, calls: list[tuple[str, dict]]) -> tuple[list[dict], float]:
        """Measure a small batch, accepting each response ID exactly once in any order."""
        pending = set()
        replies = []
        t0 = time.perf_counter_ns()
        for name, arguments in calls:
            seq = next(self.ids)
            pending.add(seq)
            self._send("tools/call", {"name": name, "arguments": arguments}, seq)
        while pending:
            msg, _ = self._recv(pending)
            pending.remove(msg["id"])
            replies.append(msg)
        return replies, (time.perf_counter_ns() - t0) / 1e6

    def call_tool(self, name: str, arguments: dict[str, Any]) -> tuple[dict[str, Any], int, int, float]:
        t0 = time.perf_counter_ns()
        msg, wire_bytes = self.request("tools/call", {"name": name, "arguments": arguments})
        elapsed_ms = (time.perf_counter_ns() - t0) / 1e6
        result = msg["result"]
        self.last_is_error = result.get("isError", False)
        if "structuredContent" in result and result["structuredContent"] is not None:
            body = result["structuredContent"]
            payload_bytes = len(json.dumps(body, separators=(",", ":"), ensure_ascii=False).encode("utf-8"))
        else:
            text = result["content"][0]["text"]
            body = json.loads(text)
            payload_bytes = len(text.encode("utf-8"))
        if not isinstance(body, dict) or not isinstance(body.get("status"), str):
            raise RuntimeError("missing MCP answer status")
        return body, wire_bytes, payload_bytes, elapsed_ms

    def close(self, abort: bool = False) -> None:
        if self.proc.stdout is None or self.proc.stdout.closed:
            return
        try:
            if abort:
                self.proc.kill()
            if self.proc.stdin is not None:
                with suppress(BrokenPipeError):
                    self.proc.stdin.close()
            try:
                rc = self.proc.wait(timeout=self.timeout_sec)
            except sp.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
                raise
            if rc and not abort:
                raise RuntimeError(f"kive-mcp exited with status {rc}")
        finally:
            self._reader.shutdown()
            self.proc.stdout.close()
