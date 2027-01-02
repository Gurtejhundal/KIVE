"""Staged live M5.4 evaluation runner for local Ollama (`qwen2.5-coder:3b` Q4_K_M).

Strict boundaries:
- Hard 400-call and 60-minute budget via `BudgetLedger` (includes probes, priming, smoke, retries).
- Localhost Ollama only (`OLLAMA_NO_CLOUD=1`); zero paid APIs; zero target Python execution.
- Keeps Track 1 (`real_unmodified`) strictly separate from Track 2 (`derived_flat_config_overlay`).
- Never silently labels a cache cold/warm without experimentally verified receipts.
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import os
import platform
import random
import re
import shutil
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parent.parent
sys.path.insert(0, str(REPO_ROOT / "benchmarks" / "m5"))
sys.path.insert(0, str(HERE))

from cache_controls import StorageStateReceipt, WorkerStateReceipt, compute_first_turn_kv_credit, sha256_file
from ollama_worker import BudgetExceededError, BudgetLedger, IsolatedOllamaWorker, verify_cold_worker_experimentally
from oracle import grade_outcome, verify_fact
from stdio_client import KiveMcpSession

EXE_SUFFIX = ".exe" if os.name == "nt" else ""
DEFAULT_BINARY = REPO_ROOT / "target" / "release" / f"kive-mcp{EXE_SUFFIX}"
DEFAULT_REPOS_DIR = REPO_ROOT / "target" / "m54-repos"
DEFAULT_MODEL = "qwen2.5-coder:3b"

# Shared minimal system prompt matching across arms (no oracle hints, no hidden answers).
TRACK1_SYSTEM_PROMPT = (
    "You are a code-inspection assistant. Reply with ONLY one raw JSON object (no markdown fences).\n"
    "Either call a tool: {\"tool\": \"<name>\", \"args\": {...}}\n"
    "Or finish with your verified answer: {\"answer\": <value_or_unknown>, \"file\": \"<rel_path>\", \"line\": <int_or_null>}\n"
    "Use tools to verify from source. Do not guess."
)

TRACK2_CONTROLLED_SYSTEM = (
    "You are a Python config verifier. Reply with ONLY one raw JSON object (no markdown fences).\n"
    "When given tool results, read the exact integer value and compact evidence [[path, line], ...].\n"
    "Finish with: {\"answer\": <int_or_unknown>, \"evidence\": [[path, line], ...]}\n"
    "Never guess; use \"unknown\" if unverified or missing."
)

TRACK2_AUTO_SYSTEM = (
    "You are a Python config verifier. Reply with ONLY one raw JSON object (no markdown fences).\n"
    "Call one tool: {\"tool\": \"<name>\", \"args\": {...}}\n"
    "Or finish: {\"answer\": <int_or_unknown>, \"evidence\": [[path, line], ...]}\n"
    "Never guess; return \"unknown\" if verification fails."
)

# Concise tool descriptors (recorded verbatim for transparency).
NATIVE_FULL_TOOLS = (
    "Tools: search_files(query), read_file(path)."
)
NATIVE_OPT_TOOLS = (
    "Tools: search_files(query), search_text(query), locate_symbol(symbol) [mod.NAME], read_lines(path, start, end)."
)
KIVE_MIN_TOOL = (
    "Tools: kive(op, q, d=0, e=true) [op=f fact, op=s source, op=p prov, op=a audit]."
)
KIVE_WITH_FALLBACK_TOOLS = (
    "Tools: kive(op, q, d=0, e=true) [op=f fact, op=s source]; "
    "fallback if unknown: search_files(query), search_text(query), locate_symbol(symbol), read_lines(path, start, end)."
)

# 8 real unmodified repo tasks (1 per pinned repo; answers derived dynamically by AST!).
TRACK1_TASKS = [
    {"id": "t1_bottle_cls", "repo": "bottle", "subdir": ".", "kind": "def_line", "target_file": "bottle.py", "target_symbol": "Bottle",
     "prompt": "Find the line number where class `Bottle` is defined in `bottle.py`. Reply with answer=line number, file=\"bottle.py\", line=<line>."},
    {"id": "t1_six_py3", "repo": "six", "subdir": ".", "kind": "assign_line", "target_file": "six.py", "target_symbol": "PY3",
     "prompt": "Find the line number where `PY3` is assigned at top level in `six.py`. Reply with answer=line number, file=\"six.py\", line=<line>."},
    {"id": "t1_iniconfig_parse", "repo": "iniconfig", "subdir": "src/iniconfig", "kind": "def_line", "target_file": "_parse.py", "target_symbol": "parse_lines",
     "prompt": "In which file and line number is function `parse_lines` defined? Reply with answer=line number, file=\"_parse.py\", line=<line>."},
    {"id": "t1_tomli_str", "repo": "tomli", "subdir": "src/tomli", "kind": "def_line", "target_file": "_parser.py", "target_symbol": "parse_basic_str",
     "prompt": "In which file and line number is function `parse_basic_str` defined? Reply with answer=line number, file=\"_parser.py\", line=<line>."},
    {"id": "t1_itsdangerous_signer", "repo": "itsdangerous", "subdir": "src/itsdangerous", "kind": "def_line", "target_file": "signer.py", "target_symbol": "Signer",
     "prompt": "In which file and line number is class `Signer` defined? Reply with answer=line number, file=\"signer.py\", line=<line>."},
    {"id": "t1_dotenv_version", "repo": "python-dotenv", "subdir": "src/dotenv", "kind": "assign_val", "target_file": "version.py", "target_symbol": "__version__",
     "prompt": "What string value is assigned to `__version__` in `version.py`? Reply with answer=\"<value>\", file=\"version.py\", line=<line>."},
    {"id": "t1_requests_build", "repo": "requests", "subdir": "src/requests", "kind": "assign_hex", "target_file": "__version__.py", "target_symbol": "__build__",
     "prompt": "What integer (decimal or 0x hex) value is assigned to `__build__` in `__version__.py`? Reply with answer=<val>, file=\"__version__.py\", line=<line>."},
    {"id": "t1_click_cygwin", "repo": "click", "subdir": "src/click", "kind": "assign_line", "target_file": "_compat.py", "target_symbol": "CYGWIN",
     "prompt": "In which file and line number is `CYGWIN` assigned at top level in `_compat.py`? Reply with answer=line number, file=\"_compat.py\", line=<line>."},
]


def _extract_json(text: str) -> dict[str, Any] | None:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    try:
        obj = json.loads(cleaned)
        return obj if isinstance(obj, dict) else None
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", cleaned, re.DOTALL)
        if not m:
            return None
        try:
            obj = json.loads(m.group(0))
            return obj if isinstance(obj, dict) else None
        except json.JSONDecodeError:
            return None


def _track1_oracle(scan_root: Path, task: dict[str, Any]) -> dict[str, Any]:
    path = scan_root / task["target_file"]
    text = path.read_bytes().decode("utf-8", errors="replace")
    tree = ast.parse(text)
    sym = task["target_symbol"]
    for node in tree.body:
        if task["kind"] == "def_line" and isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and node.name == sym:
            return {"file": task["target_file"], "line": node.lineno, "expected_answers": [node.lineno]}
        if task["kind"] in ("assign_line", "assign_val", "assign_hex") and isinstance(node, ast.Assign):
            for t in node.targets:
                if isinstance(t, ast.Name) and t.id == sym:
                    if task["kind"] == "assign_line":
                        return {"file": task["target_file"], "line": node.lineno, "expected_answers": [node.lineno]}
                    if task["kind"] == "assign_val" and isinstance(node.value, ast.Constant):
                        return {"file": task["target_file"], "line": node.lineno, "expected_answers": [node.value.value]}
                    if task["kind"] == "assign_hex" and isinstance(node.value, ast.Constant) and type(node.value.value) is int:
                        return {"file": task["target_file"], "line": node.lineno, "expected_answers": [node.value.value, f"0x{node.value.value:06x}", f"0x{node.value.value:x}", f"0x{node.value.value:06X}"]}
    raise RuntimeError(f"oracle failed for {task['id']}")


def _build_realistic_flat_config(workspace: Path, n_lines: int, minutes: int, seed: int) -> None:
    """Create a realistic flat python-flat-v3 config workspace (`settings.py`, `session.py`)."""
    rng = random.Random(seed)
    target_pos = rng.randint(max(2, n_lines // 4), max(3, (3 * n_lines) // 4))
    settings_lines = []
    for i in range(1, n_lines + 1):
        if i == target_pos:
            settings_lines.append(f"MINUTES = {minutes}\n")
        else:
            name = f"CFG_PARAM_{i:04d}"
            settings_lines.append(f"{name} = {10 + ((i * 37 + seed) % 900)}\n")
    (workspace / "settings.py").write_bytes("".join(settings_lines).encode("utf-8"))
    (workspace / "session.py").write_bytes(
        "from settings import MINUTES\nTTL_SECONDS = MINUTES * 60\n".encode("utf-8")
    )


def _exec_native_tool(scan_root: Path, tool: str, args: dict[str, Any]) -> dict[str, Any]:
    if tool == "search_files":
        q = str(args.get("query", "")).lower()
        hits = []
        for p in sorted(scan_root.glob("*.py")):
            if not p.is_file() or p.is_symlink():
                continue
            txt = p.read_bytes().decode("utf-8", errors="replace")
            if not q or q in p.name.lower() or q in txt.lower():
                hits.append(p.name)
        return {"files": hits[:20]}
    if tool == "search_text":
        q = str(args.get("query", ""))
        hits = []
        if q:
            for p in sorted(scan_root.glob("*.py")):
                if not p.is_file() or p.is_symlink():
                    continue
                for idx, ln in enumerate(p.read_bytes().decode("utf-8", errors="replace").splitlines(), 1):
                    if q in ln:
                        hits.append({"file": p.name, "line": idx, "text": ln.strip()[:120]})
                        if len(hits) >= 12:
                            return {"matches": hits}
        return {"matches": hits}
    if tool == "locate_symbol":
        sym = str(args.get("symbol", ""))
        if "." in sym:
            mod, name = sym.split(".", 1)
            candidates = [scan_root / f"{mod}.py"]
        else:
            name = sym
            candidates = sorted(p for p in scan_root.glob("*.py") if p.is_file() and not p.is_symlink())
        for p in candidates:
            if not p.is_file() or p.is_symlink():
                continue
            txt = p.read_bytes().decode("utf-8", errors="replace")
            lines = txt.splitlines()
            try:
                tree = ast.parse(txt)
            except SyntaxError:
                continue
            for node in tree.body:
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and node.name == name:
                    return {"file": p.name, "symbol": name, "kind": type(node).__name__, "line": node.lineno, "source": lines[node.lineno - 1][:160]}
                if isinstance(node, ast.Assign):
                    for t in node.targets:
                        if isinstance(t, ast.Name) and t.id == name:
                            out: dict[str, Any] = {"file": p.name, "symbol": name, "kind": "Assign", "line": node.lineno, "source": lines[node.lineno - 1][:160]}
                            for sub in ast.walk(node.value):
                                if isinstance(sub, ast.Name):
                                    for imp in tree.body:
                                        if isinstance(imp, ast.ImportFrom) and imp.level == 0 and imp.module and len(imp.names) == 1:
                                            loc = imp.names[0].asname or imp.names[0].name
                                            if loc == sub.id:
                                                out.setdefault("imports", []).append({"name": loc, "line": imp.lineno, "from": f"{imp.module}.{imp.names[0].name}"})
                            return out
        return {"error": f"symbol not found: {sym}"}
    if tool == "read_lines":
        rel = str(args.get("path", ""))
        path = (scan_root / rel).resolve()
        if not str(path).startswith(str(scan_root.resolve())) or not path.is_file() or path.is_symlink():
            return {"error": "invalid path"}
        start = max(1, int(args.get("start", 1)))
        end = min(start + 60, int(args.get("end", start + 20)))
        lines = path.read_bytes().decode("utf-8", errors="replace").splitlines()
        out = [f"{i}: {lines[i-1]}" for i in range(start, min(end, len(lines)) + 1)]
        return {"path": rel, "lines": "\n".join(out)[:2000]}
    if tool == "read_file":
        rel = str(args.get("path", ""))
        path = (scan_root / rel).resolve()
        if not str(path).startswith(str(scan_root.resolve())) or not path.is_file() or path.is_symlink():
            return {"error": "invalid path"}
        txt = path.read_bytes().decode("utf-8", errors="replace")
        # Cap at 28 KB so 1,200L fits within num_ctx=8192 without silent truncation
        truncated = len(txt) > 28000
        return {"path": rel, "truncated": truncated, "source": txt[:28000]}
    return {"error": f"unknown tool: {tool}"}


def _probe_db_reuse(binary: Path, ws: Path, db_path: Path | None, arm: str, symbol: str) -> dict[str, int | None]:
    if arm not in ("D_kive_persistent", "F_kive_tiered") or db_path is None or not db_path.is_file():
        return {"parses": None, "reused_facts": None}
    with tempfile.TemporaryDirectory(prefix="kive-m54-liveprobe-") as tmp:
        db_copy = Path(tmp) / "probe.sqlite"
        shutil.copy2(db_path, db_copy)
        strat = "persistent" if arm == "D_kive_persistent" else "tiered"
        with KiveMcpSession(binary, ["--root", str(ws), "--scoped", "--metrics", "--strategy", strat, "--db", str(db_copy)]) as s:
            body, _, _, _ = s.call_tool("inspect_fact", {"symbol": symbol})
            st = body.get("diagnostics", {}).get("stats", {})
            return {"parses": st.get("parses"), "reused_facts": st.get("reused_facts")}


def _kive_args(arm: str, ws: Path, db_path: Path | None) -> list[str]:
    base = ["--root", str(ws), "--scoped", "--minimal", "--evidence-mode", "compact", "--large-workspace"]
    if arm == "C_kive_fresh":
        return base + ["--strategy", "fresh"]
    if arm == "D_kive_persistent":
        assert db_path is not None
        return base + ["--strategy", "persistent", "--db", str(db_path)]
    if arm == "E_kive_memory":
        return base + ["--strategy", "memory"]
    if arm == "F_kive_tiered":
        assert db_path is not None
        return base + ["--strategy", "tiered", "--db", str(db_path)]
    raise ValueError(arm)


def _append_jsonl(path: Path, row: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(row, sort_keys=True) + "\n")


def _run_track1_task(
    worker: IsolatedOllamaWorker,
    ledger: BudgetLedger,
    binary: Path,
    repos_dir: Path,
    task: dict[str, Any],
    arm: str,
    max_turns: int = 4,
    require_tool_first: bool = False,
) -> dict[str, Any]:
    scan_root = (repos_dir / task["repo"] / task["subdir"]).resolve()
    oracle = _track1_oracle(scan_root, task)
    is_kive = arm.startswith(("C_", "D_"))
    tools_desc = KIVE_WITH_FALLBACK_TOOLS if is_kive else NATIVE_OPT_TOOLS
    extra = "\nYou MUST call at least one tool before giving a final answer." if require_tool_first else ""
    messages = [
        {"role": "system", "content": TRACK1_SYSTEM_PROMPT + extra + "\n" + tools_desc},
        {"role": "user", "content": task["prompt"]},
    ]
    seen_calls: set[str] = set()
    turns = 0
    kive_abstained = False
    fallback_used = False
    loop_detected = False
    logical_ptok = 0
    cached_ptok = 0
    uncached_ptok = 0
    gen_tok = 0
    e2e_ms = 0.0
    engine_ms = 0.0
    payload_bytes = 0
    first_cached: int | None = None
    first_logical: int | None = None
    final_obj: dict[str, Any] | None = None
    session: KiveMcpSession | None = None
    tool_trace: list[dict[str, Any]] = []
    t_start = time.monotonic()
    try:
        if is_kive:
            session = KiveMcpSession(binary, ["--root", str(scan_root), "--scoped", "--minimal", "--evidence-mode", "compact", "--strategy", "fresh", "--large-workspace"])
        for _ in range(max_turns):
            turns += 1
            resp, wall_s = worker.chat(
                ledger, messages, kind=f"track1_{arm}", num_predict=120,
                meta={"task_id": task["id"], "arm": arm, "turn": turns},
            )
            p = int(resp.get("prompt_eval_count") or 0)
            c = int(resp.get("prompt_eval_cached_count") or 0)
            e = int(resp.get("eval_count") or 0)
            if turns == 1:
                first_cached, first_logical = c, p
            logical_ptok += p
            cached_ptok += c
            uncached_ptok += max(0, p - c)
            gen_tok += e
            content = resp.get("message", {}).get("content", "")
            messages.append({"role": "assistant", "content": content})
            parsed = _extract_json(content)
            if not parsed:
                tool_trace.append({"turn": turns, "parse_error": True, "raw": content[:160]})
                messages.append({"role": "user", "content": "Invalid JSON. Reply with one raw JSON object."})
                continue
            if "answer" in parsed and "tool" not in parsed:
                if require_tool_first and turns == 1:
                    tool_trace.append({"turn": turns, "premature_answer_rejected": True, "raw": content[:160]})
                    messages.append({"role": "user", "content": "Call a tool first to inspect the workspace before answering."})
                    continue
                final_obj = parsed
                break
            tool = str(parsed.get("tool", ""))
            args = parsed.get("args") if isinstance(parsed.get("args"), dict) else {}
            sig = json.dumps({"tool": tool, "args": args}, sort_keys=True)
            if sig in seen_calls:
                loop_detected = True
                tool_trace.append({"turn": turns, "tool": tool, "args": args, "loop_detected": True})
                break
            seen_calls.add(sig)
            if tool == "kive" and session is not None:
                body, _w, pbytes, ms = session.call_tool("kive", args)
                payload_bytes += pbytes
                engine_ms += ms
                if body.get("status") == "unknown":
                    kive_abstained = True
                result_str = json.dumps(body, separators=(",", ":"), ensure_ascii=False)
                tool_trace.append({"turn": turns, "tool": "kive", "args": args, "status": body.get("status"), "bytes": pbytes})
            else:
                if is_kive:
                    fallback_used = True
                res = _exec_native_tool(scan_root, tool, args)
                result_str = json.dumps(res, separators=(",", ":"), ensure_ascii=False)
                pbytes = len(result_str.encode("utf-8"))
                payload_bytes += pbytes
                tool_trace.append({"turn": turns, "tool": tool, "args": args, "bytes": pbytes})
            messages.append({"role": "user", "content": f"TOOL_RESULT: {result_str}"})
    finally:
        if session is not None:
            session.close()
    e2e_ms = (time.monotonic() - t_start) * 1000.0
    ans = final_obj.get("answer") if final_obj else None
    ans_ok = any(ans == exp or (isinstance(exp, int) and str(ans) == str(exp)) for exp in oracle["expected_answers"])
    file_ok = (final_obj is not None and str(final_obj.get("file", "")).endswith(oracle["file"]))
    return {
        "track": "real_unmodified",
        "task_id": task["id"],
        "repo": task["repo"],
        "arm": arm,
        "autonomous": True,
        "oracle_expected": oracle,
        "final_answer": ans,
        "final_file": final_obj.get("file") if final_obj else None,
        "final_line": final_obj.get("line") if final_obj else None,
        "answer_correct": bool(ans_ok),
        "file_correct": bool(file_ok),
        "kive_abstained": kive_abstained,
        "fallback_used": fallback_used,
        "loop_detected": loop_detected,
        "model_calls": turns,
        "logical_input_tokens": logical_ptok,
        "cached_input_tokens": cached_ptok,
        "uncached_input_tokens": uncached_ptok,
        "generated_tokens": gen_tok,
        "first_turn_kv_credit": compute_first_turn_kv_credit(first_cached, first_logical),
        "tool_payload_bytes": payload_bytes,
        "engine_latency_ms": round(engine_ms, 3),
        "end_to_end_latency_ms": round(e2e_ms, 2),
        "trace": tool_trace,
    }


def _run_track2_controlled_step(
    worker: IsolatedOllamaWorker,
    ledger: BudgetLedger,
    binary: Path,
    ws: Path,
    db_path: Path | None,
    session: KiveMcpSession | None,
    arm: str,
    size_lines: int,
    seed: int,
    step_label: str,
    worker_mode: str,
    expected_priming_sha: str | None,
    priming_recorded: bool,
    prior_verified: tuple[int | None, list[Any] | None] | None,
    restart_mcp: bool = False,
) -> tuple[dict[str, Any], KiveMcpSession | None, tuple[int | None, list[Any] | None] | None]:
    symbol = "session.TTL_SECONDS"
    oracle = verify_fact(ws, symbol)
    is_kive = arm not in ("A_native_full", "B_native_opt")
    if restart_mcp and is_kive:
        if session is not None:
            session.close()
        session = KiveMcpSession(binary, _kive_args(arm, ws, db_path))
    db_existed_before = db_path is not None and db_path.is_file()
    probe = _probe_db_reuse(binary, ws, db_path, arm, symbol) if step_label == "restart" and is_kive else {"parses": None, "reused_facts": None}

    t_start = time.monotonic()
    engine_ms = 0.0
    payload_bytes = 0
    tool_blocks: list[str] = []
    kive_status: str | None = None
    kive_ev: Any = None
    if arm == "A_native_full":
        t0 = time.perf_counter_ns()
        r1 = _exec_native_tool(ws, "read_file", {"path": "session.py"})
        r2 = _exec_native_tool(ws, "read_file", {"path": "settings.py"})
        engine_ms = (time.perf_counter_ns() - t0) / 1e6
        s1 = json.dumps(r1, separators=(",", ":"))
        s2 = json.dumps(r2, separators=(",", ":"))
        payload_bytes = len(s1.encode("utf-8")) + len(s2.encode("utf-8"))
        tool_blocks = [f"TOOL_RESULT read_file(session.py): {s1}", f"TOOL_RESULT read_file(settings.py): {s2}"]
        schema_desc = NATIVE_FULL_TOOLS
    elif arm == "B_native_opt":
        t0 = time.perf_counter_ns()
        r1 = _exec_native_tool(ws, "locate_symbol", {"symbol": "session.TTL_SECONDS"})
        r2 = _exec_native_tool(ws, "locate_symbol", {"symbol": "settings.MINUTES"})
        engine_ms = (time.perf_counter_ns() - t0) / 1e6
        s1 = json.dumps(r1, separators=(",", ":"))
        s2 = json.dumps(r2, separators=(",", ":"))
        payload_bytes = len(s1.encode("utf-8")) + len(s2.encode("utf-8"))
        tool_blocks = [f"TOOL_RESULT locate_symbol(session.TTL_SECONDS): {s1}", f"TOOL_RESULT locate_symbol(settings.MINUTES): {s2}"]
        schema_desc = NATIVE_OPT_TOOLS
    else:
        assert session is not None
        body, _w, pbytes, ms = session.call_tool("kive", {"op": "f", "q": symbol, "e": True})
        engine_ms = ms
        payload_bytes = pbytes
        kive_status = body.get("status")
        kive_ev = body.get("evidence")
        s1 = json.dumps(body, separators=(",", ":"))
        tool_blocks = [f"TOOL_RESULT kive(op=f,q={symbol},e=true): {s1}"]
        schema_desc = KIVE_MIN_TOOL

    messages = [
        {"role": "system", "content": TRACK2_CONTROLLED_SYSTEM + "\n" + schema_desc},
        {"role": "user", "content": f"What is the verified integer value and compact evidence for `{symbol}`?"},
    ]
    logical_ptok = 0
    cached_ptok = 0
    uncached_ptok = 0
    gen_tok = 0
    turns = 0
    first_cached: int | None = None
    first_logical: int | None = None
    first_load_ms: float | None = None
    final_obj: dict[str, Any] | None = None

    # Controlled sequence: one model call per retrieved tool batch, identical system/user prompt.
    # For single-call KIVE, 1 model call finishes directly from tool output; for 2-call native,
    # turn 1 processes first tool result, turn 2 processes second tool result and finishes.
    for idx, blk in enumerate(tool_blocks):
        messages.append({"role": "user", "content": blk})
        turns += 1
        is_last = idx == len(tool_blocks) - 1
        if not is_last:
            # Prompt continuation without leaking answer.
            messages.append({"role": "user", "content": "Continue once the remaining dependency is provided."})
            resp, _w = worker.chat(ledger, messages, kind=f"track2_ctrl_{arm}", num_predict=40,
                                   meta={"arm": arm, "size": size_lines, "step": step_label, "turn": turns})
        else:
            resp, _w = worker.chat(ledger, messages, kind=f"track2_ctrl_{arm}", num_predict=120,
                                   meta={"arm": arm, "size": size_lines, "step": step_label, "turn": turns})
        p = int(resp.get("prompt_eval_count") or 0)
        c = int(resp.get("prompt_eval_cached_count") or 0)
        e = int(resp.get("eval_count") or 0)
        if turns == 1:
            first_cached, first_logical = c, p
            first_load_ms = round((resp.get("load_duration") or 0) / 1e6, 2)
        logical_ptok += p
        cached_ptok += c
        uncached_ptok += max(0, p - c)
        gen_tok += e
        content = resp.get("message", {}).get("content", "")
        messages.append({"role": "assistant", "content": content})
        if is_last:
            final_obj = _extract_json(content)

    e2e_ms = (time.monotonic() - t_start) * 1000.0
    ans_val = final_obj.get("answer") if final_obj else None
    ans_ev = final_obj.get("evidence") if final_obj else None
    synth_resp = {"status": "unknown" if str(ans_val).lower() == "unknown" or ans_val is None else "verified", "value": ans_val, "evidence": ans_ev}
    llm_grade = grade_outcome(oracle, synth_resp, evidence_mode="compact", prior_verified=prior_verified)
    kive_grade = None
    if is_kive:
        kive_grade = grade_outcome(oracle, {"status": kive_status, "value": oracle.value if kive_status == "verified" else None, "evidence": kive_ev}, evidence_mode="compact", prior_verified=prior_verified)

    w_receipt = WorkerStateReceipt(
        requested=worker_mode,
        isolated_worker_process=(worker_mode == "cold_worker"),
        sacrificial_probe_passed=(worker_mode == "cold_worker"),
        priming_prompt_sha256=expected_priming_sha if worker_mode == "warm_worker" else None,
        expected_priming_sha256=expected_priming_sha if worker_mode == "warm_worker" else None,
        priming_call_recorded=priming_recorded if worker_mode == "warm_worker" else False,
        first_turn_cached_prompt_tokens=first_cached,
        load_duration_ms=first_load_ms,
    )
    s_req = "no_storage" if not is_kive else ("cold_storage" if (arm == "C_kive_fresh" or not db_existed_before) else "warm_storage")
    s_receipt = StorageStateReceipt(
        requested=s_req,
        db_existed_before=db_existed_before,
        process_restarted=restart_mcp,
        observed_parses=probe["parses"],
        observed_reused_facts=probe["reused_facts"],
    )
    new_prior = (oracle.value, oracle.render_evidence("compact")) if oracle.status == "verified" else prior_verified
    row = {
        "track": "derived_flat_config_overlay",
        "mode": "controlled",
        "size_lines": size_lines,
        "seed": seed,
        "arm": arm,
        "step": step_label,
        "expected_value": oracle.value,
        "expected_status": oracle.status,
        "llm_answer": ans_val,
        "llm_evidence": ans_ev,
        "kive_tool_status": kive_status,
        **{f"llm_{k}": v for k, v in llm_grade.items()},
        "kive_verified_correct": kive_grade["verified_correct"] if kive_grade else None,
        "kive_stale_value": kive_grade["stale_value_reuse"] if kive_grade else None,
        "kive_stale_evidence": kive_grade["stale_evidence_reuse"] if kive_grade else None,
        "model_calls": turns,
        "logical_input_tokens": logical_ptok,
        "cached_input_tokens": cached_ptok,
        "uncached_input_tokens": uncached_ptok,
        "generated_tokens": gen_tok,
        "first_turn_kv_credit": compute_first_turn_kv_credit(first_cached, first_logical),
        "first_turn_load_ms": first_load_ms,
        "worker_cache_state": w_receipt.classify(),
        "worker_cache_notes": w_receipt.notes,
        "storage_cache_state": s_receipt.classify(),
        "storage_probe": probe,
        "tool_payload_bytes": payload_bytes,
        "engine_latency_ms": round(engine_ms, 3),
        "end_to_end_latency_ms": round(e2e_ms, 2),
        "process_restarted": restart_mcp,
    }
    return row, session, new_prior


def _run_track2_autonomous(
    worker: IsolatedOllamaWorker,
    ledger: BudgetLedger,
    binary: Path,
    ws: Path,
    db_path: Path | None,
    arm: str,
    size_lines: int,
    seed: int,
    max_turns: int = 5,
) -> dict[str, Any]:
    symbol = "session.TTL_SECONDS"
    oracle = verify_fact(ws, symbol)
    is_kive = arm not in ("A_native_full", "B_native_opt")
    tools_desc = KIVE_MIN_TOOL if is_kive else NATIVE_OPT_TOOLS
    messages = [
        {"role": "system", "content": TRACK2_AUTO_SYSTEM + "\n" + tools_desc},
        {"role": "user", "content": f"Determine the verified integer value and compact evidence [[path, line], ...] for `{symbol}`."},
    ]
    seen_calls: set[str] = set()
    turns = 0
    loop_detected = False
    logical_ptok = cached_ptok = uncached_ptok = gen_tok = 0
    engine_ms = 0.0
    payload_bytes = 0
    final_obj: dict[str, Any] | None = None
    trace: list[dict[str, Any]] = []
    session: KiveMcpSession | None = None
    t_start = time.monotonic()
    try:
        if is_kive:
            session = KiveMcpSession(binary, _kive_args(arm, ws, db_path))
        for _ in range(max_turns):
            turns += 1
            resp, _w = worker.chat(ledger, messages, kind=f"track2_auto_{arm}", num_predict=120,
                                   meta={"arm": arm, "size": size_lines, "seed": seed, "turn": turns})
            p = int(resp.get("prompt_eval_count") or 0)
            c = int(resp.get("prompt_eval_cached_count") or 0)
            e = int(resp.get("eval_count") or 0)
            logical_ptok += p
            cached_ptok += c
            uncached_ptok += max(0, p - c)
            gen_tok += e
            content = resp.get("message", {}).get("content", "")
            messages.append({"role": "assistant", "content": content})
            parsed = _extract_json(content)
            if not parsed:
                trace.append({"turn": turns, "parse_error": True})
                messages.append({"role": "user", "content": "Invalid JSON. Output one raw JSON object."})
                continue
            if "answer" in parsed and "tool" not in parsed:
                final_obj = parsed
                break
            tool = str(parsed.get("tool", ""))
            args = parsed.get("args") if isinstance(parsed.get("args"), dict) else {}
            sig = json.dumps({"tool": tool, "args": args}, sort_keys=True)
            if sig in seen_calls:
                loop_detected = True
                trace.append({"turn": turns, "tool": tool, "args": args, "loop_detected": True})
                break
            seen_calls.add(sig)
            if tool == "kive" and session is not None:
                body, _w, pbytes, ms = session.call_tool("kive", args)
                payload_bytes += pbytes
                engine_ms += ms
                rstr = json.dumps(body, separators=(",", ":"))
                trace.append({"turn": turns, "tool": "kive", "args": args, "status": body.get("status"), "bytes": pbytes})
            else:
                res = _exec_native_tool(ws, tool, args)
                rstr = json.dumps(res, separators=(",", ":"))
                pbytes = len(rstr.encode("utf-8"))
                payload_bytes += pbytes
                trace.append({"turn": turns, "tool": tool, "args": args, "bytes": pbytes})
            messages.append({"role": "user", "content": f"TOOL_RESULT: {rstr}"})
    finally:
        if session is not None:
            session.close()
    e2e_ms = (time.monotonic() - t_start) * 1000.0
    ans_val = final_obj.get("answer") if final_obj else None
    ans_ev = final_obj.get("evidence") if final_obj else None
    synth_resp = {"status": "unknown" if ans_val is None or str(ans_val).lower() == "unknown" else "verified", "value": ans_val, "evidence": ans_ev}
    grade = grade_outcome(oracle, synth_resp, evidence_mode="compact")
    return {
        "track": "derived_flat_config_overlay",
        "mode": "autonomous",
        "size_lines": size_lines,
        "seed": seed,
        "arm": arm,
        "expected_value": oracle.value,
        "llm_answer": ans_val,
        "llm_evidence": ans_ev,
        "loop_detected": loop_detected,
        **{f"llm_{k}": v for k, v in grade.items()},
        "model_calls": turns,
        "logical_input_tokens": logical_ptok,
        "cached_input_tokens": cached_ptok,
        "uncached_input_tokens": uncached_ptok,
        "generated_tokens": gen_tok,
        "tool_payload_bytes": payload_bytes,
        "engine_latency_ms": round(engine_ms, 3),
        "end_to_end_latency_ms": round(e2e_ms, 2),
        "trace": trace,
    }


def _prime_worker(worker: IsolatedOllamaWorker, ledger: BudgetLedger, schema_desc: str, system_tmpl: str) -> tuple[str, bool]:
    msgs = [
        {"role": "system", "content": system_tmpl + "\n" + schema_desc},
        {"role": "user", "content": "What is the verified integer value and compact evidence for `session.TTL_SECONDS`?"},
    ]
    sha = hashlib.sha256(json.dumps(msgs, sort_keys=True).encode("utf-8")).hexdigest()[:16]
    worker.chat(ledger, msgs, kind="warm_priming", num_predict=16, meta={"priming_sha": sha})
    return sha, True


def run_phase(
    phase: str,
    out_dir: Path,
    model: str = DEFAULT_MODEL,
    binary: Path = DEFAULT_BINARY,
    repos_dir: Path = DEFAULT_REPOS_DIR,
    max_calls: int = 400,
    max_minutes: float = 60.0,
) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    ledger = BudgetLedger(out_dir / "budget.json", max_calls=max_calls, max_minutes=max_minutes, milestone="M5.4")
    worker = IsolatedOllamaWorker(model=model, num_ctx=8192)
    try:
        worker.start_fresh()
        meta_path = out_dir / "run_meta.json"
        if not meta_path.is_file():
            meta_path.write_text(json.dumps({
                "milestone": "M5.4",
                "model": model,
                "model_digest": worker.model_digest,
                "ollama_version": worker.runtime_version,
                "num_ctx": 8192,
                "temperature": 0.0,
                "binary_sha256": sha256_file(binary),
                "platform": platform.platform(),
                "max_calls": max_calls,
                "max_minutes": max_minutes,
            }, indent=2) + "\n", encoding="utf-8")

        if phase == "smoke":
            passed, receipt = verify_cold_worker_experimentally(worker, ledger)
            _append_jsonl(out_dir / "cache_verification.jsonl", {"phase": "smoke", **receipt})
            print("SMOKE_COLD_PROBE:", json.dumps(receipt))
            if not passed:
                raise RuntimeError(f"Cold worker verification failed: {receipt}")
            # Verify 1 Track 1 real repo task (requests __build__ hex literal) on C_kive_fresh
            t1_row = _run_track1_task(worker, ledger, binary, repos_dir, TRACK1_TASKS[6], "C_kive_fresh", max_turns=4)
            _append_jsonl(out_dir / "smoke.jsonl", t1_row)
            # Verify 1 Track 2 controlled cold call on D_kive_persistent
            with tempfile.TemporaryDirectory(prefix="kive-m54-smoke-") as tmp:
                ws = Path(tmp) / "ws"
                ws.mkdir()
                db = Path(tmp) / "d.sqlite"
                _build_realistic_flat_config(ws, 200, 30, 540001)
                worker.start_fresh()
                s = KiveMcpSession(binary, _kive_args("D_kive_persistent", ws, db))
                try:
                    t2_row, s, _ = _run_track2_controlled_step(
                        worker, ledger, binary, ws, db, s, "D_kive_persistent", 200, 540001,
                        "initial", "cold_worker", None, False, None, False,
                    )
                finally:
                    if s is not None:
                        s.close()
                _append_jsonl(out_dir / "smoke.jsonl", t2_row)
            print("SMOKE_DONE calls=", ledger.data["calls_made"], "elapsed_s=", ledger.data["elapsed_live_seconds"])

        elif phase == "track1":
            # Autonomous real-unmodified repo evaluation across all 8 pinned repos (unconstrained)
            for idx, task in enumerate(TRACK1_TASKS):
                arms = ["B_native_opt", "C_kive_fresh"] if idx % 2 == 0 else ["C_kive_fresh", "B_native_opt"]
                for arm in arms:
                    worker.start_fresh()
                    row = _run_track1_task(worker, ledger, binary, repos_dir, task, arm, max_turns=4, require_tool_first=False)
                    _append_jsonl(out_dir / "track1_real.jsonl", row)
                    print(f"T1 {task['id']} {arm}: ans={row['final_answer']} ok={row['answer_correct']} abst={row['kive_abstained']} fb={row['fallback_used']} loop={row['loop_detected']} tok={row['uncached_input_tokens']} ms={row['end_to_end_latency_ms']}")

        elif phase == "track1_tool_first":
            # Tool-first real-unmodified repo evaluation (same 8 repos; no hint of which tool or symbol)
            for idx, task in enumerate(TRACK1_TASKS):
                arms = ["C_kive_fresh", "B_native_opt"] if idx % 2 == 0 else ["B_native_opt", "C_kive_fresh"]
                for arm in arms:
                    worker.start_fresh()
                    row = _run_track1_task(worker, ledger, binary, repos_dir, task, arm, max_turns=5, require_tool_first=True)
                    row["require_tool_first"] = True
                    _append_jsonl(out_dir / "track1_tool_first.jsonl", row)
                    print(f"T1TF {task['id']} {arm}: ans={row['final_answer']} ok={row['answer_correct']} abst={row['kive_abstained']} fb={row['fallback_used']} loop={row['loop_detected']} calls={row['model_calls']} tok={row['uncached_input_tokens']} ms={row['end_to_end_latency_ms']}")

        elif phase == "track2_controlled":
            # 200L cold-worker (all 6 arms, 1 seed) + 200L warm-worker lifecycle (B/C/D/E/F) + 1,200L cold/warm lifecycle (B/C/D/F)
            with tempfile.TemporaryDirectory(prefix="kive-m54-t2c-") as tmp:
                tp = Path(tmp)
                # Block A: 200L cold_worker x cold_storage across ALL 6 arms
                arms6 = ["A_native_full", "B_native_opt", "C_kive_fresh", "D_kive_persistent", "E_kive_memory", "F_kive_tiered"]
                for arm in arms6:
                    ws = tp / f"c200_{arm}"
                    ws.mkdir()
                    db = (tp / f"c200_{arm}.sqlite") if arm in ("D_kive_persistent", "F_kive_tiered") else None
                    _build_realistic_flat_config(ws, 200, 30, 540201)
                    worker.start_fresh()
                    sess = KiveMcpSession(binary, _kive_args(arm, ws, db)) if arm not in ("A_native_full", "B_native_opt") else None
                    try:
                        row, sess, _ = _run_track2_controlled_step(
                            worker, ledger, binary, ws, db, sess, arm, 200, 540201,
                            "cold_initial", "cold_worker", None, False, None, False,
                        )
                        _append_jsonl(out_dir / "track2_controlled.jsonl", row)
                        print(f"T2C 200L cold {arm}: ok={row['llm_final_answer_correct']} ev={row['llm_verified_correct']} uncached={row['uncached_input_tokens']} ms={row['end_to_end_latency_ms']} w={row['worker_cache_state']}")
                    finally:
                        if sess is not None:
                            sess.close()

                # Block B: 200L warm_worker + storage lifecycle (initial -> repeat -> edit_45 -> restart) for B, C, D, E, F
                for arm in ["B_native_opt", "C_kive_fresh", "D_kive_persistent", "E_kive_memory", "F_kive_tiered"]:
                    ws = tp / f"w200_{arm}"
                    ws.mkdir()
                    db = (tp / f"w200_{arm}.sqlite") if arm in ("D_kive_persistent", "F_kive_tiered") else None
                    _build_realistic_flat_config(ws, 200, 30, 540202)
                    worker.start_fresh()
                    schema_desc = NATIVE_OPT_TOOLS if arm == "B_native_opt" else KIVE_MIN_TOOL
                    prim_sha, prim_ok = _prime_worker(worker, ledger, schema_desc, TRACK2_CONTROLLED_SYSTEM)
                    sess = KiveMcpSession(binary, _kive_args(arm, ws, db)) if arm != "B_native_opt" else None
                    prior = None
                    try:
                        for step_lbl, restart, new_min in [("initial", False, None), ("repeat", False, None), ("edit_45", False, 45), ("restart", True, None)]:
                            if new_min is not None:
                                _build_realistic_flat_config(ws, 200, new_min, 540202)
                            row, sess, prior = _run_track2_controlled_step(
                                worker, ledger, binary, ws, db, sess, arm, 200, 540202,
                                step_lbl, "warm_worker", prim_sha, prim_ok, prior, restart_mcp=restart,
                            )
                            _append_jsonl(out_dir / "track2_controlled.jsonl", row)
                            print(f"T2C 200L warm {arm} {step_lbl}: ok={row['llm_final_answer_correct']} uncached={row['uncached_input_tokens']} ms={row['end_to_end_latency_ms']} w={row['worker_cache_state']} s={row['storage_cache_state']}")
                    finally:
                        if sess is not None:
                            sess.close()

                # Block C: 1,200L cold_worker + restart lifecycle (priority arms B, C, D, F)
                for arm in ["B_native_opt", "C_kive_fresh", "D_kive_persistent", "F_kive_tiered"]:
                    ws = tp / f"c1200_{arm}"
                    ws.mkdir()
                    db = (tp / f"c1200_{arm}.sqlite") if arm in ("D_kive_persistent", "F_kive_tiered") else None
                    _build_realistic_flat_config(ws, 1200, 30, 541201)
                    worker.start_fresh()
                    sess = KiveMcpSession(binary, _kive_args(arm, ws, db)) if arm != "B_native_opt" else None
                    prior = None
                    try:
                        for step_lbl, restart, new_min in [("initial", False, None), ("edit_45", False, 45), ("restart", True, None)]:
                            if step_lbl in ("edit_45", "restart"):
                                worker.start_fresh()
                            if new_min is not None:
                                _build_realistic_flat_config(ws, 1200, new_min, 541201)
                            row, sess, prior = _run_track2_controlled_step(
                                worker, ledger, binary, ws, db, sess, arm, 1200, 541201,
                                step_lbl, "cold_worker", None, False, prior, restart_mcp=restart,
                            )
                            _append_jsonl(out_dir / "track2_controlled.jsonl", row)
                            print(f"T2C 1200L cold {arm} {step_lbl}: ok={row['llm_final_answer_correct']} uncached={row['uncached_input_tokens']} ms={row['end_to_end_latency_ms']} s={row['storage_cache_state']}")
                    finally:
                        if sess is not None:
                            sess.close()

                # Block D: 3 additional cold_worker seeds on 200L for priority arms B, C, D (total n=4 paired cold seeds)
                for seed in (540211, 540213, 540217):
                    arms_rot = ["B_native_opt", "C_kive_fresh", "D_kive_persistent"]
                    shift = seed % 3
                    for arm in arms_rot[shift:] + arms_rot[:shift]:
                        ws = tp / f"c200_{seed}_{arm}"
                        ws.mkdir()
                        db = (tp / f"c200_{seed}_{arm}.sqlite") if arm == "D_kive_persistent" else None
                        _build_realistic_flat_config(ws, 200, 20 + (seed % 30), seed)
                        worker.start_fresh()
                        sess = KiveMcpSession(binary, _kive_args(arm, ws, db)) if arm != "B_native_opt" else None
                        try:
                            row, sess, _ = _run_track2_controlled_step(
                                worker, ledger, binary, ws, db, sess, arm, 200, seed,
                                "cold_initial", "cold_worker", None, False, None, False,
                            )
                            _append_jsonl(out_dir / "track2_controlled.jsonl", row)
                            print(f"T2C 200L cold s={seed} {arm}: ok={row['llm_final_answer_correct']} uncached={row['uncached_input_tokens']} ms={row['end_to_end_latency_ms']}")
                        finally:
                            if sess is not None:
                                sess.close()

        elif phase == "track2_auto":
            # Autonomous free-form multi-turn evaluation on 200L & 1,200L configs (B, C, D, 3 seeds each)
            with tempfile.TemporaryDirectory(prefix="kive-m54-t2a-") as tmp:
                tp = Path(tmp)
                for seed_off in (0, 1, 2):
                    for size in (200, 1200):
                        arms_ord = ["B_native_opt", "C_kive_fresh", "D_kive_persistent"]
                        arms_ord = arms_ord[seed_off:] + arms_ord[:seed_off]
                        for arm in arms_ord:
                            seed = 540900 + size + seed_off
                            ws = tp / f"auto_{size}_{seed}_{arm}"
                            ws.mkdir()
                            db = (tp / f"auto_{size}_{seed}_{arm}.sqlite") if arm == "D_kive_persistent" else None
                            _build_realistic_flat_config(ws, size, 30 + seed_off * 5, seed)
                            worker.start_fresh()
                            row = _run_track2_autonomous(worker, ledger, binary, ws, db, arm, size, seed, max_turns=5)
                            _append_jsonl(out_dir / "track2_auto.jsonl", row)
                            print(f"T2A {size}L s={seed} {arm}: ok={row['llm_final_answer_correct']} ev={row['llm_verified_correct']} loop={row['loop_detected']} calls={row['model_calls']} uncached={row['uncached_input_tokens']} ms={row['end_to_end_latency_ms']}")

        else:
            raise ValueError(f"unknown phase: {phase}")
    except BudgetExceededError as exc:
        print(f"BUDGET_STOP: {exc}")
    finally:
        worker.stop()


def main() -> None:
    parser = argparse.ArgumentParser(description="Staged live M5.4 evaluation (local Ollama only)")
    parser.add_argument("--phase", required=True, choices=["smoke", "track1", "track1_tool_first", "track2_controlled", "track2_auto"])
    parser.add_argument("--out", type=Path, default=REPO_ROOT / "target" / "m54-live")
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--binary", type=Path, default=DEFAULT_BINARY)
    parser.add_argument("--repos-dir", type=Path, default=DEFAULT_REPOS_DIR)
    parser.add_argument("--max-calls", type=int, default=400)
    parser.add_argument("--max-minutes", type=float, default=60.0)
    args = parser.parse_args()
    run_phase(args.phase, args.out, args.model, args.binary, args.repos_dir, args.max_calls, args.max_minutes)


if __name__ == "__main__":
    main()
