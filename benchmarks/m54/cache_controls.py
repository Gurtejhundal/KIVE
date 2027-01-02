"""Validated cache-state controls and counterbalanced scheduling for M5.4.

Never labels a model-worker or storage state as 'cold' or 'warm' without recorded,
independently checked reset/priming receipts. Unverified states are marked 'unclassified'.
"""

from __future__ import annotations

import hashlib
import random
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str | None:
    if not path.is_file():
        return None
    return sha256_bytes(path.read_bytes())


@dataclass
class WorkerStateReceipt:
    requested: str  # "cold_worker" | "warm_worker" | "mock_no_worker"
    isolated_worker_process: bool = False
    sacrificial_probe_passed: bool = False
    priming_prompt_sha256: str | None = None
    expected_priming_sha256: str | None = None
    priming_call_recorded: bool = False
    priming_tokens_in_setup_ledger: int = 0
    first_turn_cached_prompt_tokens: int | None = None
    load_duration_ms: float | None = None
    notes: list[str] = field(default_factory=list)

    def classify(self) -> str:
        if self.requested == "mock_no_worker":
            return "mock_no_worker"
        if self.requested == "cold_worker":
            ok = (
                self.isolated_worker_process
                and self.sacrificial_probe_passed
                and self.first_turn_cached_prompt_tokens == 0
                and self.load_duration_ms is not None
            )
            if ok:
                return "verified_cold_worker"
            if not self.isolated_worker_process:
                self.notes.append("missing_isolated_worker_process")
            if not self.sacrificial_probe_passed:
                self.notes.append("missing_sacrificial_probe")
            if self.first_turn_cached_prompt_tokens != 0:
                self.notes.append(f"nonzero_or_missing_first_turn_cache:{self.first_turn_cached_prompt_tokens}")
            if self.load_duration_ms is None:
                self.notes.append("missing_load_duration_ms")
            return "unclassified"
        if self.requested == "warm_worker":
            ok = (
                self.priming_call_recorded
                and self.priming_prompt_sha256 is not None
                and self.priming_prompt_sha256 == self.expected_priming_sha256
                and self.first_turn_cached_prompt_tokens is not None
                and self.first_turn_cached_prompt_tokens > 0
            )
            if ok:
                return "verified_warm_worker"
            if not self.priming_call_recorded:
                self.notes.append("missing_priming_call_in_ledger")
            if not self.priming_prompt_sha256 or self.priming_prompt_sha256 != self.expected_priming_sha256:
                self.notes.append("priming_prefix_sha_mismatch")
            if not (self.first_turn_cached_prompt_tokens and self.first_turn_cached_prompt_tokens > 0):
                self.notes.append(f"no_positive_first_turn_credit:{self.first_turn_cached_prompt_tokens}")
            return "unclassified"
        self.notes.append(f"unknown_requested_state:{self.requested}")
        return "unclassified"


@dataclass
class StorageStateReceipt:
    requested: str  # "cold_storage" | "warm_storage" | "no_storage"
    db_existed_before: bool = False
    db_sha256_before: str | None = None
    db_sha256_after: str | None = None
    process_restarted: bool = False
    observed_parses: int | None = None
    observed_reused_facts: int | None = None
    observed_reused_bindings: int | None = None
    observed_cache_hits: int | None = None
    notes: list[str] = field(default_factory=list)

    def classify(self) -> str:
        if self.requested == "no_storage":
            return "no_storage"
        if self.requested == "cold_storage":
            if not self.db_existed_before and (self.observed_reused_facts in (None, 0)) and (self.observed_reused_bindings in (None, 0)):
                return "verified_cold_storage"
            self.notes.append("db_existed_or_reuse_observed_in_cold_storage")
            return "unclassified"
        if self.requested == "warm_storage":
            hit_signal = any(
                (v is not None and v > 0)
                for v in (self.observed_reused_facts, self.observed_reused_bindings, self.observed_cache_hits)
            )
            if self.db_existed_before and hit_signal:
                return "verified_warm_storage"
            if not self.db_existed_before:
                self.notes.append("db_missing_before_warm_query")
            if not hit_signal:
                # Existence on disk alone never establishes a warm hit.
                self.notes.append("no_observed_reuse_or_hit_counter")
            return "unclassified"
        self.notes.append(f"unknown_requested_storage:{self.requested}")
        return "unclassified"


def compute_first_turn_kv_credit(cached_prompt_tokens: int | None, logical_prompt_tokens: int | None) -> dict[str, Any]:
    """Report raw first-turn KV credit separately without pretending addback equals cold inference."""
    if cached_prompt_tokens is None or logical_prompt_tokens is None:
        return {
            "first_turn_cached_tokens": None,
            "first_turn_logical_tokens": None,
            "first_turn_credit_fraction": None,
        }
    frac = (cached_prompt_tokens / logical_prompt_tokens) if logical_prompt_tokens > 0 else 0.0
    return {
        "first_turn_cached_tokens": cached_prompt_tokens,
        "first_turn_logical_tokens": logical_prompt_tokens,
        "first_turn_credit_fraction": round(frac, 6),
    }


def generate_counterbalanced_schedule(
    arms: list[str],
    seeds: list[int],
    cache_cells: list[str],
    schedule_seed: int = 5402027,
) -> list[dict[str, Any]]:
    """Generate a Latin-square / cyclic counterbalanced arm order across seeds within each cache cell."""
    if not arms or not seeds or not cache_cells:
        raise ValueError("arms, seeds, and cache_cells must be non-empty")
    rng = random.Random(schedule_seed)
    blocks: list[dict[str, Any]] = []
    n = len(arms)
    for cell in cache_cells:
        cell_blocks: list[dict[str, Any]] = []
        for idx, seed in enumerate(seeds):
            shift = idx % n
            rotated = arms[shift:] + arms[:shift]
            cell_blocks.append(
                {
                    "cache_cell": cell,
                    "seed": seed,
                    "arm_order": rotated,
                    "rotation_shift": shift,
                }
            )
        rng.shuffle(cell_blocks)
        blocks.extend(cell_blocks)
    # Shuffle block order across cells while recording deterministic schedule_seed
    rng.shuffle(blocks)
    return blocks
