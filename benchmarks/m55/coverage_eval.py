"""M5.5 before-vs-after practical coverage & incremental ablation across the 8 pinned repos.

Zero target Python execution, zero LLM calls, zero paid APIs.
Compares M5.4 baseline (`docs/benchmarks/m5.4/data/audit/capability_audit.json`)
against compiled `target/release/kive-mcp` (`python-flat-v4` + `KI-21`) and an
independent stdlib `ast` static oracle. Keeps unmodified repos strictly separate
from derived package overlays.
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import sys
import tempfile
from collections import Counter
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parent.parent
sys.path.insert(0, str(REPO_ROOT / "benchmarks" / "m5"))
sys.path.insert(0, str(REPO_ROOT / "benchmarks" / "m54"))
from capability_audit import _is_non_test_py
from stdio_client import KiveMcpSession

EXE_SUFFIX = ".exe" if os.name == "nt" else ""
DEFAULT_BINARY = REPO_ROOT / "target" / "release" / f"kive-mcp{EXE_SUFFIX}"


def _module_key(rel: str) -> str | None:
    if not rel.endswith(".py"):
        return None
    parts = rel[:-3].split("/")
    if len(parts) >= 2 and parts[0] == "src":
        parts = parts[1:]
    if len(parts) >= 2 and parts[-1] == "__init__":
        parts = parts[:-1]
    if not all(p.isascii() and p.isidentifier() for p in parts):
        return None
    return ".".join(parts)


def _ast_const_value(node: ast.AST) -> tuple[bool, Any]:
    """Independent static oracle for scalar/tuple literal bindings (zero exec/eval)."""
    if isinstance(node, ast.Constant):
        if type(node.value) is bool:
            return True, node.value
        if type(node.value) is int and -(1 << 63) <= node.value <= (1 << 63) - 1:
            return True, node.value
        if type(node.value) is str and len(node.value) <= 4096:
            return True, node.value
        return False, None
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub, ast.Invert)):
        ok, v = _ast_const_value(node.operand)
        if ok and type(v) is int:
            res = v if isinstance(node.op, ast.UAdd) else (-v if isinstance(node.op, ast.USub) else ~v)
            if -(1 << 63) <= res <= (1 << 63) - 1:
                return True, res
        return False, None
    if isinstance(node, ast.Tuple):
        items = []
        for el in node.elts:
            ok, v = _ast_const_value(el)
            if not ok:
                return False, None
            items.append(v)
        return True, {"type": "tuple", "items": items}
    return False, None


def _ablation_check(path: Path) -> dict[str, bool]:
    """Classify each non-test file's compatibility under progressive capability flags."""
    txt = path.read_bytes().decode("utf-8", errors="replace")
    try:
        tree = ast.parse(txt)
    except SyntaxError:
        return {"v3": False, "v4_hex_doc": False, "v4_str_bool_tuple": False, "v4_def_coexist": False}

    def check_stmts(allow_hex_doc: bool, allow_str_bool_tup: bool, allow_def: bool) -> bool:
        for idx, st in enumerate(tree.body):
            if allow_hex_doc and idx == 0 and isinstance(st, ast.Expr) and isinstance(st.value, ast.Constant) and type(st.value.value) is str:
                continue
            if allow_def and isinstance(st, ast.FunctionDef) and not st.decorator_list:
                continue
            if isinstance(st, ast.Assign) and len(st.targets) == 1 and isinstance(st.targets[0], ast.Name):
                val = st.value
                if isinstance(val, ast.Constant) and type(val.value) is int:
                    continue
                if allow_str_bool_tup and _ast_const_value(val)[0]:
                    continue
                return False
            elif isinstance(st, ast.AnnAssign) and isinstance(st.target, ast.Name) and st.value is not None:
                if allow_str_bool_tup and _ast_const_value(st.value)[0]:
                    continue
                return False
            elif isinstance(st, ast.ImportFrom) and st.level == 0 and len(st.names) == 1 and st.names[0].name != "*":
                continue
            else:
                return False
        return len(tree.body) > 0

    return {
        "v3": check_stmts(False, False, False),
        "v4_hex_doc": check_stmts(True, False, False),
        "v4_str_bool_tuple": check_stmts(True, True, False),
        "v4_def_coexist": check_stmts(True, True, True),
    }


def _collect_probe_symbols(repo_root: Path) -> tuple[list[tuple[str, str, Any]], list[tuple[str, str]]]:
    """Extract independent AST ground-truth constant bindings + def/class discovery targets."""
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
    return fact_targets, find_targets


def run_derived_overlay_check(binary: Path) -> dict[str, Any]:
    """Separate derived src/-package overlay verifying v4 persistence, relative imports, and 0 stale."""
    with tempfile.TemporaryDirectory(prefix="kive-m55-overlay-") as tmp:
        tp = Path(tmp)
        ws = tp / "ws"
        pkg = ws / "src" / "app"
        sub = pkg / "net"
        sub.mkdir(parents=True)
        db = tp / "overlay.sqlite"
        (pkg / "__init__.py").write_text('"""App config."""\nPORT_HEX = 0x1f90\nENABLED = True\nVERSION = "2.1.0"\n', encoding="utf-8")
        (pkg / "limits.py").write_text("from . import PORT_HEX\nfrom . import ENABLED\nMAX_WAIT = 0o74\nPAIR = (PORT_HEX, ENABLED)\n", encoding="utf-8")
        (sub / "http.py").write_text('from ..limits import MAX_WAIT\nfrom .. import VERSION\nTAG = "http-" + VERSION\nTIMEOUT = MAX_WAIT * 2\n', encoding="utf-8")

        checks = []
        with KiveMcpSession(binary, ["--root", str(ws), "--scoped", "--minimal", "--evidence-mode", "compact", "--strategy", "persistent", "--db", str(db)]) as s:
            for sym, exp in [
                ("app.net.http.TAG", "http-2.1.0"),
                ("app.net.http.TIMEOUT", 120),
                ("app.limits.PAIR", {"type": "tuple", "items": [8080, True]}),
            ]:
                body, _, _, _ = s.call_tool("kive", {"op": "f", "q": sym, "e": True})
                ok = body.get("status") == "verified" and body.get("value") == exp
                checks.append({"symbol": sym, "expected": exp, "observed": body.get("value"), "ok": ok})
            # Equal-value rewrite (0o74 -> 60) + value edit (0o74 -> 30)
            (pkg / "limits.py").write_text("from . import PORT_HEX\nfrom . import ENABLED\nMAX_WAIT = 60\nPAIR = (PORT_HEX, ENABLED)\n", encoding="utf-8")
            b2, _, _, _ = s.call_tool("kive", {"op": "f", "q": "app.net.http.TIMEOUT", "e": True})
            checks.append({"symbol": "equal_value_rewrite", "expected": 120, "observed": b2.get("value"), "ok": b2.get("status") == "verified" and b2.get("value") == 120})
            (pkg / "limits.py").write_text("from . import PORT_HEX\nfrom . import ENABLED\nMAX_WAIT = 30\nPAIR = (PORT_HEX, ENABLED)\n", encoding="utf-8")
            b3, _, _, _ = s.call_tool("kive", {"op": "f", "q": "app.net.http.TIMEOUT", "e": True})
            checks.append({"symbol": "dep_edit_30", "expected": 60, "observed": b3.get("value"), "ok": b3.get("status") == "verified" and b3.get("value") == 60})
            (pkg / "limits.py").unlink()
            b4, _, _, _ = s.call_tool("kive", {"op": "f", "q": "app.net.http.TIMEOUT", "e": True})
            checks.append({"symbol": "deleted_dep", "expected": "unknown", "observed": b4.get("status"), "ok": b4.get("status") == "unknown"})
        return {"track": "derived_package_overlay", "all_ok": all(c["ok"] for c in checks), "checks": checks}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repos-dir", type=Path, default=REPO_ROOT / "target" / "m54-repos")
    parser.add_argument("--m54-audit", type=Path, default=REPO_ROOT / "docs" / "benchmarks" / "m5.4" / "data" / "audit" / "capability_audit.json")
    parser.add_argument("--out", type=Path, default=REPO_ROOT / "target" / "m55-eval")
    parser.add_argument("--binary", type=Path, default=DEFAULT_BINARY)
    args = parser.parse_args()

    args.out.mkdir(parents=True, exist_ok=True)
    m54 = json.loads(args.m54_audit.read_text(encoding="utf-8"))
    manifest = json.loads((REPO_ROOT / "benchmarks" / "m54" / "repos.json").read_text(encoding="utf-8"))["repositories"]

    ablation_totals: Counter[str] = Counter()
    total_files = 0
    per_repo = []
    verified_exact = 0
    false_verified = 0
    unknown_count = 0
    restricted_count = 0
    find_total = 0
    find_ok = 0
    find_restricted_omitted = 0

    for r in manifest:
        rid = r["id"]
        root = (args.repos_dir / rid).resolve()
        repo_ab = Counter()
        n_files = 0
        for p in sorted(root.rglob("*.py")):
            if p.is_symlink():
                continue
            rel = p.relative_to(root)
            if not _is_non_test_py(rel):
                continue
            n_files += 1
            total_files += 1
            ab = _ablation_check(p)
            for k, v in ab.items():
                if v:
                    repo_ab[k] += 1
                    ablation_totals[k] += 1

        facts, finds = _collect_probe_symbols(root)
        # Sample up to 6 static const facts + 3 discovery defs/classes per repo (at repo root!)
        r_fact_res = []
        r_find_res = []
        with KiveMcpSession(args.binary, ["--root", str(root), "--scoped", "--minimal", "--evidence-mode", "compact", "--strategy", "fresh", "--large-workspace"]) as s:
            for sym, rel_expected, ast_val in facts[:8]:
                body, _, _, _ = s.call_tool("kive", {"op": "f", "q": sym, "e": True})
                st = body.get("status")
                if st == "verified":
                    if body.get("value") == ast_val:
                        verified_exact += 1
                    else:
                        false_verified += 1
                elif st == "restricted":
                    restricted_count += 1
                else:
                    unknown_count += 1
                r_fact_res.append({"symbol": sym, "rel": rel_expected, "expected": ast_val, "status": st, "observed": body.get("value"), "reason": body.get("reason")})

            for sym, rel_expected in finds[:3]:
                find_total += 1
                body, _, _, _ = s.call_tool("kive", {"op": "s", "q": sym, "d": 0})
                st = body.get("status")
                if st in ("source", "ambiguous"):
                    find_ok += 1
                if body.get("omitted") and any("restricted" in o for o in body["omitted"]):
                    find_restricted_omitted += 1
                r_find_res.append({"symbol": sym, "rel": rel_expected, "status": st, "excerpts": len(body.get("excerpts", [])), "omitted_restricted": sum(1 for o in body.get("omitted", []) if "restricted" in o)})

        per_repo.append({
            "id": rid,
            "non_test_py_files": n_files,
            "ablation": dict(repo_ab),
            "fact_probes": r_fact_res,
            "find_probes": r_find_res,
        })

    overlay = run_derived_overlay_check(args.binary)
    # Check specific M5.4 benchmark highlights directly at repo root:
    # bottle.Bottle, six.PY3, itsdangerous.signer.Signer, requests.__version__.__build__, dotenv.version.__version__
    key_probes = []
    for rid, op, q, exp_st, exp_val in [
        ("bottle", "s", "bottle.Bottle", "source", None),
        ("six", "s", "six.PY3", "source", None),
        ("itsdangerous", "s", "itsdangerous.signer.Signer", "source", None),
        ("requests", "f", "requests.__version__.__build__", "verified", 0x023402),
        ("python-dotenv", "f", "dotenv.version.__version__", "verified", "1.2.5"),
    ]:
        root = (args.repos_dir / rid).resolve()
        with KiveMcpSession(args.binary, ["--root", str(root), "--scoped", "--minimal", "--evidence-mode", "compact", "--strategy", "fresh", "--large-workspace"]) as s:
            body, _, _, _ = s.call_tool("kive", {"op": op, "q": q, "e": True} if op == "f" else {"op": op, "q": q, "d": 0})
            ok = body.get("status") == exp_st and (exp_val is None or body.get("value") == exp_val)
            key_probes.append({"repo": rid, "op": op, "q": q, "expected_status": exp_st, "expected_value": exp_val, "status": body.get("status"), "value": body.get("value"), "reason": body.get("reason"), "ok": ok})

    report = {
        "milestone": "M5.5",
        "verifier_version": "python-flat-v4/ts-0.27.3/python-0.25.0/values-v1",
        "before_m54_summary": {
            "non_test_py_files": m54["non_test_py_files_audited"],
            "top_static_eligible": m54["top_static_eligible_files"],
            "inspect_fact_verified": m54["probe_summary"]["inspect_fact_verified"],
            "inspect_fact_unknown": m54["probe_summary"]["inspect_fact_unknown"],
            "find_source_at_root": "0/8",
            "find_source_inside_src_pkg": "7/8",
            "sensitive_false_drops": "11/66",
        },
        "after_m55_unmodified": {
            "non_test_py_files": total_files,
            "ablation_file_counts": dict(ablation_totals),
            "fact_probes_total": verified_exact + false_verified + unknown_count + restricted_count,
            "verified_exact": verified_exact,
            "false_verified": false_verified,
            "unknown": unknown_count,
            "restricted": restricted_count,
            "find_probes_total": find_total,
            "find_discovered": find_ok,
            "find_with_restricted_omission_notice": find_restricted_omitted,
            "key_root_probes": key_probes,
        },
        "derived_package_overlay": overlay,
        "repositories": per_repo,
    }
    (args.out / "coverage_eval.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({
        "ablation": dict(ablation_totals),
        "verified_exact": verified_exact,
        "false_verified": false_verified,
        "unknown": unknown_count,
        "restricted": restricted_count,
        "find_discovered": f"{find_ok}/{find_total}",
        "key_probes": [(k["q"], k["status"], k["value"], k["ok"]) for k in key_probes],
        "overlay_ok": overlay["all_ok"],
    }, indent=2))


if __name__ == "__main__":
    main()
