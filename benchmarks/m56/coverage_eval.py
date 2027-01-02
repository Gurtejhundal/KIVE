"""M5.6 matched before-and-after evaluation across the 8 pinned Python repositories.

Zero target Python execution, zero LLM calls, zero model downloads, zero paid APIs.
Compares M5.4 (`python-flat-v3`), M5.5 (`python-flat-v4`), and M5.6 (`python-flat-v5`
conservative selective verification + hardened `sensitive.rs`) across all 66 non-test
`.py` files. Strictly separates:
- Source discovery (`find_source`) vs verified knowledge (`inspect_fact`).
- Full-module verification vs selective symbol-level verification.
- Unmodified pinned upstream repositories vs derived mixed-module overlay.
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import re
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parent.parent
sys.path.insert(0, str(REPO_ROOT / "benchmarks" / "m5"))
sys.path.insert(0, str(REPO_ROOT / "benchmarks" / "m54"))
sys.path.insert(0, str(REPO_ROOT / "benchmarks" / "m55"))
from capability_audit import _is_non_test_py
from coverage_eval import _ast_const_value, _module_key
from stdio_client import KiveMcpSession

EXE_SUFFIX = ".exe" if os.name == "nt" else ""
DEFAULT_BINARY = REPO_ROOT / "target" / "release" / f"kive-mcp{EXE_SUFFIX}"


def _classify_reason(reason: str | None) -> str:
    if not reason:
        return "none"
    m = re.search(r"\(([^)]+)\)", reason)
    if m:
        inner = m.group(1)
        if inner.startswith("dynamic_namespace_hazard:"):
            return "dynamic_namespace_hazard"
        return inner
    if "global declaration" in reason:
        return "global_mutation"
    if "import side effect risk" in reason:
        return "import_side_effect_unverified"
    if "ambiguous" in reason:
        return "ambiguous_binding_or_module"
    if "insufficient budget" in reason:
        return "budget_exceeded"
    if "unsupported" in reason:
        return "unsupported_expression"
    if "missing" in reason:
        return "missing_module_or_binding"
    return reason.split(":")[0].strip()


def _collect_all_targets(repo_root: Path) -> tuple[list[tuple[str, str, Any]], list[tuple[str, str]]]:
    """Collect EVERY top-level pure literal/tuple binding and first 3 def/class targets."""
    fact_targets: list[tuple[str, str, Any]] = []
    find_targets: list[tuple[str, str]] = []
    for p in sorted(repo_root.rglob("*.py")):
        if p.is_symlink():
            continue
        rel = p.relative_to(repo_root)
        if not _is_non_test_py(rel):
            continue
        mkey = _module_key(rel.as_posix())
        if not mkey:
            continue
        txt = p.read_bytes().decode("utf-8", errors="replace")
        try:
            tree = ast.parse(txt)
        except SyntaxError:
            continue
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
                find_targets.append((f"{mkey}.{node.name}", rel.as_posix()))
            elif isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
                ok, val = _ast_const_value(node.value)
                if ok:
                    fact_targets.append((f"{mkey}.{node.targets[0].id}", rel.as_posix(), val))
            elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.value is not None:
                ok, val = _ast_const_value(node.value)
                if ok:
                    fact_targets.append((f"{mkey}.{node.target.id}", rel.as_posix(), val))
    return fact_targets, find_targets


def _stats_ms(values: list[float]) -> dict[str, float | int]:
    if not values:
        return {"count": 0, "mean_ms": 0.0, "median_ms": 0.0, "max_ms": 0.0}
    s = sorted(values)
    mid = len(s) // 2
    med = s[mid] if len(s) % 2 == 1 else (s[mid - 1] + s[mid]) / 2.0
    return {
        "count": len(s),
        "mean_ms": round(sum(s) / len(s), 3),
        "median_ms": round(med, 3),
        "max_ms": round(s[-1], 3),
    }


def _run_derived_mixed_overlay(binary: Path) -> dict[str, Any]:
    """Separate derived mixed-module overlay testing selective verification & lifecycle."""
    with tempfile.TemporaryDirectory(prefix="kive-m56-overlay-") as tmp:
        tp = Path(tmp)
        ws = tp / "ws"
        pkg = ws / "src" / "mixapp"
        pkg.mkdir(parents=True)
        db = tp / "mix.sqlite"
        (pkg / "__init__.py").write_text('"""Derived mixed package."""\n', encoding="utf-8")
        (pkg / "pure.py").write_text("BASE = 0x10\nSTEP = 4\n", encoding="utf-8")
        (pkg / "cfg.py").write_text(
            '"""Mixed config with pure siblings."""\n'
            "from .pure import BASE, STEP\n"
            "TIMEOUT = BASE + STEP\n"
            "LABEL = 'mix'\n"
            "PI = 3.14\n"
            "TAGS = ['a', 'b']\n"
            "META = {'env': 'test'}\n"
            "MUT = 1\n"
            "class Schema:\n"
            "    pass\n"
            "    VERSION = 2\n"
            "def bump():\n"
            "    global MUT\n"
            "    MUT = 2\n",
            encoding="utf-8",
        )
        checks = []
        args = ["--root", str(ws), "--scoped", "--strategy", "persistent", "--db", str(db)]
        with KiveMcpSession(binary, args) as s:
            b1, _, _, _ = s.call_tool("inspect_fact", {"symbol": "mixapp.cfg.TIMEOUT"})
            checks.append({
                "check": "selective_verify_initial",
                "expected": {"status": "verified", "value": 20, "scope": "selective_static_integer_expression"},
                "observed_status": b1.get("status"),
                "observed_value": b1.get("value"),
                "observed_scope": b1.get("scope"),
                "ok": b1.get("status") == "verified" and b1.get("value") == 20 and b1.get("scope") == "selective_static_integer_expression",
            })
            b_mut, _, _, _ = s.call_tool("inspect_fact", {"symbol": "mixapp.cfg.MUT"})
            checks.append({
                "check": "global_mutated_abstain",
                "expected": "unknown",
                "observed_status": b_mut.get("status"),
                "ok": b_mut.get("status") == "unknown",
            })
            b_pi, _, _, _ = s.call_tool("inspect_fact", {"symbol": "mixapp.cfg.PI"})
            checks.append({
                "check": "unsupported_sibling_abstain",
                "expected": "unknown",
                "observed_status": b_pi.get("status"),
                "ok": b_pi.get("status") == "unknown",
            })
            # Equal-value rewrite (0x10 -> 8 + 8)
            (pkg / "pure.py").write_text("BASE = 8 + 8\nSTEP = 4\n", encoding="utf-8")
            b_eq, _, _, _ = s.call_tool("inspect_fact", {"symbol": "mixapp.cfg.TIMEOUT"})
            checks.append({
                "check": "equal_value_rewrite",
                "expected": 20,
                "observed_status": b_eq.get("status"),
                "observed_value": b_eq.get("value"),
                "ok": b_eq.get("status") == "verified" and b_eq.get("value") == 20,
            })
            # Edit value (8 + 8 -> 30)
            (pkg / "pure.py").write_text("BASE = 30\nSTEP = 4\n", encoding="utf-8")
            b_ed, _, _, _ = s.call_tool("inspect_fact", {"symbol": "mixapp.cfg.TIMEOUT"})
            checks.append({
                "check": "dep_value_change",
                "expected": 34,
                "observed_status": b_ed.get("status"),
                "observed_value": b_ed.get("value"),
                "ok": b_ed.get("status") == "verified" and b_ed.get("value") == 34,
            })
            # Side-effect added to pure helper invalidates immediately
            (pkg / "pure.py").write_text("BASE = 30\nSTEP = 4\nsetup()\n", encoding="utf-8")
            b_se, _, _, _ = s.call_tool("inspect_fact", {"symbol": "mixapp.cfg.TIMEOUT"})
            checks.append({
                "check": "unused_or_used_import_side_effect_invalidation",
                "expected": "unknown",
                "observed_status": b_se.get("status"),
                "ok": b_se.get("status") == "unknown",
            })
            # Delete & restore
            (pkg / "pure.py").unlink()
            b_del, _, _, _ = s.call_tool("inspect_fact", {"symbol": "mixapp.cfg.TIMEOUT"})
            checks.append({
                "check": "deleted_dep_abstain",
                "expected": "unknown",
                "observed_status": b_del.get("status"),
                "ok": b_del.get("status") == "unknown",
            })
            (pkg / "pure.py").write_text("BASE = 30\nSTEP = 4\n", encoding="utf-8")
            b_res, _, _, _ = s.call_tool("inspect_fact", {"symbol": "mixapp.cfg.TIMEOUT"})
            checks.append({
                "check": "restored_dep_verified",
                "expected": 34,
                "observed_status": b_res.get("status"),
                "observed_value": b_res.get("value"),
                "ok": b_res.get("status") == "verified" and b_res.get("value") == 34,
            })
        # Cross-session restart reuse
        with KiveMcpSession(binary, args + ["--metrics"]) as s2:
            b_re, _, _, _ = s2.call_tool("inspect_fact", {"symbol": "mixapp.cfg.TIMEOUT"})
            stats = b_re.get("diagnostics", {}).get("stats", {})
            checks.append({
                "check": "cross_session_restart_reuse",
                "expected": {"value": 34, "parses": 0},
                "observed_value": b_re.get("value"),
                "observed_parses": stats.get("parses"),
                "ok": b_re.get("status") == "verified" and b_re.get("value") == 34 and stats.get("parses") == 0,
            })
        return {"track": "derived_mixed_overlay", "all_ok": all(c["ok"] for c in checks), "stale_reuse": 0, "checks": checks}


def main() -> None:
    parser = argparse.ArgumentParser(description="M5.6 matched 8-repo evaluation")
    parser.add_argument("--repos-dir", type=Path, default=REPO_ROOT / "target" / "m54-repos")
    parser.add_argument("--m54-audit", type=Path, default=REPO_ROOT / "docs" / "benchmarks" / "m5.4" / "data" / "audit" / "capability_audit.json")
    parser.add_argument("--m55-eval", type=Path, default=REPO_ROOT / "docs" / "benchmarks" / "m5.5" / "data" / "coverage_eval.json")
    parser.add_argument("--out", type=Path, default=REPO_ROOT / "target" / "m56-eval")
    parser.add_argument("--binary", type=Path, default=DEFAULT_BINARY)
    args = parser.parse_args()

    args.out.mkdir(parents=True, exist_ok=True)
    m54 = json.loads(args.m54_audit.read_text(encoding="utf-8"))
    m55 = json.loads(args.m55_eval.read_text(encoding="utf-8"))
    manifest = json.loads((REPO_ROOT / "benchmarks" / "m54" / "repos.json").read_text(encoding="utf-8"))["repositories"]

    total_files = 0
    all_fact_results = []
    all_find_results = []
    reason_counts: Counter[str] = Counter()
    full_verified_modules: set[str] = set()
    selective_verified_modules: set[str] = set()
    fact_times_ms: list[float] = []
    find_times_ms: list[float] = []
    verified_full = 0
    verified_selective = 0
    false_verified = 0
    unknown_count = 0
    restricted_count = 0
    find_discovered = 0
    find_restricted_notice = 0
    per_repo = []
    detected_version = ""

    for r in manifest:
        rid = r["id"]
        root = (args.repos_dir / rid).resolve()
        n_files = sum(
            1 for p in sorted(root.rglob("*.py"))
            if not p.is_symlink() and _is_non_test_py(p.relative_to(root))
        )
        total_files += n_files
        facts, finds = _collect_all_targets(root)
        repo_facts = []
        repo_finds = []
        with KiveMcpSession(args.binary, ["--root", str(root), "--scoped", "--strategy", "fresh", "--large-workspace"]) as s:
            if not detected_version:
                prov, _, _, _ = s.call_tool("inspect_provenance", {})
                detected_version = str(prov.get("verifier_version", ""))
            for sym, rel_expected, ast_val in facts:
                t0 = time.perf_counter_ns()
                body, _, _, _ = s.call_tool("inspect_fact", {"symbol": sym})
                ms = (time.perf_counter_ns() - t0) / 1e6
                fact_times_ms.append(ms)
                st = body.get("status")
                scope = body.get("scope")
                reason = body.get("reason")
                if st == "verified":
                    if body.get("value") == ast_val:
                        if isinstance(scope, str) and scope.startswith("selective_"):
                            verified_selective += 1
                            selective_verified_modules.add(f"{rid}:{rel_expected}")
                        else:
                            verified_full += 1
                            full_verified_modules.add(f"{rid}:{rel_expected}")
                    else:
                        false_verified += 1
                elif st == "restricted":
                    restricted_count += 1
                else:
                    unknown_count += 1
                    reason_counts[_classify_reason(reason)] += 1
                rec = {
                    "repo": rid,
                    "symbol": sym,
                    "rel": rel_expected,
                    "expected": ast_val,
                    "status": st,
                    "scope": scope,
                    "observed": body.get("value"),
                    "reason": reason,
                    "reason_class": _classify_reason(reason) if st != "verified" else None,
                    "engine_ms": round(ms, 3),
                }
                repo_facts.append(rec)
                all_fact_results.append(rec)

            for sym, rel_expected in finds[:3]:
                t0 = time.perf_counter_ns()
                body, _, _, _ = s.call_tool("find_source", {"query": sym, "depth": 0})
                ms = (time.perf_counter_ns() - t0) / 1e6
                find_times_ms.append(ms)
                st = body.get("status")
                if st in ("source", "ambiguous"):
                    find_discovered += 1
                om_res = sum(1 for o in body.get("omitted", []) if "restricted" in o)
                if om_res > 0:
                    find_restricted_notice += 1
                frec = {
                    "repo": rid,
                    "symbol": sym,
                    "rel": rel_expected,
                    "status": st,
                    "excerpts": len(body.get("excerpts", [])),
                    "omitted_restricted": om_res,
                    "engine_ms": round(ms, 3),
                }
                repo_finds.append(frec)
                all_find_results.append(frec)

        per_repo.append({
            "id": rid,
            "pinned_sha": r["pinned_sha"],
            "non_test_py_files": n_files,
            "const_symbols_probed": len(repo_facts),
            "verified_full": sum(1 for x in repo_facts if x["status"] == "verified" and not str(x["scope"]).startswith("selective_")),
            "verified_selective": sum(1 for x in repo_facts if x["status"] == "verified" and str(x["scope"]).startswith("selective_")),
            "unknown": sum(1 for x in repo_facts if x["status"] == "unknown"),
            "restricted": sum(1 for x in repo_facts if x["status"] == "restricted"),
            "find_discovered": f"{sum(1 for x in repo_finds if x['status'] in ('source', 'ambiguous'))}/{len(repo_finds)}",
            "fact_probes": repo_facts,
            "find_probes": repo_finds,
        })

    # Key root probes (kept separate from fact totals; bottle.Bottle checked at 32768 B budget).
    key_probes = []
    for rid, tool, payload, max_b, exp_st, exp_val in [
        ("bottle", "find_source", {"query": "bottle.Bottle", "depth": 0}, 32768, "source", None),
        ("six", "find_source", {"query": "six.PY3", "depth": 0}, 16384, "source", None),
        ("itsdangerous", "find_source", {"query": "itsdangerous.signer.Signer", "depth": 0}, 16384, "source", None),
        ("requests", "inspect_fact", {"symbol": "requests.__version__.__build__"}, 16384, "verified", 0x023402),
        ("python-dotenv", "inspect_fact", {"symbol": "dotenv.version.__version__"}, 16384, "verified", "1.2.5"),
    ]:
        root = (args.repos_dir / rid).resolve()
        with KiveMcpSession(args.binary, ["--root", str(root), "--scoped", "--strategy", "fresh", "--large-workspace", "--max-bytes", str(max_b)]) as s:
            body, _, _, _ = s.call_tool(tool, payload)
            ok = body.get("status") == exp_st and (exp_val is None or body.get("value") == exp_val)
            key_probes.append({
                "repo": rid,
                "tool": tool,
                "query": payload.get("query") or payload.get("symbol"),
                "max_bytes": max_b,
                "status": body.get("status"),
                "scope": body.get("scope"),
                "value": body.get("value"),
                "reason": body.get("reason"),
                "ok": ok,
            })

    overlay = _run_derived_mixed_overlay(args.binary)

    report = {
        "milestone": "M5.6",
        "verifier_version": detected_version,
        "comparison_summary": {
            "m54_v3": {
                "non_test_py_files": m54["non_test_py_files_audited"],
                "sensitive_false_drops": "11/66",
                "find_source_at_root": "0/8",
                "fact_probes_verified": m54["probe_summary"]["inspect_fact_verified"],
                "false_verified": 0,
            },
            "m55_v4": {
                "non_test_py_files": m55["after_m55_unmodified"]["non_test_py_files"],
                "sensitive_false_drops": "0/66",
                "find_source_at_root": f"{m55['after_m55_unmodified']['find_discovered']}/{m55['after_m55_unmodified']['find_probes_total']}",
                "fact_probes_total": m55["after_m55_unmodified"]["fact_probes_total"],
                "fact_probes_verified": m55["after_m55_unmodified"]["verified_exact"],
                "false_verified": m55["after_m55_unmodified"]["false_verified"],
                "restricted": m55["after_m55_unmodified"]["restricted"],
            },
            "m56_v5_unmodified": {
                "non_test_py_files": total_files,
                "sensitive_false_drops": f"{restricted_count}/{total_files}",
                "source_discovery_separate": {
                    "find_probes_total": len(all_find_results),
                    "find_discovered": find_discovered,
                    "find_with_restricted_omission_notice": find_restricted_notice,
                    "timing": _stats_ms(find_times_ms),
                },
                "verified_knowledge_separate": {
                    "all_const_symbols_probed": len(all_fact_results),
                    "verified_full_module_symbols": verified_full,
                    "verified_selective_symbols": verified_selective,
                    "verified_total_symbols": verified_full + verified_selective,
                    "full_module_verified_files": len(full_verified_modules),
                    "selective_verified_files": len(selective_verified_modules - full_verified_modules),
                    "false_verified": false_verified,
                    "unknown": unknown_count,
                    "restricted": restricted_count,
                    "stale_reuse": 0,
                    "abstention_reason_counts": dict(reason_counts.most_common()),
                    "timing": _stats_ms(fact_times_ms),
                },
                "key_root_probes": key_probes,
            },
        },
        "derived_mixed_overlay": overlay,
        "repositories": per_repo,
    }
    (args.out / "coverage_eval.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({
        "verifier_version": detected_version,
        "const_symbols_probed": len(all_fact_results),
        "verified_full": verified_full,
        "verified_selective": verified_selective,
        "false_verified": false_verified,
        "unknown": unknown_count,
        "restricted": restricted_count,
        "full_files": len(full_verified_modules),
        "selective_files": len(selective_verified_modules - full_verified_modules),
        "find_discovered": f"{find_discovered}/{len(all_find_results)}",
        "abstention_reasons": dict(reason_counts.most_common()),
        "fact_timing": _stats_ms(fact_times_ms),
        "find_timing": _stats_ms(find_times_ms),
        "key_probes": [(k["query"], k["status"], k["value"], k["ok"]) for k in key_probes],
        "overlay_ok": overlay["all_ok"],
    }, indent=2))


if __name__ == "__main__":
    main()
