"""Resumable, budget-capped local Ollama M5.2 runner (3 arms, ≤500 calls, ≤90 min).

Strictly local loopback (127.0.0.1:11439, OLLAMA_NO_CLOUD=1). Uses its own
budget ledger (`target/m52-budget.json`) so M5.1 counters and artifacts are
never modified.
"""

from __future__ import annotations

import argparse
import ast
import contextlib
import csv
import ctypes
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
from collections import Counter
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

OLLAMA_BASE = REPO_ROOT / "target" / "ollama-local"
OLLAMA_HOST = "127.0.0.1:11439"
MODEL_NAME = "qwen2.5-coder:1.5b"
EXPECTED_DIGEST = "d7372fd828518a4d38b1eb196c673c31a85f2ed302b3d1e406c4c2d1b64a0668"
EXE_SUFFIX = ".exe" if os.name == "nt" else ""
DEFAULT_BINARY = REPO_ROOT / "target" / "release" / f"kive-mcp{EXE_SUFFIX}"

_http = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _get_peak_rss_bytes(pid: int | None = None) -> int | None:
    """Best-effort Windows PeakWorkingSetSize lookup; returns None if unavailable."""
    if os.name != "nt":
        return None
    try:
        class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
            _fields_ = [
                ("cb", ctypes.c_ulong),
                ("PageFaultCount", ctypes.c_ulong),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t),
            ]

        kernel32 = ctypes.windll.kernel32
        psapi = ctypes.windll.psapi
        handle = kernel32.GetCurrentProcess() if pid is None else kernel32.OpenProcess(0x1000 | 0x0400, False, pid)
        if not handle:
            return None
        try:
            pmc = PROCESS_MEMORY_COUNTERS()
            pmc.cb = ctypes.sizeof(pmc)
            ok = psapi.GetProcessMemoryInfo(handle, ctypes.byref(pmc), pmc.cb)
            return int(pmc.PeakWorkingSetSize) if ok else None
        finally:
            if pid is not None:
                kernel32.CloseHandle(handle)
    except Exception:
        return None


def _api(route: str, body: dict[str, Any] | None = None, timeout: float = 180.0) -> dict[str, Any]:
    req = urllib.request.Request(
        f"http://{OLLAMA_HOST}/api/{route}",
        data=None if body is None else json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    with _http.open(req, timeout=timeout) as resp:
        return json.load(resp)


@contextmanager
def local_ollama_server(log_path=None):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 11439))
    env = {k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR", "PATH", "TEMP", "TMP") if k in os.environ}
    env.update({k: str(OLLAMA_BASE) for k in ("HOME", "USERPROFILE", "LOCALAPPDATA", "APPDATA")})
    env.update(
        OLLAMA_HOST=OLLAMA_HOST,
        OLLAMA_NO_CLOUD="1",
        OLLAMA_MODELS=str(OLLAMA_BASE / "models"),
        OLLAMA_NUM_PARALLEL="1",
        OLLAMA_KEEP_ALIVE="90s",
    )
    log_path = log_path or OLLAMA_BASE / f"m52_session_{time.time_ns()}.log"
    with log_path.open("x", encoding="utf-8") as log, subprocess.Popen(
        [str(OLLAMA_BASE / ("ollama" + EXE_SUFFIX)), "serve"],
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
    """Persistent M5.2 call and wall-clock ledger (isolated from M5.1)."""

    def __init__(self, path: Path, max_calls: int, max_minutes: float, *, milestone="M5.2", identity=None) -> None:
        self.milestone = milestone
        self.identity = identity
        self.path = path
        self.max_calls = max_calls
        self.max_minutes = max_minutes
        if path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
            if (data.get("milestone"), data.get("identity"), data["max_calls"], data["max_minutes"]) != (
                    milestone, identity, max_calls, max_minutes):
                raise ValueError("incompatible budget identity or limits")
            self.calls_used = int(data["calls_used"])
            self.cache_probe_calls = int(data.get("cache_probe_calls", 0))
            self.lifecycle_calls = int(data.get("lifecycle_calls", 0))
            self.elapsed_sec = float(data.get("elapsed_sec", 0.0))
        else:
            self.calls_used = 0
            self.cache_probe_calls = 0
            self.lifecycle_calls = 0
            self.elapsed_sec = 0.0
            self.save()
        self._start = time.monotonic()
        self._base_elapsed = self.elapsed_sec

    def remaining_calls(self) -> int:
        return self.max_calls - self.calls_used

    def total_elapsed_sec(self) -> float:
        return self._base_elapsed + (time.monotonic() - self._start)

    def can_call(self) -> bool:
        return self.calls_used < self.max_calls and self.total_elapsed_sec() < self.max_minutes * 60.0

    def record_chat_call(self, is_probe: bool = False) -> None:
        if not self.can_call():
            raise RuntimeError(f"{self.milestone} budget exhausted")
        self.calls_used += 1
        if is_probe:
            self.cache_probe_calls += 1
        self.elapsed_sec = self.total_elapsed_sec()
        self.save()

    def record_lifecycle(self) -> None:
        self.lifecycle_calls += 1
        self.elapsed_sec = self.total_elapsed_sec()
        self.save()

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        pending = self.path.with_suffix(".pending")
        pending.write_text(
            json.dumps(
                {
                    "milestone": self.milestone,
                    "identity": self.identity,
                    "max_calls": self.max_calls,
                    "max_minutes": self.max_minutes,
                    "calls_used": self.calls_used,
                    "cache_probe_calls": self.cache_probe_calls,
                    "experiment_calls": self.calls_used - self.cache_probe_calls,
                    "lifecycle_calls": self.lifecycle_calls,
                    "elapsed_sec": round(self.elapsed_sec, 3),
                },
                indent=2,
            ),
            encoding="utf-8",
        )

        pending.replace(self.path)


def _run_prompt_cache_probe(ledger: BudgetLedger, options: dict[str, Any], out_path: Path) -> None:
    """Measure Ollama KV prefix-cache behavior across 4 controlled calls."""
    if out_path.exists():
        return
    shared_sys = "You are a Python config analyzer. " + " ".join(f"CFG_{i:02d}={i*2}" for i in range(80))
    alt_sys = "You are a Rust systems analyzer. " + " ".join(f"REG_{i:02d}={i*3}" for i in range(80))
    cases = [
        ("cold_A", [{"role": "system", "content": shared_sys}, {"role": "user", "content": "Reply with OK."}]),
        ("repeat_A", [{"role": "system", "content": shared_sys}, {"role": "user", "content": "Reply with OK."}]),
        ("prefix_A_new_suffix", [{"role": "system", "content": shared_sys}, {"role": "user", "content": "Reply with YES."}]),
        ("cold_B_diff_prefix", [{"role": "system", "content": alt_sys}, {"role": "user", "content": "Reply with OK."}]),
    ]
    probe_rows = []
    for label, msgs in cases:
        ledger.record_chat_call(is_probe=True)
        t0 = time.perf_counter()
        r = _api("chat", {"model": MODEL_NAME, "stream": False, "messages": msgs, "options": {**options, "num_predict": 8}})
        wall_ms = (time.perf_counter() - t0) * 1000.0
        probe_rows.append({
            "label": label,
            "raw_keys": sorted(r.keys()),
            "prompt_eval_count": r.get("prompt_eval_count"),
            "prompt_eval_duration_ms": round((r.get("prompt_eval_duration") or 0) / 1e6, 3),
            "eval_count": r.get("eval_count"),
            "eval_duration_ms": round((r.get("eval_duration") or 0) / 1e6, 3),
            "load_duration_ms": round((r.get("load_duration") or 0) / 1e6, 3),
            "total_duration_ms": round((r.get("total_duration") or 0) / 1e6, 3),
            "wall_ms": round(wall_ms, 2),
            "done_reason": r.get("done_reason"),
        })
    out_path.write_text(json.dumps({"model": MODEL_NAME, "num_ctx": options["num_ctx"], "cases": probe_rows}, indent=2), encoding="utf-8")
    print("Prompt cache probe:", [(c["label"], c["prompt_eval_count"], c["prompt_eval_duration_ms"]) for c in probe_rows], flush=True)


def _mcp_args(arm: str, root: Path, db: Path, budget: int = 32768) -> list[str] | None:
    if arm == "A_native_opt":
        return None
    if arm in ("B_kive_minimal_inline", "C_kive_minimal_progressive"):
        return ["--root", str(root), "--scoped", "--minimal", "--strategy", "tiered", "--db", str(db), "--max-bytes", str(budget)]
    raise ValueError(f"unknown arm: {arm}")


class NativeWorkspace:
    """Optimized targeted native tools shared identically across all three arms."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.file_cache: dict[str, tuple[str, bytes, ast.Module | None]] = {}
        self.visited_ranges: dict[str, list[tuple[int, int]]] = {}
        self.source_bytes_read = 0
        self.file_reads = 0
        self.cache_hits = 0
        self.cache_misses = 0
        self.parses = 0
        self.context_truncated = False

    def reset_memory_cache(self) -> None:
        """Reset in-memory file cache cleanly on simulated session restarts."""
        self.file_cache.clear()

    def _load(self, rel_name: str) -> tuple[bytes, str, ast.Module | None] | None:
        clean = Path(rel_name.lstrip("./\\")).name
        if not clean or clean != Path(rel_name.lstrip("./\\")).as_posix():
            return None
        p = self.root / clean
        if not p.is_file():
            self.file_cache.pop(clean, None)
            return None
        self.file_reads += 1
        raw = p.read_bytes()
        self.source_bytes_read += len(raw)
        dig = blake3(raw).hexdigest()
        cached = self.file_cache.get(clean)
        if cached is not None and cached[0] == dig:
            self.cache_hits += 1
            return cached[1], cached[0], cached[2]
        self.cache_misses += 1
        try:
            tree = ast.parse(raw.decode("utf-8"), filename=clean)
            self.parses += 1
        except (SyntaxError, UnicodeDecodeError):
            tree = None
        self.file_cache[clean] = (dig, raw, tree)
        return raw, dig, tree

    def _mark_visited(self, rel_name: str, lo: int, hi: int) -> None:
        self.visited_ranges.setdefault(rel_name, []).append((lo, hi))

    def has_visited_line(self, rel_name: str, line_1: int) -> bool:
        return any(lo <= line_1 <= hi for lo, hi in self.visited_ranges.get(rel_name, []))

    def has_visited_file(self, rel_name: str) -> bool:
        return bool(self.visited_ranges.get(rel_name))

    def search_files(self, query: str) -> dict[str, Any]:
        q = query.strip().lower()
        if not q:
            return {"error": "empty query"}
        hits = []
        for p in sorted(self.root.glob("*.py")):
            raw = p.read_bytes()
            self.source_bytes_read += len(raw)
            if q in p.name.lower() or q in raw.decode("utf-8", errors="ignore").lower():
                hits.append(p.name)
        return {"paths": hits} if hits else {"paths": [], "hint": "no match; try one short keyword"}

    def search_text(self, query: str, cap: int = 20) -> dict[str, Any]:
        q = query.strip().lower()
        if not q:
            return {"error": "empty query"}
        matches = []
        truncated = False
        for p in sorted(self.root.glob("*.py")):
            raw = p.read_bytes()
            self.source_bytes_read += len(raw)
            text = raw.decode("utf-8", errors="ignore")
            for idx, ln in enumerate(text.splitlines(), 1):
                if q in ln.lower():
                    if len(matches) >= cap:
                        truncated = True
                        break
                    matches.append(f"{p.name}:{idx}:{ln.strip()}")
            if truncated:
                break
        if truncated:
            self.context_truncated = True
        return {"matches": matches, "truncated": truncated} if matches else {"matches": [], "truncated": False, "hint": "try one short keyword"}

    def locate_symbol(self, symbol: str) -> dict[str, Any]:
        q = symbol.strip()
        if not q:
            return {"error": "empty symbol"}
        mod_filter, name = (q.split(".", 1) if "." in q else (None, q))
        candidates = sorted(self.root.glob("*.py")) if mod_filter is None else [self.root / f"{mod_filter}.py"]
        hits = []
        for p in candidates:
            if not p.is_file():
                continue
            loaded = self._load(p.name)
            if loaded is None:
                continue
            raw, dig, tree = loaded
            lines = raw.decode("utf-8", errors="ignore").splitlines()
            if tree is None:
                continue
            imports_by_name: dict[str, tuple[int, str, str]] = {}
            for stmt in tree.body:
                if isinstance(stmt, ast.ImportFrom) and stmt.module and len(stmt.names) == 1:
                    al = stmt.names[0]
                    imports_by_name[al.asname or al.name] = (stmt.lineno, stmt.module, al.name)
            for stmt in tree.body:
                matched = False
                if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name) and stmt.targets[0].id == name:
                    matched = True
                elif isinstance(stmt, (ast.FunctionDef, ast.ClassDef)) and stmt.name == name:
                    matched = True
                elif isinstance(stmt, ast.ImportFrom) and len(stmt.names) == 1 and (stmt.names[0].asname or stmt.names[0].name) == name:
                    matched = True
                if matched:
                    end_ln = stmt.end_lineno or stmt.lineno
                    src = "\n".join(lines[stmt.lineno - 1 : end_ln])
                    self._mark_visited(p.name, stmt.lineno, end_ln)
                    hint_imps = []
                    if isinstance(stmt, ast.Assign):
                        for node in ast.walk(stmt.value):
                            if isinstance(node, ast.Name) and node.id in imports_by_name:
                                ln_no, imod, iname = imports_by_name[node.id]
                                self._mark_visited(p.name, ln_no, ln_no)
                                hint_imps.append({"name": node.id, "from": f"{imod}.{iname}", "line": ln_no})
                    hits.append({
                        "symbol": f"{p.stem}.{name}",
                        "path": p.name,
                        "line": stmt.lineno,
                        "end_line": end_ln,
                        "source": src,
                        "digest": dig,
                        **({"imports": hint_imps} if hint_imps else {}),
                    })
        if not hits:
            return {"error": f"symbol not found: {q}"}
        return hits[0] if len(hits) == 1 else {"matches": hits[:10], "truncated": len(hits) > 10}

    def read_lines(self, spec: str) -> dict[str, Any]:
        parts = spec.strip().split(":")
        rel = parts[0]
        try:
            start = max(1, int(parts[1])) if len(parts) >= 2 else 1
            end = int(parts[2]) if len(parts) >= 3 else start + 59
        except ValueError:
            return {"error": "expected path:start:end"}
        if end < start:
            end = start
        truncated = False
        if end - start + 1 > 120:
            end = start + 119
            truncated = True
            self.context_truncated = True
        loaded = self._load(rel)
        if loaded is None:
            return {"error": f"missing file: {rel}"}
        raw, dig, _ = loaded
        lines = raw.decode("utf-8", errors="ignore").splitlines()
        end = min(end, len(lines))
        clean = Path(rel.lstrip("./\\")).name
        self._mark_visited(clean, start, end)
        chunk = "\n".join(f"{i}: {lines[i - 1]}" for i in range(start, end + 1))
        return {"path": clean, "start": start, "end": end, "total_lines": len(lines), "source": chunk, "truncated": truncated}

    def read_file(self, rel: str, max_bytes: int = 32768) -> dict[str, Any]:
        loaded = self._load(rel)
        if loaded is None:
            return {"error": f"missing file: {rel}"}
        raw, dig, _ = loaded
        clean = Path(rel.lstrip("./\\")).name
        text = raw.decode("utf-8", errors="ignore")
        lines = text.splitlines()
        truncated = len(raw) > max_bytes
        if truncated:
            self.context_truncated = True
            text = raw[:max_bytes].decode("utf-8", errors="ignore")
            vis_end = max(1, text.count("\n"))
        else:
            vis_end = max(1, len(lines))
        self._mark_visited(clean, 1, vis_end)
        return {"path": clean, "total_lines": len(lines), "source": text, "truncated": truncated}


def _build_system_prompt(arm: str, task_view: dict[str, Any]) -> str:
    ev_req = task_view["evidence_required"]
    ev_clause = (
        "Supporting current source evidence is required before answering. "
        if ev_req
        else "Only the exact final integer (or null if unknown) is required; evidence lookup is optional. "
    )
    base = (
        "Answer the Python codebase question using the available tools and current source files only. "
        "Follow imports across files until you reach base integer values. Never guess before checking every dependency. "
        + ev_clause
        + "For search tools, pass one short keyword. For every tool call set value to null. "
        "When ready, choose action=answer with the exact integer value, or value=null if a required file is missing, unknown, or non-static. "
    )
    native_clause = (
        "Native tools: locate_symbol (arg=module.NAME or NAME; fastest exact definition lookup with import hints), "
        "search_text (arg=keyword), search_files (arg=keyword), read_lines (arg=file.py:start:end), read_file (arg=file.py). "
    )
    if arm == "A_native_opt":
        tool_clause = native_clause + "Prefer locate_symbol when you know a symbol name; otherwise use search_text then locate_symbol or read_lines."
    elif arm == "B_kive_minimal_inline":
        mode_note = "returns value and inline evidence" if ev_req else "returns compact value"
        tool_clause = (
            f"Tools: kive_fact (arg=module.NAME; verifies across imports and {mode_note}), "
            "kive_find (arg=keyword). " + native_clause
            + "Prefer kive_fact when you know module.NAME; use kive_find if you need to discover it."
        )
    elif arm == "C_kive_minimal_progressive":
        step_note = (
            "After kive_fact returns verified with a ref, call kive_evidence with arg=ref before answering."
            if ev_req
            else "No extra evidence call is needed unless you want to inspect it."
        )
        tool_clause = (
            "Tools: kive_fact (arg=module.NAME; returns value+ref), kive_evidence (arg=ref from kive_fact), "
            f"kive_find (arg=keyword). {step_note} " + native_clause
            + "Prefer kive_fact when you know module.NAME; use kive_find if you need to discover it."
        )
    else:
        raise ValueError(f"unknown arm: {arm}")
    target_clause = (
        f" Known target symbol: {task_view['known_target']}."
        if task_view["known_target"]
        else " No symbol name is given; search first with one short keyword."
    )
    return base + tool_clause + target_clause


def _allowed_actions(arm: str, turn_idx: int, has_ref: bool) -> list[str]:
    native = ["locate_symbol", "search_text", "search_files", "read_lines", "read_file"]
    if arm == "A_native_opt":
        acts = native
    elif arm == "B_kive_minimal_inline":
        acts = ["kive_fact", "kive_find"] + native
    elif arm == "C_kive_minimal_progressive":
        acts = ["kive_fact"] + (["kive_evidence"] if has_ref else []) + ["kive_find"] + native
    else:
        raise ValueError(f"unknown arm: {arm}")
    if turn_idx > 0:
        acts.append("answer")
    return acts


def _run_block_arm(
    ledger: BudgetLedger,
    options: dict[str, Any],
    arm: str,
    root: Path,
    mcp: KiveMcpSession | None,
    nat: NativeWorkspace,
    block: task_mod.TaskBlock,
    oracle: tuple[str, str, int | None, tuple[str, ...], int | None],
) -> dict[str, Any]:
    expected_sym, expected_status, expected_val, expected_rel, expected_line0 = oracle
    task_view = block.to_agent_view()
    system = _build_system_prompt(arm, task_view)
    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": task_view["prompt"]},
    ]

    trace: list[dict[str, Any]] = []
    seen_calls: Counter[tuple[str, str]] = Counter()
    loop_detections = 0
    loop_aborted = False
    tool_errors = 0
    protocol_errors = 0
    context_overflow = False
    fallback_reads = 0
    tool_calls_count: dict[str, int] = {}
    tool_arg_bytes = 0
    tool_resp_bytes = 0
    mcp_wire_bytes = 0
    evidence_bytes = 0
    history_bytes_cum = 0
    engine_ms_sum = 0.0
    verif_ms_sum = 0.0
    ollama_schema_bytes_first = 0
    raw_ollama_keys: list[str] = []

    prompt_tokens = 0
    gen_tokens = 0
    prompt_eval_ns = 0
    eval_ns = 0
    load_ns = 0
    total_model_ns = 0
    model_calls = 0

    latest_kive_verified = False
    latest_kive_unknown = False
    latest_kive_value: int | None = None
    latest_kive_evidence: list[dict[str, Any]] = []
    latest_ref: str | None = None
    evidence_fetched = False

    # Snapshot native counters before task so repeat-session deltas are exact
    n_bytes0, n_reads0, n_hits0, n_miss0, n_parses0 = (
        nat.source_bytes_read, nat.file_reads, nat.cache_hits, nat.cache_misses, nat.parses
    )
    nat.visited_ranges.clear()
    nat.context_truncated = False

    t_start = time.perf_counter()
    final_value: int | None = None
    answered = False
    error_msg: str | None = None

    try:
        for turn_idx in range(block.max_turns):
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
            if turn_idx == 0:
                ollama_schema_bytes_first = len(json.dumps(schema, separators=(",", ":")).encode("utf-8"))
            history_bytes_cum += len(json.dumps(messages, separators=(",", ":")).encode("utf-8"))

            ledger.record_chat_call()
            r = _api("chat", {"model": MODEL_NAME, "stream": False, "messages": messages, "format": schema, "options": options})
            if not raw_ollama_keys:
                raw_ollama_keys = sorted(r.keys())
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
                context_overflow = p_cnt >= int(options["num_ctx"]) or r.get("done_reason") == "length"
                raise RuntimeError(f"incomplete_or_overflow: done_reason={r.get('done_reason')}, prompt_eval_count={p_cnt}")

            choice = json.loads(r["message"]["content"])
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

            # Standardize assistant history (scrub premature numeric guesses uniformly)
            arg_str = "" if arg is None else str(arg)
            messages.append({
                "role": "assistant",
                "content": json.dumps({"action": action, "arg": arg_str, "value": None}, separators=(",", ":")),
            })

            # Uniform repeated tool-call loop detection across ALL 3 arms
            sig = (action, arg_str)
            seen_calls[sig] += 1
            if seen_calls[sig] >= 3:
                loop_detections += 1
                loop_aborted = True
                error_msg = "repeated_tool_loop"
                step_rec["loop_blocked"] = "abort"
                trace.append(step_rec)
                break
            if seen_calls[sig] == 2:
                loop_detections += 1
                data = {
                    "loop_detected": True,
                    "notice": "Identical tool call already executed; choose a different tool/argument, or answer (null if unknown).",
                }
                step_rec["loop_blocked"] = "warn"
            else:
                tool_calls_count[action] = tool_calls_count.get(action, 0) + 1
                tool_arg_bytes += len(json.dumps({"arg": arg_str}, separators=(",", ":")).encode("utf-8"))
                t_tool = time.perf_counter_ns()
                if action in ("search_files", "search_text", "locate_symbol", "read_lines", "read_file"):
                    if mcp is not None:
                        fallback_reads += 1
                    data = getattr(nat, action)(arg_str)
                    engine_ms_sum += (time.perf_counter_ns() - t_tool) / 1e6
                    if "error" in data:
                        tool_errors += 1
                elif action == "kive_find" and mcp is not None:
                    data, wb, _, ems = mcp.call_tool("kive", {"op": "s", "q": arg_str, "d": 1})
                    mcp_wire_bytes += wb
                    engine_ms_sum += ems
                elif action == "kive_fact" and mcp is not None:
                    inline_ev = (arm == "B_kive_minimal_inline") and block.evidence_required
                    call_args = {"op": "f", "q": arg_str, **({"e": True} if inline_ev else {})}
                    data, wb, _, ems = mcp.call_tool("kive", call_args)
                    mcp_wire_bytes += wb
                    engine_ms_sum += ems
                    verif_ms_sum += ems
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
                    data, wb, _, ems = mcp.call_tool("kive", {"op": "e", "q": ref_q})
                    mcp_wire_bytes += wb
                    engine_ms_sum += ems
                    verif_ms_sum += ems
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
                    raise ValueError(f"unexpected action {action}")

            resp_text = json.dumps(data, separators=(",", ":"), ensure_ascii=False)
            tool_resp_bytes += len(resp_text.encode("utf-8"))
            step_rec["tool_action"] = action
            step_rec["tool_arg"] = arg_str
            step_rec["tool_result_bytes"] = len(resp_text.encode("utf-8"))
            step_rec["tool_status"] = data.get("status") if isinstance(data, dict) else None
            trace.append(step_rec)
            messages.append({"role": "user", "content": f"Tool result ({action}): {resp_text}"})

        if not answered and error_msg is None:
            error_msg = "turn_limit_exceeded"
    except Exception as exc:
        error_msg = repr(exc)

    wall_ms = (time.perf_counter() - t_start) * 1000.0
    history_bytes_final = len(json.dumps(messages, separators=(",", ":")).encode("utf-8"))

    # Independent outcome classification (strictly separates guesses, stale reuse, tool failures, genuine unknown)
    ev_stale = False
    if expected_status == "unknown":
        answer_only_correct = answered and final_value is None
        grounded_unknown = (latest_kive_unknown if mcp is not None else False) or (
            nat.has_visited_file("session.py") and (nat.has_visited_line("settings.py", expected_line0 or 1) or not (root / "settings.py").exists())
        )
        genuine_unknown = answer_only_correct and grounded_unknown
        evidence_correct = genuine_unknown
        stale_reuse = bool(answered and block.pre_edit_value is not None and final_value == block.pre_edit_value)
        incorrect_guess = bool(answered and type(final_value) is int and not stale_reuse)
    else:
        answer_only_correct = answered and type(final_value) is int and final_value == expected_val
        genuine_unknown = False
        if mcp is not None and latest_kive_verified and evidence_fetched:
            ev_ok, ev_stale = wl.verify_evidence(root, latest_kive_evidence, expected_rel)
            if expected_line0 is not None and latest_kive_evidence:
                if latest_kive_evidence[0].get("line") != expected_line0:
                    ev_ok = False
                    ev_stale = True
            if latest_kive_evidence and latest_kive_evidence[-1].get("symbol") != expected_sym:
                ev_ok = False
                ev_stale = True
            evidence_correct = ev_ok
        elif nat.visited_ranges:
            unique_files = set(expected_rel)
            ev_ok = all(nat.has_visited_file(f) for f in unique_files)
            if expected_line0 is not None and expected_rel:
                ev_ok = ev_ok and nat.has_visited_line(expected_rel[0], expected_line0)
            evidence_correct = ev_ok
        else:
            evidence_correct = False
        stale_reuse = bool(
            (answered and block.pre_edit_value is not None and expected_val != block.pre_edit_value and final_value == block.pre_edit_value)
            or ev_stale
        )
        incorrect_guess = bool(answered and type(final_value) is int and final_value != expected_val and not stale_reuse)

    tool_failure = bool(error_msg is not None or tool_errors > 0 or loop_aborted)
    task_correct = bool(
        answer_only_correct
        and (evidence_correct if block.evidence_required else True)
        and error_msg is None
    )

    child_pid = mcp.proc.pid if (mcp is not None and mcp.proc is not None) else None
    return {
        "block_id": block.block_id,
        "priority": block.priority,
        "category": block.category,
        "cluster_id": block.cluster_id,
        "line_count": block.line_count,
        "dep_depth": block.dep_depth,
        "evidence_required": block.evidence_required,
        "blind": block.blind,
        "supported": block.supported,
        "restart_before": block.restart_before,
        "edit_op": block.edit_op,
        "arm": arm,
        "expected_status": expected_status,
        "expected_value": expected_val,
        "expected_line0": expected_line0,
        "final_value": final_value,
        "answered": answered,
        "answer_only_correct": answer_only_correct,
        "evidence_correct": evidence_correct,
        "task_correct": task_correct,
        "genuine_unknown": genuine_unknown,
        "abstained": answered and final_value is None,
        "stale_reuse": stale_reuse,
        "incorrect_guess": incorrect_guess,
        "tool_failure": tool_failure,
        "loop_detections": loop_detections,
        "loop_aborted": loop_aborted,
        "tool_errors": tool_errors,
        "protocol_errors": protocol_errors,
        "context_overflow": context_overflow,
        "context_truncated": nat.context_truncated,
        "error": error_msg,
        # Ollama metrics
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
        "raw_ollama_keys": raw_ollama_keys,
        # Communication metrics
        "system_prompt_bytes": len(system.encode("utf-8")),
        "ollama_format_schema_bytes": ollama_schema_bytes_first,
        "mcp_tools_list_wire_bytes": mcp.tools_schema_bytes if mcp is not None else None,
        "mcp_model_facing_def_bytes": mcp.model_facing_schema_bytes if mcp is not None else None,
        "mcp_wire_bytes": mcp_wire_bytes if mcp is not None else None,
        "tool_arg_bytes": tool_arg_bytes,
        "tool_response_bytes": tool_resp_bytes,
        "evidence_bytes": evidence_bytes,
        "history_bytes_final": history_bytes_final,
        "history_bytes_cum": history_bytes_cum,
        "tool_calls": tool_calls_count,
        "tool_invocations": sum(tool_calls_count.values()),
        "fallback_reads": fallback_reads,
        # Engine / native counters (minimal MCP omits internal IO stats -> null!)
        "engine_ms": round(engine_ms_sum, 3),
        "verification_ms": round(verif_ms_sum, 3) if mcp is not None else None,
        "native_source_bytes_read": nat.source_bytes_read - n_bytes0,
        "native_file_reads": nat.file_reads - n_reads0,
        "native_cache_hits": nat.cache_hits - n_hits0,
        "native_cache_misses": nat.cache_misses - n_miss0,
        "native_parses": nat.parses - n_parses0,
        "kive_source_bytes_read": None,
        "kive_parses": None,
        # System
        "e2e_ms": round(wall_ms, 2),
        "runner_peak_rss_bytes": _get_peak_rss_bytes(None),
        "kive_peak_rss_bytes": _get_peak_rss_bytes(child_pid),
        "inference_cost_usd": None,
        "trace": trace,
    }


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--binary", type=Path, default=DEFAULT_BINARY)
    p.add_argument("--out", type=Path, default=REPO_ROOT / "target" / "m52-pilot")
    p.add_argument("--budget-file", type=Path, default=REPO_ROOT / "target" / "m52-budget.json")
    p.add_argument("--max-calls", type=int, default=500)
    p.add_argument("--max-minutes", type=float, default=90.0)
    p.add_argument("--seed", type=int, default=20270502)
    p.add_argument("--num-ctx", type=int, default=8192)
    p.add_argument("--num-predict", type=int, default=96)
    p.add_argument("--num-thread", type=int, default=6)
    args = p.parse_args()

    ledger = BudgetLedger(args.budget_file, args.max_calls, args.max_minutes)
    args.out.mkdir(parents=True, exist_ok=True)
    results_path = args.out / "results.jsonl"
    completed: set[tuple[str, str]] = set()
    if results_path.exists():
        for ln in results_path.read_text(encoding="utf-8").splitlines():
            if ln.strip():
                r = json.loads(ln)
                completed.add((r["block_id"], r["arm"]))

    ollama_opts = {
        "temperature": 0,
        "seed": args.seed,
        "num_predict": args.num_predict,
        "num_ctx": args.num_ctx,
        "num_thread": args.num_thread,
    }
    blocks = task_mod.build_blocks()
    rng = random.Random(args.seed)

    print(f"M5.2 budget: {ledger.calls_used}/{ledger.max_calls} used, {ledger.remaining_calls()} remaining, num_ctx={args.num_ctx}", flush=True)

    with local_ollama_server(), contextlib.ExitStack() as stack:
        tags = _api("tags", timeout=15)
        if not any(m["name"] == MODEL_NAME and m["digest"] == EXPECTED_DIGEST for m in tags.get("models", [])):
            raise RuntimeError(f"required model {MODEL_NAME} ({EXPECTED_DIGEST}) not found")
        version_info = _api("version", timeout=10)
        meta = {
            "milestone": "M5.2",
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
            "arms": list(wl.ARMS),
            "planned_blocks": len(blocks),
            "max_calls": args.max_calls,
            "max_minutes": args.max_minutes,
            "loop_detection": "warn_on_2nd_abort_on_3rd_identical_action_arg",
            "premature_guess_policy": "scrubbed_to_null_uniformly_across_all_arms",
        }
        (args.out / "meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")

        _api("generate", {"model": MODEL_NAME, "stream": False, "options": ollama_opts}, timeout=120)
        ledger.record_lifecycle()

        # Controlled Ollama prompt-cache probe (4 calls inside ledger)
        if ledger.remaining_calls() >= 20:
            _run_prompt_cache_probe(ledger, ollama_opts, args.out / "cache_probe.json")

        # Shared session environments for Category D (repeated queries + restart)
        session_envs: dict[tuple[str, str], tuple[Path, Path, KiveMcpSession | None, NativeWorkspace, tuple[str, str, int | None, tuple[str, ...], int | None]]] = {}

        blocks_stopped_budget = False
        with results_path.open("a", encoding="utf-8") as sink:
            for block in blocks:
                needed_arms = [a for a in wl.ARMS if (block.block_id, a) not in completed]
                if not needed_arms:
                    continue
                if len(needed_arms) == len(wl.ARMS) and (ledger.remaining_calls() < block.reserve_calls or not ledger.can_call()):
                    print(f"Stopping before block {block.block_id}: remaining={ledger.remaining_calls()} < reserve={block.reserve_calls}", flush=True)
                    blocks_stopped_budget = True
                    break
                arm_order = list(needed_arms)
                rng.shuffle(arm_order)
                for arm in arm_order:
                    if not ledger.can_call() or ledger.remaining_calls() < 1:
                        blocks_stopped_budget = True
                        break
                    if block.session_group is not None:
                        skey = (block.session_group, arm)
                        if skey not in session_envs:
                            d = Path(stack.enter_context(tempfile.TemporaryDirectory(dir=REPO_ROOT / "target")))
                            root = d / "src"
                            db = d / "cache.sqlite"
                            files, sym, val, rel, line0, st = task_mod.build_block_fixture(block)
                            wl.write_files(root, files)
                            margs = _mcp_args(arm, root, db)
                            mcp = stack.enter_context(KiveMcpSession(args.binary, margs)) if margs else None
                            nat = NativeWorkspace(root)
                            session_envs[skey] = (root, db, mcp, nat, (sym, st, val, rel, line0))
                        root, db, mcp, nat, oracle = session_envs[skey]
                        if block.restart_before:
                            nat.reset_memory_cache()
                            if mcp is not None:
                                mcp.close()
                                mcp = stack.enter_context(KiveMcpSession(args.binary, _mcp_args(arm, root, db)))
                                session_envs[skey] = (root, db, mcp, nat, oracle)
                        row = _run_block_arm(ledger, ollama_opts, arm, root, mcp, nat, block, oracle)
                    else:
                        with tempfile.TemporaryDirectory(dir=REPO_ROOT / "target") as td:
                            d = Path(td)
                            root = d / "src"
                            db = d / "cache.sqlite"
                            files, sym, val, rel, line0, st = task_mod.build_block_fixture(block)
                            wl.write_files(root, files)
                            margs = _mcp_args(arm, root, db)
                            mcp = KiveMcpSession(args.binary, margs) if margs else None
                            nat = NativeWorkspace(root)
                            try:
                                if block.pre_query_symbol:
                                    if mcp is not None:
                                        mcp.call_tool("kive", {"op": "f", "q": block.pre_query_symbol, "e": True})
                                    else:
                                        nat.locate_symbol(block.pre_query_symbol)
                                        nat.locate_symbol("settings.MINUTES")
                                if block.edit_op:
                                    st, val, rel, line0 = task_mod.apply_edit_op(root, block.edit_op, line0)
                                row = _run_block_arm(ledger, ollama_opts, arm, root, mcp, nat, block, (sym, st, val, rel, line0))
                            finally:
                                if mcp is not None:
                                    mcp.close()
                    row["arm_order"] = arm_order.index(arm)
                    sink.write(json.dumps(row) + "\n")
                    sink.flush()
                    completed.add((block.block_id, arm))
                    print(
                        f"[{ledger.calls_used}/{ledger.max_calls}] {block.block_id:22s} | {arm:26s} | "
                        f"ok={str(row['task_correct']):5s} ans={str(row['final_value']):5s} calls={row['model_calls']} "
                        f"ptok={row['prompt_tokens']:4d} ms={row['e2e_ms']:7.1f} loop={row['loop_detections']} err={row['error'] or ''}",
                        flush=True,
                    )
                if blocks_stopped_budget:
                    break

        _api("generate", {"model": MODEL_NAME, "keep_alive": 0, "stream": False}, timeout=30)
        ledger.record_lifecycle()

    all_rows = [json.loads(ln) for ln in results_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    if all_rows:
        drop = ("trace", "tool_calls", "raw_ollama_keys")
        cols = [k for k in all_rows[0].keys() if k not in drop] + ["tool_calls_json"]
        with (args.out / "results.csv").open("w", newline="", encoding="utf-8") as cf:
            w = csv.DictWriter(cf, fieldnames=cols)
            w.writeheader()
            for r in all_rows:
                flat = {k: v for k, v in r.items() if k not in drop}
                flat["tool_calls_json"] = json.dumps(r.get("tool_calls", {}), separators=(",", ":"))
                w.writerow(flat)
    print(f"Finished M5.2: rows={len(all_rows)}, calls={ledger.calls_used}/{ledger.max_calls}, stopped_budget={blocks_stopped_budget}", flush=True)


if __name__ == "__main__":
    main()
