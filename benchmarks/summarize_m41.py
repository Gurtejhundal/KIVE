"""Calculate selection quality only after all measured replies have been collected."""
import csv
import json
import math
from collections import defaultdict
from pathlib import Path
from statistics import median
import sys

ARMS = ("fresh","persistent","auto")
COUNTERS = ("files_read source_bytes scans metadata hashes hashed_bytes parses arithmetic "
            "revalidated sql_selects sql_row_changes evaluated_facts reused_facts retries "
            "lookups hits misses invalidated binding_visits validation_reads").split()


def summarize(triples):
    n = len(triples)
    def times(seq):
        values = sorted(int(r["wall_ns"])/1e6 for r in seq)
        return dict(median=median(values),p95=values[math.ceil(.95*n)-1],
                    p99=values[math.ceil(.99*n)-1] if n>=100 else None,
                    total=sum(values))

    out = {"n":n}
    for arm in (*ARMS, "oracle"):
        rows = [t[arm] for t in triples]
        valid = sum(r["status"]=="verified" for r in rows)
        out[arm] = dict(**times(rows),verified=valid,unknown=n-valid,
                        max_kib=max((int(r["peak_kib"]) for r in rows if r["peak_kib"]),default=None),
                        cpu_ms=sum(float(r["cpu_ms"]) for r in rows) if rows[0]["cpu_ms"] else None,
                        **{k:sum(int(r[k]) for r in rows) for k in COUNTERS})
    auto = [t["auto"] for t in triples]
    slow = sum(t["auto"]["selected"]!=t["oracle"]["arm"] for t in triples)
    actual, best = out["auto"],out["oracle"]
    pick = sum(int(t[t["auto"]["selected"]]["wall_ns"])/1e6 for t in triples)
    overhead = [int(r["selection_ns"])+int(r["update_ns"]) for r in auto]
    switches = opportunities = 0
    prev = {}
    for row in auto:
        key = (row["case"],row["scope"],row["seed"])
        if key in prev:
            opportunities+=1
            switches+=prev[key]!=row["selected"]
        prev[key] = row["selected"]
    out.update(
        fresh_choices=sum(r["selected"]=="fresh" for r in auto),
        persistent_choices=sum(r["selected"]=="persistent" for r in auto),
        fallbacks=sum(bool(r["fallback"]) for r in auto),
        switches=switches, possible_switches=opportunities, slower_choices=slow,
        accuracy=100*(n-slow)/n, selection_us=median(int(r["selection_ns"]) for r in auto)/1000,
        overhead_us=median(overhead)/1000,
        overhead_pct=100*sum(overhead)/1e6/actual["total"],
        overhead_under_5=sum(x < .05*int(r["wall_ns"]) for x,r in zip(overhead,auto)),
        choice_regret_pct=100*(pick/best["total"]-1),
        actual_regret_pct=100*(actual["total"]/best["total"]-1),
        median_gap_pct=100*(actual["median"]/min(out[a]["median"] for a in ARMS[:2])-1),
        first_10_ms={a:sum(int(t[a]["wall_ns"])/1e6 for t in triples[:10]) for a in ARMS},
    )
    return out


def main(folder):
    pairs = defaultdict(dict)
    with (folder/"raw.csv").open(newline="",encoding="utf8") as f:
        for r in csv.DictReader(f):
            key = tuple(r[k] for k in ["scope","case","seed","step"])
            assert r["arm"] not in pairs[key]
            pairs[key][r["arm"]]=r
    groups = defaultdict(list)
    for (scope,case,seed,_),t in pairs.items():
        assert set(t)==set(ARMS)
        assert len({(r["value"],r["symbol"],r["status"]) for r in t.values()})==1
        assert sorted(r["order"] for r in t.values())==["0","1","2"]
        t["oracle"]=min((t[a] for a in ARMS[:2]),key=lambda r:int(r["wall_ns"]))
        groups[f"{scope}/{case}"].append(t)
        if case.startswith("hold_"):
            groups["heldout"].append(t)
            groups[f"heldout/{case}/{seed}"].append(t)
        if not case.startswith("warmup") and not case.endswith(("_seed","_cold","_index")):
            groups["combined"].append(t)
    report = {k:summarize(v) for k,v in groups.items()}
    (folder/"summary.json").write_text(json.dumps(report,indent=1,sort_keys=True)+"\n")
    for k in ("heldout","combined"):
        if k in report:
            print(k,{key:round(v,4) for key,v in report[k].items() if isinstance(v,(int,float))})


if __name__ == "__main__":
    main(Path(sys.argv[1]))
