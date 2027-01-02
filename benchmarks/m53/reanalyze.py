"""Reclassify the immutable M5.3 archive without imputing missing observations."""
import itertools
import json
import statistics
from runs import ROOT, arguments, new_run, sha, write

SOURCE = ROOT/"docs/benchmarks/m5.3/data/ollama/results.jsonl"
NATIVE, COMPACT = "B_native_opt_nodigest", "E_kive_compact"


def compare(rows):
    paired = {}
    for r in rows:
        if r["suite"] == "continuity_200L" and r["arm"] in (NATIVE, COMPACT):
            d = paired.setdefault(r["block_id"], {})
            if r["arm"] in d:
                raise ValueError("duplicate observation")
            d[r["arm"]] = r
    if len(paired) != 5 or any(len(d) != 2 for d in paired.values()):
        raise ValueError("missing continuity pair")
    vals = {}
    for arm in (NATIVE, COMPACT):
        sample = [paired[k][arm] for k in sorted(paired)]
        vals[arm] = {k: [r[k] for r in sample] for k in ("prompt_tokens", "uncached_prompt_tokens", "e2e_ms")}
        first = [r["trace"][0]["prompt_eval_cached_count"] for r in sample]
        vals[arm]["first_credit"] = first
        vals[arm]["addback_sensitivity"] = [x+y for x, y in zip(vals[arm]["uncached_prompt_tokens"], first)]
    estimates = {}
    for key in vals[NATIVE]:
        a, b = vals[NATIVE][key], vals[COMPACT][key]
        line = {NATIVE: statistics.mean(a), COMPACT: statistics.mean(b)}
        if key != "first_credit":
            def reduction(ix):
                return 100*(1-sum(b[i] for i in ix)/sum(a[i] for i in ix))
            boot = sorted(reduction(ix) for ix in itertools.product(range(5), repeat=5))
            line["reduction_pct"] = reduction(range(5))
            line["paired_percentile_95"] = [boot[int(p*len(boot))] for p in (.025, .975)]
        estimates[key] = line
    return estimates


def classify(rows):
    previous = {}
    for r in rows:
        if r["suite"] == "repeat_session" and r["step_label"] == "warm":
            previous[r["block_id"], r["arm"]] = r["final_value"]
    result = []
    for i, r in enumerate(rows, 1):
        bad_route = (r["suite"] == "dep_depth" and r["dep_depth"] == 1 and r["arm"] == NATIVE
                     and any(t["raw_choice"]["arg"] == "settings.MINUTES" for t in r["trace"]))
        edited = r["suite"] == "repeat_session" and r["step_label"] in ("edit_45", "restart")
        prior = previous[r["block_id"], r["arm"]] if edited else None
        observed = r["final_value"]
        answered = bool(r["answered"] and type(observed) is int)
        result.append(dict(line=i, block=r["block_id"], arm=r["arm"], step=r["step_label"],
                           original_stale=r["stale_reuse"], exclude_bad_route=bad_route,
                           post_edit=edited, numeric_answer=answered,
                           stale_final=(prior == observed != r["expected_value"]) if edited and answered else None,
                           correct_final=bool(r["answered"] and observed == r["expected_value"]) if not bad_route else None,
                           evidence_correct=None, stale_evidence=None))
    return result


def main():
    args = arguments(__doc__).parse_args()
    origin = dict(source=SOURCE.relative_to(ROOT).as_posix(), sha256=sha(SOURCE),
                  original_base="e6105ab82733374652b9f99e58aff403e57ae941", model_calls=0)
    out = new_run("historical-regrade", origin, args.out, binary=None)
    rows = [json.loads(line) for line in SOURCE.read_bytes().splitlines()]
    changes = classify(rows)
    with (out/"classification.jsonl").open("x", encoding="utf8") as sink:
        for item in changes:
            sink.write(json.dumps(item)+"\n")
    result = dict(**origin, continuity=compare(rows), rows=len(rows),
                  original_flags=sum(c["original_stale"] for c in changes),
                  quarantined=[c["line"] for c in changes if c["exclude_bad_route"]],
                  wrong_unedited_depth=[c["line"] for c in changes if c["original_stale"]
                                        and not c["post_edit"] and not c["exclude_bad_route"]],
                  post_edit=sum(c["post_edit"] for c in changes),
                  eligible=sum(c["stale_final"] is not None for c in changes),
                  stale_final=sum(c["stale_final"] is True for c in changes),
                  autonomous_loops=sum(r["loop_failure"] for r in rows if r["experiment_kind"] == "autonomous"),
                  limitations="No historical tool bodies. Addback is arithmetic only. Five pairs share one fixture.")
    write(out/"summary.json", result)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
