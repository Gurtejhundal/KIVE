"""M5.3.1 six-arm offline attribution. No inference, target imports or token estimates."""
import json
import random
import statistics
import sys
import tempfile
import time
from pathlib import Path

from runs import BINARY, ROOT, arguments, new_run, write
from grading import identical, native_grade, proof, render, stale_signals

sys.path[:0] = [str(ROOT / "benchmarks" / n) for n in ("m52", "m5")]
from runner import NativeWorkspace
from stdio_client import KiveMcpSession
from workloads import gen_realistic_ttl_repo, replace_target_line

ARMS = {"A": ("native", "source"), "B": ("fresh", "full"), "C": ("fresh", "compact"),
        "D": ("persistent", "compact"), "E": ("memory", "compact"), "F": ("tiered", "compact")}
SYMBOL = "session.TTL_SECONDS"
SEEDS = [531711, 531713, 531719, 531721, 531731, 531739]


def schedule(seed):
    v = random.Random(seed).randint(11, 80)
    return [("initial", v), ("repeat", v), ("repeat_again", v), ("restart", v),
            ("unrelated", v), ("change", v+3), ("equal", v+3), ("delete", None),
            ("restore", v+7), ("restart_after_edit", v+7), ("repeat_restored", v+7),
            ("independent_workspace", v+7)]


def fixtures(seed, lines, label, minutes):
    base = minutes if minutes is not None else 30
    files = gen_realistic_ttl_repo(lines, seed, str(base), base)[0]
    if label == "equal":
        files["settings.py"] = replace_target_line(files["settings.py"], "MINUTES =", f"MINUTES = {base-1} + 1\n")
    if minutes is None:
        del files["settings.py"]
    if label in ("unrelated", "change", "equal", "delete", "restore", "restart_after_edit",
                 "repeat_restored", "independent_workspace"):
        files["rates.py"] = b"def discount(a):\n    return a // 7\n"
    return files


def native_query(nat):
    calls = []
    reads, parses, size = nat.file_reads, nat.parses, nat.source_bytes_read
    symbol = SYMBOL
    t = time.perf_counter_ns()
    while symbol:
        data = nat.locate_symbol(symbol)
        data.pop("digest", None)
        calls.append({"raw_choice": {"action": "locate_symbol", "arg": symbol}, "tool_result": data})
        hints = data.get("imports", [])
        if len(calls) > 2 or len(hints) > 1:
            raise ValueError("not a linear TTL fixture")
        symbol = hints[0]["from"] if hints else None
    return calls, dict(engine_ns=time.perf_counter_ns()-t, source_reads=nat.file_reads-reads,
                       source_bytes=nat.source_bytes_read-size, parses=nat.parses-parses,
                       revalidated=None, evaluated=None, reused=None, selected="native")


def measure(root, db, arm, client, previous, value, edited):
    # Both B and C use the same measured Rust path. Only the client renderer changes.
    mode, shape = ARMS[arm]
    start = time.perf_counter_ns()
    if mode == "native":
        calls, counters = native_query(client)
        payload = [c["tool_result"] for c in calls]
        answer, observed = None, None
    else:
        body, _, _, _ = client.call_tool("inspect_fact", {"symbol": SYMBOL})
        stats = body["diagnostics"]["stats"]
        execution, io = stats["execution"], stats["io"]
        counters = dict(engine_ns=execution["engine_ns"], source_reads=stats["files_read"],
                        source_bytes=io["source_bytes"], parses=stats["parses"],
                        revalidated=io["revalidated"], evaluated=stats["evaluated_facts"],
                        reused=stats["reused_facts"], selected=execution["selected"])
        answer = body.get("value")
        observed = body.get("evidence")
        response = {"status": body["status"]}
        if observed is not None:
            response.update(value=answer, evidence=render(observed, shape))
        else:
            response["reason"] = body.get("reason")
        payload = [response]
    encoded = [json.dumps(v, separators=(",", ":"), ensure_ascii=False).encode() for v in payload]
    elapsed = time.perf_counter_ns() - start
    # Independent oracle and grading are never in the timed region.
    expected, route = proof(root, SYMBOL)
    if mode == "native":
        good = native_grade(root, calls, expected, route[-1] if value is None else None)
        status = "missing" if any("error" in data for data in payload) else "retrieved"
        stale_value = stale_ev = None
        if edited and previous:
            old = previous[1]
            stale_ev = bool(any(
                prior in payload and prior.get("source") and
                prior["source"] not in [e["source"] for e in expected] for prior in old))
    else:
        status = body["status"]
        if value is None:
            good = (status == "unknown" and not ({"value","evidence","ref"} & body.keys())
                    and body.get("reason") == "missing or excluded module: settings")
        else:
            good = (status == "verified" and identical(answer, value) and identical(observed, expected)
                    and identical(response["evidence"], render(expected, shape)))
        stale_value, stale_ev = stale_signals(previous if edited else None, value, answer, observed, expected)
    record = dict(**counters, status=status, correct=good, expected=value, value=answer, edited=edited,
                  stale_value=stale_value, stale_evidence=stale_ev, client_ns=elapsed,
                  model_facing_bytes=sum(map(len, encoded)), tool_calls=len(payload),
                  db_after=db.is_file(), model_calls=0, model_cache="not_applicable", tokens=None, cost=None)
    if not good:
        record["unexpected_payload"] = payload
    return record, (answer, payload if mode == "native" else observed)


def history(arm, seed, lines, order):
    mode = ARMS[arm][0]
    rows, client, previous = [], None, None
    with tempfile.TemporaryDirectory(dir=ROOT/"target") as td:
        folder = Path(td)
        root, db = folder/"src", folder/"cache.sqlite"
        try:
            for step, (label, minutes) in enumerate(schedule(seed)):
                restart = label.startswith("restart") or label == "independent_workspace"
                if restart:
                    if mode != "native":
                        client.close()
                    client = None
                if label == "independent_workspace":
                    root, db, previous = folder/"other", folder/"other.sqlite", None
                files = fixtures(seed, lines, label, minutes)
                root.mkdir(exist_ok=True)
                for name, content in files.items():
                    if step == 0 or label == "independent_workspace" or (
                            (label == "unrelated" and name == "rates.py") or
                            (label in ("change","equal","restore") and name == "settings.py")):
                        (root / name).write_bytes(content)
                if label == "delete":
                    (root/"settings.py").unlink()
                db_before = db.is_file()
                new_client = client is None
                setup = time.perf_counter_ns()
                if new_client:
                    if mode == "native":
                        client = NativeWorkspace(root)
                    else:
                        args = ["--root",str(root),"--scoped","--metrics","--strategy",mode,"--max-bytes","65536"]
                        if mode in ("persistent","tiered"):
                            args.extend(["--db",str(db)])
                        client = KiveMcpSession(BINARY, args)
                setup_ns = time.perf_counter_ns() - setup if new_client else 0
                edited = label in ("unrelated","change","equal","delete","restore")
                row, previous = measure(root, db, arm, client, previous,
                                        minutes*60 if minutes is not None else None, edited)
                rows.append(dict(arm=arm,seed=seed,lines=lines,order=order,step=step,phase=label,
                                 new_client=new_client,db_before=db_before,setup_ns=setup_ns,**row))
        finally:
            if client is not None and mode != "native":
                client.close()
    return rows


def summarize(rows):
    result = {}
    for arm in ARMS:
        g = [r for r in rows if r["arm"] == arm]
        eligible = [r for r in g if r["edited"] and r["status"] in ("verified","retrieved")]
        result[arm] = dict(n=len(g), correct=sum(r["correct"] for r in g),
            verified=sum(r["status"]=="verified" for r in g) if arm!="A" else None,
            abstained=sum(r["status"]=="unknown" for r in g) if arm!="A" else None,
            supported=sum(r["expected"] is not None for r in g),
            supported_correct=sum(r["correct"] and r["expected"] is not None for r in g),
            unexpected_unknown=sum(r["expected"] is not None and r["status"] in ("missing","unknown") for r in g),
            eligible_post_edit=len(eligible), stale_answers=sum(bool(r["stale_value"]) for r in eligible) if arm!="A" else None,
            stale_evidence=sum(bool(r["stale_evidence"]) for r in eligible),
            median_engine_us=round(statistics.median(r["engine_ns"] for r in g)/1000,1),
            selected_persistent=sum(r["selected"]=="persistent" for r in g),
            **{k:sum(r[k] for r in g) if all(r[k] is not None for r in g) else None
               for k in ("model_facing_bytes","source_reads","source_bytes","parses","evaluated","reused","revalidated")})
    return result


def main():
    parser = arguments(__doc__)
    parser.add_argument("--smoke", action="store_true")
    args = parser.parse_args()
    seeds = SEEDS[:1] if args.smoke else SEEDS
    sizes = [200] if args.smoke else [200, 1200]
    out = new_run("attribution", dict(arms=ARMS, seeds=seeds, lines=sizes, order_seed=531,
                  model_calls=0, contract="offline projection without handles or diagnostics"), args.out)
    rng = random.Random(531)
    rows = []
    with (out/"rows.jsonl").open("x", encoding="utf-8") as stream:
        for size in sizes:
            perm = rng.sample(list(ARMS), len(ARMS))
            for i, seed in enumerate(seeds):
                for order, arm in enumerate(perm[i:] + perm[:i]):
                    group = history(arm, seed, size, order)
                    for row in group:
                        stream.write(json.dumps(row)+"\n")
                    stream.flush()
                    rows.extend(group)
    result = summarize(rows)
    phases = {f"{size}/{label}": summarize([r for r in rows if r["lines"] == size and r["phase"] == label])
              for size in sizes for label, _ in schedule(seeds[0])}
    write(out/"by_phase.json", phases)
    write(out/"summary.json", result)
    print(out, json.dumps(result, indent=2))
    if any(not r["correct"] for r in rows):
        raise SystemExit("oracle mismatch, results retained")


if __name__ == "__main__":
    main()
