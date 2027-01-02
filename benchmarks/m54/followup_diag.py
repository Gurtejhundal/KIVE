"""Targeted M5.4 follow-up diagnostics using the SAME 400-call / 60-minute budget ledger.

1. `track2_auto_json`: tests autonomous tool calling with Ollama `format="json"` and saves raw replies.
2. `track2_scratchpad`: checks whether B_native_opt's 0/12 arithmetic failures persist when JSON includes a `reasoning` field.
3. `track1_raw_probe`: logs exact raw model outputs with `format="json"` on 4 representative real unmodified repos.
"""

from __future__ import annotations

import json
import sys
import tempfile
import time
import urllib.request
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parent.parent
sys.path.insert(0, str(REPO_ROOT / "benchmarks" / "m5"))
sys.path.insert(0, str(HERE))

from live_eval import (
    DEFAULT_BINARY,
    DEFAULT_MODEL,
    DEFAULT_REPOS_DIR,
    KIVE_MIN_TOOL,
    KIVE_WITH_FALLBACK_TOOLS,
    NATIVE_OPT_TOOLS,
    TRACK1_TASKS,
    _append_jsonl,
    _build_realistic_flat_config,
    _exec_native_tool,
    _extract_json,
    _kive_args,
    _track1_oracle,
)
from ollama_worker import BudgetExceededError, BudgetLedger, IsolatedOllamaWorker
from oracle import grade_outcome, verify_fact
from stdio_client import KiveMcpSession


def _chat_json(
    worker: IsolatedOllamaWorker,
    ledger: BudgetLedger,
    messages: list[dict[str, str]],
    kind: str,
    num_predict: int = 200,
    meta: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], float]:
    ledger.check_available(1)
    payload = {
        "model": worker.model,
        "messages": messages,
        "stream": False,
        "format": "json",
        "keep_alive": "5m",
        "options": {"temperature": 0.0, "seed": 5402027, "num_ctx": worker.num_ctx, "num_predict": num_predict},
    }
    req = urllib.request.Request(
        f"{worker.base_url}/api/chat",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    t0 = time.monotonic()
    with urllib.request.urlopen(req, timeout=180.0) as resp:
        parsed = json.loads(resp.read().decode("utf-8"))
    wall_s = time.monotonic() - t0
    ledger.record(kind, wall_s, parsed, {"format": "json", "worker_gen": worker.worker_generation, **(meta or {})})
    return parsed, wall_s


def main() -> None:
    out_dir = REPO_ROOT / "target" / "m54-live"
    ledger = BudgetLedger(out_dir / "budget.json", max_calls=400, max_minutes=60.0, milestone="M5.4")
    worker = IsolatedOllamaWorker(model=DEFAULT_MODEL, num_ctx=8192)
    try:
        # 1. Scratchpad fairness check on 200L cold (3 seeds x B_native_opt vs C_kive_fresh)
        sys_sp = (
            "You are a Python config verifier. Reply with one JSON object: "
            "{\"reasoning\": \"<show step-by-step arithmetic>\", \"answer\": <int_or_unknown>, \"evidence\": [[path, line], ...]}. "
            "Never guess; use \"unknown\" if unverified."
        )
        with tempfile.TemporaryDirectory(prefix="kive-m54-sp-") as tmp:
            tp = Path(tmp)
            for seed in (540211, 540213, 540217):
                ws = tp / f"sp_{seed}"
                ws.mkdir()
                _build_realistic_flat_config(ws, 200, 20 + (seed % 30), seed)
                oracle = verify_fact(ws, "session.TTL_SECONDS")
                for arm in ("B_native_opt", "C_kive_fresh"):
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
                        with KiveMcpSession(DEFAULT_BINARY, _kive_args(arm, ws, None)) as s:
                            body, _, _, _ = s.call_tool("kive", {"op": "f", "q": "session.TTL_SECONDS", "e": True})
                        blks = [f"TOOL_RESULT kive(op=f,q=session.TTL_SECONDS,e=true): {json.dumps(body, separators=(',', ':'))}"]
                        tools = KIVE_MIN_TOOL
                    msgs = [
                        {"role": "system", "content": sys_sp + "\n" + tools},
                        {"role": "user", "content": "What is the verified integer value and compact evidence for `session.TTL_SECONDS`?"},
                    ] + [{"role": "user", "content": b} for b in blks]
                    t0 = time.monotonic()
                    resp, _ = _chat_json(worker, ledger, msgs, f"diag_scratchpad_{arm}", num_predict=220, meta={"seed": seed, "arm": arm})
                    e2e_ms = round((time.monotonic() - t0) * 1000.0, 2)
                    raw = resp.get("message", {}).get("content", "")
                    parsed = _extract_json(raw)
                    ans = parsed.get("answer") if parsed else None
                    ev = parsed.get("evidence") if parsed else None
                    g = grade_outcome(oracle, {"status": "unknown" if ans is None or str(ans).lower() == "unknown" else "verified", "value": ans, "evidence": ev}, evidence_mode="compact")
                    row = {
                        "diag": "scratchpad_fairness",
                        "seed": seed,
                        "arm": arm,
                        "expected_value": oracle.value,
                        "llm_answer": ans,
                        "llm_evidence": ev,
                        "raw": raw[:400],
                        "uncached_input_tokens": int(resp.get("prompt_eval_count") or 0) - int(resp.get("prompt_eval_cached_count") or 0),
                        "generated_tokens": int(resp.get("eval_count") or 0),
                        "end_to_end_latency_ms": e2e_ms,
                        **g,
                    }
                    _append_jsonl(out_dir / "diag_followup.jsonl", row)
                    print(f"SP s={seed} {arm}: exp={oracle.value} ans={ans} ok={g['final_answer_correct']} ev_ok={g['verified_correct']} uncached={row['uncached_input_tokens']} gen={row['generated_tokens']} ms={e2e_ms}")

        # 2. Autonomous tool calling with format="json" + explicit raw capture (200L, B/C/D)
        sys_auto = (
            "You are a Python config verifier with tools. Output one JSON object per turn.\n"
            "To call a tool: {\"tool\": \"<name>\", \"args\": {...}}\n"
            "To finish after reading tool results: {\"answer\": <int>, \"evidence\": [[path, line], ...]}\n"
            "Example KIVE call: {\"tool\": \"kive\", \"args\": {\"op\": \"f\", \"q\": \"module.NAME\", \"e\": true}}\n"
            "Example native call: {\"tool\": \"locate_symbol\", \"args\": {\"symbol\": \"module.NAME\"}}"
        )
        with tempfile.TemporaryDirectory(prefix="kive-m54-autoj-") as tmp:
            tp = Path(tmp)
            for arm in ("B_native_opt", "C_kive_fresh", "D_kive_persistent"):
                ws = tp / f"aj_{arm}"
                ws.mkdir()
                db = (tp / f"aj_{arm}.sqlite") if arm == "D_kive_persistent" else None
                _build_realistic_flat_config(ws, 200, 35, 540955)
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
                t0 = time.monotonic()
                try:
                    for turn in range(1, 5):
                        resp, _ = _chat_json(worker, ledger, msgs, f"diag_auto_json_{arm}", num_predict=140, meta={"arm": arm, "turn": turn})
                        p = int(resp.get("prompt_eval_count") or 0)
                        c = int(resp.get("prompt_eval_cached_count") or 0)
                        tot_l += p
                        tot_u += max(0, p - c)
                        tot_g += int(resp.get("eval_count") or 0)
                        raw = resp.get("message", {}).get("content", "")
                        msgs.append({"role": "assistant", "content": raw})
                        obj = _extract_json(raw)
                        if not obj:
                            trace.append({"turn": turn, "parse_error": True, "raw": raw[:200]})
                            break
                        if "answer" in obj and "tool" not in obj:
                            ans, ev = obj.get("answer"), obj.get("evidence")
                            trace.append({"turn": turn, "final": True, "raw": raw[:200]})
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
                            trace.append({"turn": turn, "tool": tool, "args": args, "res_preview": rstr[:120]})
                        msgs.append({"role": "user", "content": f"TOOL_RESULT: {rstr}"})
                finally:
                    if sess is not None:
                        sess.close()
                g = grade_outcome(oracle, {"status": "unknown" if ans is None or str(ans).lower() == "unknown" else "verified", "value": ans, "evidence": ev}, evidence_mode="compact")
                row = {
                    "diag": "auto_format_json",
                    "arm": arm,
                    "expected_value": oracle.value,
                    "llm_answer": ans,
                    "llm_evidence": ev,
                    "loop_detected": loop_det,
                    "logical_input_tokens": tot_l,
                    "uncached_input_tokens": tot_u,
                    "generated_tokens": tot_g,
                    "end_to_end_latency_ms": round((time.monotonic() - t0) * 1000.0, 2),
                    "trace": trace,
                    **g,
                }
                _append_jsonl(out_dir / "diag_followup.jsonl", row)
                print(f"AUTOJ {arm}: exp={oracle.value} ans={ans} ok={g['final_answer_correct']} ev_ok={g['verified_correct']} loop={loop_det} uncached={tot_u} ms={row['end_to_end_latency_ms']} trace={trace}")

        # 3. Real unmodified repo raw JSON check (4 representative tasks on C_kive_fresh + fallback, forced tool call)
        t1_pick = [TRACK1_TASKS[0], TRACK1_TASKS[5], TRACK1_TASKS[6], TRACK1_TASKS[2]]  # bottle, dotenv, requests, iniconfig
        sys_t1 = (
            "You are a code-inspection assistant with tools. Reply with one JSON object.\n"
            "Call a tool: {\"tool\": \"<name>\", \"args\": {...}}\n"
            "Or finish: {\"answer\": <value_or_unknown>, \"file\": \"<rel_path>\", \"line\": <int_or_null>}\n"
            "Use locate_symbol(symbol) or kive(op=\"f\", q=\"mod.NAME\") first; do not guess."
        )
        for task in t1_pick:
            scan_root = (DEFAULT_REPOS_DIR / task["repo"] / task["subdir"]).resolve()
            oracle = _track1_oracle(scan_root, task)
            msgs = [
                {"role": "system", "content": sys_t1 + "\n" + KIVE_WITH_FALLBACK_TOOLS},
                {"role": "user", "content": task["prompt"]},
            ]
            worker.start_fresh()
            trace = []
            ans = None
            abstained = fallback = False
            with KiveMcpSession(DEFAULT_BINARY, ["--root", str(scan_root), "--scoped", "--minimal", "--evidence-mode", "compact", "--strategy", "fresh", "--large-workspace"]) as sess:
                for turn in range(1, 5):
                    resp, _ = _chat_json(worker, ledger, msgs, "diag_track1_json", num_predict=140, meta={"task_id": task["id"], "turn": turn})
                    raw = resp.get("message", {}).get("content", "")
                    msgs.append({"role": "assistant", "content": raw})
                    obj = _extract_json(raw)
                    if not obj:
                        trace.append({"turn": turn, "parse_error": True, "raw": raw[:200]})
                        break
                    if "answer" in obj and "tool" not in obj:
                        ans = obj.get("answer")
                        trace.append({"turn": turn, "final": True, "raw": raw[:200]})
                        break
                    tool = str(obj.get("tool", ""))
                    args = obj.get("args") if isinstance(obj.get("args"), dict) else {}
                    if tool == "kive":
                        body, _, _, _ = sess.call_tool("kive", args)
                        if body.get("status") == "unknown":
                            abstained = True
                        rstr = json.dumps(body, separators=(",", ":"))
                        trace.append({"turn": turn, "tool": "kive", "args": args, "status": body.get("status"), "reason": body.get("reason")})
                    else:
                        fallback = True
                        res = _exec_native_tool(scan_root, tool, args)
                        rstr = json.dumps(res, separators=(",", ":"))
                        trace.append({"turn": turn, "tool": tool, "args": args, "res_preview": rstr[:160]})
                    msgs.append({"role": "user", "content": f"TOOL_RESULT: {rstr}"})
            ok = any(ans == exp or (isinstance(exp, int) and str(ans) == str(exp)) for exp in oracle["expected_answers"])
            row = {"diag": "track1_json_fallback", "task_id": task["id"], "repo": task["repo"], "expected": oracle, "ans": ans, "answer_correct": ok, "kive_abstained": abstained, "fallback_used": fallback, "trace": trace}
            _append_jsonl(out_dir / "diag_followup.jsonl", row)
            print(f"T1J {task['id']}: ans={ans} exp={oracle['expected_answers']} ok={ok} abst={abstained} fb={fallback} trace={trace}")

    except BudgetExceededError as exc:
        print(f"BUDGET_STOP: {exc}")
    finally:
        worker.stop()
        print(f"FOLLOWUP_DONE calls={ledger.data['calls_made']}/{ledger.data['max_calls']} elapsed_s={ledger.data['elapsed_live_seconds']}")


if __name__ == "__main__":
    main()
