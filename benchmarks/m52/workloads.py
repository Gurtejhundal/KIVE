"""Realistic static-Python configuration generators for M5.2 break-even evaluation.

Generates multi-module Python config repositories with realistic independent
constants, meaningful arithmetic expressions, similar-looking distractors,
shared dependencies, and unrelated helper modules. Target declaration positions
are deterministically randomized per seed. Respects all KIVE verifier limits.
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from blake3 import blake3

MAX_ENTRIES_DEFAULT = 4096
MAX_MODULES_DEFAULT = 128
MAX_FILE_BYTES = 256 * 1024
MAX_TOTAL_BYTES = 4 * 1024 * 1024
MAX_DEPTH = 48
MAX_VISITS = 4096

ARMS = (
    "A_native_opt",
    "B_kive_minimal_inline",
    "C_kive_minimal_progressive",
)

SOURCE_SIZES = (200, 100, 500, 1000, 2000, 50, 10)

# Distractor prefixes that deliberately resemble real service config names
_CONFIG_GROUPS = (
    ("HTTP_PORT", 8000, "HTTP_ALT_PORT", 80),
    ("DB_POOL_MIN", 4, "DB_POOL_MAX", 3),
    ("WORKER_BASE", 8, "WORKER_THREADS", 2),
    ("BATCH_UNIT", 25, "BATCH_LIMIT", 4),
    ("RETRY_SLOT", 5, "RETRY_CAP_SEC", 6),
    ("QUEUE_SHARD", 16, "QUEUE_CAPACITY", 8),
    ("TOKEN_LEN", 32, "TOKEN_BUF_SIZE", 2),
    ("LOG_CHUNK", 64, "LOG_RING_KB", 16),
    ("CACHE_PAGE", 128, "CACHE_ARENA_KB", 4),
    ("AUDIT_STEP", 10, "AUDIT_WINDOW_S", 12),
)

_DISTRACTORS = (
    "SESSION_GRACE_SECS = 120\n",
    "SESSION_IDLE_MINS = 15\n",
    "AUTH_TTL_CAP = 7200\n",
    "SESSION_WARN_BEFORE = 60\n",
    "CHECKOUT_MAX_WAIT = 300\n",
    "RETRY_JITTER_MS = 250\n",
    "TIMEOUT_DEFAULT_HINT = 900\n",
    "SESSION_REFRESH_UNIT = 10\n",
)


@dataclass(frozen=True)
class LimitCheck:
    supported: bool
    reason: str | None
    module_count: int
    total_bytes: int
    max_file_bytes: int


def check_limits(files: dict[str, bytes]) -> LimitCheck:
    n = len(files)
    total = sum(len(v) for v in files.values())
    max_f = max((len(v) for v in files.values()), default=0)
    if n > MAX_MODULES_DEFAULT or n > MAX_ENTRIES_DEFAULT:
        return LimitCheck(False, "exceeds_default_module_limit_128", n, total, max_f)
    if max_f > MAX_FILE_BYTES:
        return LimitCheck(False, "exceeds_max_file_bytes_256kib", n, total, max_f)
    if total > MAX_TOTAL_BYTES:
        return LimitCheck(False, "exceeds_max_total_bytes_4mib", n, total, max_f)
    return LimitCheck(True, None, n, total, max_f)


def write_files(root: Path, files: dict[str, bytes]) -> None:
    root.mkdir(parents=True, exist_ok=True)
    for rel, content in files.items():
        (root / rel).write_bytes(content)


def _unrelated_helpers() -> dict[str, bytes]:
    return {
        "billing.py": (
            "from rates import discount\n\n\n"
            "def calculate_payment(amount):\n"
            "    return amount - discount(amount)\n\n\n"
            "def report():\n"
            "    return 'billing-ok'\n"
        ).encode("utf-8"),
        "rates.py": b"def discount(amount):\n    return amount // 10\n",
        "mailer.py": b"def format_subject(tag):\n    return 'notice-' + tag\n",
        "formatter.py": b"def clip(text, n):\n    return text[:n]\n",
    }


def _gen_config_lines(
    total_lines: int,
    target_line_stmt: str,
    seed: int,
    import_stmt: str | None = None,
    include_distractors: bool = True,
    target_pos_ratio: float | None = None,
) -> tuple[str, int]:
    """Build a realistic static Python module of exactly `total_lines` lines.

    Returns (source_text, target_line_1based).
    """
    rng = random.Random(seed)
    prefix_lines: list[str] = []
    if import_stmt:
        prefix_lines.append(import_stmt)
    remaining = max(0, total_lines - len(prefix_lines) - 1)
    if target_pos_ratio is not None:
        insert_at = int(round(remaining * target_pos_ratio))
    elif remaining >= 4:
        lo = max(1, int(remaining * 0.15))
        hi = max(lo, int(remaining * 0.85))
        insert_at = rng.randint(lo, hi)
    else:
        insert_at = remaining // 2

    filler: list[str] = []
    idx = 0
    if include_distractors and remaining >= 12:
        for d in _DISTRACTORS:
            if len(filler) >= remaining:
                break
            filler.append(d)
    while len(filler) < remaining:
        g_base, b_val, g_der, mult = _CONFIG_GROUPS[idx % len(_CONFIG_GROUPS)]
        tag = f"{idx:03d}"
        if remaining - len(filler) >= 2:
            b_name = f"{g_base}_{tag}"
            d_name = f"{g_der}_{tag}"
            filler.append(f"{b_name} = {b_val + (idx % 7)}\n")
            filler.append(f"{d_name} = {b_name} * {mult}\n")
        else:
            filler.append(f"FLAG_CONST_{tag} = {idx + 1}\n")
        idx += 1

    # Assemble with target declaration inserted at `insert_at`
    body_before = filler[:insert_at]
    body_after = filler[insert_at:]
    lines = prefix_lines + body_before + [target_line_stmt] + body_after
    target_line = len(prefix_lines) + len(body_before) + 1
    assert len(lines) == total_lines, f"expected {total_lines} lines, got {len(lines)}"
    return "".join(lines), target_line


def gen_realistic_ttl_repo(
    line_count: int,
    seed: int = 52001,
    minutes_expr: str = "30",
    expected_minutes: int = 30,
    target_in_settings_ratio: float | None = None,
    use_defaults_module: bool = False,
) -> tuple[dict[str, bytes], str, int, tuple[str, ...], int]:
    """Generate a realistic multi-module config repo of `line_count` lines in settings.py.

    Also populates session.py with realistic non-target lines (scaled modestly)
    and includes unrelated helper modules (billing, rates, mailer, formatter).
    Returns (files, target_symbol, expected_value, expected_rel, expected_line_0).
    """
    settings_src, minutes_line = _gen_config_lines(
        total_lines=line_count,
        target_line_stmt=f"MINUTES = {minutes_expr}\n",
        seed=seed,
        import_stmt=None,
        include_distractors=True,
        target_pos_ratio=target_in_settings_ratio,
    )
    session_lines = max(2, min(line_count, 20 if line_count >= 50 else line_count))
    imp_mod = "defaults" if use_defaults_module else "settings"
    session_src, _ = _gen_config_lines(
        total_lines=session_lines,
        target_line_stmt="TTL_SECONDS = MINUTES * 60\n",
        seed=seed + 17,
        import_stmt=f"from {imp_mod} import MINUTES\n",
        include_distractors=False,
        target_pos_ratio=0.6 if session_lines >= 6 else None,
    )
    # Build defaults.py for realistic shared-config structure (even when unused)
    defaults_src = (
        f"MINUTES = {expected_minutes}\n"
        if use_defaults_module
        else "DEFAULT_WINDOW = 60\nDEFAULT_RETRIES = 3\n"
    )
    files: dict[str, bytes] = {
        "settings.py": settings_src.encode("utf-8"),
        "session.py": session_src.encode("utf-8"),
        "defaults.py": defaults_src.encode("utf-8"),
        "common.py": b"UNIT_SECONDS = 60\nUNIT_MINUTES = 1\n",
    }
    files.update(_unrelated_helpers())
    ev_rel = (f"{imp_mod}.py", "session.py", "session.py")
    ev_line0 = 1 if use_defaults_module else minutes_line
    return files, "session.TTL_SECONDS", expected_minutes * 60, ev_rel, ev_line0


def gen_depth_chain_repo(
    depth: int,
    seed: int = 52100,
    lines_per_mod: int = 12,
) -> tuple[dict[str, bytes], str, int, tuple[str, ...], int]:
    """Generate a realistic cross-module chain of length `depth` (`m0`..`m{depth}`)."""
    files: dict[str, bytes] = {}
    val = 3
    m0_src, m0_line = _gen_config_lines(lines_per_mod, "V0 = 3\n", seed, include_distractors=False)
    files["m0.py"] = m0_src.encode("utf-8")
    ev = ["m0.py"]
    for i in range(1, depth + 1):
        prev = f"V{i - 1}"
        cur = f"V{i}"
        if i % 2 == 1:
            stmt = f"{cur} = {prev} * 2\n"
            val *= 2
        else:
            stmt = f"{cur} = {prev} + 4\n"
            val += 4
        src, _ = _gen_config_lines(
            lines_per_mod,
            stmt,
            seed + i * 31,
            import_stmt=f"from m{i - 1} import {prev}\n",
            include_distractors=False,
        )
        files[f"m{i}.py"] = src.encode("utf-8")
        ev.extend((f"m{i}.py", f"m{i}.py"))
    files.update(_unrelated_helpers())
    return files, f"m{depth}.V{depth}", val, tuple(ev), m0_line


def gen_blind_timeout_repo(
    line_count: int = 200,
    seed: int = 52200,
) -> tuple[dict[str, bytes], str, int, tuple[str, ...], int]:
    """Realistic repo where target symbol/file are NOT revealed in the NL prompt."""
    cfg_src, cfg_line = _gen_config_lines(
        line_count,
        "BASE_MINUTES = 25\n",
        seed,
        include_distractors=True,
    )
    policy_src, _ = _gen_config_lines(
        max(4, min(line_count, 20)),
        "SESSION_TIMEOUT_SECS = BASE_MINUTES * 60\n",
        seed + 13,
        import_stmt="from timeout_cfg import BASE_MINUTES\n",
        include_distractors=False,
    )
    files: dict[str, bytes] = {
        "timeout_cfg.py": cfg_src.encode("utf-8"),
        "auth_policy.py": policy_src.encode("utf-8"),
        "defaults.py": b"DEFAULT_WINDOW = 60\n",
        "common.py": b"UNIT_SECONDS = 60\n",
    }
    files.update(_unrelated_helpers())
    return files, "auth_policy.SESSION_TIMEOUT_SECS", 1500, ("timeout_cfg.py", "auth_policy.py", "auth_policy.py"), cfg_line


def gen_blind_retry_repo(
    line_count: int = 500,
    seed: int = 52300,
    after_edit: bool = False,
) -> tuple[dict[str, bytes], str, int, tuple[str, ...], int]:
    """Realistic 500-line repo for blind checkout retry discovery."""
    base = 20 if after_edit else 15
    cfg_src, cfg_line = _gen_config_lines(
        line_count,
        f"RETRY_BASE = {base}\n",
        seed,
        include_distractors=True,
    )
    policy_src, _ = _gen_config_lines(
        max(4, min(line_count, 20)),
        "CHECKOUT_RETRY_SECONDS = RETRY_BASE * 4\n",
        seed + 19,
        import_stmt="from retry_cfg import RETRY_BASE\n",
        include_distractors=False,
    )
    files: dict[str, bytes] = {
        "retry_cfg.py": cfg_src.encode("utf-8"),
        "checkout_policy.py": policy_src.encode("utf-8"),
        "defaults.py": b"DEFAULT_RETRIES = 3\n",
        "common.py": b"UNIT_SECONDS = 60\n",
    }
    files.update(_unrelated_helpers())
    return files, "checkout_policy.CHECKOUT_RETRY_SECONDS", base * 4, ("retry_cfg.py", "checkout_policy.py", "checkout_policy.py"), cfg_line


def replace_target_line(source_bytes: bytes, old_prefix: str, new_line: str) -> bytes:
    """Replace the declaration starting with `old_prefix` without disturbing line positions."""
    lines = source_bytes.decode("utf-8").splitlines(keepends=True)
    replaced = False
    out: list[str] = []
    for ln in lines:
        if ln.startswith(old_prefix):
            out.append(new_line)
            replaced = True
        else:
            out.append(ln)
    if not replaced:
        raise ValueError(f"prefix not found: {old_prefix}")
    return "".join(out).encode("utf-8")


def verify_evidence(root: Path, evidence: list[dict[str, Any]], expected_rel: tuple[str, ...]) -> tuple[bool, bool]:
    """Independently verify evidence spans, digests, UTF-8 text, and 1-based line numbers."""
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
