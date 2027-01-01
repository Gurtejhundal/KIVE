"""Deterministic workload generators for M5.1 break-even evaluation.

Respects KIVE verifier resource limits without weakening them. Unsupported
combinations are explicitly tagged and recorded separately rather than dropped.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from blake3 import blake3

# Hard limits mirrored from crates/engine/src/workspace.rs and verifier.rs
MAX_ENTRIES_DEFAULT = 4096
MAX_MODULES_DEFAULT = 128
MAX_ENTRIES_LARGE = 20000
MAX_MODULES_LARGE = 10000
MAX_FILE_BYTES = 256 * 1024
MAX_TOTAL_BYTES = 4 * 1024 * 1024
MAX_DEPTH = 48
MAX_VISITS = 4096

REPO_SIZES = (10, 100, 1000, 10000)
SOURCE_LINE_COUNTS = (10, 50, 100, 500, 1000, 5000, 10000)
DEP_DEPTHS = (1, 3, 5, 10, 20)
REPEAT_COUNTS = (1, 2, 5, 10, 25, 50, 100)
MOD_FREQS = (0.0, 0.01, 0.10, 0.25, 0.50, 1.00)

ALL_ARMS = (
    "A_native",
    "B_file_cache",
    "C_kive_fresh",
    "D_kive_persistent",
    "E_kive_memory",
    "F_kive_minimal_tiered",
    "G_kive_minimal_inline",
    "H_kive_minimal_progressive",
)


@dataclass(frozen=True)
class LimitCheck:
    supported: bool
    needs_large_workspace: bool
    reason: str | None = None
    total_bytes: int = 0
    max_file_bytes: int = 0
    module_count: int = 0


def check_workspace_limits(files: dict[str, bytes], depth_estimate: int = 1) -> LimitCheck:
    """Classify a generated workspace against KIVE's documented limits."""
    module_count = len(files)
    total_bytes = sum(len(v) for v in files.values())
    max_file = max((len(v) for v in files.values()), default=0)
    needs_large = module_count > MAX_MODULES_DEFAULT or module_count > MAX_ENTRIES_DEFAULT
    if module_count > MAX_MODULES_LARGE or module_count > MAX_ENTRIES_LARGE:
        return LimitCheck(False, True, "exceeds_large_workspace_module_limit", total_bytes, max_file, module_count)
    if max_file > MAX_FILE_BYTES:
        return LimitCheck(False, needs_large, "exceeds_max_file_bytes_256kib", total_bytes, max_file, module_count)
    if total_bytes > MAX_TOTAL_BYTES:
        return LimitCheck(False, needs_large, "exceeds_max_total_bytes_4mib", total_bytes, max_file, module_count)
    if depth_estimate > MAX_DEPTH:
        return LimitCheck(False, needs_large, "exceeds_max_depth_48", total_bytes, max_file, module_count)
    return LimitCheck(True, needs_large, None, total_bytes, max_file, module_count)


def write_files(root: Path, files: dict[str, bytes]) -> None:
    root.mkdir(parents=True, exist_ok=True)
    for rel, content in files.items():
        (root / rel).write_bytes(content)


def _balanced_sum(terms: list[str]) -> str:
    if len(terms) == 1:
        return terms[0]
    mid = len(terms) // 2
    return f"({_balanced_sum(terms[:mid])} + {_balanced_sum(terms[mid:])})"


def gen_sparse_repo(repo_size: int) -> tuple[dict[str, bytes], str, int, tuple[str, ...]]:
    """Generate a flat sparse repo of `repo_size` modules with a 2-module target closure."""
    files: dict[str, bytes] = {}
    files["m0.py"] = b"BASE = 30\n"
    files["m1.py"] = b"from m0 import BASE\nTTL_SECONDS = BASE * 60\n"
    for i in range(2, repo_size):
        files[f"u{i}.py"] = f"N = {i}\n".encode("utf-8")
    return files, "m1.TTL_SECONDS", 1800, ("m0.py", "m1.py", "m1.py")


def gen_padded_source(line_count: int, line_bytes_mode: str = "compact_comment") -> tuple[dict[str, bytes], str, int, tuple[str, ...]]:
    """Generate a 2-module repo where settings.py has `line_count` total lines.

    `compact_comment` keeps 10,000 lines under 256 KiB (~12 B/line).
    `realistic_comment` uses ~40 B/line to explicitly test the 256 KiB limit boundary.
    `assignments` emits valid integer assignments (testing parse/binding overhead).
    """
    if line_bytes_mode == "compact_comment":
        pad = [f"# p{i:05d}\n" for i in range(1, line_count)]
        settings = "".join(pad) + "MINUTES = 30\n"
    elif line_bytes_mode == "realistic_comment":
        pad = [f"# configuration documentation line {i:05d}\n" for i in range(1, line_count)]
        settings = "".join(pad) + "MINUTES = 30\n"
    elif line_bytes_mode == "assignments":
        pad = [f"P{i:05d} = {i}\n" for i in range(1, line_count)]
        settings = "".join(pad) + "MINUTES = 30\n"
    else:
        raise ValueError(f"unknown line_bytes_mode: {line_bytes_mode}")
    files = {
        "settings.py": settings.encode("utf-8"),
        "session.py": b"from settings import MINUTES\nTTL_SECONDS = MINUTES * 60\n",
    }
    return files, "session.TTL_SECONDS", 1800, ("settings.py", "session.py", "session.py")


def gen_depth_chain(depth: int, repo_size: int | None = None) -> tuple[dict[str, bytes], str, int, tuple[str, ...]]:
    """Generate a linear cross-module chain of length `depth` (depth+1 active modules).

    Uses unique per-module names (`V0`, `V1`, ...) so each module has single
    unambiguous bindings (import + assignment), matching KIVE's static subset.
    """
    files: dict[str, bytes] = {"m0.py": b"V0 = 3\n"}
    val = 3
    for i in range(1, depth + 1):
        prev = f"V{i-1}"
        cur = f"V{i}"
        if i % 2 == 1:
            files[f"m{i}.py"] = f"from m{i-1} import {prev}\n{cur} = {prev} * 2\n".encode("utf-8")
            val *= 2
        else:
            files[f"m{i}.py"] = f"from m{i-1} import {prev}\n{cur} = {prev} + 4\n".encode("utf-8")
            val += 4
    total = repo_size if repo_size is not None else max(depth + 1, 10)
    for i in range(depth + 1, total):
        files[f"u{i}.py"] = f"N = {i}\n".encode("utf-8")
    # Evidence order: leaf definition m0, then import+assignment for each hop m1..m{depth}.
    ev = ["m0.py"]
    for i in range(1, depth + 1):
        ev.extend((f"m{i}.py", f"m{i}.py"))
    return files, f"m{depth}.V{depth}", val, tuple(ev)


def gen_dense_dag(module_count: int = 10) -> tuple[dict[str, bytes], str, int, tuple[str, ...]]:
    """Generate a complete DAG across `module_count` modules."""
    files: dict[str, bytes] = {"m0.py": b"V0 = 1\n"}
    vals = [1]
    for i in range(1, module_count):
        imports = "".join(f"from m{j} import V{j}\n" for j in range(i))
        expr = " + ".join(f"V{j}" for j in range(i))
        files[f"m{i}.py"] = f"{imports}V{i} = {expr}\n".encode("utf-8")
        vals.append(sum(vals))
    return files, f"m{module_count - 1}.V{module_count - 1}", vals[-1], ()


def gen_shared_deps(fan_in: int = 10) -> tuple[dict[str, bytes], str, int, tuple[str, ...]]:
    """Generate a hub-and-spoke repo where `fan_in` modules all import one shared constant."""
    files: dict[str, bytes] = {"shared.py": b"BASE = 10\n"}
    for i in range(fan_in):
        files[f"svc{i}.py"] = f"from shared import BASE\nVAL = BASE + {i}\n".encode("utf-8")
    return files, "svc0.VAL", 10, ("shared.py", "svc0.py", "svc0.py")


def gen_repeated_refs(count: int = 256) -> tuple[dict[str, bytes], str, int, tuple[str, ...]]:
    """Generate a single module with `count` duplicate references to A."""
    terms = ["A"] * count
    content = f"A = 1\nX = {_balanced_sum(terms)}\n".encode("utf-8")
    return {"m.py": content}, "m.X", count, ("m.py", "m.py")


def gen_blind_timeout_repo() -> tuple[dict[str, bytes], str, int, tuple[str, ...]]:
    """10-file repo where target symbol/file names are NOT hinted in the NL prompt."""
    files = {
        "timeout_cfg.py": b"BASE_MINUTES = 25\n",
        "auth_policy.py": b"from timeout_cfg import BASE_MINUTES\nSESSION_TIMEOUT_SECS = BASE_MINUTES * 60\n",
        "billing.py": b"from rates import discount\ndef calculate_payment(amount):\n    return amount - discount(amount)\n",
        "rates.py": b"def discount(amount):\n    return amount // 10\n",
        "logging_cfg.py": b"LOG_LEVEL_CODE = 20\n",
        "metrics_cfg.py": b"FLUSH_INTERVAL = 15\n",
        "ui_theme.py": b'THEME = "dark"\n',
        "mailer.py": b"MAX_BATCH = 50\n",
        "flags.py": b"FEATURE_FLAG = 1\n",
        "version.py": b"MAJOR = 1\nMINOR = 2\n",
    }
    return files, "auth_policy.SESSION_TIMEOUT_SECS", 1500, ("timeout_cfg.py", "auth_policy.py", "auth_policy.py")


def gen_blind_retry_repo(after_edit: bool = False) -> tuple[dict[str, bytes], str, int, tuple[str, ...]]:
    """10-file repo for blind NL checkout retry discovery (pre- or post-edit)."""
    base = 20 if after_edit else 15
    files = {
        "retry_cfg.py": f"RETRY_BASE = {base}\n".encode("utf-8"),
        "checkout_policy.py": b"from retry_cfg import RETRY_BASE\nCHECKOUT_RETRY_SECONDS = RETRY_BASE * 4\n",
        "billing.py": b"from rates import discount\ndef calculate_payment(amount):\n    return amount - discount(amount)\n",
        "rates.py": b"def discount(amount):\n    return amount // 10\n",
        "logging_cfg.py": b"LOG_LEVEL_CODE = 20\n",
        "metrics_cfg.py": b"FLUSH_INTERVAL = 15\n",
        "ui_theme.py": b'THEME = "dark"\n',
        "mailer.py": b"MAX_BATCH = 50\n",
        "flags.py": b"FEATURE_FLAG = 1\n",
        "version.py": b"MAJOR = 1\nMINOR = 2\n",
    }
    return files, "checkout_policy.CHECKOUT_RETRY_SECONDS", base * 4, ("retry_cfg.py", "checkout_policy.py", "checkout_policy.py")


def gen_m1_base_10file() -> tuple[dict[str, bytes], str, int, tuple[str, ...]]:
    """Standard settings/session target inside a 10-file workspace."""
    files = {
        "settings.py": b'MINUTES = 30\nTHEME = "dark"\n',
        "session.py": b"from settings import MINUTES\nTTL_SECONDS = MINUTES * 60\n",
        "billing.py": b"from rates import discount\ndef calculate_payment(amount):\n    return amount - discount(amount)\n",
        "rates.py": b"def discount(amount):\n    return amount // 10\n",
        "logging_cfg.py": b"LOG_LEVEL_CODE = 20\n",
        "metrics_cfg.py": b"FLUSH_INTERVAL = 15\n",
        "mailer.py": b"MAX_BATCH = 50\n",
        "flags.py": b"FEATURE_FLAG = 1\n",
        "cache_cfg.py": b"BUCKETS = 16\n",
        "version.py": b"MAJOR = 1\n",
    }
    return files, "session.TTL_SECONDS", 1800, ("settings.py", "session.py", "session.py")


def make_edge_case_specs() -> list[dict[str, Any]]:
    """Return all deterministic edge-case scenarios for the zero-LLM engine sweep."""
    return [
        {"id": "EC01_relevant_edit", "edits": [("settings.py", "MINUTES = 45\n")], "expected_status": "verified", "expected_value": 2700, "expected_rel": ("settings.py", "session.py", "session.py"), "expected_line_0": 1},
        {"id": "EC02_unrelated_edit", "edits": [("rates.py", "def discount(amount):\n    return amount // 5\n")], "expected_status": "verified", "expected_value": 1800, "expected_rel": ("settings.py", "session.py", "session.py"), "expected_line_0": 1},
        {"id": "EC03_comment_only", "edits": [("settings.py", "# moved comment\nMINUTES = 30\n")], "expected_status": "verified", "expected_value": 1800, "expected_rel": ("settings.py", "session.py", "session.py"), "expected_line_0": 2},
        {"id": "EC04_equal_value_expr", "edits": [("settings.py", "MINUTES = 15 + 15\n")], "expected_status": "verified", "expected_value": 1800, "expected_rel": ("settings.py", "session.py", "session.py"), "expected_line_0": 1},
        {"id": "EC05_import_switch", "edits": [("defaults.py", "MINUTES = 30\n"), ("session.py", "from defaults import MINUTES\nTTL_SECONDS = MINUTES * 60\n")], "expected_status": "verified", "expected_value": 1800, "expected_rel": ("defaults.py", "session.py", "session.py"), "expected_line_0": 1},
        {"id": "EC06_delete_dep", "edits": [("settings.py", None)], "expected_status": "unknown", "expected_value": None, "expected_rel": (), "expected_line_0": None},
        {"id": "EC07_restore_dep", "edits": [("settings.py", None), ("settings.py", "MINUTES = 35\n")], "expected_status": "verified", "expected_value": 2100, "expected_rel": ("settings.py", "session.py", "session.py"), "expected_line_0": 1},
        {"id": "EC08_ambiguous_dup", "edits": [("settings.py", "MINUTES = 10\nMINUTES = 30\n")], "expected_status": "unknown", "expected_value": None, "expected_rel": (), "expected_line_0": None},
        {"id": "EC09_unsupported_getenv", "edits": [("settings.py", "MINUTES = getenv('MINUTES')\n")], "expected_status": "unknown", "expected_value": None, "expected_rel": (), "expected_line_0": None},
        {"id": "EC10_evidence_shift_utf8", "edits": [("settings.py", "# café\r\nMINUTES = 30\r\n")], "expected_status": "verified", "expected_value": 1800, "expected_rel": ("settings.py", "session.py", "session.py"), "expected_line_0": 2},
        {"id": "EC11_cross_session_restart", "edits": [("settings.py", "MINUTES = 50\n")], "restart": True, "expected_status": "verified", "expected_value": 3000, "expected_rel": ("settings.py", "session.py", "session.py"), "expected_line_0": 1},
    ]


def verify_evidence(root: Path, evidence: list[dict[str, Any]], expected_rel: tuple[str, ...]) -> tuple[bool, bool]:
    """Return (evidence_correct, stale_detected) independently of KIVE."""
    if expected_rel and tuple(e.get("relative_path") for e in evidence) != expected_rel:
        return False, True
    if not evidence:
        return False, False
    for e in evidence:
        rel = e.get("relative_path")
        if not rel or Path(rel).name != rel:
            return False, True
        p = root / rel
        if not p.is_file():
            return False, True
        raw = p.read_bytes()
        dig = blake3(raw).hexdigest()
        a, b = e.get("start_byte"), e.get("end_byte")
        if e.get("digest") != dig:
            return False, True
        if type(a) is not int or type(b) is not int or not 0 <= a < b <= len(raw):
            return False, True
        try:
            source = raw[a:b].decode("utf-8")
        except UnicodeDecodeError:
            return False, True
        if source != e.get("source"):
            return False, True
        if type(e.get("line")) is not int or type(e.get("end_line")) is not int:
            return False, True
        if e["line"] != raw[:a].count(b"\n") + 1 or e["end_line"] != raw[:b].count(b"\n") + 1:
            return False, True
    return True, False
