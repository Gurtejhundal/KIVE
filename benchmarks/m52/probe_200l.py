"""Controlled 11-call 200L Ollama probe (499/500 total M5.2 budget).

Separately labeled from Run 1 (unconstrained 120 rows) and Run 2 (free-form
canonical 32 rows). Removes the literal `module.NAME` placeholder and uses
strict argument enums (matching M5.1 sensitivity probe style) to measure the
actual Qwen2.5-Coder 1.5B prompt_eval_count, prompt_eval_cached_count, and
end-to-end latency on the previously unreached 200-line realistic fixture.
"""

from __future__ import annotations

import contextlib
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


def run_probe_arm(ledger: r52.BudgetLedger, opts: dict, mode: str, root: Path, db: Path, oracle):
    sym, exp_val, exp_rel, exp_line0 = oracle
    margs = r52._mcp_args("B_kive_minimal_inline", root, db) if "kive" in mode else None
    mcp = KiveMcpSession(r52.DEFAULT_BINARY, margs) if margs else None
    nat = r52.NativeWorkspace(root)
    if mode == "A_native_full_file":
        sys_txt = "Find the exact integer value of session.TTL_SECONDS. Read both session.py and settings.py before answering. Set value=null on tool calls."
        base_actions = ["read_file"]
        arg_enum_map = {"read_file": ["session.py", "settings.py"]}
    elif mode == "A_native_opt":
        sys_txt = "Find the exact integer value of session.TTL_SECONDS. Use locate_symbol on session.TTL_SECONDS and settings.MINUTES before answering. Set value=null on tool calls."
        base_actions = ["locate_symbol"]
        arg_enum_map = {"locate_symbol": ["session.TTL_SECONDS", "settings.MINUTES"]}
    elif mode == "B_kive_minimal_inline":
        sys_txt = "Find the exact integer value of session.TTL_SECONDS using kive_fact (returns value and supporting evidence). Set value=null on tool calls."
        base_actions = ["kive_fact"]
        arg_enum_map = {"kive_fact": ["session.TTL_SECONDS"]}
    else:
        sys_txt = "Find the exact integer value of session.TTL_SECONDS using kive_fact, then call kive_evidence with the returned ref before answering. Set value=null on tool calls."
        base_actions = ["kive_fact"]
        arg_enum_map = {"kive_fact": ["session.TTL_SECONDS"]}

    messages = [
        {"role": "system", "content": sys_txt},
        {"role": "user", "content": "What is the exact integer value of session.TTL_SECONDS now?"},
    ]
    trace = []
    seen = set()
    ref_id = None
    ev_fetched = False
    latest_val = None
    latest_ev = []
    pt = gt = ct = pe_ns = ev_ns = 0
    resp_bytes = 0
    t0 = time.perf_counter()
    final_val = None
    answered = False
    try:
        for turn in range(4):
            if mode == "C_kive_minimal_progressive" and ref_id and not ev_fetched:
                allowed = ["kive_evidence"]
                arg_vals = [ref_id]
            elif mode == "A_native_full_file":
                rem = [f for f in ("session.py", "settings.py") if ("read_file", f) not in seen]
                allowed = (["read_file"] if rem else []) + (["answer"] if not rem else [])
                arg_vals = rem if rem else [None]
            elif mode == "A_native_opt":
                rem = [s for s in ("session.TTL_SECONDS", "settings.MINUTES") if ("locate_symbol", s) not in seen]
                allowed = (["locate_symbol"] if rem else []) + (["answer"] if not rem else [])
                arg_vals = rem if rem else [None]
            elif mode == "B_kive_minimal_inline":
                allowed = ["answer"] if ev_fetched else ["kive_fact"]
                arg_vals = [None] if ev_fetched else ["session.TTL_SECONDS"]
            else:
                allowed = ["answer"] if ev_fetched else ["kive_fact"]
                arg_vals = [None] if ev_fetched else ["session.TTL_SECONDS"]

            schema = {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": allowed},
                    "arg": {"enum": arg_vals},
                    "value": {"type": ["integer", "null"]},
                },
                "required": ["action", "arg", "value"],
                "additionalProperties": False,
            }
            ledger.record_chat_call()
            r = r52._api("chat", {"model": r52.MODEL_NAME, "stream": False, "messages": messages, "format": schema, "options": opts})
            p_c = int(r.get("prompt_eval_count") or 0)
            c_c = int(r.get("prompt_eval_cached_count") or 0)
            g_c = int(r.get("eval_count") or 0)
            pt += p_c
            ct += c_c
            gt += g_c
            pe_ns += int(r.get("prompt_eval_duration") or 0)
            ev_ns += int(r.get("eval_duration") or 0)
            choice = json.loads(r["message"]["content"])
            action, arg, val = choice["action"], choice["arg"], choice["value"]
            step = {"turn": turn, "raw_choice": choice, "prompt_eval_count": p_c, "prompt_eval_cached_count": c_c, "eval_count": g_c, "prompt_eval_duration_ms": round((r.get("prompt_eval_duration") or 0) / 1e6, 2)}
            if action == "answer":
                final_val = val
                answered = True
                trace.append(step)
                break
            seen.add((action, arg))
            messages.append({"role": "assistant", "content": json.dumps({"action": action, "arg": arg, "value": None}, separators=(",", ":"))})
            if action == "read_file":
                data = nat.read_file(arg)
            elif action == "locate_symbol":
                data = nat.locate_symbol(arg)
            elif action == "kive_fact" and mcp is not None:
                inline = (mode == "B_kive_minimal_inline")
                data, _, _, _ = mcp.call_tool("kive", {"op": "f", "q": arg, **({"e": True} if inline else {})})
                latest_val = data.get("value")
                ref_id = data.get("ref")
                if inline:
                    latest_ev = data.get("evidence", [])
                    ev_fetched = True
            elif action == "kive_evidence" and mcp is not None:
                data, _, _, _ = mcp.call_tool("kive", {"op": "e", "q": arg})
                latest_ev = data.get("evidence", [])
                ev_fetched = True
            txt = json.dumps(data, separators=(",", ":"), ensure_ascii=False)
            resp_bytes += len(txt.encode("utf-8"))
            step["tool_result_bytes"] = len(txt.encode("utf-8"))
            trace.append(step)
            messages.append({"role": "user", "content": f"Tool result ({action}): {txt}"})
    finally:
        if mcp is not None:
            mcp.close()

    ms = (time.perf_counter() - t0) * 1000.0
    if "kive" in mode:
        ev_ok, _ = wl.verify_evidence(root, latest_ev, exp_rel)
        ev_ok = ev_ok and latest_ev[0]["line"] == exp_line0
    else:
        ev_ok = all(nat.has_visited_file(f) for f in set(exp_rel)) and nat.has_visited_line(exp_rel[0], exp_line0)
    ok = bool(answered and final_val == exp_val and ev_ok)
    return {
        "arm": mode,
        "line_count": 200,
        "expected_value": exp_val,
        "expected_line0": exp_line0,
        "final_value": final_val,
        "task_correct": ok,
        "evidence_correct": ev_ok,
        "model_calls": len(trace),
        "prompt_tokens": pt,
        "cached_prompt_tokens": ct,
        "uncached_prompt_tokens": pt - ct,
        "generated_tokens": gt,
        "total_tokens": pt + gt,
        "prompt_eval_ms": round(pe_ns / 1e6, 2),
        "eval_ms": round(ev_ns / 1e6, 2),
        "tool_response_bytes": resp_bytes,
        "e2e_ms": round(ms, 2),
        "trace": trace,
    }


def main() -> None:
    out_dir = REPO_ROOT / "target" / "m52-probe200"
    out_dir.mkdir(parents=True, exist_ok=True)
    ledger = r52.BudgetLedger(REPO_ROOT / "target" / "m52-budget.json", max_calls=500, max_minutes=90.0)
    opts = {"temperature": 0, "seed": 20270502, "num_predict": 96, "num_ctx": 8192, "num_thread": 6}
    files, sym, val, rel, line0 = wl.gen_realistic_ttl_repo(200, seed=52010)
    rows = []
    # Run cold first (each arm gets isolated fresh workspace)
    with r52.local_ollama_server():
        r52._api("generate", {"model": r52.MODEL_NAME, "stream": False, "options": opts}, timeout=120)
        ledger.record_lifecycle()
        for mode in ("A_native_full_file", "A_native_opt", "B_kive_minimal_inline", "C_kive_minimal_progressive"):
            with tempfile.TemporaryDirectory(dir=REPO_ROOT / "target") as td:
                root = Path(td) / "src"
                db = Path(td) / "cache.sqlite"
                wl.write_files(root, files)
                row = run_probe_arm(ledger, opts, mode, root, db, (sym, val, rel, line0))
                rows.append(row)
                print(
                    f"[{ledger.calls_used}/{ledger.max_calls}] {mode:26s} | ok={str(row['task_correct']):5s} val={row['final_value']} "
                    f"calls={row['model_calls']} ptok={row['prompt_tokens']:4d} cached={row['cached_prompt_tokens']:4d} "
                    f"uncached={row['uncached_prompt_tokens']:4d} respB={row['tool_response_bytes']:5d} ms={row['e2e_ms']:8.1f}",
                    flush=True,
                )
        r52._api("generate", {"model": r52.MODEL_NAME, "keep_alive": 0, "stream": False}, timeout=30)
        ledger.record_lifecycle()
    (out_dir / "results.json").write_text(json.dumps(rows, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
