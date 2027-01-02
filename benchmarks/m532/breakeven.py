"""M5.3.2 zero-LLM break-even sweep across fresh, persistent, memory, tiered, and auto."""
from __future__ import annotations

import json
import os
import platform
import random
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "benchmarks" / n) for n in ("m52", "m5", "m53")]
from stdio_client import KiveMcpSession
from workloads import gen_realistic_ttl_repo, replace_target_line
from grading import proof

BINARY = ROOT / "target" / "release" / ("kive-mcp.exe" if os.name == "nt" else "kive-mcp")
STRATEGIES = ["fresh", "persistent", "memory", "tiered", "auto"]
SYMBOL = "session.TTL_SECONDS"


def p95(xs: list[float]) -> float:
    s = sorted(xs)
    idx = min(len(s) - 1, max(0, int(0.95 * (len(s) - 1) + 0.9999)))
    return s[idx]


def make_chain(depth: int, base: int = 3) -> tuple[dict[str, bytes], str, int]:
    files = {"m0.py": f"V0 = {base}\n".encode()}
    val = base
    for i in range(1, depth + 1):
        files[f"m{i}.py"] = f"from m{i-1} import V{i-1}\nV{i} = V{i-1} * 2 + {i}\n".encode()
        val = val * 2 + i
    return files, f"m{depth}.V{depth}", val


def run_seq(
    strategy: str,
    files_init: dict[str, bytes],
    symbol: str,
    steps: list[tuple[str, dict[str, bytes] | None, list[str], int | None, bool]],
    order_idx: int,
) -> dict:
    """Execute one step sequence against a fresh workspace copy.
    Each step: (label, write_files_or_none, unlink_files, expected_val_or_none, restart_before).
    """
    with tempfile.TemporaryDirectory(dir=ROOT / "target") as td:
        folder = Path(td)
        src = folder / "src"
        src.mkdir()
        db = folder / "cache.sqlite"
        for name, data in files_init.items():
            (src / name).write_bytes(data)

        def open_client() -> KiveMcpSession:
            args = ["--root", str(src), "--scoped", "--metrics", "--strategy", strategy, "--max-bytes", "65536"]
            if strategy in ("persistent", "tiered", "auto"):
                args.extend(["--db", str(db)])
            return KiveMcpSession(BINARY, args)

        client = open_client()
        lat_us: list[float] = []
        reads = parses = evaluated = reused = revalidated = hits = misses = 0
        correct = verified = unknown = stale = 0
        selected_counts: dict[str, int] = {}
        try:
            for idx, (label, patch, unlinks, exp_val, restart) in enumerate(steps):
                if restart and idx > 0:
                    client.close()
                    client = open_client()
                if patch:
                    for name, data in patch.items():
                        (src / name).write_bytes(data)
                for name in unlinks:
                    p = src / name
                    if p.exists():
                        p.unlink()
                body, _, _, _ = client.call_tool("inspect_fact", {"symbol": symbol})
                st = body["diagnostics"]["stats"]
                ex = st["execution"]
                io = st["io"]
                lat_us.append(ex["engine_ns"] / 1000.0)
                reads += st["files_read"]
                parses += st["parses"]
                evaluated += st["evaluated_facts"]
                reused += st["reused_facts"]
                revalidated += io["revalidated"]
                hits += io["hits"]
                misses += io["misses"]
                sel = ex["selected"]
                selected_counts[sel] = selected_counts.get(sel, 0) + 1
                status = body["status"]
                if exp_val is None:
                    ok = status == "unknown" and "value" not in body
                    unknown += int(status == "unknown")
                else:
                    ok = status == "verified" and body.get("value") == exp_val
                    verified += int(status == "verified")
                    if status == "verified" and body.get("value") != exp_val:
                        stale += 1
                correct += int(ok)
        finally:
            client.close()

        db_bytes = db.stat().st_size if db.is_file() else 0
        total_ms = sum(lat_us) / 1000.0
        return {
            "strategy": strategy,
            "order": order_idx,
            "steps": len(steps),
            "total_ms": round(total_ms, 3),
            "median_ms": round(statistics.median(lat_us) / 1000.0, 3),
            "p95_ms": round(p95(lat_us) / 1000.0, 3),
            "db_bytes": db_bytes,
            "reads": reads,
            "parses": parses,
            "evaluated": evaluated,
            "reused": reused,
            "revalidated": revalidated,
            "l2_hits": hits,
            "l2_misses": misses,
            "correct": correct,
            "verified": verified,
            "unknown": unknown,
            "stale": stale,
            "selected": selected_counts,
        }


def sweep_size_repeats(out_rows: list[dict], seed: int = 532001) -> None:
    """In-process repeat break-even across file sizes (10..2000L) and repeat counts."""
    sizes = [10, 50, 100, 200, 500, 1000, 1200, 2000]
    repeats = [1, 2, 5, 10, 25]
    rng = random.Random(seed)
    for lines in sizes:
        files = gen_realistic_ttl_repo(lines, seed + lines, "30", 30)[0]
        for reps in repeats:
            order = rng.sample(STRATEGIES, len(STRATEGIES))
            steps = [("cold" if i == 0 else "repeat", None, [], 1800, False) for i in range(reps)]
            for idx, strat in enumerate(order):
                r = run_seq(strat, files, SYMBOL, steps, idx)
                r.update(experiment="size_x_repeats", lines=lines, repeats=reps, depth=1)
                out_rows.append(r)


def sweep_cross_process_restart(out_rows: list[dict], seed: int = 532101) -> None:
    """Cross-process restart break-even (every query restarts kive-mcp on retained DB)."""
    rng = random.Random(seed)
    for lines in [100, 200, 500, 1200, 2000]:
        files = gen_realistic_ttl_repo(lines, seed + lines, "30", 30)[0]
        for restarts in [2, 5, 10]:
            order = rng.sample(STRATEGIES, len(STRATEGIES))
            steps = [("cold" if i == 0 else "restart", None, [], 1800, i > 0) for i in range(restarts)]
            for idx, strat in enumerate(order):
                r = run_seq(strat, files, SYMBOL, steps, idx)
                r.update(experiment="cross_process_restarts", lines=lines, restarts=restarts, depth=1)
                out_rows.append(r)


def sweep_edit_frequency(out_rows: list[dict], seed: int = 532201) -> None:
    """20-query stream varying relevant edit rate (0%, 10%, 50%, 100%) on 200L and 1200L."""
    rng = random.Random(seed)
    for lines in [200, 1200]:
        base_files = gen_realistic_ttl_repo(lines, seed + lines, "30", 30)[0]
        for rate_pct in [0, 10, 50, 100]:
            local_rng = random.Random(seed + lines + rate_pct)
            steps = []
            cur_min = 30
            for i in range(20):
                if i == 0:
                    steps.append(("cold", None, [], cur_min * 60, False))
                elif rate_pct == 100 or (rate_pct > 0 and local_rng.randrange(100) < rate_pct):
                    cur_min = 30 + ((i % 7) + 1) * 3
                    new_s = replace_target_line(base_files["settings.py"], "MINUTES =", f"MINUTES = {cur_min}\n")
                    steps.append(("edit", {"settings.py": new_s}, [], cur_min * 60, False))
                else:
                    steps.append(("repeat", None, [], cur_min * 60, False))
            order = rng.sample(STRATEGIES, len(STRATEGIES))
            for idx, strat in enumerate(order):
                r = run_seq(strat, base_files, SYMBOL, steps, idx)
                r.update(experiment="edit_frequency", lines=lines, edit_rate_pct=rate_pct, depth=1)
                out_rows.append(r)


def sweep_depths(out_rows: list[dict], seed: int = 532301) -> None:
    """Dependency depths 1, 3, 5, 10 over a 10-step mixed lifecycle."""
    rng = random.Random(seed)
    for depth in [1, 3, 5, 10]:
        files, sym, val0 = make_chain(depth, 3)
        f_chg = {**files, "m0.py": b"V0 = 5\n"}
        _, _, val_chg = make_chain(depth, 5)
        f_eq = {**files, "m0.py": b"V0 = 2 + 3\n"}
        steps = [
            ("cold", None, [], val0, False),
            ("repeat", None, [], val0, False),
            ("restart", None, [], val0, True),
            ("unrelated", {"unrelated.py": b"U = 123\n"}, [], val0, False),
            ("edit", {"m0.py": f_chg["m0.py"]}, [], val_chg, False),
            ("equal_value", {"m0.py": f_eq["m0.py"]}, [], val_chg, False),
            ("delete", None, ["m0.py"], None, False),
            ("restore", {"m0.py": files["m0.py"]}, [], val0, False),
            ("restart_after_restore", None, [], val0, True),
            ("repeat_end", None, [], val0, False),
        ]
        order = rng.sample(STRATEGIES, len(STRATEGIES))
        for idx, strat in enumerate(order):
            r = run_seq(strat, files, sym, steps, idx)
            r.update(experiment="dep_depth_lifecycle", lines=depth + 1, depth=depth)
            out_rows.append(r)


def main() -> None:
    out_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "target" / "m532" / "breakeven"
    out_dir.mkdir(parents=True, exist_ok=True)
    rows: list[dict] = []
    t0 = time.perf_counter()
    sweep_size_repeats(rows)
    sweep_cross_process_restart(rows)
    sweep_edit_frequency(rows)
    sweep_depths(rows)
    elapsed = time.perf_counter() - t0
    meta = {
        "milestone": "M5.3.2",
        "platform": platform.platform(),
        "binary": "target/release/kive-mcp.exe",
        "row_count": len(rows),
        "elapsed_sec": round(elapsed, 2),
        "stale_total": sum(r["stale"] for r in rows),
        "all_correct": all(r["correct"] == r["steps"] for r in rows),
    }
    (out_dir / "meta.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    with (out_dir / "rows.jsonl").open("w", encoding="utf-8", newline="\n") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")
    print(json.dumps(meta, indent=2))
    if not meta["all_correct"] or meta["stale_total"] != 0:
        raise SystemExit("CORRECTNESS OR STALE FAILURE DETECTED")


if __name__ == "__main__":
    main()
