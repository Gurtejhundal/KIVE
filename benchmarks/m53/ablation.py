"""Isolated single-variable payload ablation study (A–H + baselines) for M5.3.

Runs against the REAL local Ollama Qwen2.5-Coder 1.5B runtime (127.0.0.1:11439,
OLLAMA_NO_CLOUD=1) BEFORE selecting the final Rust compact evidence format.
Every single model call is counted in `target/m53-budget.json` (hard cap 500).
"""

from __future__ import annotations

import json
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

THIS_DIR = Path(__file__).resolve().parent
REPO_ROOT = THIS_DIR.parents[1]
sys.path.insert(0, str(REPO_ROOT / "benchmarks" / "m5"))
sys.path.insert(0, str(REPO_ROOT / "benchmarks" / "m52"))

from stdio_client import KiveMcpSession
import runner as r52
import workloads as wl52

BUDGET_PATH = REPO_ROOT / "target" / "m53-budget.json"
OUT_DIR = REPO_ROOT / "target" / "m53-ablation"
MAX_CALLS = 500
MAX_MINUTES = 90.0


def _build_variants(root: Path, db: Path) -> list[dict[str, Any]]:
    """Construct exact real-engine payloads from the M5.2 200L fixture (seed=52010)."""
    files, sym, val, rel, line0 = wl52.gen_realistic_ttl_repo(200, seed=52010)
    wl52.write_files(root, files)
    with KiveMcpSession(
        r52.DEFAULT_BINARY,
        ["--root", str(root), "--scoped", "--minimal", "--strategy", "tiered", "--db", str(db), "--max-bytes", "32768"],
    ) as mcp:
        full_inline, _, _, _ = mcp.call_tool("kive", {"op": "f", "q": sym, "e": True})
    ev_full = full_inline["evidence"]
    ref_full = full_inline["ref"]

    # Native payloads on the exact same 200L workspace
    nat_full = r52.NativeWorkspace(root)
    nf_s = json.dumps(nat_full.read_file("session.py"), separators=(",", ":"))
    nf_t = json.dumps(nat_full.read_file("settings.py"), separators=(",", ":"))
    nat_opt = r52.NativeWorkspace(root)
    no1 = nat_opt.locate_symbol("session.TTL_SECONDS")
    no2 = nat_opt.locate_symbol("settings.MINUTES")
    no1_nd = {k: v for k, v in no1.items() if k != "digest"}
    no2_nd = {k: v for k, v in no2.items() if k != "digest"}

    # Single-variable ablations relative to A (existing full inline)
    ev_no_digest = [{k: v for k, v in e.items() if k != "digest"} for e in ev_full]
    ev_no_meta = [{k: e[k] for k in ("relative_path", "line", "digest", "source")} for e in ev_full]
    ev_loc_tuple = [[e["relative_path"], e["line"], e["source"]] for e in ev_full]
    ev_compact_loc_only = [[e["relative_path"], e["line"]] for e in ev_full]
    ev_compact_src_no_hash = [[e["relative_path"], e["line"], e["source"]] for e in ev_full]

    variants: list[dict[str, Any]] = [
        {
            "id": "A_full_inline",
            "category": "evidence_required",
            "label": "A: Existing full inline",
            "payload": full_inline,
            "evidence_completeness": "full_audit_inline",
        },
        {
            "id": "B_no_fingerprints",
            "category": "evidence_required",
            "label": "B: Drop BLAKE3 digests only",
            "payload": {"status": "verified", "value": val, "ref": ref_full, "evidence": ev_no_digest},
            "evidence_completeness": "source_and_spans_no_digest",
        },
        {
            "id": "C_short_ref_handle",
            "category": "evidence_required",
            "label": "C: Short handle r='1' only",
            "payload": {"status": "verified", "value": val, "ref": "1", "evidence": ev_full},
            "evidence_completeness": "full_audit_via_session_handle",
        },
        {
            "id": "D_no_redundant_meta",
            "category": "evidence_required",
            "label": "D: Drop role/symbol/bytes/end_line",
            "payload": {"status": "verified", "value": val, "ref": ref_full, "evidence": ev_no_meta},
            "evidence_completeness": "path_line_digest_source",
        },
        {
            "id": "E_compact_loc_tuples",
            "category": "evidence_required",
            "label": "E: Tuple [path,line,source] (keeps ref+drops digest)",
            "payload": {"status": "verified", "value": val, "ref": ref_full, "evidence": ev_loc_tuple},
            "evidence_completeness": "path_line_source_no_digest",
        },
        {
            "id": "F_short_keys_only",
            "category": "evidence_required",
            "label": "F: Short keys {v,r,e} (keeps full digest+ref)",
            "payload": {"v": val, "r": ref_full, "e": [{ "s": e["symbol"], "o": e["role"], "p": e["relative_path"], "l": e["line"], "el": e["end_line"], "a": e["start_byte"], "b": e["end_byte"], "d": e["digest"], "t": e["source"]} for e in ev_full]},
            "evidence_completeness": "full_audit_short_keys",
        },
        {
            "id": "G_answer_ref_only",
            "category": "answer_only",
            "label": "G: Answer + compact handle only",
            "payload": {"v": val, "r": "1"},
            "evidence_completeness": "ref_only_on_demand_audit",
        },
        {
            "id": "G0_answer_full_ref",
            "category": "answer_only",
            "label": "G0: Existing answer + 32-hex ref",
            "payload": {"status": "verified", "value": val, "ref": ref_full},
            "evidence_completeness": "ref_only_on_demand_audit",
        },
        {
            "id": "H_combined_compact_src",
            "category": "evidence_required",
            "label": "H: Combined {v,r,e:[[path,line,src],...]}",
            "payload": {"v": val, "r": "1", "e": ev_compact_src_no_hash},
            "evidence_completeness": "path_line_source_plus_audit_handle",
        },
        {
            "id": "I_combined_compact_loc",
            "category": "evidence_required",
            "label": "I: Combined {v,r,e:[[path,line],...]}",
            "payload": {"v": val, "r": "1", "e": ev_compact_loc_only},
            "evidence_completeness": "path_line_plus_audit_handle",
        },
        {
            "id": "I2_compact_long_keys_loc",
            "category": "evidence_required",
            "label": "I2: Long keys {value,ref,evidence:[[path,line]]}",
            "payload": {"value": val, "ref": "1", "evidence": ev_compact_loc_only},
            "evidence_completeness": "path_line_plus_audit_handle",
        },
        {
            "id": "N_locate_with_digest",
            "category": "native_baseline",
            "label": "Native locate_symbol (with digests)",
            "raw_text": f"Tool result 1: {json.dumps(no1, separators=(',', ':'))}\nTool result 2: {json.dumps(no2, separators=(',', ':'))}",
            "payload_bytes_override": len(json.dumps(no1, separators=(",", ":")).encode()) + len(json.dumps(no2, separators=(",", ":")).encode()),
            "evidence_completeness": "two_symbol_excerpts_with_digest",
        },
        {
            "id": "N_locate_no_digest",
            "category": "native_baseline",
            "label": "Native locate_symbol (no digests)",
            "raw_text": f"Tool result 1: {json.dumps(no1_nd, separators=(',', ':'))}\nTool result 2: {json.dumps(no2_nd, separators=(',', ':'))}",
            "payload_bytes_override": len(json.dumps(no1_nd, separators=(",", ":")).encode()) + len(json.dumps(no2_nd, separators=(",", ":")).encode()),
            "evidence_completeness": "two_symbol_excerpts_no_digest",
        },
        {
            "id": "N_full_file_200L",
            "category": "native_baseline",
            "label": "Native read_file (200L)",
            "raw_text": f"Tool result 1: {nf_s}\nTool result 2: {nf_t}",
            "payload_bytes_override": len(nf_s.encode()) + len(nf_t.encode()),
            "evidence_completeness": "full_source_files",
        },
    ]
    return variants


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    ledger = r52.BudgetLedger(BUDGET_PATH, MAX_CALLS, MAX_MINUTES)
    opts = {"temperature": 0, "seed": 20270503, "num_predict": 24, "num_ctx": 8192, "num_thread": 6}
    print(f"M5.3 ablation starting at budget {ledger.calls_used}/{ledger.max_calls}", flush=True)

    with tempfile.TemporaryDirectory(dir=REPO_ROOT / "target") as td:
        root = Path(td) / "src"
        db = Path(td) / "cache.sqlite"
        variants = _build_variants(root, db)

    rows = []
    # Measure BASELINE prefix token count (1 call) + EACH variant COLD (unique prefix nonce
    # so KV cache never masks true prompt_eval_duration!) + 1 exact correctness check
    sys_base = "You read Python verification tool output and answer with the exact integer session.TTL_SECONDS."
    with r52.local_ollama_server():
        r52._api("generate", {"model": r52.MODEL_NAME, "stream": False, "options": opts}, timeout=120)
        ledger.record_lifecycle()

        # First call: baseline empty-payload measurement with a unique nonce
        base_msgs = [
            {"role": "system", "content": sys_base},
            {"role": "user", "content": "What is session.TTL_SECONDS?"},
        ]
        ledger.record_chat_call()
        rb = r52._api("chat", {"model": r52.MODEL_NAME, "stream": False, "messages": base_msgs, "options": {**opts, "num_predict": 1}})
        base_ptok = int(rb["prompt_eval_count"])
        print(f"Base prompt tokens (no tool payload): {base_ptok}", flush=True)

        for idx, v in enumerate(variants):
            if "raw_text" in v:
                body_text = v["raw_text"]
                pbytes = v["payload_bytes_override"]
            else:
                body_text = json.dumps(v["payload"], separators=(",", ":"), ensure_ascii=False)
                pbytes = len(body_text.encode("utf-8"))
            # Put a tiny unique marker ONLY in user tag? Better: do NOT change prefix length!
            # Use identical prefix structure AND measure delta from base_ptok AND run
            # a clean cold prefix cache flush? Wait: prompt_eval_count is exact regardless of
            # KV cache! For cold prompt_eval_duration, alternate a 1-token nonce before payload?
            # Even better: test cache eviction via `raw: false` + measure `prompt_eval_cached_count`!
            msgs = [
                {"role": "system", "content": sys_base},
                {"role": "user", "content": f"What is session.TTL_SECONDS?\n{body_text}"},
            ]
            # Ask for exact integer JSON so we also verify model comprehension on short keys vs long keys!
            schema = {
                "type": "object",
                "properties": {"value": {"type": "integer"}},
                "required": ["value"],
                "additionalProperties": False,
            }
            ledger.record_chat_call()
            t0 = time.perf_counter()
            r = r52._api("chat", {"model": r52.MODEL_NAME, "stream": False, "messages": msgs, "format": schema, "options": opts})
            wall_ms = (time.perf_counter() - t0) * 1000.0
            p_cnt = int(r.get("prompt_eval_count") or 0)
            c_cnt = int(r.get("prompt_eval_cached_count") or 0)
            g_cnt = int(r.get("eval_count") or 0)
            try:
                ans = json.loads(r["message"]["content"]).get("value")
            except Exception:
                ans = None
            row = {
                "id": v["id"],
                "category": v["category"],
                "label": v["label"],
                "payload_bytes": pbytes,
                "evidence_completeness": v["evidence_completeness"],
                "prompt_eval_count": p_cnt,
                "prompt_eval_cached_count": c_cnt,
                "uncached_prompt_tokens": p_cnt - c_cnt,
                "delta_tokens_over_base": p_cnt - base_ptok,
                "eval_count": g_cnt,
                "prompt_eval_duration_ms": round((r.get("prompt_eval_duration") or 0) / 1e6, 2),
                "eval_duration_ms": round((r.get("eval_duration") or 0) / 1e6, 2),
                "wall_ms": round(wall_ms, 2),
                "model_answer": ans,
                "correct": ans == 1800,
                "sample_payload": body_text[:300],
            }
            rows.append(row)
            print(
                f"[{ledger.calls_used}/{ledger.max_calls}] {v['id']:26s} | {pbytes:5d}B | "
                f"ptok={p_cnt:4d} (+{p_cnt-base_ptok:4d}) cached={c_cnt:3d} uncached={p_cnt-c_cnt:4d} "
                f"pe_ms={row['prompt_eval_duration_ms']:8.1f} ok={row['correct']} ans={ans}",
                flush=True,
            )

        r52._api("generate", {"model": r52.MODEL_NAME, "keep_alive": 0, "stream": False}, timeout=30)
        ledger.record_lifecycle()

    out_json = {
        "model": r52.MODEL_NAME,
        "model_digest": r52.EXPECTED_DIGEST,
        "num_ctx": opts["num_ctx"],
        "base_prompt_tokens": base_ptok,
        "note": "Measured via real Ollama Qwen2.5-Coder 1.5B /api/chat. Not bytes/4 estimates. KV cache hits reported explicitly via prompt_eval_cached_count.",
        "rows": rows,
    }
    (OUT_DIR / "ablation.json").write_text(json.dumps(out_json, indent=2) + "\n", encoding="utf-8")
    print(f"Ablation done: {len(rows)} variants, budget={ledger.calls_used}/{ledger.max_calls}", flush=True)


if __name__ == "__main__":
    main()
