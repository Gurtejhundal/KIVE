"""Resumable, budget-capped local Ollama M5.1 real AI-agent benchmark runner.

Strictly local loopback (127.0.0.1:11439, OLLAMA_NO_CLOUD=1). Never downloads
weights, never calls paid APIs, never executes target Python code, never
overwrites historical runs under `.cache/` or `docs/benchmarks/`.
"""

from __future__ import annotations

import argparse
import ast
import contextlib
import csv
import hashlib
import json
import os
import platform
import random
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from blake3 import blake3

THIS_DIR = Path(__file__).resolve().parent
REPO_ROOT = THIS_DIR.parents[1]
sys.path.insert(0, str(REPO_ROOT / "benchmarks" / "m5"))
sys.path.insert(0, str(THIS_DIR))

from stdio_client import KiveMcpSession
import tasks as task_mod
import workloads as wl

verify_evidence = wl.verify_evidence

OLLAMA_BASE = REPO_ROOT / "target" / "ollama-local"
OLLAMA_HOST = "127.0.0.1:11439"
MODEL_NAME = "qwen2.5-coder:1.5b"
EXPECTED_DIGEST = "d7372fd828518a4d38b1eb196c673c31a85f2ed302b3d1e406c4c2d1b64a0668"
EXE_SUFFIX = ".exe" if os.name == "nt" else ""
DEFAULT_BINARY = REPO_ROOT / "target" / "release" / f"kive-mcp{EXE_SUFFIX}"

_http = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _api(route: str, body: dict[str, Any] | None = None, timeout: float = 120.0) -> dict[str, Any]:
    req = urllib.request.Request(
        f"http://{OLLAMA_HOST}/api/{route}",
        data=None if body is None else json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    with _http.open(req, timeout=timeout) as resp:
        return json.load(resp)


@contextmanager
def local_ollama_server():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 11439))
    env = {k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR", "PATH", "TEMP", "TMP") if k in os.environ}
    env.update({k: str(OLLAMA_BASE) for k in ("HOME", "USERPROFILE", "LOCALAPPDATA", "APPDATA")})
    env.update(
        OLLAMA_HOST=OLLAMA_HOST,
        OLLAMA_NO_CLOUD="1",
        OLLAMA_MODELS=str(OLLAMA_BASE / "models"),
        OLLAMA_NUM_PARALLEL="1",
        OLLAMA_KEEP_ALIVE="60s",
    )
    log_path = OLLAMA_BASE / "m51_session.log"
    with log_path.open("w", encoding="utf-8") as log, subprocess.Popen(
        [str(OLLAMA_BASE / "ollama.exe"), "serve"],
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        env=env,
        cwd=OLLAMA_BASE,
        stdout=log,
        stderr=log,
    ) as proc:
        try:
            for _ in range(80):
                if proc.poll() is not None:
                    raise RuntimeError("local Ollama exited unexpectedly")
                try:
                    ver = _api("version", timeout=5)
                    print(f"Ollama local server ready: {ver}", flush=True)
                    break
                except OSError:
                    time.sleep(0.25)
            else:
                raise TimeoutError("timed out waiting for local Ollama server")
            yield
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()


class BudgetLedger:
    """Persistent call and wall-clock budget ledger across restarts."""

    def __init__(self, path: Path, max_calls: int, max_minutes: float, prior_repro_calls: int = 0) -> None:
        self.path = path
        self.max_calls = max_calls
        self.max_minutes = max_minutes
        if path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
            self.calls_used = int(data["calls_used"])
            self.lifecycle_calls = int(data.get("lifecycle_calls", 0))
            self.prior_repro_calls = int(data.get("prior_repro_calls", prior_repro_calls))
            self.elapsed_sec = float(data.get("elapsed_sec", 0.0))
        else:
            self.calls_used = prior_repro_calls
            self.lifecycle_calls = 0
            self.prior_repro_calls = prior_repro_calls
            self.elapsed_sec = 0.0
            self.save()
        self._session_start = time.monotonic()
        self._base_elapsed = self.elapsed_sec

    def remaining_calls(self) -> int:
        return self.max_calls - self.calls_used

    def total_elapsed_sec(self) -> float:
        return self._base_elapsed + (time.monotonic() - self._session_start)

    def can_call(self) -> bool:
        return self.calls_used < self.max_calls and self.total_elapsed_sec() < self.max_minutes * 60.0

    def record_chat_call(self) -> None:
        if not self.can_call():
            raise RuntimeError("M5.1 budget exhausted")
        self.calls_used += 1
        self.elapsed_sec = self.total_elapsed_sec()
        self.save()

    def record_lifecycle(self) -> None:
        self.lifecycle_calls += 1
        self.elapsed_sec = self.total_elapsed_sec()
        self.save()

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            json.dumps(
                {
                    "max_calls": self.max_calls,
                    "max_minutes": self.max_minutes,
                    "prior_repro_calls": self.prior_repro_calls,
                    "calls_used": self.calls_used,
                    "pilot_calls": self.calls_used - self.prior_repro_calls,
                    "lifecycle_calls": self.lifecycle_calls,
                    "elapsed_sec": round(self.elapsed_sec, 3),
                },
                indent=2,
            ),
            encoding="utf-8",
        )


def mcp_args_for(arm: str, root: Path, db: Path, large_workspace: bool, budget: int = 32768) -> list[str] | None:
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


def _search_files(root: Path, query: str) -> tuple[dict[str, Any], int]:
    q = query.strip().lower()
    if not q:
        return {"paths": [], "error": "empty query"}, 0
    hits: list[str] = []
    source_bytes = 0
    for p in sorted(root.glob("*.py")):
        raw = p.read_bytes()
        source_bytes += len(raw)
        if q in raw.decode("utf-8", errors="ignore").lower():
            hits.append(p.name)
    if not hits:
        return {"paths": [], "hint": "no substring match; try a single keyword"}, source_bytes
    return {"paths": hits}, source_bytes


def _read_file_tool(
    root: Path,
    rel_name: str,
    file_cache: dict[str, tuple[str, dict[str, Any]]] | None,
) -> tuple[dict[str, Any], int, int, int, int, int]:
    """Return (payload, reads, source_bytes, cache_hits, parses, ast_check)."""
    name = Path(rel_name).name
    p = root / name
    if not rel_name or name != rel_name or not p.is_file():
        if file_cache is not None:
            file_cache.pop(name, None)
        return {"error": f"missing file: {name}"}, 0, 0, 0, 0, 0
    raw = p.read_bytes()
    fp = blake3(raw).hexdigest()
    if file_cache is not None and name in file_cache and file_cache[name][0] == fp:
        return file_cache[name][1], 1, len(raw), 1, 0, 0
    text = raw.decode("utf-8")
    parses = 0
    try:
        ast.parse(text, filename=name)
        parses = 1
    except SyntaxError:
        pass
    payload = {"path": name, "source": text}
    if file_cache is not None:
        file_cache[name] = (fp, payload)
    return payload, 1, len(raw), 0, parses, 0


def _build_system_prompt(arm: str, task_view: dict[str, Any]) -> str:
    base = (
        "Answer the Python codebase question using the available tools and current source files only. "
        "Follow imports across files. Do not guess before inspecting source or verification output. "
        "For every tool call, set value to null. When done, choose action=answer with the exact integer value, "
        "or value=null if a required file is missing, unknown, or cannot be determined statically. "
    )
    if arm in ("A_native", "B_file_cache"):
        tool_clause = (
            "Tools: search_files (arg=keyword), read_file (arg=filename.py). "
            "Read every file needed to trace imports before answering."
        )
    elif arm in ("C_kive_fresh", "D_kive_persistent", "E_kive_memory"):
        tool_clause = (
            "Tools: find_source (arg=keyword), inspect_fact (arg=module.SYMBOL), "
            "search_files (arg=keyword), read_file (arg=filename.py). "
            "Prefer inspect_fact when you know module.SYMBOL; use find_source if you need to discover it."
        )
    elif arm in ("F_kive_minimal_tiered", "G_kive_minimal_inline"):
        tool_clause = (
            "Tools: kive_find (arg=keyword), kive_fact (arg=module.SYMBOL, returns value+evidence), "
            "search_files (arg=keyword), read_file (arg=filename.py). "
            "Prefer kive_fact when you know module.SYMBOL; use kive_find if you need to discover it."
        )
    elif arm == "H_kive_minimal_progressive":
        tool_clause = (
            "Tools: kive_find (arg=keyword), kive_fact (arg=module.SYMBOL, returns value+ref), "
            "kive_evidence (arg=ref from kive_fact), search_files (arg=keyword), read_file (arg=filename.py). "
            "After kive_fact returns verified with a ref, call kive_evidence with that ref to verify the source evidence before answering."
        )
    else:
        raise ValueError(f"unknown arm: {arm}")
    hint = (
        f" Known target symbol: {task_view['known_target']}."
        if task_view["known_target"]
        else " First search using a single relevant keyword (no module/symbol name is given)."
    )
    return base + tool_clause + hint


def _allowed_actions(arm: str, turn_idx: int, has_ref: bool) -> list[str]:
    if arm in ("A_native", "B_file_cache"):
        acts = ["search_files", "read_file"]
    elif arm in ("C_kive_fresh", "D_kive_persistent", "E_kive_memory"):
        acts = ["find_source", "inspect_fact", "search_files", "read_file"]
    elif arm in ("F_kive_minimal_tiered", "G_kive_minimal_inline"):
        acts = ["kive_find", "kive_fact", "search_files", "read_file"]
    elif arm == "H_kive_minimal_progressive":
        acts = ["kive_find", "kive_fact"] + (["kive_evidence"] if has_ref else []) + ["search_files", "read_file"]
    else:
        raise ValueError(f"unknown arm: {arm}")
    if turn_idx > 0:
        acts.append("answer")
    return acts


def _run_task(
    ledger: BudgetLedger,
    options: dict[str, Any],
    arm: str,
    root: Path,
    mcp: KiveMcpSession | None,
    file_cache: dict[str, tuple[str, dict[str, Any]]] | None,
    task: task_mod.PilotTask,
) -> dict[str, Any]:
    task_view = task.to_agent_view()
    system = _build_system_prompt(arm, task_view)
    messages: list[dict[str, str]] = [
        {"role": "system", "content": system},
        {"role": "user", "content": task_view["prompt"]},
    ]
    trace: list[dict[str, Any]] = []
    seen_files: set[str] = set()
    latest_kive_verified = False
    latest_kive_unknown = False
    latest_kive_value: int | None = None
    latest_kive_evidence: list[dict[str, Any]] = []
    latest_ref: str | None = None
    evidence_fetched = False

    # Metrics accumulators
    prompt_tokens = 0
    gen_tokens = 0
    prompt_eval_ns = 0
    eval_ns = 0
    load_ns = 0
    total_model_ns = 0
    model_calls = 0
    tool_calls_count: dict[str, int] = {}
    tool_arg_bytes = 0
    tool_resp_bytes = 0
    mcp_wire_bytes = 0
    evidence_bytes = 0
    history_bytes_cum = 0
    ollama_schema_bytes_first = 0
    fallback_reads = 0
    tool_errors = 0
    protocol_errors = 0
    context_overflow = False
    arith_error = False

    source_reads_sum: int | None = 0 if arm in ("A_native", "B_file_cache", "C_kive_fresh", "D_kive_persistent", "E_kive_memory") else None
    source_bytes_sum: int | None = 0 if source_reads_sum is not None else None
    metadata_ops_sum: int | None = 0 if arm in ("C_kive_fresh", "D_kive_persistent", "E_kive_memory") else None
    parses_sum: int | None = 0 if source_reads_sum is not None else None
    reused_sum: int | None = 0 if arm in ("B_file_cache", "C_kive_fresh", "D_kive_persistent", "E_kive_memory") else None
    arith_ops_sum: int | None = 0 if arm in ("C_kive_fresh", "D_kive_persistent", "E_kive_memory") else None
    cache_hits_file = 0

    t_start = time.perf_counter()
    final_value: int | None = None
    answered = False
    error_msg: str | None = None

    try:
        for turn_idx in range(task.max_turns):
            allowed = _allowed_actions(arm, turn_idx, latest_ref is not None)
            schema = {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": allowed},
                    "arg": {"type": ["string", "null"]},
                    "value": {"type": ["integer", "null"]},
                },
                "required": ["action", "arg", "value"],
                "additionalProperties": False,
            }
            schema_bytes = len(json.dumps(schema, separators=(",", ":")).encode("utf-8"))
            if turn_idx == 0:
                ollama_schema_bytes_first = schema_bytes
            history_bytes_cum += len(json.dumps(messages, separators=(",", ":")).encode("utf-8"))

            ledger.record_chat_call()
            r = _api(
                "chat",
                {
                    "model": MODEL_NAME,
                    "stream": False,
                    "messages": messages,
                    "format": schema,
                    "options": options,
                },
            )
            model_calls += 1
            p_cnt = int(r.get("prompt_eval_count") or 0)
            g_cnt = int(r.get("eval_count") or 0)
            prompt_tokens += p_cnt
            gen_tokens += g_cnt
            prompt_eval_ns += int(r.get("prompt_eval_duration") or 0)
            eval_ns += int(r.get("eval_duration") or 0)
            load_ns += int(r.get("load_duration") or 0)
            total_model_ns += int(r.get("total_duration") or 0)
            if p_cnt >= int(options["num_ctx"]) or r.get("done_reason") != "stop":
                context_overflow = p_cnt >= int(options["num_ctx"])
                raise RuntimeError(f"incomplete_or_overflow: done_reason={r.get('done_reason')}, prompt_eval_count={p_cnt}")

            raw_content = r["message"]["content"]
            choice = json.loads(raw_content)
            action = choice.get("action")
            arg = choice.get("arg")
            val = choice.get("value")
            if action not in allowed:
                protocol_errors += 1
                raise ValueError(f"disallowed action: {action}")

            step_rec: dict[str, Any] = {
                "turn": turn_idx,
                "raw_choice": choice,
                "prompt_eval_count": p_cnt,
                "eval_count": g_cnt,
                "prompt_eval_duration_ns": r.get("prompt_eval_duration"),
                "eval_duration_ns": r.get("eval_duration"),
                "load_duration_ns": r.get("load_duration"),
                "total_duration_ns": r.get("total_duration"),
                "done_reason": r.get("done_reason"),
            }

            if action == "answer":
                final_value = val
                answered = True
                trace.append(step_rec)
                break

            # Consistent premature-guess scrubbing across ALL arms (raw_choice preserved above).
            messages.append({
                "role": "assistant",
                "content": json.dumps({"action": action, "arg": arg, "value": None}, separators=(",", ":")),
            })
            tool_calls_count[action] = tool_calls_count.get(action, 0) + 1
            arg_str = "" if arg is None else str(arg)
            tool_arg_bytes += len(json.dumps({"arg": arg_str}, separators=(",", ":")).encode("utf-8"))

            # Execute allowlisted tool
            if action == "search_files":
                if mcp is not None:
                    fallback_reads += 1
                data, sb = _search_files(root, arg_str)
                if source_bytes_sum is not None:
                    source_bytes_sum += sb
                if "error" in data:
                    tool_errors += 1
            elif action == "read_file":
                if mcp is not None:
                    fallback_reads += 1
                # Strip accidental leading ./ if emitted
                clean_arg = arg_str.lstrip("./\\")
                data, rds, sb, hits, prs, _ = _read_file_tool(root, clean_arg, file_cache)
                seen_files.add(Path(clean_arg).name)
                cache_hits_file += hits
                if source_reads_sum is not None:
                    source_reads_sum += rds
                if source_bytes_sum is not None:
                    source_bytes_sum += sb
                if parses_sum is not None:
                    parses_sum += prs
                if reused_sum is not None and arm == "B_file_cache":
                    reused_sum += hits
                if "error" in data:
                    tool_errors += 1
            elif action == "find_source" and mcp is not None:
                data, wb, pb, _ = mcp.call_tool("find_source", {"query": arg_str, "depth": 1})
                mcp_wire_bytes += wb
                diag = data.get("diagnostics", {})
                stats = diag.get("stats") if isinstance(diag, dict) else None
                if isinstance(stats, dict):
                    io = stats.get("io", {})
                    if source_reads_sum is not None:
                        source_reads_sum += int(io.get("opens", 0))
                    if source_bytes_sum is not None:
                        source_bytes_sum += int(io.get("source_bytes", 0))
                    if metadata_ops_sum is not None:
                        metadata_ops_sum += int(io.get("metadata", 0))
                    if parses_sum is not None:
                        parses_sum += int(stats.get("parses", 0))
            elif action == "inspect_fact" and mcp is not None:
                data, wb, pb, _ = mcp.call_tool("inspect_fact", {"symbol": arg_str})
                mcp_wire_bytes += wb
                diag = data.get("diagnostics", {})
                stats = diag.get("stats") if isinstance(diag, dict) else None
                if isinstance(stats, dict):
                    io = stats.get("io", {})
                    if source_reads_sum is not None:
                        source_reads_sum += int(io.get("opens", 0))
                    if source_bytes_sum is not None:
                        source_bytes_sum += int(io.get("source_bytes", 0))
                    if metadata_ops_sum is not None:
                        metadata_ops_sum += int(io.get("metadata", 0))
                    if parses_sum is not None:
                        parses_sum += int(stats.get("parses", 0))
                    if reused_sum is not None:
                        reused_sum += int(stats.get("reused_facts", 0))
                    if arith_ops_sum is not None:
                        arith_ops_sum += int(stats.get("arithmetic", 0))
                if data.get("status") == "verified":
                    latest_kive_verified = True
                    latest_kive_unknown = False
                    latest_kive_value = data.get("value")
                    latest_kive_evidence = data.get("evidence", [])
                    evidence_fetched = True
                    evidence_bytes += len(json.dumps(latest_kive_evidence, separators=(",", ":")).encode("utf-8"))
                elif data.get("status") == "unknown":
                    latest_kive_verified = False
                    latest_kive_unknown = True
                    latest_kive_value = None
                    latest_kive_evidence = []
                    evidence_fetched = True
                else:
                    tool_errors += 1
            elif action == "kive_find" and mcp is not None:
                data, wb, pb, _ = mcp.call_tool("kive", {"op": "s", "q": arg_str, "d": 1})
                mcp_wire_bytes += wb
            elif action == "kive_fact" and mcp is not None:
                inline_ev = arm in ("F_kive_minimal_tiered", "G_kive_minimal_inline")
                payload_args = {"op": "f", "q": arg_str, **({"e": True} if inline_ev else {})}
                data, wb, pb, _ = mcp.call_tool("kive", payload_args)
                mcp_wire_bytes += wb
                if data.get("status") == "verified":
                    latest_kive_verified = True
                    latest_kive_unknown = False
                    latest_kive_value = data.get("value")
                    latest_ref = data.get("ref")
                    if inline_ev:
                        latest_kive_evidence = data.get("evidence", [])
                        evidence_fetched = True
                        evidence_bytes += len(json.dumps(latest_kive_evidence, separators=(",", ":")).encode("utf-8"))
                elif data.get("status") == "unknown":
                    latest_kive_verified = False
                    latest_kive_unknown = True
                    latest_kive_value = None
                    latest_kive_evidence = []
                    latest_ref = None
                    evidence_fetched = True
                else:
                    tool_errors += 1
            elif action == "kive_evidence" and mcp is not None:
                ref_q = arg_str if arg_str.startswith("k") else (latest_ref or arg_str)
                data, wb, pb, _ = mcp.call_tool("kive", {"op": "e", "q": ref_q})
                mcp_wire_bytes += wb
                if data.get("status") == "evidence" and data.get("value") == latest_kive_value:
                    latest_kive_evidence = data.get("evidence", [])
                    evidence_fetched = True
                    evidence_bytes += len(json.dumps(latest_kive_evidence, separators=(",", ":")).encode("utf-8"))
                else:
                    latest_kive_verified = False
                    latest_kive_unknown = True
                    latest_kive_evidence = []
                    tool_errors += 1
            else:
                protocol_errors += 1
                raise ValueError(f"unexpected tool action {action}")

            resp_text = json.dumps(data, separators=(",", ":"), ensure_ascii=False)
            tool_resp_bytes += len(resp_text.encode("utf-8"))
            step_rec["tool_action"] = action
            step_rec["tool_arg"] = arg_str
            step_rec["tool_result_bytes"] = len(resp_text.encode("utf-8"))
            step_rec["tool_status"] = data.get("status") if isinstance(data, dict) else None
            trace.append(step_rec)
            messages.append({"role": "user", "content": f"Tool result ({action}): {resp_text}"})

        if not answered:
            error_msg = "turn_limit_exceeded"
    except Exception as exc:
        error_msg = repr(exc)

    wall_ms = (time.perf_counter() - t_start) * 1000.0
    history_bytes_final = len(json.dumps(messages, separators=(",", ":")).encode("utf-8"))

    # Independent oracle evaluation (strictly after model completes!)
    if task.expected_status == "unknown":
        value_correct = answered and final_value is None
        if mcp is not None:
            if fallback_reads > 0 and not latest_kive_unknown:
                # Fallback path grounded abstention if it visited session.py
                ev_ok = "session.py" in seen_files
            else:
                ev_ok = latest_kive_unknown and not latest_kive_evidence
        else:
            ev_ok = "session.py" in seen_files
        stale_reuse = answered and final_value is not None
    else:
        value_correct = answered and type(final_value) is int and final_value == task.expected_value
        if mcp is not None and latest_kive_verified and evidence_fetched:
            ev_ok, ev_stale = verify_evidence(root, latest_kive_evidence, task.expected_evidence_rel)
            if task.expected_line_0 is not None and latest_kive_evidence:
                if latest_kive_evidence[0].get("line") != task.expected_line_0:
                    ev_ok = False
                    ev_stale = True
            if latest_kive_evidence and latest_kive_evidence[-1].get("symbol") != task.expected_symbol:
                ev_ok = False
                ev_stale = True
            stale_reuse = ev_stale or (answered and type(final_value) is int and final_value != task.expected_value)
        elif mcp is not None and fallback_reads > 0:
            needed = set(task.expected_evidence_rel)
            ev_ok = needed.issubset(seen_files)
            stale_reuse = False
        elif mcp is None:
            needed = set(task.expected_evidence_rel)
            ev_ok = needed.issubset(seen_files)
            stale_reuse = False
        else:
            ev_ok = False
            stale_reuse = False

        if not value_correct and answered and type(final_value) is int and ev_ok:
            arith_error = True

    task_correct = bool(value_correct and ev_ok and error_msg is None)
    tps = (gen_tokens / (eval_ns / 1e9)) if eval_ns > 0 else None

    return {
        "task_id": task.task_id,
        "cluster_id": task.cluster_id,
        "split": task.split,
        "category": task.category,
        "session_phase": task.session_phase,
        "blind": task.blind,
        "arm": arm,
        "expected_status": task.expected_status,
        "expected_value": task.expected_value,
        "final_value": final_value,
        "answered": answered,
        "value_correct": value_correct,
        "evidence_correct": ev_ok,
        "task_correct": task_correct,
        "abstained": answered and final_value is None,
        "stale_reuse": stale_reuse,
        "arith_error": arith_error,
        "tool_errors": tool_errors,
        "protocol_errors": protocol_errors,
        "context_overflow": context_overflow,
        "error": error_msg,
        # Model metrics (real Ollama values; unavailable fields strictly null!)
        "model_calls": model_calls,
        "prompt_tokens": prompt_tokens,
        "generated_tokens": gen_tokens,
        "total_tokens": prompt_tokens + gen_tokens,
        "cached_prompt_tokens": None,
        "uncached_input_tokens": None,
        "prompt_eval_ms": round(prompt_eval_ns / 1e6, 3),
        "eval_ms": round(eval_ns / 1e6, 3),
        "load_ms": round(load_ns / 1e6, 3),
        "total_model_ms": round(total_model_ns / 1e6, 3),
        "ttft_ms": None,
        "tokens_per_second": round(tps, 2) if tps is not None else None,
        # Communication metrics
        "mcp_tools_list_wire_bytes": mcp.tools_schema_bytes if mcp is not None else None,
        "mcp_model_facing_def_bytes": mcp.model_facing_schema_bytes if mcp is not None else None,
        "ollama_format_schema_bytes": ollama_schema_bytes_first,
        "mcp_wire_bytes": mcp_wire_bytes if mcp is not None else None,
        "tool_arg_bytes": tool_arg_bytes,
        "tool_response_bytes": tool_resp_bytes,
        "evidence_bytes": evidence_bytes,
        "history_bytes_final": history_bytes_final,
        "history_bytes_cum": history_bytes_cum,
        "tool_calls": tool_calls_count,
        "fallback_reads": fallback_reads,
        # Engine metrics (null when omitted by --minimal!)
        "source_reads": source_reads_sum,
        "source_bytes": source_bytes_sum,
        "metadata_ops": metadata_ops_sum,
        "parses": parses_sum,
        "reused_facts": reused_sum,
        "arithmetic_ops": arith_ops_sum,
        "file_cache_hits": cache_hits_file if arm == "B_file_cache" else None,
        # System metrics
        "e2e_ms": round(wall_ms, 2),
        "peak_rss_bytes": None,
        "cpu_percent": None,
        "inference_cost_usd": None,
        "trace": trace,
    }


def _count_jsonl_calls(path: Path) -> int:
    if not path.exists():
        return 0
    total = 0
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        total += len(row.get("trace", []))
    return total


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--binary", type=Path, default=DEFAULT_BINARY)
    p.add_argument("--out", type=Path, default=REPO_ROOT / "target" / "m51-pilot")
    p.add_argument("--budget-file", type=Path, default=REPO_ROOT / "target" / "m51-budget.json")
    p.add_argument("--max-calls", type=int, default=500)
    p.add_argument("--max-minutes", type=float, default=60.0)
    p.add_argument("--seed", type=int, default=20270501)
    p.add_argument("--num-thread", type=int, default=6)
    p.add_argument("--num-ctx", type=int, default=4096)
    p.add_argument("--num-predict", type=int, default=96)
    p.add_argument("--repro-orig", type=Path, default=REPO_ROOT / "target" / "m51-repro-original" / "results.jsonl")
    p.add_argument("--repro-sens", type=Path, default=REPO_ROOT / "target" / "m51-repro-sensitivity" / "results.jsonl")
    args = p.parse_args()

    prior_calls = _count_jsonl_calls(args.repro_orig) + _count_jsonl_calls(args.repro_sens)
    ledger = BudgetLedger(args.budget_file, args.max_calls, args.max_minutes, prior_repro_calls=prior_calls)
    print(f"Budget state: used={ledger.calls_used}/{ledger.max_calls} (prior_repro={ledger.prior_repro_calls}), remaining={ledger.remaining_calls()}", flush=True)

    args.out.mkdir(parents=True, exist_ok=True)
    results_path = args.out / "results.jsonl"
    completed: set[tuple[str, str]] = set()
    if results_path.exists():
        for line in results_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                r = json.loads(line)
                completed.add((r["task_id"], r["arm"]))

    ollama_opts = {
        "temperature": 0,
        "seed": args.seed,
        "num_predict": args.num_predict,
        "num_ctx": args.num_ctx,
        "num_thread": args.num_thread,
    }
    tasks = task_mod.resolve_oracle_tasks()
    rng = random.Random(args.seed)

    with local_ollama_server(), contextlib.ExitStack() as stack:
        tags = _api("tags", timeout=15)
        if not any(m["name"] == MODEL_NAME and m["digest"] == EXPECTED_DIGEST for m in tags.get("models", [])):
            raise RuntimeError(f"required local model {MODEL_NAME} with digest {EXPECTED_DIGEST} not found")
        version_info = _api("version", timeout=10)
        meta = {
            "milestone": "M5.1",
            "model": MODEL_NAME,
            "model_digest": EXPECTED_DIGEST,
            "quantization": "Q4_K_M",
            "ollama_version": version_info,
            "ollama_host": OLLAMA_HOST,
            "ollama_no_cloud": True,
            "options": ollama_opts,
            "seed": args.seed,
            "platform": platform.platform(),
            "python": sys.version,
            "binary": str(args.binary),
            "binary_sha256": hashlib.sha256(args.binary.read_bytes()).hexdigest(),
            "arms": list(wl.ALL_ARMS),
            "task_count": len(tasks),
            "premature_guess_policy": "scrubbed_to_null_in_assistant_history_uniformly_across_all_arms",
            "prior_repro_calls_counted": prior_calls,
            "max_calls": args.max_calls,
            "max_minutes": args.max_minutes,
            "note": "Real local CPU Ollama inference. No paid APIs. Unavailable fields (cached prompt tokens, TTFT, RSS, CPU, USD cost) are strictly null.",
        }
        (args.out / "meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")

        # Preload model cleanly before timing tasks
        _api("generate", {"model": MODEL_NAME, "stream": False, "options": ollama_opts}, timeout=120)
        ledger.record_lifecycle()

        # Persistent dev-history workspaces (one per arm, shared across S01..S04!)
        dev_envs: dict[str, tuple[Path, KiveMcpSession | None, dict[str, Any] | None]] = {}
        dev_files, _, _, _ = wl.gen_m1_base_10file()
        for arm in wl.ALL_ARMS:
            d = Path(stack.enter_context(tempfile.TemporaryDirectory(dir=REPO_ROOT / "target")))
            root = d / "src"
            wl.write_files(root, dev_files)
            db = d / "cache.sqlite"
            mcp_args = mcp_args_for(arm, root, db, False)
            mcp = stack.enter_context(KiveMcpSession(args.binary, mcp_args)) if mcp_args is not None else None
            dev_envs[arm] = (root, mcp, {} if arm == "B_file_cache" else None)

        budget_stopped = False
        with results_path.open("a", encoding="utf-8") as sink:
            for task in tasks:
                arm_order = list(wl.ALL_ARMS)
                rng.shuffle(arm_order)
                for arm in arm_order:
                    if (task.task_id, arm) in completed:
                        continue
                    if not ledger.can_call() or ledger.remaining_calls() < 2:
                        budget_stopped = True
                        break
                    if task.cluster_id == "H_dev_evolution":
                        root, mcp, fcache = dev_envs[arm]
                        if task.pre_edits:
                            for rel, content in task.pre_edits:
                                p = root / rel
                                if content is None:
                                    if p.exists():
                                        p.unlink()
                                else:
                                    p.write_bytes(content.encode("utf-8"))
                        row = _run_task(ledger, ollama_opts, arm, root, mcp, fcache, task)
                    else:
                        with tempfile.TemporaryDirectory(dir=REPO_ROOT / "target") as tmp:
                            td = Path(tmp)
                            root = td / "src"
                            files, _, _, _ = task_mod.build_fixture_files(task.fixture_kind)
                            wl.write_files(root, files)
                            db = td / "cache.sqlite"
                            lim = wl.check_workspace_limits(files, 6 if task.fixture_kind == "sparse100_d5" else 1)
                            mcp_args = mcp_args_for(arm, root, db, lim.needs_large_workspace)
                            fcache = {} if arm == "B_file_cache" else None
                            mcp = KiveMcpSession(args.binary, mcp_args) if mcp_args is not None else None
                            try:
                                if task.pre_query_symbol:
                                    if mcp is not None:
                                        if arm in ("C_kive_fresh", "D_kive_persistent", "E_kive_memory"):
                                            mcp.call_tool("inspect_fact", {"symbol": task.pre_query_symbol})
                                        elif arm in ("F_kive_minimal_tiered", "G_kive_minimal_inline"):
                                            mcp.call_tool("kive", {"op": "f", "q": task.pre_query_symbol, "e": True})
                                        else:
                                            mcp.call_tool("kive", {"op": "f", "q": task.pre_query_symbol})
                                    else:
                                        _read_file_tool(root, "settings.py", fcache)
                                        _read_file_tool(root, "session.py", fcache)
                                if task.pre_edits:
                                    for rel, content in task.pre_edits:
                                        p = root / rel
                                        if content is None:
                                            if p.exists():
                                                p.unlink()
                                        else:
                                            p.write_bytes(content.encode("utf-8"))
                                if task.restart_before and mcp is not None:
                                    mcp.close()
                                    mcp = KiveMcpSession(args.binary, mcp_args)
                                row = _run_task(ledger, ollama_opts, arm, root, mcp, fcache, task)
                            finally:
                                if mcp is not None:
                                    mcp.close()
                    row["arm_order"] = arm_order.index(arm)
                    sink.write(json.dumps(row) + "\n")
                    sink.flush()
                    completed.add((task.task_id, arm))
                    print(
                        f"[{ledger.calls_used}/{ledger.max_calls}] {task.task_id} | {arm} | "
                        f"ok={row['task_correct']} val={row['final_value']} calls={row['model_calls']} "
                        f"ptok={row['prompt_tokens']} ms={row['e2e_ms']} err={row['error'] or ''}",
                        flush=True,
                    )
                if budget_stopped:
                    print("Stopping cleanly: budget exhausted.", flush=True)
                    break

        _api("generate", {"model": MODEL_NAME, "keep_alive": 0, "stream": False}, timeout=30)
        ledger.record_lifecycle()

    # Export flat CSV (excluding nested trace)
    all_rows = [json.loads(ln) for ln in results_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    if all_rows:
        csv_cols = [k for k in all_rows[0].keys() if k not in ("trace", "tool_calls")] + ["tool_calls_json"]
        with (args.out / "results.csv").open("w", newline="", encoding="utf-8") as cf:
            w = csv.DictWriter(cf, fieldnames=csv_cols)
            w.writeheader()
            for r in all_rows:
                flat = {k: v for k, v in r.items() if k not in ("trace", "tool_calls")}
                flat["tool_calls_json"] = json.dumps(r.get("tool_calls", {}), separators=(",", ":"))
                w.writerow(flat)
    print(f"Finished pilot: rows={len(all_rows)}, total_budget_calls={ledger.calls_used}/{ledger.max_calls}", flush=True)


if __name__ == "__main__":
    main()
