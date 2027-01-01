"""Provider-independent adapters for offline M5 harness validation.

IMPORTANT: MockDeterministicAdapter simulates tool-calling orchestration only.
All provider token counts and inference costs remain None (null in JSONL).
"""

from __future__ import annotations

import ast
import itertools
import json
import os
import subprocess as sp
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from blake3 import blake3

EXE_SUFFIX = ".exe" if os.name == "nt" else ""


@dataclass
class AdapterOutcome:
    status: str  # verified | source | provenance | unknown | ambiguous | error
    value: int | None = None
    evidence: list[dict[str, Any]] = field(default_factory=list)
    tool_calls: dict[str, int] = field(default_factory=dict)
    tool_definition_bytes: int = 0  # Layer 1: raw tools/list wire bytes
    model_facing_tool_def_bytes: int = 0  # Layer 2: name+description+inputSchema (no outputSchema)
    tool_response_bytes: int = 0  # Layer 1: raw tools/call wire bytes
    model_facing_tool_resp_bytes: int = 0  # Layer 2: single JSON response payload bytes
    source_bytes_read: int | None = 0  # None when omitted by --compact / --minimal
    fallback_reads: int = 0
    parses: int | None = 0  # None when omitted by --compact / --minimal
    reused_facts: int | None = 0  # None when omitted by --compact / --minimal
    verification_ms: float | None = None
    local_compute_ms: float = 0.0
    raw_response: dict[str, Any] = field(default_factory=dict)
    # Provider-dependent metrics MUST remain None in offline mock mode:
    input_tokens: int | None = None
    cached_input_tokens: int | None = None
    uncached_input_tokens: int | None = None
    output_tokens: int | None = None
    inference_cost_usd: float | None = None
    token_measurement_status: str = "unavailable_mock_adapter"


class ModelAdapter(ABC):
    @abstractmethod
    def run_task(self, agent_task: dict[str, Any], arm_ctx: ArmContext) -> AdapterOutcome:
        raise NotImplementedError


class KiveMcpSession:
    """Thin stdio JSON-RPC client around compiled `kive-mcp`."""

    def __init__(self, binary: Path, args: list[str], timeout_sec: float) -> None:
        self.timeout_sec = timeout_sec
        self.proc = sp.Popen(
            [str(binary), *args],
            stdin=sp.PIPE,
            stdout=sp.PIPE,
            stderr=sp.PIPE,
        )
        self.ids = itertools.count(1)
        self._send(
            "initialize",
            {
                "protocolVersion": "2025-11-25",
                "capabilities": {},
                "clientInfo": {"name": "kive-m5-offline", "version": "0.1.0"},
            },
            0,
        )
        msg, _ = self._recv(0)
        assert msg["result"]["protocolVersion"] == "2025-11-25", msg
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

    def _recv(self, seq: int) -> tuple[dict[str, Any], int]:
        assert self.proc.stdout is not None
        line = self.proc.stdout.readline()
        if not line:
            stderr = self.proc.stderr.read().decode("utf-8", errors="replace") if self.proc.stderr else ""
            raise RuntimeError(f"kive-mcp exited unexpectedly: {stderr}")
        msg = json.loads(line)
        assert msg["id"] == seq, msg
        return msg, len(line)

    def request(self, method: str, params: dict[str, Any]) -> tuple[dict[str, Any], int]:
        seq = next(self.ids)
        self._send(method, params, seq)
        return self._recv(seq)

    def call_tool(self, name: str, arguments: dict[str, Any]) -> tuple[dict[str, Any], int, int, float]:
        t0 = time.perf_counter_ns()
        msg, wire_bytes = self.request("tools/call", {"name": name, "arguments": arguments})
        elapsed_ms = (time.perf_counter_ns() - t0) / 1e6
        if "error" in msg:
            err_body = {"status": "unknown", "reason": msg["error"].get("message", "protocol error")}
            return err_body, wire_bytes, len(json.dumps(err_body, separators=(",", ":")).encode("utf-8")), elapsed_ms
        result = msg["result"]
        if "structuredContent" in result and result["structuredContent"] is not None:
            body = result["structuredContent"]
            payload_bytes = len(json.dumps(body, separators=(",", ":"), ensure_ascii=False).encode("utf-8"))
        else:
            text = result["content"][0]["text"]
            body = json.loads(text)
            payload_bytes = len(text.encode("utf-8"))
        return body, wire_bytes, payload_bytes, elapsed_ms

    def close(self) -> None:
        if self.proc.stdin is not None:
            self.proc.stdin.close()
        rc = self.proc.wait(timeout=self.timeout_sec)
        if self.proc.stdout is not None:
            self.proc.stdout.close()
        if self.proc.stderr is not None:
            self.proc.stderr.close()
        if rc != 0:
            raise RuntimeError(f"kive-mcp exited with status {rc}")


NATIVE_TOOL_SCHEMA = [
    {
        "name": "search_files",
        "description": "Search workspace Python files for an identifier substring.",
        "inputSchema": {"type": "object", "required": ["query"], "properties": {"query": {"type": "string"}}},
    },
    {
        "name": "read_file",
        "description": "Read a UTF-8 Python file from the workspace root.",
        "inputSchema": {"type": "object", "required": ["path"], "properties": {"path": {"type": "string"}}},
    },
]


def _native_schema_bytes() -> int:
    return len(json.dumps(NATIVE_TOOL_SCHEMA, separators=(",", ":")).encode("utf-8"))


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


def _span_evidence(path: Path, raw: bytes, digest: str, node: ast.stmt, symbol: str, role: str) -> dict[str, Any]:
    lines = raw.splitlines(keepends=True)
    start_line = node.lineno
    end_line = node.end_lineno or node.lineno
    start_byte = sum(len(lines[i]) for i in range(start_line - 1)) + node.col_offset
    end_byte = sum(len(lines[i]) for i in range(end_line - 1)) + (node.end_col_offset or 0)
    return {
        "symbol": symbol,
        "role": role,
        "relative_path": path.name,
        "line": start_line,
        "end_line": end_line,
        "start_byte": start_byte,
        "end_byte": end_byte,
        "digest": digest,
        "source": raw[start_byte:end_byte].decode("utf-8"),
    }


def _run_native_or_cached(
    root: Path,
    agent_task: dict[str, Any],
    file_cache: dict[str, tuple[str, bytes, ast.Module]] | None,
) -> AdapterOutcome:
    t0 = time.perf_counter_ns()
    native_bytes = _native_schema_bytes()
    out = AdapterOutcome(
        status="unknown",
        tool_definition_bytes=native_bytes,
        model_facing_tool_def_bytes=native_bytes,
    )
    tool_kind = agent_task["tool_kind"]
    target = agent_task["target"]
    # Per-query in-context AST memoization so naive Arm A does not artificially
    # re-read/re-parse the exact same file 256 times inside one expression query.
    query_asts: dict[str, tuple[bytes, str, ast.Module]] = {}

    def read_mod(name: str) -> tuple[bytes, str, ast.Module]:
        if name in query_asts:
            return query_asts[name]
        p = root / f"{name}.py"
        if not p.is_file():
            raise FileNotFoundError(name)
        raw = p.read_bytes()
        out.source_bytes_read = (out.source_bytes_read or 0) + len(raw)
        out.tool_calls["read_file"] = out.tool_calls.get("read_file", 0) + 1
        digest = blake3(raw).hexdigest()
        if file_cache is not None and name in file_cache and file_cache[name][0] == digest:
            out.reused_facts = (out.reused_facts or 0) + 1
            res = (raw, digest, file_cache[name][2])
            query_asts[name] = res
            return res
        tree = ast.parse(raw.decode("utf-8"), filename=f"{name}.py")
        out.parses = (out.parses or 0) + 1
        if file_cache is not None:
            file_cache[name] = (digest, raw, tree)
        res = (raw, digest, tree)
        query_asts[name] = res
        return res

    try:
        if tool_kind == "find_source":
            depth = int(agent_task.get("depth", 0))
            out.tool_calls["search_files"] = 1
            hits = []
            for p in sorted(root.glob("*.py")):
                raw = p.read_bytes()
                out.source_bytes_read += len(raw)
                text = raw.decode("utf-8")
                if target.lower() in text.lower():
                    tree = ast.parse(text)
                    out.parses += 1
                    for stmt in tree.body:
                        if isinstance(stmt, (ast.FunctionDef, ast.ClassDef)) and target.lower() in stmt.name.lower():
                            hits.append((f"{p.stem}.{stmt.name}", p, raw, blake3(raw).hexdigest(), stmt, tree))
            if len(hits) == 1:
                sym, p, raw, dig, stmt, tree = hits[0]
                out.status = "source"
                out.evidence = [_span_evidence(p, raw, dig, stmt, sym, "target")]
                if depth >= 1 and isinstance(stmt, ast.FunctionDef):
                    imported: dict[str, tuple[str, str]] = {}
                    for top in tree.body:
                        if isinstance(top, ast.ImportFrom) and top.level == 0 and top.module:
                            for alias in top.names:
                                if alias.name != "*":
                                    imported[alias.asname or alias.name] = (top.module, alias.name)
                    seen_callees: set[tuple[str, str]] = set()
                    for node in ast.walk(stmt):
                        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                            target_imp = imported.get(node.func.id)
                            if target_imp and target_imp not in seen_callees:
                                seen_callees.add(target_imp)
                                mod_name, fn_name = target_imp
                                try:
                                    c_raw, c_dig, c_tree = read_mod(mod_name)
                                    for c_stmt in c_tree.body:
                                        if isinstance(c_stmt, (ast.FunctionDef, ast.ClassDef)) and c_stmt.name == fn_name:
                                            out.evidence.append(
                                                _span_evidence(
                                                    root / f"{mod_name}.py",
                                                    c_raw,
                                                    c_dig,
                                                    c_stmt,
                                                    f"{mod_name}.{fn_name}",
                                                    "call_hint",
                                                )
                                            )
                                            break
                                except FileNotFoundError:
                                    pass
            elif len(hits) > 1:
                out.status = "ambiguous"
            else:
                out.status = "unknown"
        elif tool_kind == "inspect_provenance":
            out.status = "unknown"  # Native file tools do not provide cache/edge provenance.
        elif tool_kind == "inspect_fact":
            mod_name, sym_name = target.split(".", 1)
            visiting: set[str] = set()
            evidence: list[dict[str, Any]] = []

            def resolve(mod: str, name: str, before_line: int = 10**9) -> int:
                key = f"{mod}.{name}"
                if key in visiting:
                    raise ValueError("cycle")
                visiting.add(key)
                raw, dig, tree = read_mod(mod)
                _check_static_module(tree)
                matches = []
                for stmt in tree.body:
                    if isinstance(stmt, ast.ImportFrom):
                        alias = stmt.names[0].asname or stmt.names[0].name
                        if alias == name:
                            matches.append(stmt)
                    elif isinstance(stmt, ast.Assign):
                        if stmt.targets[0].id == name:
                            matches.append(stmt)
                if len(matches) != 1:
                    raise ValueError("missing or ambiguous binding")
                stmt = matches[0]
                if stmt.lineno >= before_line:
                    raise ValueError("forward reference")
                if isinstance(stmt, ast.ImportFrom):
                    val = resolve(stmt.module, stmt.names[0].name)
                    evidence.append(_span_evidence(root / f"{mod}.py", raw, dig, stmt, key, "import"))
                else:
                    env: dict[str, int] = {}
                    for dep in ast.walk(stmt.value):
                        if isinstance(dep, ast.Name) and dep.id not in env:
                            env[dep.id] = resolve(mod, dep.id, stmt.lineno)
                    val = _eval_ast_int(stmt.value, env)
                    if not (-(2**63) <= val < 2**63):
                        raise ValueError("overflow")
                    evidence.append(_span_evidence(root / f"{mod}.py", raw, dig, stmt, key, "assignment"))
                visiting.remove(key)
                return val

            val = resolve(mod_name, sym_name)
            out.status = "verified"
            out.value = val
            out.evidence = evidence
    except Exception:
        out.status = "unknown"
        out.value = None
        out.evidence = []

    out.raw_response = {"status": out.status, "value": out.value, "evidence": out.evidence}
    resp_bytes = len(json.dumps(out.raw_response, separators=(",", ":")).encode("utf-8"))
    out.tool_response_bytes = resp_bytes
    out.model_facing_tool_resp_bytes = resp_bytes
    out.local_compute_ms = (time.perf_counter_ns() - t0) / 1e6
    return out


@dataclass
class ArmContext:
    arm: str
    root: Path
    mcp: KiveMcpSession | None = None
    file_cache: dict[str, tuple[str, bytes, ast.Module]] | None = None


class MockDeterministicAdapter(ModelAdapter):
    """Deterministic adapter mapping prompts directly to the arm's available tools."""

    def run_task(self, agent_task: dict[str, Any], arm_ctx: ArmContext) -> AdapterOutcome:
        if arm_ctx.mcp is None:
            return _run_native_or_cached(arm_ctx.root, agent_task, arm_ctx.file_cache)

        tool_kind = agent_task["tool_kind"]
        target = agent_task["target"]
        native_bytes = _native_schema_bytes()

        if arm_ctx.arm == "F_kive_minimal_tiered":
            if tool_kind == "find_source":
                body, wire_bytes, payload_bytes, elapsed_ms = arm_ctx.mcp.call_tool(
                    "kive", {"op": "s", "q": target, "d": agent_task["depth"]}
                )
                calls = {"kive": 1}
            elif tool_kind == "inspect_provenance":
                body, wire_bytes, payload_bytes, elapsed_ms = arm_ctx.mcp.call_tool(
                    "kive", {"op": "p", "q": target}
                )
                calls = {"kive": 1}
            else:
                body, wire_bytes, payload_bytes, elapsed_ms = arm_ctx.mcp.call_tool(
                    "kive", {"op": "f", "q": target}
                )
                calls = {"kive": 1}
                if body.get("status") == "verified" and "ref" in body:
                    ev_body, ev_wire, ev_payload, ev_ms = arm_ctx.mcp.call_tool(
                        "kive", {"op": "e", "q": body["ref"]}
                    )
                    wire_bytes += ev_wire
                    payload_bytes += ev_payload
                    elapsed_ms += ev_ms
                    calls["kive"] += 1
                    body = {
                        "status": body["status"],
                        "value": body["value"],
                        "ref": body["ref"],
                        "evidence": ev_body.get("evidence", []),
                    }
            return AdapterOutcome(
                status=body.get("status", "unknown"),
                value=body.get("value"),
                evidence=body.get("evidence", body.get("excerpts", [])),
                tool_calls=calls,
                tool_definition_bytes=arm_ctx.mcp.tools_schema_bytes + native_bytes,
                model_facing_tool_def_bytes=arm_ctx.mcp.model_facing_schema_bytes + native_bytes,
                tool_response_bytes=wire_bytes,
                model_facing_tool_resp_bytes=payload_bytes,
                source_bytes_read=None,
                fallback_reads=0,
                parses=None,
                reused_facts=None,
                verification_ms=elapsed_ms,
                local_compute_ms=elapsed_ms,
                raw_response=body,
            )

        if tool_kind == "find_source":
            args = {"query": target, "depth": agent_task["depth"]}
        elif tool_kind == "inspect_fact":
            args = {"symbol": target}
        else:
            args = {"symbol": target}

        body, wire_bytes, payload_bytes, elapsed_ms = arm_ctx.mcp.call_tool(tool_kind, args)
        diag = body.get("diagnostics", {})
        stats = diag.get("stats") if isinstance(diag, dict) else None
        has_stats = isinstance(stats, dict)
        io = stats.get("io", {}) if has_stats else None
        return AdapterOutcome(
            status=body.get("status", "unknown"),
            value=body.get("value"),
            evidence=body.get("evidence", body.get("excerpts", [])),
            tool_calls={tool_kind: 1},
            tool_definition_bytes=arm_ctx.mcp.tools_schema_bytes + native_bytes,
            model_facing_tool_def_bytes=arm_ctx.mcp.model_facing_schema_bytes + native_bytes,
            tool_response_bytes=wire_bytes,
            model_facing_tool_resp_bytes=payload_bytes,
            source_bytes_read=int(io.get("source_bytes", 0)) if isinstance(io, dict) and io else None,
            fallback_reads=0,
            parses=int(stats.get("parses", 0)) if has_stats else None,
            reused_facts=int(stats.get("reused_facts", 0)) if has_stats else None,
            verification_ms=elapsed_ms,
            local_compute_ms=elapsed_ms,
            raw_response=body,
        )
