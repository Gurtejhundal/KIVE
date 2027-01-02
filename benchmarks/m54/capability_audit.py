"""Offline real-world capability gap audit across the 8 unmodified pinned Python repos.

Never executes or imports target Python code. Uses stdlib `ast`/`tokenize` plus the real
compiled `kive-mcp` release binary to measure exact abstention rates, discovery behavior,
and categorized limitations across all non-test `.py` files.
"""

from __future__ import annotations

import argparse
import ast
import io
import json
import os
import sys
import tokenize
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parent.parent
sys.path.insert(0, str(REPO_ROOT / "benchmarks" / "m5"))
from stdio_client import KiveMcpSession

EXE_SUFFIX = ".exe" if os.name == "nt" else ""
DEFAULT_BINARY = REPO_ROOT / "target" / "release" / f"kive-mcp{EXE_SUFFIX}"

CATEGORIES = (
    "nested_directories_packages",
    "relative_imports",
    "hex_oct_bin_literals",
    "strings_and_booleans",
    "collections",
    "functions_and_classes",
    "type_annotations",
    "dependency_resolution",
    "unsupported_expressions",
    "source_discovery_and_semantics",
)

# Representative real target symbols sampled per unmodified repository (for live kive-mcp tests).
UNMODIFIED_PROBES: dict[str, list[dict[str, str]]] = {
    "bottle": [
        {"subdir": ".", "find": "Bottle", "fact": "bottle.MAX_PARAMS"},
        {"subdir": ".", "find": "route", "fact": "bottle.DEBUG"},
    ],
    "six": [
        {"subdir": ".", "find": "PY3", "fact": "six.PY3"},
        {"subdir": ".", "find": "add_metaclass", "fact": "six.MAXSIZE"},
    ],
    "iniconfig": [
        {"subdir": ".", "find": "IniConfig", "fact": "iniconfig.IniConfig"},
        {"subdir": "src/iniconfig", "find": "parse_lines", "fact": "_parse.COMMENTCHARS"},
    ],
    "tomli": [
        {"subdir": ".", "find": "loads", "fact": "tomli.loads"},
        {"subdir": "src/tomli", "find": "parse_basic_str", "fact": "_parser.ASCII_CTRL"},
    ],
    "itsdangerous": [
        {"subdir": ".", "find": "Signer", "fact": "itsdangerous.Signer"},
        {"subdir": "src/itsdangerous", "find": "Signer", "fact": "signer.Signer"},
    ],
    "python-dotenv": [
        {"subdir": ".", "find": "load_dotenv", "fact": "dotenv.load_dotenv"},
        {"subdir": "src/dotenv", "find": "__version__", "fact": "version.__version__"},
    ],
    "requests": [
        {"subdir": ".", "find": "__build__", "fact": "requests.__version__.__build__"},
        {"subdir": "src/requests", "find": "__build__", "fact": "__version__.__build__"},
        {"subdir": "src/requests", "find": "PreparedRequest", "fact": "models.PreparedRequest"},
    ],
    "click": [
        {"subdir": ".", "find": "Command", "fact": "click.Command"},
        {"subdir": "src/click", "find": "echo", "fact": "_compat.CYGWIN"},
    ],
}

# Expected complexity & correctness-risk assessment for ranking table.
CATEGORY_META: dict[str, dict[str, str]] = {
    "nested_directories_packages": {
        "complexity": "Medium",
        "correctness_risk": "High (shadowing, __init__.py re-exports, sys.path ambiguity)",
        "impact": "Blocks src/-layout packages immediately at workspace root",
    },
    "relative_imports": {
        "complexity": "Medium",
        "correctness_risk": "High (package context and __package__ resolution)",
        "impact": "Blocks intra-package dependency chains in 6/8 repos",
    },
    "hex_oct_bin_literals": {
        "complexity": "Low",
        "correctness_risk": "Low (deterministic base-2/8/16 integer parsing with i64 bounds)",
        "impact": "Blocks integer constants like requests.__version__.__build__ = 0x023402",
    },
    "strings_and_booleans": {
        "complexity": "Low-Medium",
        "correctness_risk": "Low-Medium (bool subclasses int in Python; string escape/concat semantics)",
        "impact": "Prevents verifying version strings, flags, and config labels",
    },
    "collections": {
        "complexity": "Medium-High",
        "correctness_risk": "High (mutability, aliasing, comprehensions, runtime construction)",
        "impact": "Blocks static dicts, tuples, sets, lists (e.g., headers/status/char tables)",
    },
    "functions_and_classes": {
        "complexity": "High",
        "correctness_risk": "Very High (control flow, side effects, dynamic dispatch, metaclasses)",
        "impact": "Marks almost all real-world Python modules static_module=false",
    },
    "type_annotations": {
        "complexity": "Low-Medium",
        "correctness_risk": "Medium (TYPE_CHECKING blocks, forward refs, postponed annotations)",
        "impact": "AnnAssign syntax marks module non-static even for simple constants",
    },
    "dependency_resolution": {
        "complexity": "Medium-High",
        "correctness_risk": "High (plain imports, multi-name/wildcard imports, stdlib/external deps)",
        "impact": "Breaks cross-module resolution whenever `import X` or `from a import b, c` appears",
    },
    "unsupported_expressions": {
        "complexity": "Medium-High",
        "correctness_risk": "High (calls, attribute access, division/bitwise/unary/f-strings, ternary)",
        "impact": "Prevents evaluating simple computed constants (e.g., shifts, `-1`, `os.getenv`, ternary)",
    },
    "source_discovery_and_semantics": {
        "complexity": "Medium",
        "correctness_risk": "Medium-High (docstrings, control flow `if/try/with`, size/module caps, non-ASCII)",
        "impact": "Even bare module docstrings or `if`/`try` guards fail static_module; >256 KiB or >128 modules hit caps",
    },
}


def _is_non_test_py(rel: Path) -> bool:
    if rel.suffix != ".py":
        return False
    parts = {p.lower() for p in rel.parts[:-1]}
    if parts & {"test", "tests", "testing", "doc", "docs", "example", "examples", "bench", "benchmark", "benchmarks", "fuzzer", "profiler"}:
        return False
    if rel.name.startswith("test_") or rel.name == "conftest.py":
        return False
    return True


def _classify_file(path: Path, rel: Path) -> dict[str, Any]:
    raw = path.read_bytes()
    hits: dict[str, int] = {c: 0 for c in CATEGORIES}
    if len(rel.parts) > 1:
        hits["nested_directories_packages"] += 1
    if len(raw) > 256 * 1024 or b"\x00" in raw:
        hits["source_discovery_and_semantics"] += 1
    text = raw.decode("utf-8", errors="replace")
    try:
        for tok in tokenize.generate_tokens(io.StringIO(text).readline):
            if tok.type == tokenize.NAME and not tok.string.isascii():
                hits["source_discovery_and_semantics"] += 1
            elif tok.type == tokenize.NUMBER and tok.string.lower().startswith(("0x", "0o", "0b")):
                hits["hex_oct_bin_literals"] += 1
    except (tokenize.TokenError, IndentationError):
        hits["source_discovery_and_semantics"] += 1

    try:
        tree = ast.parse(text)
    except SyntaxError:
        hits["source_discovery_and_semantics"] += 1
        return {"path": rel.as_posix(), "bytes": len(raw), "lines": text.count("\n") + 1, "parse_error": True, "hits": hits}

    # Check top-level statements + full AST counts
    for stmt in tree.body:
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            hits["functions_and_classes"] += 1
        elif isinstance(stmt, ast.AnnAssign):
            hits["type_annotations"] += 1
        elif isinstance(stmt, ast.Import):
            hits["dependency_resolution"] += 1
        elif isinstance(stmt, ast.ImportFrom):
            if stmt.level > 0:
                hits["relative_imports"] += 1
            if stmt.module and "." in stmt.module:
                hits["dependency_resolution"] += 1
            if len(stmt.names) > 1 or any(a.name == "*" for a in stmt.names):
                hits["dependency_resolution"] += 1
        elif isinstance(stmt, (ast.If, ast.Try, ast.With, ast.AsyncWith, ast.For, ast.AsyncFor, ast.While, ast.Delete)):
            hits["source_discovery_and_semantics"] += 1
        elif isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant) and type(stmt.value.value) is str:
            hits["source_discovery_and_semantics"] += 1  # bare docstring
        elif isinstance(stmt, ast.Assign):
            if len(stmt.targets) != 1 or not isinstance(stmt.targets[0], ast.Name):
                hits["unsupported_expressions"] += 1

    for node in ast.walk(tree):
        if isinstance(node, (ast.List, ast.Dict, ast.Tuple, ast.Set, ast.ListComp, ast.DictComp, ast.SetComp, ast.GeneratorExp)):
            hits["collections"] += 1
        elif isinstance(node, ast.Constant):
            if type(node.value) in (bool, bytes) or (type(node.value) is str and not isinstance(node, ast.FormattedValue)):
                hits["strings_and_booleans"] += 1
        elif isinstance(node, ast.arg) and node.annotation is not None:
            hits["type_annotations"] += 1
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.returns is not None:
            hits["type_annotations"] += 1
        elif isinstance(node, (ast.Subscript, ast.IfExp, ast.JoinedStr, ast.Lambda, ast.NamedExpr, ast.UnaryOp)):
            hits["unsupported_expressions"] += 1
        elif isinstance(node, ast.BinOp) and not isinstance(node.op, (ast.Add, ast.Mult)):
            hits["unsupported_expressions"] += 1
        elif isinstance(node, ast.Call):
            hits["unsupported_expressions"] += 1

    # Top-level static_module eligibility check (strictly matching python-flat-v3 intent)
    top_static_ok = True
    for stmt in tree.body:
        if isinstance(stmt, ast.ImportFrom):
            if stmt.level != 0 or stmt.module is None or "." in stmt.module or len(stmt.names) != 1 or stmt.names[0].name == "*":
                top_static_ok = False
        elif isinstance(stmt, ast.Assign):
            if len(stmt.targets) != 1 or not isinstance(stmt.targets[0], ast.Name):
                top_static_ok = False
            elif any(isinstance(sub, (ast.Call, ast.List, ast.Dict, ast.Tuple, ast.Set, ast.Attribute, ast.Subscript, ast.IfExp, ast.UnaryOp)) for sub in ast.walk(stmt.value)):
                top_static_ok = False
        else:
            top_static_ok = False

    return {
        "path": rel.as_posix(),
        "bytes": len(raw),
        "lines": text.count("\n") + 1,
        "parse_error": False,
        "top_static_eligible": top_static_ok,
        "hits": hits,
    }


def _probe_kive(binary: Path, repo_root: Path, repo_id: str) -> list[dict[str, Any]]:
    probes = UNMODIFIED_PROBES.get(repo_id, [])
    results = []
    for p in probes:
        scan_root = (repo_root / p["subdir"]).resolve()
        if not scan_root.is_dir():
            results.append({**p, "error": "missing_subdir"})
            continue
        with KiveMcpSession(binary, ["--root", str(scan_root), "--scoped", "--minimal", "--evidence-mode", "compact", "--strategy", "fresh", "--large-workspace"]) as sess:
            find_body, find_wire, find_pay, find_ms = sess.call_tool("kive", {"op": "s", "q": p["find"], "d": 1})
            fact_body, fact_wire, fact_pay, fact_ms = sess.call_tool("kive", {"op": "f", "q": p["fact"], "e": True})
            results.append({
                "subdir": p["subdir"],
                "find_query": p["find"],
                "find_status": find_body.get("status"),
                "find_excerpts": len(find_body.get("excerpts", [])),
                "find_reason": find_body.get("reason"),
                "find_bytes": find_pay,
                "find_ms": round(find_ms, 3),
                "fact_symbol": p["fact"],
                "fact_status": fact_body.get("status"),
                "fact_value": fact_body.get("value"),
                "fact_reason": fact_body.get("reason"),
                "fact_bytes": fact_pay,
                "fact_ms": round(fact_ms, 3),
            })
    return results


def run_audit(repos_dir: Path, out_dir: Path, binary: Path = DEFAULT_BINARY) -> dict[str, Any]:
    manifest = json.loads((HERE / "repos.json").read_text(encoding="utf-8"))["repositories"]
    out_dir.mkdir(parents=True, exist_ok=True)
    repo_reports = []
    cat_files: Counter[str] = Counter()
    cat_repos: dict[str, set[str]] = defaultdict(set)
    cat_occurrences: Counter[str] = Counter()
    total_files = 0
    total_static = 0
    all_probes = []

    for r in manifest:
        rid = r["id"]
        root = repos_dir / rid
        if not root.is_dir():
            raise FileNotFoundError(f"missing snapshot for {rid}: {root}")
        file_rows = []
        repo_cat_files: Counter[str] = Counter()
        for p in sorted(root.rglob("*.py")):
            if p.is_symlink():
                continue
            rel = p.relative_to(root)
            if not _is_non_test_py(rel):
                continue
            info = _classify_file(p, rel)
            file_rows.append(info)
            total_files += 1
            if info.get("top_static_eligible"):
                total_static += 1
            for cat, cnt in info["hits"].items():
                if cnt > 0:
                    cat_files[cat] += 1
                    repo_cat_files[cat] += 1
                    cat_repos[cat].add(rid)
                    cat_occurrences[cat] += cnt
        probes = _probe_kive(binary, root, rid)
        all_probes.extend({"repo": rid, **pr} for pr in probes)
        repo_reports.append({
            "id": rid,
            "repo": r["repo"],
            "license": r["license"],
            "pinned_sha": r["pinned_sha"],
            "non_test_py_files": len(file_rows),
            "top_static_eligible_files": sum(1 for f in file_rows if f.get("top_static_eligible")),
            "category_file_counts": dict(repo_cat_files),
            "kive_probes": probes,
        })

    ranking = []
    for cat in CATEGORIES:
        meta = CATEGORY_META[cat]
        ranking.append({
            "category": cat,
            "repos_affected": len(cat_repos[cat]),
            "files_affected": cat_files[cat],
            "file_pct": round(100.0 * cat_files[cat] / max(1, total_files), 1),
            "total_occurrences": cat_occurrences[cat],
            **meta,
        })
    ranking.sort(key=lambda x: (x["repos_affected"], x["files_affected"], x["total_occurrences"]), reverse=True)

    probe_find_ok = sum(1 for p in all_probes if p.get("find_status") == "source")
    probe_find_ambig = sum(1 for p in all_probes if p.get("find_status") == "ambiguous")
    probe_fact_verified = sum(1 for p in all_probes if p.get("fact_status") == "verified")
    probe_fact_unknown = sum(1 for p in all_probes if p.get("fact_status") == "unknown")

    report = {
        "milestone": "M5.4",
        "audit_type": "real_unmodified_capability_gap_audit",
        "repos_audited": len(repo_reports),
        "non_test_py_files_audited": total_files,
        "top_static_eligible_files": total_static,
        "supported_verification_coverage_pct": round(100.0 * total_static / max(1, total_files), 2),
        "probe_summary": {
            "total_probes": len(all_probes),
            "find_source_ok": probe_find_ok,
            "find_source_ambiguous": probe_find_ambig,
            "find_source_other": len(all_probes) - probe_find_ok - probe_find_ambig,
            "inspect_fact_verified": probe_fact_verified,
            "inspect_fact_unknown": probe_fact_unknown,
        },
        "limitation_ranking": ranking,
        "repositories": repo_reports,
    }
    (out_dir / "capability_audit.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    md = [
        "# M5.4 Real-World Capability Gap Audit (8 Unmodified Pinned Repos)",
        "",
        f"Non-test `.py` files audited: **{total_files}** | `top_static_eligible`: **{total_static}** (**{report['supported_verification_coverage_pct']}%**)",
        f"Live `kive-mcp` probes: **{len(all_probes)}** (`find_source` source={probe_find_ok}, ambiguous={probe_find_ambig}, other={len(all_probes)-probe_find_ok-probe_find_ambig}; `inspect_fact` verified={probe_fact_verified}, unknown={probe_fact_unknown})",
        "",
        "| Rank | Category | Repos | Files (%) | Occurrences | Complexity | Correctness Risk |",
        "|---:|---|---:|---:|---:|---|---|",
    ]
    for idx, row in enumerate(ranking, 1):
        md.append(
            f"| {idx} | `{row['category']}` | {row['repos_affected']}/8 | {row['files_affected']} ({row['file_pct']}%) | "
            f"{row['total_occurrences']} | {row['complexity']} | {row['correctness_risk']} |"
        )
    md.extend(["", "## Live `kive-mcp` Probes on Unmodified Snapshots", "", "| Repo | Subdir | `find` | `find_status` (excerpts) | `fact` | `fact_status` | Reason |", "|---|---|---|---|---|---|---|"])
    for p in all_probes:
        md.append(
            f"| `{p['repo']}` | `{p['subdir']}` | `{p['find_query']}` | `{p['find_status']}` ({p.get('find_excerpts', 0)}) | "
            f"`{p['fact_symbol']}` | `{p['fact_status']}` | `{p.get('fact_reason') or p.get('find_reason') or ''}` |"
        )
    (out_dir / "capability_audit.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description="Audit 8 unmodified Python repos against kive-mcp")
    parser.add_argument("--repos-dir", type=Path, default=REPO_ROOT / "target" / "m54-repos")
    parser.add_argument("--out", type=Path, default=REPO_ROOT / "target" / "m54-audit")
    parser.add_argument("--binary", type=Path, default=DEFAULT_BINARY)
    args = parser.parse_args()
    rep = run_audit(args.repos_dir, args.out, args.binary)
    print(json.dumps({"files": rep["non_test_py_files_audited"], "eligible": rep["top_static_eligible_files"], "probes": rep["probe_summary"]}))


if __name__ == "__main__":
    main()
