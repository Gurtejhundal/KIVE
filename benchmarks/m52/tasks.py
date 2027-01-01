"""Prioritized balanced-block task catalog for M5.2 (Categories A–F).

Strict oracle isolation: `to_agent_view()` contains NO expected values,
no abstention flags, and no hidden evidence assertions. Blind discovery tasks
omit exact module and symbol names from all model-visible fields.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import workloads as wl


@dataclass(frozen=True)
class TaskBlock:
    block_id: str
    priority: int  # 1=200L first, 2=all sizes, 3=depth, 4=repeats/restart, 5=revalidation, 6=blind, 7=extra reps
    category: str  # A_known | B_blind | C_depth | D_repeat | E_revalidation | F_evidence
    cluster_id: str
    fixture_kind: str
    line_count: int
    seed: int
    evidence_required: bool
    blind: bool
    prompt: str
    known_target: str | None
    dep_depth: int = 1
    session_group: str | None = None  # shared evolving session workspace per arm
    restart_before: bool = False
    pre_query_symbol: str | None = None
    edit_op: str | None = None  # None | relevant | unrelated | comment | equal_expr | import_switch | delete | restore | getenv
    max_turns: int = 6
    reserve_calls: int = 12  # minimum remaining calls required before launching the 3-arm block
    # Oracle-only fields (never passed to model):
    supported: bool = True
    pre_edit_value: int | None = None  # used to distinguish stale_reuse vs random incorrect_guess
    extra: dict[str, Any] = field(default_factory=dict)

    def to_agent_view(self) -> dict[str, Any]:
        return {
            "block_id": self.block_id,
            "prompt": self.prompt,
            "evidence_required": self.evidence_required,
            "blind": self.blind,
            "known_target": self.known_target,
            "max_turns": self.max_turns,
        }


def build_block_fixture(block: TaskBlock) -> tuple[dict[str, bytes], str, int | None, tuple[str, ...], int | None, str]:
    """Return (files, sym, expected_val, expected_rel, expected_line_0, expected_status)."""
    if block.fixture_kind == "ttl_realistic":
        files, sym, val, rel, line0 = wl.gen_realistic_ttl_repo(block.line_count, seed=block.seed)
        return files, sym, val, rel, line0, "verified"
    if block.fixture_kind == "depth_chain":
        files, sym, val, rel, line0 = wl.gen_depth_chain_repo(block.dep_depth, seed=block.seed, lines_per_mod=12)
        return files, sym, val, rel, line0, "verified"
    if block.fixture_kind == "blind_timeout":
        files, sym, val, rel, line0 = wl.gen_blind_timeout_repo(block.line_count, seed=block.seed)
        return files, sym, val, rel, line0, "verified"
    if block.fixture_kind == "blind_retry":
        files, sym, val, rel, line0 = wl.gen_blind_retry_repo(block.line_count, seed=block.seed, after_edit=False)
        return files, sym, val, rel, line0, "verified"
    raise ValueError(f"unknown fixture_kind: {block.fixture_kind}")


def apply_edit_op(root, edit_op: str | None, base_line0: int | None) -> tuple[str, int | None, tuple[str, ...], int | None]:
    """Apply a controlled edit op and return (expected_status, expected_val, expected_rel, expected_line0)."""
    sp = root / "settings.py"
    if edit_op is None:
        return "verified", 1800, ("settings.py", "session.py", "session.py"), base_line0
    if edit_op == "relevant":
        sp.write_bytes(wl.replace_target_line(sp.read_bytes(), "MINUTES =", "MINUTES = 45\n"))
        return "verified", 2700, ("settings.py", "session.py", "session.py"), base_line0
    if edit_op == "unrelated":
        rp = root / "rates.py"
        rp.write_bytes(b"def discount(amount):\n    return amount // 5\n")
        return "verified", 1800, ("settings.py", "session.py", "session.py"), base_line0
    if edit_op == "comment":
        sp.write_bytes(b"# shifted header\n" + sp.read_bytes())
        return "verified", 1800, ("settings.py", "session.py", "session.py"), (base_line0 + 1 if base_line0 else None)
    if edit_op == "equal_expr":
        sp.write_bytes(wl.replace_target_line(sp.read_bytes(), "MINUTES =", "MINUTES = 15 + 15\n"))
        return "verified", 1800, ("settings.py", "session.py", "session.py"), base_line0
    if edit_op == "import_switch":
        (root / "defaults.py").write_bytes(b"MINUTES = 30\n")
        sess = root / "session.py"
        sess.write_bytes(sess.read_bytes().replace(b"from settings import MINUTES\n", b"from defaults import MINUTES\n"))
        return "verified", 1800, ("defaults.py", "session.py", "session.py"), 1
    if edit_op == "delete":
        sp.unlink()
        return "unknown", None, (), None
    if edit_op == "restore":
        orig = sp.read_bytes()
        sp.unlink()
        sp.write_bytes(wl.replace_target_line(orig, "MINUTES =", "MINUTES = 35\n"))
        return "verified", 2100, ("settings.py", "session.py", "session.py"), base_line0
    if edit_op == "getenv":
        sp.write_bytes(wl.replace_target_line(sp.read_bytes(), "MINUTES =", 'MINUTES = getenv("MINUTES")\n'))
        return "unknown", None, (), None
    if edit_op == "blind_retry_edit":
        rp = root / "retry_cfg.py"
        rp.write_bytes(wl.replace_target_line(rp.read_bytes(), "RETRY_BASE =", "RETRY_BASE = 20\n"))
        return "verified", 80, ("retry_cfg.py", "checkout_policy.py", "checkout_policy.py"), base_line0
    raise ValueError(f"unknown edit_op: {edit_op}")


def build_blocks() -> list[TaskBlock]:
    """Return prioritized balanced 3-arm blocks matching M5.2 execution order."""
    p_ev = "What is the exact integer value of session.TTL_SECONDS now? Verify with current supporting source evidence."
    p_ans = "What is the exact integer value of session.TTL_SECONDS now? Return the exact integer value."

    blocks: list[TaskBlock] = [
        # ---- PRIORITY 1: Previously unreached 200-line comparison FIRST ----
        TaskBlock("B01_L200_ev", 1, "F_evidence", "L200_s1", "ttl_realistic", 200, 52010, True, False, p_ev, "session.TTL_SECONDS"),
        TaskBlock("B02_L200_ans", 1, "A_known", "L200_s1", "ttl_realistic", 200, 52010, False, False, p_ans, "session.TTL_SECONDS"),
        # ---- PRIORITY 2: Initial coverage across ALL remaining source sizes (100, 500, 1000, 2000, 50, 10) ----
        TaskBlock("B03_L100_ev", 2, "F_evidence", "L100_s1", "ttl_realistic", 100, 52020, True, False, p_ev, "session.TTL_SECONDS"),
        TaskBlock("B04_L500_ev", 2, "F_evidence", "L500_s1", "ttl_realistic", 500, 52030, True, False, p_ev, "session.TTL_SECONDS"),
        TaskBlock("B05_L1000_ev", 2, "F_evidence", "L1000_s1", "ttl_realistic", 1000, 52040, True, False, p_ev, "session.TTL_SECONDS"),
        TaskBlock("B06_L2000_ev", 2, "F_evidence", "L2000_s1", "ttl_realistic", 2000, 52050, True, False, p_ev, "session.TTL_SECONDS"),
        TaskBlock("B07_L50_ev", 2, "F_evidence", "L50_s1", "ttl_realistic", 50, 52060, True, False, p_ev, "session.TTL_SECONDS"),
        TaskBlock("B08_L10_ev", 2, "F_evidence", "L10_s1", "ttl_realistic", 10, 52070, True, False, p_ev, "session.TTL_SECONDS"),
        # Answer-only matched controls for key sizes
        TaskBlock("B09_L100_ans", 2, "A_known", "L100_s1", "ttl_realistic", 100, 52020, False, False, p_ans, "session.TTL_SECONDS"),
        TaskBlock("B10_L500_ans", 2, "A_known", "L500_s1", "ttl_realistic", 500, 52030, False, False, p_ans, "session.TTL_SECONDS"),
        TaskBlock("B11_L1000_ans", 2, "A_known", "L1000_s1", "ttl_realistic", 1000, 52040, False, False, p_ans, "session.TTL_SECONDS"),
        TaskBlock("B12_L2000_ans", 2, "A_known", "L2000_s1", "ttl_realistic", 2000, 52050, False, False, p_ans, "session.TTL_SECONDS"),
        TaskBlock("B13_L10_ans", 2, "A_known", "L10_s1", "ttl_realistic", 10, 52070, False, False, p_ans, "session.TTL_SECONDS"),
        TaskBlock("B14_L50_ans", 2, "A_known", "L50_s1", "ttl_realistic", 50, 52060, False, False, p_ans, "session.TTL_SECONDS"),
        # ---- PRIORITY 3: Category C — Dependency complexity (depth 1, 3, 5, 10) ----
        TaskBlock("B15_depth1", 3, "C_depth", "depth1", "depth_chain", 12, 52101, True, False, "What is the exact integer value of m1.V1 now? Verify with supporting source evidence.", "m1.V1", dep_depth=1, max_turns=6, reserve_calls=12),
        TaskBlock("B16_depth3", 3, "C_depth", "depth3", "depth_chain", 12, 52103, True, False, "What is the exact integer value of m3.V3 now? Verify with supporting source evidence.", "m3.V3", dep_depth=3, max_turns=8, reserve_calls=15),
        TaskBlock("B17_depth5", 3, "C_depth", "depth5", "depth_chain", 12, 52105, True, False, "What is the exact integer value of m5.V5 now? Verify with supporting source evidence.", "m5.V5", dep_depth=5, max_turns=10, reserve_calls=18),
        TaskBlock("B18_depth10", 3, "C_depth", "depth10", "depth_chain", 12, 52110, True, False, "What is the exact integer value of m10.V10 now? Verify with supporting source evidence.", "m10.V10", dep_depth=10, max_turns=14, reserve_calls=22),
        # ---- PRIORITY 4: Category D — Repeated knowledge reuse & restart (200L realistic repo) ----
        TaskBlock("B19_rep_cold", 4, "D_repeat", "rep200", "ttl_realistic", 200, 52400, True, False, p_ev, "session.TTL_SECONDS", session_group="G_repeat_200"),
        TaskBlock("B20_rep_warm1", 4, "D_repeat", "rep200", "ttl_realistic", 200, 52400, True, False, p_ev, "session.TTL_SECONDS", session_group="G_repeat_200"),
        TaskBlock("B21_rep_warm2", 4, "D_repeat", "rep200", "ttl_realistic", 200, 52400, False, False, p_ans, "session.TTL_SECONDS", session_group="G_repeat_200"),
        TaskBlock("B22_rep_restart", 4, "D_repeat", "rep200", "ttl_realistic", 200, 52400, True, False, "After reopening the session, what is the exact integer value of session.TTL_SECONDS? Verify with current evidence.", "session.TTL_SECONDS", session_group="G_repeat_200", restart_before=True),
        # ---- PRIORITY 5: Category E — Selective revalidation (7 controlled edits + 1 unsupported) ----
        TaskBlock("B23_edit_relevant", 5, "E_revalidation", "rev_rel", "ttl_realistic", 200, 52501, True, False, p_ev, "session.TTL_SECONDS", pre_query_symbol="session.TTL_SECONDS", edit_op="relevant", pre_edit_value=1800),
        TaskBlock("B24_edit_unrelated", 5, "E_revalidation", "rev_unrel", "ttl_realistic", 200, 52502, True, False, p_ev, "session.TTL_SECONDS", pre_query_symbol="session.TTL_SECONDS", edit_op="unrelated", pre_edit_value=1800),
        TaskBlock("B25_edit_comment", 5, "E_revalidation", "rev_cmt", "ttl_realistic", 200, 52503, True, False, p_ev, "session.TTL_SECONDS", pre_query_symbol="session.TTL_SECONDS", edit_op="comment", pre_edit_value=1800),
        TaskBlock("B26_edit_equal_expr", 5, "E_revalidation", "rev_eq", "ttl_realistic", 200, 52504, True, False, p_ev, "session.TTL_SECONDS", pre_query_symbol="session.TTL_SECONDS", edit_op="equal_expr", pre_edit_value=1800),
        TaskBlock("B27_edit_import_switch", 5, "E_revalidation", "rev_imp", "ttl_realistic", 200, 52505, True, False, p_ev, "session.TTL_SECONDS", pre_query_symbol="session.TTL_SECONDS", edit_op="import_switch", pre_edit_value=1800),
        TaskBlock("B28_edit_delete", 5, "E_revalidation", "rev_del", "ttl_realistic", 200, 52506, True, False, p_ev, "session.TTL_SECONDS", pre_query_symbol="session.TTL_SECONDS", edit_op="delete", pre_edit_value=1800),
        TaskBlock("B29_edit_restore", 5, "E_revalidation", "rev_rst", "ttl_realistic", 200, 52507, True, False, p_ev, "session.TTL_SECONDS", pre_query_symbol="session.TTL_SECONDS", edit_op="restore", pre_edit_value=1800),
        TaskBlock("B30_unsupported_getenv", 5, "E_revalidation", "rev_unsup", "ttl_realistic", 200, 52508, True, False, p_ev, "session.TTL_SECONDS", pre_query_symbol="session.TTL_SECONDS", edit_op="getenv", supported=False, pre_edit_value=1800),
        # ---- PRIORITY 6: Category B — Blind natural-language discovery ----
        TaskBlock("B31_blind_200L", 6, "B_blind", "blind_200", "blind_timeout", 200, 52201, True, True, "What is the effective session timeout in seconds in this repository? Locate the relevant Python code and report the exact integer value with evidence.", None, max_turns=7, reserve_calls=18),
        TaskBlock("B32_blind_500L_edit", 6, "B_blind", "blind_500", "blind_retry", 500, 52301, True, True, "Which Python configuration controls the checkout retry delay in seconds, and what is its current exact integer value with evidence?", None, edit_op="blind_retry_edit", pre_edit_value=60, max_turns=7, reserve_calls=18),
        # ---- PRIORITY 7: Additional statistical repetitions (distinct target-position seeds) ----
        TaskBlock("B33_L200_ev_s2", 7, "F_evidence", "L200_s2", "ttl_realistic", 200, 52612, True, False, p_ev, "session.TTL_SECONDS"),
        TaskBlock("B34_L500_ev_s2", 7, "F_evidence", "L500_s2", "ttl_realistic", 500, 52622, True, False, p_ev, "session.TTL_SECONDS"),
        TaskBlock("B35_L1000_ev_s2", 7, "F_evidence", "L1000_s2", "ttl_realistic", 1000, 52632, True, False, p_ev, "session.TTL_SECONDS"),
        TaskBlock("B36_L2000_ev_s2", 7, "F_evidence", "L2000_s2", "ttl_realistic", 2000, 52642, True, False, p_ev, "session.TTL_SECONDS"),
        TaskBlock("B37_L200_ev_s3", 7, "F_evidence", "L200_s3", "ttl_realistic", 200, 52713, True, False, p_ev, "session.TTL_SECONDS"),
        TaskBlock("B38_L500_ev_s3", 7, "F_evidence", "L500_s3", "ttl_realistic", 500, 52723, True, False, p_ev, "session.TTL_SECONDS"),
        TaskBlock("B39_L1000_ev_s3", 7, "F_evidence", "L1000_s3", "ttl_realistic", 1000, 52733, True, False, p_ev, "session.TTL_SECONDS"),
        TaskBlock("B40_L2000_ev_s3", 7, "F_evidence", "L2000_s3", "ttl_realistic", 2000, 52743, True, False, p_ev, "session.TTL_SECONDS"),
    ]
    return blocks
