"""Capped, randomized local Ollama M5.3 benchmark runner (≤500 total calls).

Shares an experiment-specific ledger with `ablation.py` so every model call across
ablation, calibration, retries, controlled runs, KV probes, and autonomous runs
is counted against the single 500-call / 90-minute cap.
"""

from __future__ import annotations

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

from runs import BINARY, model_stage, ledger_for, preflight, chat, write
from grading import proof, grade, cache_credit, cache_fields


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
    prior=None,
) -> dict[str, Any]:
    """Run one controlled (valid arg enum) task to isolate payload/routing effects."""
    sym, exp_val, exp_rel, exp_line0 = oracle
    # Controlled route only. Never give this list to the autonomous model.
    _, chain_syms = proof(root, sym)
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

    fixture = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in root.glob("*.py")}
    db_before = db.exists()
    setup = time.perf_counter()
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
    pt = ct = gt = pe_ns = ev_ns = ld_ns = 0
    resp_bytes = mcp_wire = 0
    engine_ms = 0.0
    final_val: int | None = None
    answered = False
    err_msg: str | None = None
    max_turns = max(4, dep_depth + 3) if arm.startswith(("B_", "B2_")) else 4
    start_calls = ledger.calls_used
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
            r = chat(r52, ledger, {"model": r52.MODEL_NAME, "stream": False, "messages": messages, "format": schema, "options": opts})
            p_c = int(r.get("prompt_eval_count") or 0)
            c_c = cache_credit(r)
            g_c = int(r.get("eval_count") or 0)
            pt += p_c
            ct += (c_c or 0)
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
                    ev_fetched = True
            elif action == "kive_evidence" and mcp is not None:
                data, wb, _, ems = mcp.call_tool("kive", {"op": "e", "q": arg})
                mcp_wire += wb
                engine_ms += ems
                ev_fetched = True
            elif action == "kive_audit" and mcp is not None:
                data, wb, _, ems = mcp.call_tool("kive", {"op": "a", "q": arg})
                mcp_wire += wb
                engine_ms += ems
                ev_fetched = True
            else:
                raise ValueError(f"unexpected action: {action}")
            if action.startswith("kive_") and mcp is not None and "loop_detected" not in data:
                step["is_error"] = mcp.last_is_error
            step["tool_result"] = data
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
        finished = time.perf_counter()
        if owns_mcp and mcp is not None:
            mcp.close()

    end = time.perf_counter()
    attempts = ledger.calls_used - start_calls
    cache = cache_fields(trace, attempts)
    grades = grade(root, trace, arm, sym, exp_val, final_val, answered, err_msg, prior)
    return {
        **grades, **cache,
        "setup_ms": round((t0 - setup) * 1000, 3),
        "cleanup_ms": round((end - finished) * 1000, 3),
        "task_ms": round((finished - t0) * 1000, 3),
        "target": sym, "fixture": fixture, "db_before": db_before,
        "experiment_kind": "controlled",
        "suite": suite, "marker": nonce,
        "block_id": block_id,
        "step_label": step_label,
        "arm": arm,
        "line_count": line_count,
        "dep_depth": dep_depth,
        "evidence_required": ev_req,
        "expected_value": exp_val,
        "final_value": final_val,
        "answered": answered,
        "loop_failure": False,
        "tool_failure": bool(err_msg and err_msg not in ("turn_limit_exceeded", "repeated_tool_loop")),
        "tool_error_flags": sum(bool(t.get("is_error")) for t in trace),
        "error": err_msg,
        "model_calls": attempts,
        "prompt_tokens": pt,
        "cached_prompt_tokens": ct if cache["cache_accounting_complete"] else None,
        "uncached_prompt_tokens": pt - ct if cache["cache_accounting_complete"] else None,
        "generated_tokens": gt,
        "total_tokens": pt + gt,
        "prompt_eval_ms": round(pe_ns / 1e6, 2),
        "eval_ms": round(ev_ns / 1e6, 2),
        "load_ms": round(ld_ns / 1e6, 2),
        "engine_ms": round(engine_ms, 3),
        "tool_response_bytes": resp_bytes,
        "mcp_wire_bytes": mcp_wire if mcp_wire else None,
        "e2e_ms": round((end - setup) * 1000, 2),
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
    fixture = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in root.glob("*.py")}
    db_before = db.exists()
    setup = time.perf_counter()
    mcp = None
    if arm != "B_native_opt_nodigest":
        mode = "compact" if arm == "E_kive_compact" else "full"
        mcp = KiveMcpSession(BINARY, _minimal_args(root, db, mode))
    nat = r52.NativeWorkspace(root)
    seen: Counter[tuple[str, str]] = Counter()
    trace = []
    pt = ct = gt = pe_ns = ev_ns = ld_ns = 0
    engine_ms = 0.0
    mcp_wire = 0
    resp_bytes = 0
    loop_fail = False
    answered = False
    final_val = None
    err_msg = None
    start_calls = ledger.calls_used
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
            r = chat(r52, ledger, {"model": r52.MODEL_NAME, "stream": False, "messages": messages, "format": schema, "options": opts})
            p_c = int(r.get("prompt_eval_count") or 0)
            c_c = cache_credit(r)
            g_c = int(r.get("eval_count") or 0)
            pt += p_c; ct += (c_c or 0); gt += g_c
            pe_ns += int(r.get("prompt_eval_duration") or 0)
            ev_ns += int(r.get("eval_duration") or 0)
            ld_ns += int(r.get("load_duration") or 0)
            if p_c >= opts["num_ctx"] or r.get("done_reason") != "stop":
                raise RuntimeError("overflow_or_incomplete")
            choice = json.loads(r["message"]["content"])
            action, arg, val = choice["action"], "" if choice["arg"] is None else str(choice["arg"]), choice["value"]
            step = {"turn": turn, "raw_choice": choice, "prompt_eval_count": p_c, "prompt_eval_cached_count": c_c, "eval_count": g_c}
            if action == "answer":
                final_val = val; answered = True; trace.append(step); break
            messages.append({"role": "assistant", "content": json.dumps({"action": action, "arg": arg, "value": None}, separators=(",", ":"))})
            seen[(action, arg)] += 1
            if seen[(action, arg)] >= 3:
                loop_fail = True; err_msg = "repeated_tool_loop"; trace.append(step); break
            te = time.perf_counter_ns()
            if seen[(action, arg)] == 2:
                data = {"loop_detected": True, "notice": "duplicate call blocked; try a different tool or answer."}
            elif action == "kive_fact" and mcp is not None:
                data, wb, _, ems = mcp.call_tool("kive", {"op": "f", "q": arg, "e": True})
                mcp_wire += wb
                engine_ms += ems
            elif action == "kive_find" and mcp is not None:
                data, wb, _, ems = mcp.call_tool("kive", {"op": "s", "q": arg, "d": 1})
                mcp_wire += wb
                engine_ms += ems
            elif action in ("locate_symbol", "search_text", "read_lines"):
                data = getattr(nat, action)(arg)
                engine_ms += (time.perf_counter_ns() - te) / 1e6
                if action == "locate_symbol" and isinstance(data, dict):
                    data = {k: v for k, v in data.items() if k != "digest"}
            else:
                data = {"error": "unknown tool"}
            if action.startswith("kive_") and mcp is not None and "loop_detected" not in data:
                step["is_error"] = mcp.last_is_error
            step["tool_result"] = data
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
        finished = time.perf_counter()
        if mcp is not None:
            mcp.close()

    end = time.perf_counter()
    attempts = ledger.calls_used - start_calls
    cache = cache_fields(trace, attempts)
    grades = grade(root, trace, arm, sym, exp_val, final_val, answered, err_msg, None)
    return {
        **grades, **cache,
        "setup_ms": round((t0 - setup) * 1000, 3),
        "cleanup_ms": round((end - finished) * 1000, 3),
        "task_ms": round((finished - t0) * 1000, 3),
        "target": sym, "fixture": fixture, "db_before": db_before,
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
        "loop_failure": loop_fail,
        "tool_failure": bool(err_msg and err_msg not in ("turn_limit_exceeded", "repeated_tool_loop")),
        "tool_error_flags": sum(bool(t.get("is_error")) for t in trace),
        "error": err_msg,
        "model_calls": attempts,
        "prompt_tokens": pt,
        "cached_prompt_tokens": ct if cache["cache_accounting_complete"] else None,
        "uncached_prompt_tokens": pt - ct if cache["cache_accounting_complete"] else None,
        "generated_tokens": gt,
        "total_tokens": pt + gt,
        "prompt_eval_ms": round(pe_ns / 1e6, 2),
        "eval_ms": round(ev_ns / 1e6, 2),
        "load_ms": round(ld_ns / 1e6, 2),
        "engine_ms": round(engine_ms, 3),
        "tool_response_bytes": resp_bytes,
        "mcp_wire_bytes": mcp_wire or None,
        "e2e_ms": round((end - setup) * 1000, 2),
        "trace": trace,
    }


def main() -> None:
    opts = {"temperature": 0, "seed": 20270503, "num_predict": 96, "num_ctx": 8192, "num_thread": 6}
    OUT_DIR, budget_path = model_stage("ollama", opts)
    ledger = ledger_for(r52, OUT_DIR, budget_path)
    rng = random.Random(20270503)
    results_path = OUT_DIR / "results.jsonl"
    print(f"M5.3 Ollama bench starting at budget {ledger.calls_used}/{ledger.max_calls} (remaining={ledger.remaining_calls()})", flush=True)

    meta = {
        "milestone": "M5.3.1",
        "model": r52.MODEL_NAME,
        "model_digest": r52.EXPECTED_DIGEST,
        "options": opts,
        "platform": platform.platform(),
        "binary": BINARY.name,
        "binary_sha256": hashlib.sha256(BINARY.read_bytes()).hexdigest(),
        "max_calls": 500,
        "max_minutes": 90.0,
    }
    write(OUT_DIR / "meta.json", meta)

    with r52.local_ollama_server(OUT_DIR / "runtime.log"), results_path.open("x", encoding="utf-8") as sink:
        preflight(r52, OUT_DIR)
        r52._api("generate", {"model": r52.MODEL_NAME, "stream": False, "options": opts}, timeout=120)
        ledger.record_lifecycle()

        def emit(row: dict[str, Any]) -> None:
            row["call_end"] = ledger.calls_used
            row["call_start"] = ledger.calls_used - row["model_calls"] + 1
            sink.write(json.dumps(row) + "\n")
            sink.flush()
            print(
                f"[{ledger.calls_used:3d}/500] {row['suite']:18s} | {row['block_id']:18s} | {row['arm']:22s} | "
                f"ok={str(row['task_correct']):5s} c={row['model_calls']} pt={row['prompt_tokens']:4d} "
                f"ca={row['cached_prompt_tokens']} un={row['uncached_prompt_tokens']} ms={row['e2e_ms']:7.1f} {row['error'] or ''}",
                flush=True,
            )

        # 1. Continuity 200L (seed=52010, 5 randomized reps × 5 core arms; distinct markers, cache state measured separately)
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
                    emit(_run_controlled(ledger, opts, "continuity_200L", f"L200_r{rep}", arm, root, db, (sym200, val200, rel200, line200), 200, nonce=f"c{rep}-{rng.getrandbits(48):012x}"))

        # Reference arms on 200L (full-file, progressive full, compact ans-only, compact + op=a audit recovery)
        references = ["A_native_full", "D_kive_prog_full", "F_kive_compact_ans", "E_kive_compact_audit"]
        for arm in rng.sample(references, len(references)):
            reps = 1 if arm == "A_native_full" else 3
            for rep in range(1, reps + 1):
                if ledger.remaining_calls() < 5:
                    break
                with tempfile.TemporaryDirectory(dir=REPO_ROOT / "target") as td:
                    root, db = Path(td) / "src", Path(td) / "c.sqlite"
                    wl52.write_files(root, files200)
                    emit(_run_controlled(ledger, opts, "ref_200L", f"L200_ref_r{rep}", arm, root, db, (sym200, val200, rel200, line200), 200, nonce=f"r{rep}-{rng.getrandbits(48):012x}"))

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
                        emit(_run_controlled(ledger, opts, "multi_size", f"L{sz}_s{s_idx}", arm, root, db, (sym, val, rel, line0), sz, nonce=f"ms{sz}s{s_idx}-{rng.getrandbits(48):012x}"))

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
                        emit(_run_controlled(ledger, opts, "dep_depth", f"d{depth}_s{s_idx}", arm, root, db, (sym, val, rel, line0), 12, dep_depth=depth, nonce=f"dp{depth}s{s_idx}-{rng.getrandbits(48):012x}"))

        # 4. Repeated session + edit + restart (200L, 4 steps × 3 arms × 2 seeds; measure actual first-turn credit)
        for s_idx, seed in enumerate((56001, 56002), 1):
            if ledger.remaining_calls() < 32:
                break
            files, sym, val, rel, line0 = wl52.gen_realistic_ttl_repo(200, seed=seed)
            for arm in rng.sample(["B_native_opt_nodigest", "C_kive_inline_full", "E_kive_compact"], 3):
                with tempfile.TemporaryDirectory(dir=REPO_ROOT / "target") as td:
                    root, db = Path(td) / "src", Path(td) / "c.sqlite"
                    wl52.write_files(root, files)
                    mode = "full" if arm == "C_kive_inline_full" else "compact"
                    mcp = KiveMcpSession(BINARY, _minimal_args(root, db, mode)) if arm != "B_native_opt_nodigest" else None
                    marker = f"rp{s_idx}-{rng.getrandbits(48):012x}"
                    try:
                        emit(_run_controlled(ledger, opts, "repeat_session", f"rep_s{s_idx}", arm, root, db, (sym, val, rel, line0), 200, step_label="initial", mcp_override=mcp, nonce=marker))
                        emit(_run_controlled(ledger, opts, "repeat_session", f"rep_s{s_idx}", arm, root, db, (sym, val, rel, line0), 200, step_label="repeat", mcp_override=mcp, nonce=marker))
                        before, _ = proof(root, sym)
                        if arm == "E_kive_compact":
                            before = [[e["relative_path"], e["line"]] for e in before]
                        root.joinpath("settings.py").write_bytes(wl52.replace_target_line(files["settings.py"], "MINUTES =", "MINUTES = 45\n"))
                        emit(_run_controlled(ledger, opts, "repeat_session", f"rep_s{s_idx}", arm, root, db, (sym, 2700, rel, line0), 200, step_label="edit_45", mcp_override=mcp, nonce=marker, prior=(val, before)))
                        if mcp is not None:
                            mcp.close()
                            mcp = KiveMcpSession(BINARY, _minimal_args(root, db, mode))
                        emit(_run_controlled(ledger, opts, "repeat_session", f"rep_s{s_idx}", arm, root, db, (sym, 2700, rel, line0), 200, step_label="restart", mcp_override=mcp, nonce=marker, prior=(val, before)))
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
            for arm in rng.sample(["B_native_opt_nodigest", "C_kive_inline_full", "E_kive_compact"], 3):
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
        cols = sorted(set().union(*(r.keys() for r in rows)) - {"trace"})
        with (OUT_DIR / "results.csv").open("x", newline="", encoding="utf-8") as cf:
            w = csv.DictWriter(cf, fieldnames=cols)
            w.writeheader()
            for r in rows:
                w.writerow({k: v for k, v in r.items() if k != "trace"})
    print(f"M5.3 Ollama bench finished: rows={len(rows)}, budget={ledger.calls_used}/{ledger.max_calls}", flush=True)


if __name__ == "__main__":
    main()
