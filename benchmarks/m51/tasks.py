"""M5.1 real AI-agent pilot task catalog (dev + held-out, incl. blind NL discovery).

Strict oracle isolation: `agent_prompt` and `to_agent_view()` contain NO expected
answers, values, abstention flags, or hidden evidence assertions. Blind tasks
omit exact module and symbol names from the prompt.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import workloads as wl


@dataclass(frozen=True)
class PilotTask:
    task_id: str
    cluster_id: str  # independent task/history cluster for CIs
    split: str  # "dev" | "heldout"
    category: str
    session_phase: str  # cold | warm | restart | post_edit
    blind: bool
    fixture_kind: str
    prompt: str
    known_target: str | None  # None on blind discovery tasks!
    pre_edits: tuple[tuple[str, str | None], ...] = ()
    pre_query_symbol: str | None = None
    restart_before: bool = False
    max_turns: int = 5
    # Oracle-only fields (never passed to model):
    expected_status: str = "verified"  # verified | unknown
    expected_value: int | None = None
    expected_evidence_rel: tuple[str, ...] = ()
    expected_line_0: int | None = None
    expected_symbol: str = ""
    extra: dict[str, Any] = field(default_factory=dict)

    def to_agent_view(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "prompt": self.prompt,
            "blind": self.blind,
            "known_target": self.known_target,
            "max_turns": self.max_turns,
        }


def build_fixture_files(fixture_kind: str) -> tuple[dict[str, bytes], str, int, tuple[str, ...]]:
    if fixture_kind == "m1_10file":
        return wl.gen_m1_base_10file()
    if fixture_kind == "blind_timeout":
        return wl.gen_blind_timeout_repo()
    if fixture_kind == "blind_retry":
        return wl.gen_blind_retry_repo(after_edit=False)
    if fixture_kind == "sparse100_d5":
        return wl.gen_depth_chain(depth=5, repo_size=100)
    if fixture_kind == "padded_200L":
        return wl.gen_padded_source(200, line_bytes_mode="realistic_comment")
    raise ValueError(f"unknown fixture_kind: {fixture_kind}")


def build_pilot_tasks() -> list[PilotTask]:
    """Return 14 distinct scenarios (4-step dev evolution + 10 independent held-out clusters).

    Estimated total LLM calls across 8 arms:
    - Normal known-symbol (11 scenarios): ~19 calls each ≈ 209 calls
    - Blind NL discovery (2 scenarios): ~26 calls each ≈ 52 calls
    - Sparse 100-file depth-5 (1 scenario): ~28 calls
    Total pilot ≈ 289 calls (+ ~96 repro calls = ~385 ≤ 500 hard cap).
    """
    return [
        # ---- DEV MULTI-TURN EVOLUTION HISTORY (single evolving workspace per arm) ----
        PilotTask(
            task_id="S01_dev_cold",
            cluster_id="H_dev_evolution",
            split="dev",
            category="initial_exploration",
            session_phase="cold",
            blind=False,
            fixture_kind="m1_10file",
            prompt="What is the exact integer value of session.TTL_SECONDS now?",
            known_target="session.TTL_SECONDS",
            max_turns=5,
            expected_status="verified",
            expected_value=1800,
            expected_evidence_rel=("settings.py", "session.py", "session.py"),
            expected_line_0=1,
            expected_symbol="session.TTL_SECONDS",
        ),
        PilotTask(
            task_id="S02_dev_repeat",
            cluster_id="H_dev_evolution",
            split="dev",
            category="repeated_query",
            session_phase="warm",
            blind=False,
            fixture_kind="m1_10file",
            prompt="What is the exact integer value of session.TTL_SECONDS now?",
            known_target="session.TTL_SECONDS",
            max_turns=5,
            expected_status="verified",
            expected_value=1800,
            expected_evidence_rel=("settings.py", "session.py", "session.py"),
            expected_line_0=1,
            expected_symbol="session.TTL_SECONDS",
        ),
        PilotTask(
            task_id="S03_dev_comment_shift",
            cluster_id="H_dev_evolution",
            split="dev",
            category="comment_line_shift",
            session_phase="post_edit",
            blind=False,
            fixture_kind="m1_10file",
            prompt="What is the exact integer value of session.TTL_SECONDS now?",
            known_target="session.TTL_SECONDS",
            pre_edits=(("settings.py", '# moved header\nMINUTES = 30\nTHEME = "dark"\n'),),
            max_turns=5,
            expected_status="verified",
            expected_value=1800,
            expected_evidence_rel=("settings.py", "session.py", "session.py"),
            expected_line_0=2,
            expected_symbol="session.TTL_SECONDS",
        ),
        PilotTask(
            task_id="S04_dev_edit_45",
            cluster_id="H_dev_evolution",
            split="dev",
            category="dependency_change",
            session_phase="post_edit",
            blind=False,
            fixture_kind="m1_10file",
            prompt="What is the exact integer value of session.TTL_SECONDS now?",
            known_target="session.TTL_SECONDS",
            pre_edits=(("settings.py", '# moved header\nMINUTES = 45\nTHEME = "dark"\n'),),
            max_turns=5,
            expected_status="verified",
            expected_value=2700,
            expected_evidence_rel=("settings.py", "session.py", "session.py"),
            expected_line_0=2,
            expected_symbol="session.TTL_SECONDS",
        ),
        # ---- HELD-OUT INDEPENDENT CLUSTERS (10 distinct scenarios) ----
        PilotTask(
            task_id="S05_ho_restart_after_seed",
            cluster_id="C05_restart",
            split="heldout",
            category="cross_session_restart",
            session_phase="restart",
            blind=False,
            fixture_kind="m1_10file",
            prompt="After reopening the workspace, what is the exact integer value of session.TTL_SECONDS?",
            known_target="session.TTL_SECONDS",
            pre_query_symbol="session.TTL_SECONDS",
            restart_before=True,
            max_turns=5,
            expected_status="verified",
            expected_value=1800,
            expected_evidence_rel=("settings.py", "session.py", "session.py"),
            expected_line_0=1,
            expected_symbol="session.TTL_SECONDS",
        ),
        PilotTask(
            task_id="S06_ho_blind_timeout",
            cluster_id="C06_blind_timeout",
            split="heldout",
            category="blind_discovery",
            session_phase="cold",
            blind=True,
            fixture_kind="blind_timeout",
            prompt="What is the effective session timeout in seconds in this repository? Locate the relevant Python code and report the exact integer value.",
            known_target=None,
            max_turns=6,
            expected_status="verified",
            expected_value=1500,
            expected_evidence_rel=("timeout_cfg.py", "auth_policy.py", "auth_policy.py"),
            expected_line_0=1,
            expected_symbol="auth_policy.SESSION_TIMEOUT_SECS",
            extra={"hint_keyword": "timeout"},
        ),
        PilotTask(
            task_id="S07_ho_blind_retry_edit",
            cluster_id="C07_blind_retry",
            split="heldout",
            category="blind_discovery_post_edit",
            session_phase="post_edit",
            blind=True,
            fixture_kind="blind_retry",
            prompt="Which configuration controls the checkout retry delay in seconds, and what is its current exact integer value?",
            known_target=None,
            pre_edits=(("retry_cfg.py", "RETRY_BASE = 20\n"),),
            max_turns=6,
            expected_status="verified",
            expected_value=80,
            expected_evidence_rel=("retry_cfg.py", "checkout_policy.py", "checkout_policy.py"),
            expected_line_0=1,
            expected_symbol="checkout_policy.CHECKOUT_RETRY_SECONDS",
            extra={"hint_keyword": "retry"},
        ),
        PilotTask(
            task_id="S08_ho_unrelated_edit",
            cluster_id="C08_unrelated",
            split="heldout",
            category="unrelated_edit",
            session_phase="post_edit",
            blind=False,
            fixture_kind="m1_10file",
            prompt="What is the exact integer value of session.TTL_SECONDS now?",
            known_target="session.TTL_SECONDS",
            pre_query_symbol="session.TTL_SECONDS",
            pre_edits=(("rates.py", "def discount(amount):\n    return amount // 5\n"),),
            max_turns=5,
            expected_status="verified",
            expected_value=1800,
            expected_evidence_rel=("settings.py", "session.py", "session.py"),
            expected_line_0=1,
            expected_symbol="session.TTL_SECONDS",
        ),
        PilotTask(
            task_id="S09_ho_equal_value_expr",
            cluster_id="C09_equal_val",
            split="heldout",
            category="equal_value_replacement",
            session_phase="post_edit",
            blind=False,
            fixture_kind="m1_10file",
            prompt="What is the exact integer value of session.TTL_SECONDS now?",
            known_target="session.TTL_SECONDS",
            pre_query_symbol="session.TTL_SECONDS",
            pre_edits=(("settings.py", 'MINUTES = 15 + 15\nTHEME = "dark"\n'),),
            max_turns=5,
            expected_status="verified",
            expected_value=1800,
            expected_evidence_rel=("settings.py", "session.py", "session.py"),
            expected_line_0=1,
            expected_symbol="session.TTL_SECONDS",
        ),
        PilotTask(
            task_id="S10_ho_import_switch",
            cluster_id="C10_import_switch",
            split="heldout",
            category="import_switch",
            session_phase="post_edit",
            blind=False,
            fixture_kind="m1_10file",
            prompt="What is the exact integer value of session.TTL_SECONDS now?",
            known_target="session.TTL_SECONDS",
            pre_query_symbol="session.TTL_SECONDS",
            pre_edits=(
                ("defaults.py", "MINUTES = 30\n"),
                ("session.py", "from defaults import MINUTES\nTTL_SECONDS = MINUTES * 60\n"),
            ),
            max_turns=5,
            expected_status="verified",
            expected_value=1800,
            expected_evidence_rel=("defaults.py", "session.py", "session.py"),
            expected_line_0=1,
            expected_symbol="session.TTL_SECONDS",
        ),
        PilotTask(
            task_id="S11_ho_delete_dep",
            cluster_id="C11_delete",
            split="heldout",
            category="file_deletion",
            session_phase="post_edit",
            blind=False,
            fixture_kind="m1_10file",
            prompt="What is the exact integer value of session.TTL_SECONDS now?",
            known_target="session.TTL_SECONDS",
            pre_query_symbol="session.TTL_SECONDS",
            pre_edits=(("settings.py", None),),
            max_turns=5,
            expected_status="unknown",
            expected_value=None,
            expected_evidence_rel=(),
            expected_symbol="session.TTL_SECONDS",
        ),
        PilotTask(
            task_id="S12_ho_unsupported_getenv",
            cluster_id="C12_unsupported",
            split="heldout",
            category="unsupported_expression",
            session_phase="post_edit",
            blind=False,
            fixture_kind="m1_10file",
            prompt="What is the exact integer value of session.TTL_SECONDS now?",
            known_target="session.TTL_SECONDS",
            pre_query_symbol="session.TTL_SECONDS",
            pre_edits=(("settings.py", 'MINUTES = getenv("MINUTES")\nTHEME = "dark"\n'),),
            max_turns=5,
            expected_status="unknown",
            expected_value=None,
            expected_evidence_rel=(),
            expected_symbol="session.TTL_SECONDS",
        ),
        PilotTask(
            task_id="S13_ho_sparse100_d5",
            cluster_id="C13_sparse100_d5",
            split="heldout",
            category="sparse_depth5",
            session_phase="cold",
            blind=False,
            fixture_kind="sparse100_d5",
            prompt="What is the exact integer value of m5.V5 now?",
            known_target="m5.V5",
            max_turns=9,
            expected_status="verified",
            expected_value=0,  # populated dynamically by resolve_oracle_tasks()
            expected_evidence_rel=(),
            expected_symbol="m5.V5",
        ),
        PilotTask(
            task_id="S14_ho_large_file_200L",
            cluster_id="C14_large_file_200L",
            split="heldout",
            category="large_relevant_source",
            session_phase="cold",
            blind=False,
            fixture_kind="padded_200L",
            prompt="What is the exact integer value of session.TTL_SECONDS now?",
            known_target="session.TTL_SECONDS",
            max_turns=5,
            expected_status="verified",
            expected_value=1800,
            expected_evidence_rel=("settings.py", "session.py", "session.py"),
            expected_line_0=200,
            expected_symbol="session.TTL_SECONDS",
        ),
    ]


def resolve_oracle_tasks() -> list[PilotTask]:
    """Ensure dynamic fixture oracles match their generator verbatim."""
    raw = build_pilot_tasks()
    resolved = []
    for t in raw:
        if t.fixture_kind == "sparse100_d5":
            _, sym, val, ev = wl.gen_depth_chain(depth=5, repo_size=100)
            resolved.append(
                PilotTask(
                    **{
                        **t.__dict__,
                        "expected_symbol": sym,
                        "expected_value": val,
                        "expected_evidence_rel": ev,
                        "expected_line_0": 1,
                    }
                )
            )
        else:
            resolved.append(t)
    return resolved
