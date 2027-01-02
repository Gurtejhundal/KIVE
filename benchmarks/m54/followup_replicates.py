"""Replicates AUTOJ (autonomous format='json') and 1,200L scratchpad fairness under the SAME 400-call ledger."""

from __future__ import annotations

import json
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parent.parent
sys.path.insert(0, str(REPO_ROOT / "benchmarks" / "m5"))
sys.path.insert(0, str(HERE))

from followup_diag import _chat_json
from live_eval import (
    DEFAULT_BINARY,
    DEFAULT_MODEL,
    KIVE_MIN_TOOL,
    NATIVE_OPT_TOOLS,
    _append_jsonl,
    _build_realistic_flat_config,
    _exec_native_tool,
    _extract_json,
    _kive_args,
)
from ollama_worker import BudgetExceededError, BudgetLedger, IsolatedOllamaWorker
from oracle import grade_outcome, verify_fact
from stdio_client import KiveMcpSession


def main() -> None:
    out_dir = REPO_ROOT / "target" / "m54-live"
    ledger = BudgetLedger(out_dir / "budget.json", max_calls=400, max_minutes=60.0, milestone="M5.4")
    worker = IsolatedOllamaWorker(model=DEFAULT_MODEL, num_ctx=8192)
    sys_auto = (
        "You are a Python config verifier with tools. Output one JSON object per turn.\n"
        "To call a tool: {\"tool\": \"<name>\", \"args\": {...}}\n"
        "To finish after reading tool results: {\"answer\": <int>, \"evidence\": [[path, line], ...]}\n"
        "Example KIVE call: {\"tool\": \"kive\", \"args\": {\"op\": \"f\", \"q\": \"module.NAME\", \"e\": true}}\n"
        "Example native call: {\"tool\": \"locate_symbol\", \"args\": {\"symbol\": \"module.NAME\"}}"
    )
    sys_sp = (
        "You are a Python config verifier. Reply with one JSON object: "
        "{\"reasoning\": \"<show step-by-step arithmetic>\", \"answer\": <int_or_unknown>, \"evidence\": [[path, line], ...]}. "
        "Never guess; use \"unknown\" if unverified."
    )
    try:
        with tempfile.TemporaryDirectory(prefix="kive-m54-rep-") as tmp:
            tp = Path(tmp)
            # A. Replicate AUTOJ across 200L (3 new seeds) and 1,200L (3 seeds) x B, C, D
            for size in (200, 1200):
                for off in (0, 1, 2):
                    seed = 543000 + size + off
                    arms = ["B_native_opt", "C_kive_fresh", "D_kive_persistent"]
                    arms = arms[off:] + arms[:off]
                    for arm in arms:
                        ws = tp / f"aj_{size}_{seed}_{arm}"
                        ws.mkdir()
                        db = (tp / f"aj_{size}_{seed}_{arm}.sqlite") if arm == "D_kive_persistent" else None
                        _build_realistic_flat_config(ws, size, 22 + off * 7, seed)
                        oracle = verify_fact(ws, "session.TTL_SECONDS")
                        tools = NATIVE_OPT_TOOLS if arm == "B_native_opt" else KIVE_MIN_TOOL
                        msgs = [
                            {"role": "system", "content": sys_auto + "\n" + tools},
                            {"role": "user", "content": "Find the verified integer value and compact evidence for `session.TTL_SECONDS`."},
                        ]
                        worker.start_fresh()
                        sess = KiveMcpSession(DEFAULT_BINARY, _kive_args(arm, ws, db)) if arm != "B_native_opt" else None
                        trace = []
                        seen = set()
                        ans = ev = None
                        loop_det = False
                        tot_u = tot_l = tot_g = 0
                        turns = 0
                        t0 = time.monotonic()
                        try:
                            for turn in range(1, 5):
                                turns = turn
                                resp, _ = _chat_json(worker, ledger, msgs, f"rep_auto_json_{arm}", num_predict=140, meta={"size": size, "seed": seed, "arm": arm, "turn": turn})
                                p = int(resp.get("prompt_eval_count") or 0)
                                c = int(resp.get("prompt_eval_cached_count") or 0)
                                tot_l += p
                                tot_u += max(0, p - c)
                                tot_g += int(resp.get("eval_count") or 0)
                                raw = resp.get("message", {}).get("content", "")
                                msgs.append({"role": "assistant", "content": raw})
                                obj = _extract_json(raw)
                                if not obj:
                                    trace.append({"turn": turn, "parse_error": True, "raw": raw[:160]})
                                    break
                                if "answer" in obj and "tool" not in obj:
                                    ans, ev = obj.get("answer"), obj.get("evidence")
                                    trace.append({"turn": turn, "final": True})
                                    break
                                tool = str(obj.get("tool", ""))
                                args = obj.get("args") if isinstance(obj.get("args"), dict) else {}
                                sig = json.dumps({"tool": tool, "args": args}, sort_keys=True)
                                if sig in seen:
                                    loop_det = True
                                    trace.append({"turn": turn, "loop": True, "tool": tool, "args": args})
                                    break
                                seen.add(sig)
                                if tool == "kive" and sess is not None:
                                    body, _, _, _ = sess.call_tool("kive", args)
                                    rstr = json.dumps(body, separators=(",", ":"))
                                    trace.append({"turn": turn, "tool": "kive", "args": args, "status": body.get("status")})
                                else:
                                    res = _exec_native_tool(ws, tool, args)
                                    rstr = json.dumps(res, separators=(",", ":"))
                                    trace.append({"turn": turn, "tool": tool, "args": args})
                                msgs.append({"role": "user", "content": f"TOOL_RESULT: {rstr}"})
                        finally:
                            if sess is not None:
                                sess.close()
                        g = grade_outcome(oracle, {"status": "unknown" if ans is None or str(ans).lower() == "unknown" else "verified", "value": ans, "evidence": ev}, evidence_mode="compact")
                        row = {
                            "diag": "auto_format_json_rep",
                            "size_lines": size,
                            "seed": seed,
                            "arm": arm,
                            "expected_value": oracle.value,
                            "llm_answer": ans,
                            "llm_evidence": ev,
                            "loop_detected": loop_det,
                            "model_calls": turns,
                            "logical_input_tokens": tot_l,
                            "uncached_input_tokens": tot_u,
                            "generated_tokens": tot_g,
                            "end_to_end_latency_ms": round((time.monotonic() - t0) * 1000.0, 2),
                            "trace": trace,
                            **g,
                        }
                        _append_jsonl(out_dir / "diag_replicates.jsonl", row)
                        print(f"REP_AUTO {size}L s={seed} {arm}: exp={oracle.value} ans={ans} ok={g['final_answer_correct']} ev_ok={g['verified_correct']} calls={turns} uncached={tot_u} ms={row['end_to_end_latency_ms']}")

            # B. 1,200L cold scratchpad fairness check (3 seeds x B, C, D)
            for off in (0, 1, 2):
                seed = 544200 + off
                ws = tp / f"sp1200_{seed}"
                ws.mkdir()
                _build_realistic_flat_config(ws, 1200, 25 + off * 8, seed)
                oracle = verify_fact(ws, "session.TTL_SECONDS")
                for arm in ("B_native_opt", "C_kive_fresh", "D_kive_persistent"):
                    db = (tp / f"sp1200_{seed}_{arm}.sqlite") if arm == "D_kive_persistent" else None
                    worker.start_fresh()
                    if arm == "B_native_opt":
                        r1 = _exec_native_tool(ws, "locate_symbol", {"symbol": "session.TTL_SECONDS"})
                        r2 = _exec_native_tool(ws, "locate_symbol", {"symbol": "settings.MINUTES"})
                        blks = [
                            f"TOOL_RESULT locate_symbol(session.TTL_SECONDS): {json.dumps(r1, separators=(',', ':'))}",
                            f"TOOL_RESULT locate_symbol(settings.MINUTES): {json.dumps(r2, separators=(',', ':'))}",
                        ]
                        tools = NATIVE_OPT_TOOLS
                    else:
                        with KiveMcpSession(DEFAULT_BINARY, _kive_args(arm, ws, db)) as s:
                            body, _, _, _ = s.call_tool("kive", {"op": "f", "q": "session.TTL_SECONDS", "e": True})
                        blks = [f"TOOL_RESULT kive(op=f,q=session.TTL_SECONDS,e=true): {json.dumps(body, separators=(',', ':'))}"]
                        tools = KIVE_MIN_TOOL
                    msgs = [
                        {"role": "system", "content": sys_sp + "\n" + tools},
                        {"role": "user", "content": "What is the verified integer value and compact evidence for `session.TTL_SECONDS`?"},
                    ] + [{"role": "user", "content": b} for b in blks]
                    t0 = time.monotonic()
                    resp, _ = _chat_json(worker, ledger, msgs, f"rep_sp1200_{arm}", num_predict=220, meta={"size": 1200, "seed": seed, "arm": arm})
                    e2e_ms = round((time.monotonic() - t0) * 1000.0, 2)
                    raw = resp.get("message", {}).get("content", "")
                    obj = _extract_json(raw)
                    ans = obj.get("answer") if obj else None
                    ev = obj.get("evidence") if obj else None
                    g = grade_outcome(oracle, {"status": "unknown" if ans is None or str(ans).lower() == "unknown" else "verified", "value": ans, "evidence": ev}, evidence_mode="compact")
                    row = {
                        "diag": "scratchpad_1200L",
                        "size_lines": 1200,
                        "seed": seed,
                        "arm": arm,
                        "expected_value": oracle.value,
                        "llm_answer": ans,
                        "llm_evidence": ev,
                        "uncached_input_tokens": int(resp.get("prompt_eval_count") or 0) - int(resp.get("prompt_eval_cached_count") or 0),
                        "generated_tokens": int(resp.get("eval_count") or 0),
                        "end_to_end_latency_ms": e2e_ms,
                        **g,
                    }
                    _append_jsonl(out_dir / "diag_replicates.jsonl", row)
                    print(f"REP_SP1200 s={seed} {arm}: exp={oracle.value} ans={ans} ok={g['final_answer_correct']} ev_ok={g['verified_correct']} uncached={row['uncached_input_tokens']} gen={row['generated_tokens']} ms={e2e_ms}")

    except BudgetExceededError as exc:
        print(f"BUDGET_STOP: {exc}")
    finally:
        worker.stop()
        print(f"REP_DONE calls={ledger.data['calls_made']}/{ledger.data['max_calls']} elapsed_s={ledger.data['elapsed_live_seconds']}")


if __name__ == "__main__":
    main()
