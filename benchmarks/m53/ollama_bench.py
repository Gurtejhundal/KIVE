"""Capped, counterbalanced local Ollama M5.3 benchmark runner (≤500 total calls).

Shares `target/m53-budget.json` with `ablation.py` so every model call across
ablation, calibration, retries, controlled runs, KV probes, and autonomous runs
is counted against the single 500-call / 90-minute cap.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import platform
import random
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path
from typing import Any

THIS_DIR = Path(__file__).resolve().parent
REPO_ROOT = THIS_DIR.parents[1]
sys.path.insert(0, str(REPO_ROOT / "benchmarks" / "m5"))
sys.path.insert(0, str(REPO_ROOT / "benchmarks" / "m52"))

from stdio_client import KiveMcpSession
import runner as r52
import workloads as wl52

BINARY = REPO_ROOT / "target" / "release" / "kive-mcp.exe"
BUDGET_PATH = REPO_ROOT / "target" / "m53-budget.json"
OUT_DIR = REPO_ROOT / "target" / "m53-ollama"


def _minimal_args(root: Path, db: Path, mode: str) -> list[str]:
    return [
        "--root", str(root),
        "--scoped",
        "--minimal",
        "--evidence-mode", mode,
        "--strategy", "tiered",
        "--db", str(db),
        "--max-bytes", "65536",
    ]


def _run_controlled(
    ledger: r52.BudgetLedger,
    opts: dict[str, Any],
    suite: str,
    block_id: str,
    arm: str,
    root: Path,
    db: Path,
    oracle: tuple[str, int, tuple[str, ...], int],
    line_count: int,
    dep_depth: int = 1,
    step_label: str = "single",
    mcp_override: KiveMcpSession | None = None,
    nonce: str | None = None,
) -> dict[str, Any]:
    """Run one controlled (valid arg enum) task to isolate payload/routing effects."""
    sym, exp_val, exp_rel, exp_line0 = oracle
    chain_syms = [f"m{i}.V{i}" for i in range(dep_depth, -1, -1)] if dep_depth > 1 and sym.startswith("m") else [sym, "settings.MINUTES"]
    if arm == "A_native_full":
        sys_txt = f"Find the exact integer value of {sym}. Read both session.py and settings.py before answering. Set value=null on tool calls."
        ev_req = True
    elif arm in ("B_native_opt_nodigest", "B2_native_opt_digest"):
        sys_txt = f"Find the exact integer value of {sym}. Use locate_symbol across its dependencies before answering. Set value=null on tool calls."
        ev_req = True
    elif arm in ("C_kive_inline_full", "E_kive_compact", "G_kive_compact_source"):
        sys_txt = f"Find the exact integer value of {sym} using kive_fact (returns value and evidence). Set value=null on tool calls."
        ev_req = True
    elif arm == "F_kive_compact_ans":
        sys_txt = f"Find the exact integer value of {sym} using kive_fact. Return the exact integer value. Set value=null on tool calls."
        ev_req = False
    elif arm == "D_kive_prog_full":
        sys_txt = f"Find the exact integer value of {sym} using kive_fact, then call kive_evidence with the returned ref before answering. Set value=null on tool calls."
        ev_req = True
    elif arm == "E_kive_compact_audit":
        sys_txt = f"Find the exact integer value of {sym} using kive_fact, then call kive_audit with the returned ref for full cryptographic audit evidence before answering. Set value=null on tool calls."
        ev_req = True
    else:
        raise ValueError(arm)

    if nonce:
        sys_txt = f"[{nonce}] " + sys_txt

    messages = [
        {"role": "system", "content": sys_txt},
        {"role": "user", "content": f"What is the exact integer value of {sym} now?"},
    ]

    owns_mcp = False
    mcp = mcp_override
    if mcp is None and arm.startswith(("C_", "D_", "E_", "F_", "G_")):
        mode = "full" if arm in ("C_kive_inline_full", "D_kive_prog_full") else ("compact-source" if arm == "G_kive_compact_source" else "compact")
        mcp = KiveMcpSession(BINARY, _minimal_args(root, db, mode))
        owns_mcp = True
    nat = r52.NativeWorkspace(root)

    trace = []
    seen: set[tuple[str, str]] = set()
    ref_id: str | None = None
    ev_fetched = False
    audit_recovered = False
    latest_ev: Any = None
    pt = ct = gt = pe_ns = ev_ns = ld_ns = 0
    resp_bytes = mcp_wire = 0
    engine_ms = 0.0
    final_val: int | None = None
    answered = False
    err_msg: str | None = None
    max_turns = max(4, dep_depth + 3) if arm.startswith(("B_", "B2_")) else 4
    t0 = time.perf_counter()

    try:
        for turn in range(max_turns):
            if arm == "A_native_full":
                rem = [f for f in ("session.py", "settings.py") if ("read_file", f) not in seen]
                allowed = ["read_file"] if rem else ["answer"]
                arg_vals = rem if rem else [None]
            elif arm in ("B_native_opt_nodigest", "B2_native_opt_digest"):
                rem = [s for s in chain_syms if ("locate_symbol", s) not in seen]
                allowed = ["locate_symbol"] if rem else ["answer"]
                arg_vals = rem if rem else [None]
            elif arm in ("D_kive_prog_full",) and ref_id and not ev_fetched:
                allowed = ["kive_evidence"]
                arg_vals = [ref_id]
            elif arm == "E_kive_compact_audit" and ref_id and not ev_fetched:
                allowed = ["kive_audit"]
                arg_vals = [ref_id]
            else:
                allowed = ["answer"] if (ev_fetched or (not ev_req and ref_id)) else ["kive_fact"]
                arg_vals = [None] if allowed == ["answer"] else [sym]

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
            ld_ns += int(r.get("load_duration") or 0)
            if p_c >= int(opts["num_ctx"]) or r.get("done_reason") != "stop":
                raise RuntimeError(f"overflow_or_incomplete: {r.get('done_reason')} {p_c}")
            choice = json.loads(r["message"]["content"])
            action, arg, val = choice["action"], choice["arg"], choice["value"]
            step = {
                "turn": turn,
                "raw_choice": choice,
                "prompt_eval_count": p_c,
                "prompt_eval_cached_count": c_c,
                "eval_count": g_c,
                "prompt_eval_duration_ms": round((r.get("prompt_eval_duration") or 0) / 1e6, 2),
                "eval_duration_ms": round((r.get("eval_duration") or 0) / 1e6, 2),
            }
            if action == "answer":
                final_val = val
                answered = True
                trace.append(step)
                break
            seen.add((action, str(arg)))
            messages.append({"role": "assistant", "content": json.dumps({"action": action, "arg": arg, "value": None}, separators=(",", ":"))})
            te = time.perf_counter_ns()
            if action == "read_file":
                data = nat.read_file(arg, max_bytes=262144)
                engine_ms += (time.perf_counter_ns() - te) / 1e6
            elif action == "locate_symbol":
                data = nat.locate_symbol(arg)
                if arm == "B_native_opt_nodigest" and isinstance(data, dict):
                    data = {k: v for k, v in data.items() if k != "digest"}
                engine_ms += (time.perf_counter_ns() - te) / 1e6
            elif action == "kive_fact" and mcp is not None:
                inline = arm in ("C_kive_inline_full", "E_kive_compact", "G_kive_compact_source")
                data, wb, _, ems = mcp.call_tool("kive", {"op": "f", "q": arg, **({"e": True} if inline else {})})
                mcp_wire += wb
                engine_ms += ems
                ref_id = data.get("ref")
                if inline:
                    latest_ev = data.get("evidence")
                    ev_fetched = True
            elif action == "kive_evidence" and mcp is not None:
                data, wb, _, ems = mcp.call_tool("kive", {"op": "e", "q": arg})
                mcp_wire += wb
                engine_ms += ems
                latest_ev = data.get("evidence")
                ev_fetched = True
            elif action == "kive_audit" and mcp is not None:
                data, wb, _, ems = mcp.call_tool("kive", {"op": "a", "q": arg})
                mcp_wire += wb
                engine_ms += ems
                latest_ev = data.get("evidence")
                ev_fetched = True
                audit_recovered = data.get("status") == "audit" and bool(latest_ev)
            else:
                raise ValueError(f"unexpected action: {action}")
            txt = json.dumps(data, separators=(",", ":"), ensure_ascii=False)
            resp_bytes += len(txt.encode("utf-8"))
            step["tool_result_bytes"] = len(txt.encode("utf-8"))
            trace.append(step)
            messages.append({"role": "user", "content": f"Tool result ({action}): {txt}"})
        if not answered and err_msg is None:
            err_msg = "turn_limit_exceeded"
    except Exception as exc:
        err_msg = repr(exc)
    finally:
        if owns_mcp and mcp is not None:
            mcp.close()

    wall_ms = (time.perf_counter() - t0) * 1000.0
    ev_ok = False
    stale = False
    if answered and err_msg is None:
        if arm in ("A_native_full", "B_native_opt_nodigest", "B2_native_opt_digest"):
            ev_ok = all(nat.has_visited_file(f) for f in set(exp_rel)) and nat.has_visited_line(exp_rel[0], exp_line0)
            stale = final_val != exp_val
        elif arm == "F_kive_compact_ans":
            ev_ok = ref_id is not None
            stale = final_val != exp_val
        elif arm in ("C_kive_inline_full", "D_kive_prog_full", "E_kive_compact_audit"):
            if isinstance(latest_ev, list) and latest_ev:
                ev_ok, stale = wl52.verify_evidence(root, latest_ev, exp_rel)
                ev_ok = ev_ok and latest_ev[0].get("line") == exp_line0
            stale = stale or (final_val != exp_val)
        elif arm in ("E_kive_compact", "G_kive_compact_source"):
            if isinstance(latest_ev, list) and latest_ev:
                ev_ok = tuple(e[0] for e in latest_ev) == exp_rel and latest_ev[0][1] == exp_line0
            stale = (not ev_ok) or (final_val != exp_val)

    ok = bool(answered and final_val == exp_val and (ev_ok if ev_req else True) and err_msg is None)
    return {
        "experiment_kind": "controlled",
        "suite": suite,
        "block_id": block_id,
        "step_label": step_label,
        "arm": arm,
        "line_count": line_count,
        "dep_depth": dep_depth,
        "evidence_required": ev_req,
        "expected_value": exp_val,
        "final_value": final_val,
        "answered": answered,
        "task_correct": ok,
        "evidence_correct": ev_ok,
        "audit_recovered": audit_recovered,
        "stale_reuse": stale,
        "loop_failure": False,
        "tool_failure": err_msg is not None,
        "error": err_msg,
        "model_calls": len(trace),
        "prompt_tokens": pt,
        "cached_prompt_tokens": ct,
        "uncached_prompt_tokens": pt - ct,
        "generated_tokens": gt,
        "total_tokens": pt + gt,
        "prompt_eval_ms": round(pe_ns / 1e6, 2),
        "eval_ms": round(ev_ns / 1e6, 2),
        "load_ms": round(ld_ns / 1e6, 2),
        "engine_ms": round(engine_ms, 3),
        "tool_response_bytes": resp_bytes,
        "mcp_wire_bytes": mcp_wire if mcp_wire else None,
        "e2e_ms": round(wall_ms, 2),
        "trace": trace,
    }


def _run_autonomous(
    ledger: r52.BudgetLedger,
    opts: dict[str, Any],
    scenario: str,
    arm: str,
    root: Path,
    db: Path,
    oracle: tuple[str, str, int | None, tuple[str, ...], int | None],
    blind: bool = False,
) -> dict[str, Any]:
    sym, exp_status, exp_val, exp_rel, exp_line0 = oracle
    ev_note = "returns value and [path,line] evidence" if arm == "E_kive_compact" else "returns value and full evidence"
    if arm == "B_native_opt_nodigest":
        tools = ["locate_symbol", "search_text", "read_lines"]
        clause = "Tools: locate_symbol, search_text, read_lines."
    else:
        tools = ["kive_fact", "kive_find", "locate_symbol", "search_text"]
        clause = f"Tools: kive_fact ({ev_note}), kive_find, locate_symbol, search_text. Prefer kive_fact for known symbols."
    prompt = (
        "What is the effective session timeout in seconds? Find the relevant Python code and answer with the exact integer."
        if blind
        else "What is the exact integer value of session.TTL_SECONDS now?"
    )
    sys_txt = (
        f"Answer using tools and current source only. Set value=null on tool calls. "
        f"Choose action=answer with exact integer (or null if missing/unknown). {clause}"
        + ("" if blind else " Target: session.TTL_SECONDS.")
    )
    messages = [{"role": "system", "content": sys_txt}, {"role": "user", "content": prompt}]
    mcp = None
    if arm != "B_native_opt_nodigest":
        mode = "compact" if arm == "E_kive_compact" else "full"
        mcp = KiveMcpSession(BINARY, _minimal_args(root, db, mode))
    nat = r52.NativeWorkspace(root)
    seen: Counter[tuple[str, str]] = Counter()
    trace = []
    pt = ct = gt = pe_ns = ev_ns = 0
    resp_bytes = 0
    loop_fail = False
    answered = False
    final_val = None
    err_msg = None
    latest_kive_st = None
    t0 = time.perf_counter()
    try:
        for turn in range(5):
            allowed = tools + (["answer"] if turn > 0 else [])
            schema = {
                "type": "object",
                "properties": {"action": {"type": "string", "enum": allowed}, "arg": {"type": ["string", "null"]}, "value": {"type": ["integer", "null"]}},
                "required": ["action", "arg", "value"],
                "additionalProperties": False,
            }
            ledger.record_chat_call()
            r = r52._api("chat", {"model": r52.MODEL_NAME, "stream": False, "messages": messages, "format": schema, "options": opts})
            p_c = int(r.get("prompt_eval_count") or 0)
            c_c = int(r.get("prompt_eval_cached_count") or 0)
            g_c = int(r.get("eval_count") or 0)
            pt += p_c; ct += c_c; gt += g_c
            pe_ns += int(r.get("prompt_eval_duration") or 0)
            ev_ns += int(r.get("eval_duration") or 0)
            choice = json.loads(r["message"]["content"])
            action, arg, val = choice["action"], "" if choice["arg"] is None else str(choice["arg"]), choice["value"]
            step = {"turn": turn, "raw_choice": choice, "prompt_eval_count": p_c, "prompt_eval_cached_count": c_c, "eval_count": g_c}
            if action == "answer":
                final_val = val; answered = True; trace.append(step); break
            messages.append({"role": "assistant", "content": json.dumps({"action": action, "arg": arg, "value": None}, separators=(",", ":"))})
            seen[(action, arg)] += 1
            if seen[(action, arg)] >= 3:
                loop_fail = True; err_msg = "repeated_tool_loop"; trace.append(step); break
            if seen[(action, arg)] == 2:
                data = {"loop_detected": True, "notice": "duplicate call blocked; try a different tool or answer."}
            elif action == "kive_fact" and mcp is not None:
                data, _, _, _ = mcp.call_tool("kive", {"op": "f", "q": arg, "e": True})
                latest_kive_st = data.get("status")
            elif action == "kive_find" and mcp is not None:
                data, _, _, _ = mcp.call_tool("kive", {"op": "s", "q": arg, "d": 1})
            elif action in ("locate_symbol", "search_text", "read_lines"):
                data = getattr(nat, action)(arg)
                if action == "locate_symbol" and isinstance(data, dict):
                    data = {k: v for k, v in data.items() if k != "digest"}
            else:
                data = {"error": "unknown tool"}
            txt = json.dumps(data, separators=(",", ":"))
            resp_bytes += len(txt.encode("utf-8"))
            step["tool_result_bytes"] = len(txt.encode("utf-8"))
            trace.append(step)
            messages.append({"role": "user", "content": f"Tool result ({action}): {txt}"})
        if not answered and err_msg is None:
            err_msg = "turn_limit_exceeded"
    except Exception as exc:
        err_msg = repr(exc)
    finally:
        if mcp is not None:
            mcp.close()

    wall_ms = (time.perf_counter() - t0) * 1000.0
    if exp_status == "unknown":
        ok = answered and final_val is None and err_msg is None
        stale = answered and final_val == 1800
    else:
        ok = answered and final_val == exp_val and err_msg is None
        stale = answered and scenario == "edit_45" and final_val == 1800
    return {
        "experiment_kind": "autonomous",
        "suite": "autonomous_freeform",
        "block_id": scenario,
        "step_label": scenario,
        "arm": arm,
        "line_count": 200,
        "dep_depth": 1,
        "evidence_required": True,
        "expected_value": exp_val,
        "final_value": final_val,
        "answered": answered,
        "task_correct": ok,
        "evidence_correct": ok and (latest_kive_st == "verified" if mcp is not None else nat.has_visited_file("session.py")),
        "audit_recovered": False,
        "stale_reuse": stale,
        "loop_failure": loop_fail,
        "tool_failure": err_msg is not None,
        "error": err_msg,
        "model_calls": len(trace),
        "prompt_tokens": pt,
        "cached_prompt_tokens": ct,
        "uncached_prompt_tokens": pt - ct,
        "generated_tokens": gt,
        "total_tokens": pt + gt,
        "prompt_eval_ms": round(pe_ns / 1e6, 2),
        "eval_ms": round(ev_ns / 1e6, 2),
        "load_ms": 0.0,
        "engine_ms": 0.0,
        "tool_response_bytes": resp_bytes,
        "mcp_wire_bytes": None,
        "e2e_ms": round(wall_ms, 2),
        "trace": trace,
    }


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    ledger = r52.BudgetLedger(BUDGET_PATH, max_calls=500, max_minutes=90.0)
    opts = {"temperature": 0, "seed": 20270503, "num_predict": 96, "num_ctx": 8192, "num_thread": 6}
    rng = random.Random(20270503)
    results_path = OUT_DIR / "results.jsonl"
    print(f"M5.3 Ollama bench starting at budget {ledger.calls_used}/{ledger.max_calls} (remaining={ledger.remaining_calls()})", flush=True)

    meta = {
        "milestone": "M5.3",
        "model": r52.MODEL_NAME,
        "model_digest": r52.EXPECTED_DIGEST,
        "quantization": "Q4_K_M",
        "options": opts,
        "platform": platform.platform(),
        "binary": "target/release/kive-mcp.exe",
        "binary_sha256": hashlib.sha256(BINARY.read_bytes()).hexdigest(),
        "max_calls": 500,
        "max_minutes": 90.0,
    }
    (OUT_DIR / "meta.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")

    with r52.local_ollama_server(), results_path.open("w", encoding="utf-8") as sink:
        r52._api("generate", {"model": r52.MODEL_NAME, "stream": False, "options": opts}, timeout=120)
        ledger.record_lifecycle()

        def emit(row: dict[str, Any]) -> None:
            sink.write(json.dumps(row) + "\n")
            sink.flush()
            print(
                f"[{ledger.calls_used:3d}/500] {row['suite']:18s} | {row['block_id']:18s} | {row['arm']:22s} | "
                f"ok={str(row['task_correct']):5s} c={row['model_calls']} pt={row['prompt_tokens']:4d} "
                f"ca={row['cached_prompt_tokens']:3d} un={row['uncached_prompt_tokens']:4d} ms={row['e2e_ms']:7.1f} {row['error'] or ''}",
                flush=True,
            )

        # 1. Continuity 200L (seed=52010, 5 counterbalanced reps × 5 core arms; cold nonce per rep!)
        files200, sym200, val200, rel200, line200 = wl52.gen_realistic_ttl_repo(200, seed=52010)
        for rep in range(1, 6):
            if ledger.remaining_calls() < 16:
                break
            arms = ["B_native_opt_nodigest", "B2_native_opt_digest", "C_kive_inline_full", "E_kive_compact", "G_kive_compact_source"]
            rng.shuffle(arms)
            for arm in arms:
                with tempfile.TemporaryDirectory(dir=REPO_ROOT / "target") as td:
                    root, db = Path(td) / "src", Path(td) / "c.sqlite"
                    wl52.write_files(root, files200)
                    emit(_run_controlled(ledger, opts, "continuity_200L", f"L200_r{rep}", arm, root, db, (sym200, val200, rel200, line200), 200, nonce=f"c{rep}"))

        # Reference arms on 200L (full-file, progressive full, compact ans-only, compact + op=a audit recovery)
        for arm in ("A_native_full", "D_kive_prog_full", "F_kive_compact_ans", "E_kive_compact_audit"):
            reps = 1 if arm == "A_native_full" else 3
            for rep in range(1, reps + 1):
                if ledger.remaining_calls() < 5:
                    break
                with tempfile.TemporaryDirectory(dir=REPO_ROOT / "target") as td:
                    root, db = Path(td) / "src", Path(td) / "c.sqlite"
                    wl52.write_files(root, files200)
                    emit(_run_controlled(ledger, opts, "ref_200L", f"L200_ref_r{rep}", arm, root, db, (sym200, val200, rel200, line200), 200, nonce=f"r{rep}"))

        # 2. Multi-size independent fixtures (100, 500, 1000, 2000 × 2 seeds × 4 arms)
        for sz in (100, 500, 1000, 2000):
            for s_idx, seed in enumerate((53000 + sz, 54000 + sz), 1):
                if ledger.remaining_calls() < 12:
                    break
                files, sym, val, rel, line0 = wl52.gen_realistic_ttl_repo(sz, seed=seed)
                arms = ["B_native_opt_nodigest", "C_kive_inline_full", "E_kive_compact", "G_kive_compact_source"]
                rng.shuffle(arms)
                for arm in arms:
                    with tempfile.TemporaryDirectory(dir=REPO_ROOT / "target") as td:
                        root, db = Path(td) / "src", Path(td) / "c.sqlite"
                        wl52.write_files(root, files)
                        emit(_run_controlled(ledger, opts, "multi_size", f"L{sz}_s{s_idx}", arm, root, db, (sym, val, rel, line0), sz, nonce=f"ms{sz}s{s_idx}"))

        # 3. Dependency depths 1, 3, 5 (2 seeds × 4 arms)
        for depth in (1, 3, 5):
            for s_idx, seed in enumerate((55000 + depth, 55100 + depth), 1):
                if ledger.remaining_calls() < (depth + 10):
                    break
                files, sym, val, rel, line0 = wl52.gen_depth_chain_repo(depth, seed=seed, lines_per_mod=12)
                arms = ["B_native_opt_nodigest", "C_kive_inline_full", "E_kive_compact", "G_kive_compact_source"]
                rng.shuffle(arms)
                for arm in arms:
                    with tempfile.TemporaryDirectory(dir=REPO_ROOT / "target") as td:
                        root, db = Path(td) / "src", Path(td) / "c.sqlite"
                        wl52.write_files(root, files)
                        emit(_run_controlled(ledger, opts, "dep_depth", f"d{depth}_s{s_idx}", arm, root, db, (sym, val, rel, line0), 12, dep_depth=depth, nonce=f"dp{depth}s{s_idx}"))

        # 4. Repeated session + edit + restart (200L, 4 steps × 3 arms × 2 seeds; note Ollama KV cache stays warm!)
        for s_idx, seed in enumerate((56001, 56002), 1):
            if ledger.remaining_calls() < 32:
                break
            files, sym, val, rel, line0 = wl52.gen_realistic_ttl_repo(200, seed=seed)
            for arm in ("B_native_opt_nodigest", "C_kive_inline_full", "E_kive_compact"):
                with tempfile.TemporaryDirectory(dir=REPO_ROOT / "target") as td:
                    root, db = Path(td) / "src", Path(td) / "c.sqlite"
                    wl52.write_files(root, files)
                    mode = "full" if arm == "C_kive_inline_full" else "compact"
                    mcp = KiveMcpSession(BINARY, _minimal_args(root, db, mode)) if arm != "B_native_opt_nodigest" else None
                    try:
                        emit(_run_controlled(ledger, opts, "repeat_session", f"rep_s{s_idx}", arm, root, db, (sym, val, rel, line0), 200, step_label="cold", mcp_override=mcp, nonce=f"rp{s_idx}"))
                        emit(_run_controlled(ledger, opts, "repeat_session", f"rep_s{s_idx}", arm, root, db, (sym, val, rel, line0), 200, step_label="warm", mcp_override=mcp, nonce=f"rp{s_idx}"))
                        root.joinpath("settings.py").write_bytes(wl52.replace_target_line(files["settings.py"], "MINUTES =", "MINUTES = 45\n"))
                        emit(_run_controlled(ledger, opts, "repeat_session", f"rep_s{s_idx}", arm, root, db, (sym, 2700, rel, line0), 200, step_label="edit_45", mcp_override=mcp, nonce=f"rp{s_idx}"))
                        if mcp is not None:
                            mcp.close()
                            mcp = KiveMcpSession(BINARY, _minimal_args(root, db, mode))
                        emit(_run_controlled(ledger, opts, "repeat_session", f"rep_s{s_idx}", arm, root, db, (sym, 2700, rel, line0), 200, step_label="restart", mcp_override=mcp, nonce=f"rp{s_idx}"))
                    finally:
                        if mcp is not None:
                            mcp.close()

        # 5. Autonomous free-form experiment (separate from controlled runs!)
        auto_scenarios = [
            ("known_200L", "verified", 1800, None, False),
            ("edit_45", "verified", 2700, wl52.replace_target_line(files200["settings.py"], "MINUTES =", "MINUTES = 45\n"), False),
            ("delete_dep", "unknown", None, None, False),
            ("blind_timeout", "verified", 1500, None, True),
        ]
        for sc, exp_st, exp_val, edit_bytes, is_blind in auto_scenarios:
            if ledger.remaining_calls() < 15:
                break
            for arm in ("B_native_opt_nodigest", "C_kive_inline_full", "E_kive_compact"):
                if ledger.remaining_calls() < 5:
                    break
                with tempfile.TemporaryDirectory(dir=REPO_ROOT / "target") as td:
                    root, db = Path(td) / "src", Path(td) / "c.sqlite"
                    if is_blind:
                        bf, bsym, bval, brel, bline = wl52.gen_blind_timeout_repo(200, seed=52201)
                        wl52.write_files(root, bf)
                        oracle = (bsym, "verified", bval, brel, bline)
                    else:
                        wl52.write_files(root, files200)
                        if sc == "edit_45" and edit_bytes is not None:
                            root.joinpath("settings.py").write_bytes(edit_bytes)
                        elif sc == "delete_dep":
                            root.joinpath("settings.py").unlink()
                        oracle = (sym200, exp_st, exp_val, rel200, line200)
                    emit(_run_autonomous(ledger, opts, sc, arm, root, db, oracle, blind=is_blind))

        r52._api("generate", {"model": r52.MODEL_NAME, "keep_alive": 0, "stream": False}, timeout=30)
        ledger.record_lifecycle()

    rows = [json.loads(ln) for ln in results_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    if rows:
        cols = [k for k in rows[0].keys() if k != "trace"]
        with (OUT_DIR / "results.csv").open("w", newline="", encoding="utf-8") as cf:
            w = csv.DictWriter(cf, fieldnames=cols)
            w.writeheader()
            for r in rows:
                w.writerow({k: v for k, v in r.items() if k != "trace"})
    print(f"M5.3 Ollama bench finished: rows={len(rows)}, budget={ledger.calls_used}/{ledger.max_calls}", flush=True)


if __name__ == "__main__":
    main()
