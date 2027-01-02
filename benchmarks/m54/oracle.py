"""Independent M5.4 correctness oracle for flat Python config slices and real-repo Unknown checks.

Never imports kive-core/kive-mcp and never executes or imports target Python source.
Mirrors the documented python-flat-v3 specification independently using Python's stdlib
ast/tokenize modules and blake3 digests.
"""

from __future__ import annotations

import ast
import io
import json
import tokenize
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from blake3 import blake3

MAX_DEPTH = 48
MAX_VISITS = 4096
I64_MIN = -(1 << 63)
I64_MAX = (1 << 63) - 1
SUPPORTED_OPS = (ast.Add, ast.Mult)
SUPPORTED_POLICIES = ("python-flat-v3", "python-flat-v4", "python-flat-v5")


def normalize_policy(policy: str) -> str:
    """Normalize an explicit policy name or full verifier_version string."""
    for base in SUPPORTED_POLICIES:
        if policy == base or policy.startswith(f"{base}/"):
            return base
    raise ValueError(f"unsupported oracle policy: {policy!r}")


def _is_ascii_ident(name: str) -> bool:
    if not name or name == "__debug__":
        return False
    first = name[0]
    if not (first.isascii() and (first.isalpha() or first == "_")):
        return False
    return all(ch.isascii() and (ch.isalnum() or ch == "_") for ch in name[1:])


def _is_int_literal(src_slice: str, policy: str = "python-flat-v3") -> bool:
    p = normalize_policy(policy)
    stripped = src_slice.strip()
    if not stripped:
        return False
    if p == "python-flat-v3":
        if not all(ch.isascii() and ch.isdigit() for ch in stripped):
            return False
        if stripped.startswith("0") and stripped.strip("0") != "":
            return False
        return True
    # python-flat-v4 supports underscore-separated decimal, hex, binary, and octal integer literals.
    clean = stripped.replace("_", "")
    if not clean:
        return False
    if clean.startswith(("0x", "0X")):
        digits = clean[2:]
        return bool(digits) and all(ch.isascii() and ch in "0123456789abcdefABCDEF" for ch in digits)
    if clean.startswith(("0b", "0B")):
        digits = clean[2:]
        return bool(digits) and all(ch in "01" for ch in digits)
    if clean.startswith(("0o", "0O")):
        digits = clean[2:]
        return bool(digits) and all(ch in "01234567" for ch in digits)
    if not all(ch.isascii() and ch.isdigit() for ch in clean):
        return False
    if clean.startswith("0") and clean.strip("0") != "":
        return False
    return True


def _is_decimal_int_literal(src_slice: str) -> bool:
    return _is_int_literal(src_slice, policy="python-flat-v3")


def _check_tokens_ascii_idents(raw_text: str) -> str | None:
    """Reject non-ASCII identifier tokens anywhere in code (matches v3 flat-policy intent)."""
    try:
        for tok in tokenize.generate_tokens(io.StringIO(raw_text).readline):
            if tok.type == tokenize.NAME and not tok.string.isascii():
                return "unsupported non-ASCII identifier token"
    except (tokenize.TokenError, IndentationError):
        return "invalid syntax"
    return None


def _static_rhs_ok(
    node: ast.AST,
    raw_bytes: bytes,
    line_offsets: list[int],
    policy: str = "python-flat-v3",
) -> bool:
    """Check whether an RHS node stays inside the static flat expression subset."""
    for sub in ast.walk(node):
        if isinstance(sub, ast.Name) and not _is_ascii_ident(sub.id):
            return False
        if isinstance(sub, ast.Constant):
            if type(sub.value) is int:
                start = line_offsets[sub.lineno - 1] + sub.col_offset
                end = line_offsets[sub.end_lineno - 1] + sub.end_col_offset
                if not _is_int_literal(raw_bytes[start:end].decode("utf-8"), policy=policy):
                    return False
                continue
            if type(sub.value) is str:
                continue
            return False
        if isinstance(sub, ast.BinOp):
            if not isinstance(sub.op, SUPPORTED_OPS):
                return False
            continue
        if isinstance(sub, (ast.Add, ast.Mult, ast.Name, ast.Load)):
            continue
        return False
    return True


def _line_byte_offsets(raw_bytes: bytes) -> list[int]:
    lines = raw_bytes.splitlines(keepends=True)
    offsets = [0]
    acc = 0
    for ln in lines:
        acc += len(ln)
        offsets.append(acc)
    return offsets


@dataclass
class OracleEvidence:
    symbol: str
    role: str
    relative_path: str
    line: int
    end_line: int
    start_byte: int
    end_byte: int
    source: str
    digest: str

    def to_full(self) -> dict[str, Any]:
        return {
            "symbol": self.symbol,
            "role": self.role,
            "relative_path": self.relative_path,
            "line": self.line,
            "end_line": self.end_line,
            "start_byte": self.start_byte,
            "end_byte": self.end_byte,
            "source": self.source,
            "digest": self.digest,
        }

    def to_compact(self) -> list[Any]:
        return [self.relative_path, self.line]

    def to_compact_source(self) -> list[Any]:
        return [self.relative_path, self.line, self.source]


@dataclass
class OracleResult:
    status: str  # "verified" | "unknown"
    symbol: str
    value: int | None = None
    reason: str | None = None
    evidence: list[OracleEvidence] = field(default_factory=list)

    def render_evidence(self, mode: str) -> list[Any]:
        if mode == "full":
            return [e.to_full() for e in self.evidence]
        if mode == "compact":
            return [e.to_compact() for e in self.evidence]
        if mode == "compact-source":
            return [e.to_compact_source() for e in self.evidence]
        raise ValueError(f"unsupported evidence mode: {mode}")


def _parse_module(
    path: Path, policy: str = "python-flat-v3"
) -> tuple[bytes, str, list[int], ast.Module, bool, str | None]:
    p = normalize_policy(policy)
    raw_bytes = path.read_bytes()
    if b"\x00" in raw_bytes:
        return raw_bytes, "", [], ast.Module(body=[], type_ignores=[]), False, "invalid syntax"
    raw_text = raw_bytes.decode("utf-8")
    tok_err = _check_tokens_ascii_idents(raw_text)
    try:
        tree = ast.parse(raw_text)
    except SyntaxError:
        return raw_bytes, raw_text, [], ast.Module(body=[], type_ignores=[]), False, "invalid syntax"
    if tok_err is not None:
        return raw_bytes, raw_text, [], tree, False, tok_err
    offsets = _line_byte_offsets(raw_bytes)
    static_ok = True
    for stmt in tree.body:
        if stmt.col_offset != 0:
            return raw_bytes, raw_text, offsets, tree, False, "unsupported indentation"
        if isinstance(stmt, ast.Assign):
            if len(stmt.targets) != 1 or not isinstance(stmt.targets[0], ast.Name):
                static_ok = False
                continue
            target = stmt.targets[0]
            if not _is_ascii_ident(target.id) or not _static_rhs_ok(
                stmt.value, raw_bytes, offsets, policy=p
            ):
                static_ok = False
        elif isinstance(stmt, ast.ImportFrom):
            if stmt.level != 0 or stmt.module is None or len(stmt.names) != 1:
                static_ok = False
                continue
            alias = stmt.names[0]
            local = alias.asname or alias.name
            if not _is_ascii_ident(stmt.module) or not _is_ascii_ident(alias.name) or not _is_ascii_ident(local):
                static_ok = False
        elif isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant) and type(stmt.value.value) is str:
            # Bare module docstrings/string statements are non-static under KIVE reader.rs
            static_ok = False
        else:
            static_ok = False
    return raw_bytes, raw_text, offsets, tree, static_ok, None


def verify_fact(root: Path, symbol: str, policy: str = "python-flat-v3") -> OracleResult:
    """Independently compute the expected verified fact or Unknown status for `module.NAME`."""
    p = normalize_policy(policy)
    parts = symbol.split(".")
    if len(parts) != 2 or not _is_ascii_ident(parts[0]) or not _is_ascii_ident(parts[1]):
        return OracleResult("unknown", symbol, reason="invalid or non-ASCII symbol")
    target_mod, target_name = parts
    cache: dict[str, tuple[bytes, list[int], ast.Module, bool, str | None, str]] = {}
    visiting: set[str] = set()
    memo: dict[str, tuple[int, list[OracleEvidence]]] = {}
    visits = [0]

    def load_mod(mod: str) -> tuple[bytes, list[int], ast.Module, bool, str | None, str]:
        if mod in cache:
            return cache[mod]
        path = root / f"{mod}.py"
        if not path.is_file() or path.is_symlink():
            raise ValueError(f"missing module: {mod}")
        raw_bytes, _text, offsets, tree, static_ok, err = _parse_module(path, policy=p)
        digest = blake3(raw_bytes).hexdigest()
        entry = (raw_bytes, offsets, tree, static_ok, err, digest)
        cache[mod] = entry
        return entry

    def node_ev(mod: str, local: str, role: str, stmt: ast.stmt, raw_bytes: bytes, offsets: list[int], digest: str) -> OracleEvidence:
        start = offsets[stmt.lineno - 1] + stmt.col_offset
        end = offsets[stmt.end_lineno - 1] + stmt.end_col_offset
        return OracleEvidence(
            symbol=f"{mod}.{local}",
            role=role,
            relative_path=f"{mod}.py",
            line=stmt.lineno,
            end_line=stmt.end_lineno,
            start_byte=start,
            end_byte=end,
            source=raw_bytes[start:end].decode("utf-8"),
            digest=digest,
        )

    def eval_expr(expr: ast.AST, mod: str, raw_bytes: bytes, offsets: list[int], depth: int) -> tuple[int, list[str]]:
        visits[0] += 1
        if depth > MAX_DEPTH or visits[0] > MAX_VISITS:
            raise ValueError("expression depth or traversal limit exceeded")
        if isinstance(expr, ast.Constant):
            if type(expr.value) is not int:
                raise ValueError("unsupported integer expression")
            start = offsets[expr.lineno - 1] + expr.col_offset
            end = offsets[expr.end_lineno - 1] + expr.end_col_offset
            if not _is_int_literal(raw_bytes[start:end].decode("utf-8"), policy=p):
                raise ValueError("expected a supported integer literal")
            if not (I64_MIN <= expr.value <= I64_MAX):
                raise ValueError("integer outside i64 range")
            return expr.value, []
        if isinstance(expr, ast.Name):
            if not _is_ascii_ident(expr.id):
                raise ValueError("non-ASCII identifier")
            return 0, [expr.id]
        if isinstance(expr, ast.BinOp) and isinstance(expr.op, SUPPORTED_OPS):
            lv, lnames = eval_expr(expr.left, mod, raw_bytes, offsets, depth + 1)
            rv, rnames = eval_expr(expr.right, mod, raw_bytes, offsets, depth + 1)
            # Actual substitution happens via eval_with_env below
            return 0, lnames + rnames
        raise ValueError("unsupported integer expression")

    def eval_with_env(expr: ast.AST, env: dict[str, int], raw_bytes: bytes, offsets: list[int], depth: int) -> int:
        if depth > MAX_DEPTH:
            raise ValueError("expression depth or traversal limit exceeded")
        if isinstance(expr, ast.Constant):
            if type(expr.value) is not int:
                raise ValueError("unsupported integer expression")
            start = offsets[expr.lineno - 1] + expr.col_offset
            end = offsets[expr.end_lineno - 1] + expr.end_col_offset
            if not _is_int_literal(raw_bytes[start:end].decode("utf-8"), policy=p):
                raise ValueError("expected a supported integer literal")
            if not (I64_MIN <= expr.value <= I64_MAX):
                raise ValueError("integer outside i64 range")
            return expr.value
        if isinstance(expr, ast.Name):
            return env[expr.id]
        if isinstance(expr, ast.BinOp):
            lv = eval_with_env(expr.left, env, raw_bytes, offsets, depth + 1)
            rv = eval_with_env(expr.right, env, raw_bytes, offsets, depth + 1)
            val = lv + rv if isinstance(expr.op, ast.Add) else lv * rv
            if not (I64_MIN <= val <= I64_MAX):
                raise ValueError("integer overflow")
            return val
        raise ValueError("unsupported integer expression")

    def collect_bindings(tree: ast.Module) -> dict[str, list[ast.stmt]]:
        found: dict[str, list[ast.stmt]] = {}
        for stmt in tree.body:
            if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name):
                found.setdefault(stmt.targets[0].id, []).append(stmt)
            elif isinstance(stmt, ast.ImportFrom) and len(stmt.names) == 1:
                local = stmt.names[0].asname or stmt.names[0].name
                found.setdefault(local, []).append(stmt)
            elif isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                found.setdefault(stmt.name, []).append(stmt)
        return found

    def resolve(mod: str, name: str, depth: int) -> tuple[int, list[OracleEvidence]]:
        key = f"{mod}.{name}"
        if key in memo:
            return memo[key]
        if depth > MAX_DEPTH:
            raise ValueError("expression depth or traversal limit exceeded")
        if key in visiting:
            raise ValueError("cyclic dependency")
        raw_bytes, offsets, tree, static_ok, err, digest = load_mod(mod)
        if err is not None:
            raise ValueError(err)
        if not static_ok:
            raise ValueError("non-static module outside flat policy")
        bindings = collect_bindings(tree)
        matches = bindings.get(name, [])
        if len(matches) == 0:
            raise ValueError(f"missing binding: {name}")
        if len(matches) > 1:
            raise ValueError(f"ambiguous binding: {name}")
        stmt = matches[0]
        visiting.add(key)
        try:
            if isinstance(stmt, ast.ImportFrom):
                if stmt.level != 0 or stmt.module is None or len(stmt.names) != 1:
                    raise ValueError("unsupported import")
                src_mod = stmt.module
                src_name = stmt.names[0].name
                val, upstream_ev = resolve(src_mod, src_name, depth + 1)
                ev = list(upstream_ev)
                ev.append(node_ev(mod, name, "import", stmt, raw_bytes, offsets, digest))
                memo[key] = (val, ev)
                return val, ev
            if isinstance(stmt, ast.Assign):
                _, names = eval_expr(stmt.value, mod, raw_bytes, offsets, depth + 1)
                ev: list[OracleEvidence] = []
                seen_ev: set[tuple[str, str, int]] = set()
                env: dict[str, int] = {}
                for dep in names:
                    dval, dev = resolve(mod, dep, depth + 1)
                    env[dep] = dval
                    for item in dev:
                        ekey = (item.symbol, item.relative_path, item.line)
                        if ekey not in seen_ev:
                            seen_ev.add(ekey)
                            ev.append(item)
                val = eval_with_env(stmt.value, env, raw_bytes, offsets, depth + 1)
                ev.append(node_ev(mod, name, "assignment", stmt, raw_bytes, offsets, digest))
                memo[key] = (val, ev)
                return val, ev
            raise ValueError("unsupported binding kind")
        finally:
            visiting.remove(key)

    try:
        val, ev = resolve(target_mod, target_name, 0)
        return OracleResult("verified", symbol, value=val, evidence=ev)
    except (ValueError, OSError, UnicodeDecodeError) as exc:
        return OracleResult("unknown", symbol, reason=str(exc))


def _strict_json_eq(a: Any, b: Any) -> bool:
    return json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)


def grade_outcome(
    oracle: OracleResult,
    response: dict[str, Any],
    evidence_mode: str = "compact",
    prior_verified: tuple[int | None, list[Any] | None] | None = None,
) -> dict[str, Any]:
    """Grade one response against an independent oracle without conflating errors."""
    status = response.get("status")
    val = response.get("value")
    ev = response.get("evidence")
    expected_ev = oracle.render_evidence(evidence_mode)

    if oracle.status == "verified":
        verified_correct = status == "verified" and type(val) is int and val == oracle.value and _strict_json_eq(ev, expected_ev)
        final_answer_correct = status == "verified" and type(val) is int and val == oracle.value
        unknown_covered = False
        false_verified = status == "verified" and not final_answer_correct
        false_unknown = status == "unknown"
        missing_evidence = status == "verified" and not _strict_json_eq(ev, expected_ev)
    else:
        verified_correct = status == "unknown"
        final_answer_correct = status == "unknown"
        unknown_covered = status == "unknown"
        false_verified = status == "verified"
        false_unknown = False
        missing_evidence = False

    stale_value_reuse = False
    stale_evidence_reuse = False
    if prior_verified is not None:
        prev_val, prev_ev = prior_verified
        if status == "verified" and type(val) is int and prev_val is not None:
            if oracle.status == "unknown" and val == prev_val:
                stale_value_reuse = True
            elif oracle.status == "verified" and val != oracle.value and val == prev_val:
                stale_value_reuse = True
        if isinstance(ev, list) and prev_ev:
            for item in ev:
                if any(_strict_json_eq(item, old) for old in prev_ev) and not any(_strict_json_eq(item, cur) for cur in expected_ev):
                    stale_evidence_reuse = True
                    break

    return {
        "verified_correct": verified_correct,
        "final_answer_correct": final_answer_correct,
        "unknown_covered": unknown_covered,
        "false_verified": false_verified,
        "false_unknown": false_unknown,
        "missing_evidence": missing_evidence,
        "stale_value_reuse": stale_value_reuse,
        "stale_evidence_reuse": stale_evidence_reuse,
    }


def build_lifecycle_scenarios(seed: int, policy: str = "python-flat-v3") -> list[dict[str, Any]]:
    """Build all 10 required semantic scenarios for one independent workspace seed."""
    p = normalize_policy(policy)
    base = 20 + (seed % 37)
    updated = base + 15
    mult = 60
    part_a = updated // 2
    part_b = updated - part_a
    unrelated = 100 + (seed % 19)

    def make_files(settings_src: str, session_src: str, extra: dict[str, str] | None = None) -> dict[str, str | None]:
        out: dict[str, str | None] = {"settings.py": settings_src, "session.py": session_src}
        if extra:
            out.update(extra)
        return out

    return [
        {
            "step": 0,
            "scenario": "constant_resolution",
            "symbol": "settings.MINUTES",
            "restart_storage": False,
            "files": make_files(
                f"MINUTES = {base}\n",
                f"from settings import MINUTES\nTTL_SECONDS = MINUTES * {mult}\n",
            ),
            "expect_status": "verified",
        },
        {
            "step": 1,
            "scenario": "imported_value",
            "symbol": "session.MINUTES",
            "restart_storage": False,
            "files": {},
            "expect_status": "verified",
        },
        {
            "step": 2,
            "scenario": "arithmetic_expression",
            "symbol": "session.TTL_SECONDS",
            "restart_storage": False,
            "files": {},
            "expect_status": "verified",
        },
        {
            "step": 3,
            "scenario": "dependency_change",
            "symbol": "session.TTL_SECONDS",
            "restart_storage": False,
            "files": {"settings.py": f"MINUTES = {updated}\n"},
            "expect_status": "verified",
        },
        {
            "step": 4,
            "scenario": "equal_value_rewrite",
            "symbol": "session.TTL_SECONDS",
            "restart_storage": False,
            "files": {"settings.py": f"MINUTES = {part_a} + {part_b}\n"},
            "expect_status": "verified",
        },
        {
            "step": 5,
            "scenario": "unrelated_modification",
            "symbol": "session.TTL_SECONDS",
            "restart_storage": False,
            "files": {
                "settings.py": f"# unrelated header comment\nEXTRA = {unrelated}\nMINUTES = {part_a} + {part_b}\n",
                "other.py": f"UNUSED = {unrelated * 2}\n",
            },
            "expect_status": "verified",
        },
        {
            "step": 6,
            "scenario": "deleted_dependency",
            "symbol": "session.TTL_SECONDS",
            "restart_storage": False,
            "files": {"settings.py": None},
            "expect_status": "unknown",
        },
        {
            "step": 7,
            "scenario": "restored_dependency",
            "symbol": "session.TTL_SECONDS",
            "restart_storage": False,
            "files": {"settings.py": f"MINUTES = {updated}\n"},
            "expect_status": "verified",
        },
        {
            "step": 8,
            "scenario": "unsupported_hex_literal",
            "symbol": "req_ver.__build__",
            "restart_storage": False,
            # Mirrors psf/requests src/requests/__version__.py hex literal semantics:
            # rejected under python-flat-v3, verified as 144386 under python-flat-v4+.
            "files": {"req_ver.py": "__build__ = 0x023402\n"},
            "expect_status": "verified" if p in ("python-flat-v4", "python-flat-v5") else "unknown",
        },
        {
            "step": 9,
            "scenario": "unsupported_unicode_alias",
            "symbol": "uni_sess.TTL_SECONDS",
            "restart_storage": False,
            # Cyrillic capital I (U+0406) lookalike identifier rejected under python-flat-v3
            "files": {
                "uni_set.py": f"MINUTES = {base}\nM\u0406NUTES = {updated}\n",
                "uni_sess.py": f"from uni_set import MINUTES\nTTL_SECONDS = MINUTES * {mult}\n",
            },
            "expect_status": "unknown",
        },
        {
            "step": 10,
            "scenario": "cross_session_reuse",
            "symbol": "session.TTL_SECONDS",
            "restart_storage": True,
            "files": {},
            "expect_status": "verified",
        },
    ]
