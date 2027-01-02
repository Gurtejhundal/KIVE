"""Compare complete histories paired by size and seed, never independent query rows."""
import argparse
import json
import random
import statistics
from collections import defaultdict
from pathlib import Path
from runs import sha, write
from attribution import ARMS, schedule


def contrast(group):
    n = len(group)
    rng = random.Random(531)
    draws = sorted(statistics.mean(rng.choices(group, k=n)) for _ in range(10000))
    return dict(histories=n, paired_deltas_ms=group, mean_ms=statistics.mean(group),
                percentile95_ms=[draws[250], draws[9750]] if n > 1 else None)


def compare(rows, config):
    expected = {(size, seed, arm, step) for size in config["lines"] for seed in config["seeds"]
                for arm in ARMS for step in range(len(schedule(seed)))}
    totals = defaultdict(int)
    contracts = {}
    for r in rows:
        size, seed, arm, step = (r[k] for k in ("lines","seed","arm","step"))
        key = size, seed, arm, step
        if key not in expected or not r["correct"] or schedule(seed)[step][0] != r["phase"]:
            raise ValueError("Duplicate, unexpected or incorrect outcome. Withhold performance conclusion.")
        expected.remove(key)
        if arm in "CDEF":
            k = size, seed, step
            payload = r["status"], r["value"], r["model_facing_bytes"]
            if contracts.setdefault(k, payload) != payload:
                raise ValueError("unequal result contracts")
        totals[size, seed, arm] += r["engine_ns"]
    if expected:
        raise ValueError("missing observations")
    return {str(size): {arm+"-C": contrast([(totals[size, seed, arm] - totals[size, seed, "C"])/1e6
                                            for seed in config["seeds"]]) for arm in "BDEF"}
            for size in config["lines"]}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("folder", type=Path)
    folder = p.parse_args().folder
    raw = folder/"rows.jsonl"
    run = json.loads((folder/"run.json").read_bytes())
    results = compare([json.loads(line) for line in raw.read_bytes().splitlines()], run["config"])
    write(folder/"paired.json", dict(source_sha256=sha(raw), run_id=run["run_id"], results=results,
          unit="12-step engine total, ms. Negative means faster than C. 10,000 cluster draws, seed 531."))
    for size, pairs in results.items():
        for name, cell in pairs.items():
            print(size, name, round(cell["mean_ms"],2), cell["percentile95_ms"])


if __name__ == "__main__":
    main()
