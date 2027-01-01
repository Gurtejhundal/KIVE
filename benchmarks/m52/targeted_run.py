"""Controlled targeted-tool M5.2 follow-up (uses remaining ≤94 calls of M5.2 budget).

Preserves `target/m52-pilot/` (Run 1, unconstrained 6-8 tool menu where 1.5B
chose `search_text` 120/120 times) untouched. Writes to `target/m52-targeted/`.

Isolates actual token & latency break-even when each arm invokes its canonical
targeted tool (`locate_symbol` for A_native_opt, `kive_fact` for B inline,
`kive_fact`+`kive_evidence` for C progressive) — plus a 200L naive `read_file`
control (`T11_L200_fullfile_vs_targeted`) to bracket naive vs optimized native.
"""

from __future__ import annotations

import argparse
import contextlib
import csv
import hashlib
import json
import platform
import random
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

THIS_DIR = Path(__file__).resolve().parent
REPO_ROOT = THIS_DIR.parents[1]
sys.path.insert(0, str(REPO_ROOT / "benchmarks" / "m5"))
sys.path.insert(0, str(THIS_DIR))

from stdio_client import KiveMcpSession
import runner as r52
import tasks as task_mod
import workloads as wl


def _run_canonical(
    ledger: r52.BudgetLedger,
    options: dict[str, Any],
    arm: str,
    root: Path,
    mcp: KiveMcpSession | None,
    nat: r52.NativeWorkspace,
    block_id: str,
    line_count: int,
    ev_req: bool,
    edit_op: str | None,
    oracle: tuple[str, str, int | None, tuple[str, ...], int | None],
    max_turns: int = 4,
    native_mode: str = "locate",  # "locate" | "full_file"
) -> dict[str, Any]:
    sym, exp_status, exp_val, exp_rel, exp_line0 = oracle
    if arm == "A_native_opt" and native_mode == "full_file":
        tool_list = ["read_file"]
        sys_txt = (
            "Determine the exact integer value of session.TTL_SECONDS using read_file. "
            "Follow imports until you reach base integer values. Set value=null on tool calls. "
            "When ready, choose action=answer with the exact integer (or null if missing/unknown). "
            "Files: session.py and settings.py."
        )
    elif arm == "A_native_opt":
        tool_list = ["locate_symbol"]
        sys_txt = (
            "Determine the exact integer value of session.TTL_SECONDS using locate_symbol(arg=module.NAME). "
            "Follow imports until you reach base integer values. Set value=null on tool calls. "
            "When ready, choose action=answer with the exact integer (or null if missing/unknown)."
        )
    elif arm == "B_kive_minimal_inline":
        tool_list = ["kive_fact"]
        ev_note = "returns value and inline supporting evidence" if ev_req else "returns compact value"
        sys_txt = (
            f"Determine the exact integer value of session.TTL_SECONDS using kive_fact(arg=module.NAME), which verifies across imports and {ev_note}. "
            "Set value=null on tool calls. When ready, choose action=answer with the exact integer (or null if status is unknown)."
        )
    elif arm == "C_kive_minimal_progressive":
        tool_list = ["kive_fact"]
        step = "Then call kive_evidence(arg=ref) to verify evidence before answering. " if ev_req else ""
        sys_txt = (
            f"Determine the exact integer value of session.TTL_SECONDS using kive_fact(arg=module.NAME). {step}"
            "Set value=null on tool calls. When ready, choose action=answer with the exact integer (or null if status is unknown)."
        )
    else:
        raise ValueError(arm)

    messages = [
        {"role": "system", "content": sys_txt},
        {"role": "user", "content": "What is the exact integer value of session.TTL_SECONDS now?"},
    ]
    trace = []
    prompt_tokens = gen_tokens = cached_tokens = prompt_eval_ns = eval_ns = load_ns = total_model_ns = model_calls = 0
    saw_cached_field = False
    tool_resp_bytes = evidence_bytes = mcp_wire_bytes = 0
    engine_ms = 0.0
    latest_ref: str | None = None
    latest_kive_verified = False
    latest_kive_unknown = False
    latest_kive_value: int | None = None
    latest_kive_evidence: list[dict[str, Any]] = []
    evidence_fetched = False
    final_value: int | None = None
    answered = False
    error_msg: str | None = None
    nat.visited_ranges.clear()
    n_bytes0 = nat.source_bytes_read
    seen_calls: set[tuple[str, str]] = set()
    t0 = time.perf_counter()

    try:
        for turn_idx in range(max_turns):
            allowed = list(tool_list)
            if arm == "C_kive_minimal_progressive" and ev_req and latest_ref is not None and not evidence_fetched:
                allowed = allowed + ["kive_evidence"]
            if turn_idx > 0:
                allowed = allowed + ["answer"]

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
            ledger.record_chat_call()
            r = r52._api("chat", {"model": r52.MODEL_NAME, "stream": False, "messages": messages, "format": schema, "options": options})
            model_calls += 1
            p_cnt = int(r.get("prompt_eval_count") or 0)
            g_cnt = int(r.get("eval_count") or 0)
            c_cnt = r.get("prompt_eval_cached_count")
            if c_cnt is not None:
                saw_cached_field = True
                cached_tokens += int(c_cnt)
            prompt_tokens += p_cnt
            gen_tokens += g_cnt
            prompt_eval_ns += int(r.get("prompt_eval_duration") or 0)
            eval_ns += int(r.get("eval_duration") or 0)
            load_ns += int(r.get("load_duration") or 0)
            total_model_ns += int(r.get("total_duration") or 0)
            if p_cnt >= int(options["num_ctx"]) or r.get("done_reason") != "stop":
                raise RuntimeError(f"overflow_or_incomplete: {r.get('done_reason')} {p_cnt}")
            choice = json.loads(r["message"]["content"])
            action, arg, val = choice.get("action"), choice.get("arg"), choice.get("value")
            step = {
                "turn": turn_idx,
                "raw_choice": choice,
                "prompt_eval_count": p_cnt,
                "prompt_eval_cached_count": c_cnt,
                "eval_count": g_cnt,
                "prompt_eval_duration_ns": r.get("prompt_eval_duration"),
                "eval_duration_ns": r.get("eval_duration"),
                "total_duration_ns": r.get("total_duration"),
            }
            if action == "answer":
                final_value = val
                answered = True
                trace.append(step)
                break
            arg_str = "" if arg is None else str(arg)
            seen_calls.add((action, arg_str))
            messages.append({"role": "assistant", "content": json.dumps({"action": action, "arg": arg_str, "value": None}, separators=(",", ":"))})
            te = time.perf_counter_ns()
            if action == "locate_symbol":
                data = nat.locate_symbol(arg_str)
                engine_ms += (time.perf_counter_ns() - te) / 1e6
            elif action == "read_file":
                data = nat.read_file(arg_str)
                engine_ms += (time.perf_counter_ns() - te) / 1e6
            elif action == "kive_fact" and mcp is not None:
                inline_ev = (arm == "B_kive_minimal_inline") and ev_req
                data, wb, _, ems = mcp.call_tool("kive", {"op": "f", "q": arg_str, **({"e": True} if inline_ev else {})})
                mcp_wire_bytes += wb
                engine_ms += ems
                if data.get("status") == "verified":
                    latest_kive_verified = True
                    latest_kive_value = data.get("value")
                    latest_ref = data.get("ref")
                    if inline_ev:
                        latest_kive_evidence = data.get("evidence", [])
                        evidence_fetched = True
                        evidence_bytes += len(json.dumps(latest_kive_evidence, separators=(",", ":")).encode("utf-8"))
                elif data.get("status") == "unknown":
                    latest_kive_unknown = True
                    evidence_fetched = True
            elif action == "kive_evidence" and mcp is not None:
                ref_q = arg_str if arg_str.startswith("k") else (latest_ref or arg_str)
                data, wb, _, ems = mcp.call_tool("kive", {"op": "e", "q": ref_q})
                mcp_wire_bytes += wb
                engine_ms += ems
                if data.get("status") == "evidence" and data.get("value") == latest_kive_value:
                    latest_kive_evidence = data.get("evidence", [])
                    evidence_fetched = True
                    evidence_bytes += len(json.dumps(latest_kive_evidence, separators=(",", ":")).encode("utf-8"))
            else:
                raise ValueError(f"unexpected action {action}")
            txt = json.dumps(data, separators=(",", ":"), ensure_ascii=False)
            tool_resp_bytes += len(txt.encode("utf-8"))
            step["tool_action"] = action
            step["tool_arg"] = arg_str
            step["tool_result_bytes"] = len(txt.encode("utf-8"))
            step["tool_status"] = data.get("status") if isinstance(data, dict) else None
            trace.append(step)
            messages.append({"role": "user", "content": f"Tool result ({action}): {txt}"})
        if not answered:
            error_msg = "turn_limit_exceeded"
    except Exception as exc:
        error_msg = repr(exc)

    wall_ms = (time.perf_counter() - t0) * 1000.0
    if exp_status == "unknown":
        ans_ok = answered and final_value is None
        ev_ok = ans_ok and (latest_kive_unknown if mcp is not None else nat.has_visited_file("session.py"))
        stale = answered and final_value == 1800
    else:
        ans_ok = answered and type(final_value) is int and final_value == exp_val
        if mcp is not None and latest_kive_verified and evidence_fetched:
            ev_ok, ev_stale = wl.verify_evidence(root, latest_kive_evidence, exp_rel)
            if exp_line0 is not None and latest_kive_evidence:
                ev_ok = ev_ok and latest_kive_evidence[0].get("line") == exp_line0
                ev_stale = ev_stale or latest_kive_evidence[0].get("line") != exp_line0
            stale = ev_stale or (answered and edit_op == "relevant" and final_value == 1800)
        elif nat.visited_ranges:
            ev_ok = all(nat.has_visited_file(f) for f in set(exp_rel)) and (exp_line0 is None or nat.has_visited_line(exp_rel[0], exp_line0))
            stale = answered and edit_op == "relevant" and final_value == 1800
        else:
            ev_ok = False
            stale = False
    ok = bool(ans_ok and (ev_ok if ev_req else True) and error_msg is None)
    return {
        "block_id": block_id,
        "line_count": line_count,
        "evidence_required": ev_req,
        "edit_op": edit_op,
        "arm": "A_native_full_file" if native_mode == "full_file" else arm,
        "expected_value": exp_val,
        "expected_line0": exp_line0,
        "final_value": final_value,
        "answered": answered,
        "answer_only_correct": ans_ok,
        "evidence_correct": ev_ok,
        "task_correct": ok,
        "stale_reuse": stale,
        "error": error_msg,
        "model_calls": model_calls,
        "prompt_tokens": prompt_tokens,
        "generated_tokens": gen_tokens,
        "total_tokens": prompt_tokens + gen_tokens,
        "prompt_eval_ms": round(prompt_eval_ns / 1e6, 3),
        "eval_ms": round(eval_ns / 1e6, 3),
        "load_ms": round(load_ns / 1e6, 3),
        "total_model_ms": round(total_model_ns / 1e6, 3),
        "tool_response_bytes": tool_resp_bytes,
        "evidence_bytes": evidence_bytes,
        "mcp_wire_bytes": mcp_wire_bytes if mcp is not None else None,
        "native_source_bytes_read": nat.source_bytes_read - n_bytes0,
        "engine_ms": round(engine_ms, 3),
        "e2e_ms": round(wall_ms, 2),
        "cached_prompt_tokens": cached_tokens if saw_cached_field else None,
        "uncached_prompt_tokens": (prompt_tokens - cached_tokens) if saw_cached_field else None,
        "inference_cost_usd": None,
        "trace": trace,
    }


def main() -> None:
    out_dir = REPO_ROOT / "target" / "m52-targeted"
    out_dir.mkdir(parents=True, exist_ok=True)
    ledger = r52.BudgetLedger(REPO_ROOT / "target" / "m52-budget.json", max_calls=500, max_minutes=90.0)
    opts = {"temperature": 0, "seed": 20270502, "num_predict": 96, "num_ctx": 8192, "num_thread": 6}
    schedule = [
        ("T01_L200_ev", 200, 52010, True, None, ("A_native_opt", "B_kive_minimal_inline", "C_kive_minimal_progressive"), "locate"),
        ("T02_L200_ans", 200, 52010, False, None, ("A_native_opt", "B_kive_minimal_inline", "C_kive_minimal_progressive"), "locate"),
        ("T03_L100_ev", 100, 52020, True, None, ("A_native_opt", "B_kive_minimal_inline", "C_kive_minimal_progressive"), "locate"),
        ("T04_L500_ev", 500, 52030, True, None, ("A_native_opt", "B_kive_minimal_inline", "C_kive_minimal_progressive"), "locate"),
        ("T05_L1000_ev", 1000, 52040, True, None, ("A_native_opt", "B_kive_minimal_inline", "C_kive_minimal_progressive"), "locate"),
        ("T06_L2000_ev", 2000, 52050, True, None, ("A_native_opt", "B_kive_minimal_inline", "C_kive_minimal_progressive"), "locate"),
        ("T07_L50_ev", 50, 52060, True, None, ("A_native_opt", "B_kive_minimal_inline", "C_kive_minimal_progressive"), "locate"),
        ("T08_L10_ev", 10, 52070, True, None, ("A_native_opt", "B_kive_minimal_inline", "C_kive_minimal_progressive"), "locate"),
        ("T09_L200_edit_rel", 200, 52501, True, "relevant", ("A_native_opt", "B_kive_minimal_inline", "C_kive_minimal_progressive"), "locate"),
        ("T10_L200_edit_del", 200, 52506, True, "delete", ("A_native_opt", "B_kive_minimal_inline", "C_kive_minimal_progressive"), "locate"),
        ("T11_L200_fullfile_ctl", 200, 52010, True, None, ("A_native_opt",), "full_file"),
        ("T12_L500_fullfile_ctl", 500, 52030, True, None, ("A_native_opt",), "full_file"),
    ]
    print(f"Targeted M5.2 starting at budget {ledger.calls_used}/{ledger.max_calls} (remaining={ledger.remaining_calls()})", flush=True)
    results_path = out_dir / "results.jsonl"
    rng = random.Random(20270502)
    with r52.local_ollama_server(), contextlib.ExitStack() as stack:
        r52._api("generate", {"model": r52.MODEL_NAME, "stream": False, "options": opts}, timeout=120)
        ledger.record_lifecycle()
        with results_path.open("w", encoding="utf-8") as sink:
            for bid, lines, seed, ev_req, edit_op, arms, nmode in schedule:
                reserve = 9 if len(arms) == 3 else 4
                if ledger.remaining_calls() < reserve:
                    print(f"Stopping before {bid}: remaining={ledger.remaining_calls()} < reserve={reserve}", flush=True)
                    break
                order = list(arms)
                rng.shuffle(order)
                for arm in order:
                    if ledger.remaining_calls() < 1:
                        break
                    with tempfile.TemporaryDirectory(dir=REPO_ROOT / "target") as td:
                        d = Path(td)
                        root = d / "src"
                        db = d / "cache.sqlite"
                        files, sym, val, rel, line0 = wl.gen_realistic_ttl_repo(lines, seed=seed)
                        wl.write_files(root, files)
                        st = "verified"
                        if edit_op:
                            st, val, rel, line0 = task_mod.apply_edit_op(root, edit_op, line0)
                        margs = r52._mcp_args(arm, root, db)
                        mcp = KiveMcpSession(r52.DEFAULT_BINARY, margs) if margs else None
                        nat = r52.NativeWorkspace(root)
                        try:
                            row = _run_canonical(ledger, opts, arm, root, mcp, nat, bid, lines, ev_req, edit_op, (sym, st, val, rel, line0), native_mode=nmode)
                        finally:
                            if mcp is not None:
                                mcp.close()
                        sink.write(json.dumps(row) + "\n")
                        sink.flush()
                        print(
                            f"[{ledger.calls_used}/{ledger.max_calls}] {bid:22s} | {row['arm']:26s} | "
                            f"ok={str(row['task_correct']):5s} ans={str(row['final_value']):5s} calls={row['model_calls']} "
                            f"ptok={row['prompt_tokens']:4d} gtok={row['generated_tokens']:3d} ms={row['e2e_ms']:7.1f} err={row['error'] or ''}",
                            flush=True,
                        )
        r52._api("generate", {"model": r52.MODEL_NAME, "keep_alive": 0, "stream": False}, timeout=30)
        ledger.record_lifecycle()

    rows = [json.loads(ln) for ln in results_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    if rows:
        cols = [k for k in rows[0].keys() if k != "trace"]
        with (out_dir / "results.csv").open("w", newline="", encoding="utf-8") as cf:
            w = csv.DictWriter(cf, fieldnames=cols)
            w.writeheader()
            for r in rows:
                w.writerow({k: v for k, v in r.items() if k != "trace"})
    print(f"Targeted M5.2 done: rows={len(rows)}, calls={ledger.calls_used}/{ledger.max_calls}", flush=True)


if __name__ == "__main__":
    main()
