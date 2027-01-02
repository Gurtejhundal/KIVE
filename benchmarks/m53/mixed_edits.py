"""Independent static oracle, synthetic files only. No model or target code execution."""
import json
import random
import sqlite3
import sys
import tempfile
from collections import Counter
from pathlib import Path

from blake3 import blake3
from runs import BINARY, ROOT, arguments, new_run, sha, write

sys.path.insert(0, str(ROOT / "benchmarks/m5"))
from stdio_client import KiveMcpSession

SEEDS = [531031, 531127, 531203, 531353, 531401]
MODES = ("fresh", "persistent", "memory", "tiered", "auto")
COLLISION = "K = 30\nK = 45\nV = K * 60\n"


def client(folder, mode, scoped, binary=BINARY):
    args = ["--root", str(folder / "src"), "--db", str(folder / "cache.sqlite"),
            "--strategy", mode, "--minimal", "--evidence-mode", "compact"]
    return KiveMcpSession(binary, args + (["--scoped"] if scoped else []))


def call(c, op, q):
    return c.call_tool("kive", {"op": op, "q": q, **({"e": True} if op == "f" else {})})[0]


def migration(legacy):
    with tempfile.TemporaryDirectory(dir=ROOT / "target") as td:
        folder = Path(td)
        root = folder / "src"
        root.mkdir()
        (root / "x.py").write_bytes(COLLISION.encode())
        with client(folder, "persistent", True, legacy) as c:
            old = call(c, "f", "x.V")
            assert old["status"] == "verified" and old["value"] == 1800
        observed = {}
        for mode in ("tiered", "persistent"):
            with client(folder, mode, True) as c:
                observed[mode] = call(c, "f", "x.V")
                assert observed[mode]["status"] == "unknown" and "value" not in observed[mode]
                assert call(c, "a", old["ref"])["status"] == "unknown"
        con = sqlite3.connect((folder / "cache.sqlite").as_uri() + "?mode=ro", uri=True)
        try:
            rows = con.execute("SELECT verifier, count(symbol) FROM scopes LEFT JOIN facts "
                               "ON scopes.id=facts.scope GROUP BY verifier ORDER BY verifier").fetchall()
            assert len(rows) == 2 and rows[0][0].startswith("python-flat-v2/") and rows[0][1] == 2
            assert rows[1][0].startswith("python-flat-v3/") and rows[1][1] == 0
        finally:
            con.close()
        return dict(old_binary_sha256=sha(legacy), old=old, new=observed, scopes=rows)


def history(seed, count):
    rng = random.Random(seed)
    for i in range(count):
        if i % 10 == 0:
            cases = list(range(10))
            rng.shuffle(cases)
        case = cases[i % 10]
        v = rng.randrange(2, 1000)
        dep = "alt" if case == 1 else "base"
        line = 2 if case == 2 else 1
        definition = {2: f"# K {i}\r\nM = {v}", 3: f"M = {v-1} + 1", 4: None,
                      5: "M = get()", 6: f"M = {v}\nＭ = 10", 7: "M = 1\nM = 2",
                      8: f"M = {v}\nLABEL = '東京'", 9: "M = 9223372036854775807"}.get(case, f"M = {v}")
        yield i, case, dep, definition, line, v * 60 if case in (0, 1, 2, 3, 8) else None


def check(c, root, dep, line, expected):
    fact = call(c, "f", "x.V")
    if expected is None:
        assert fact["status"] == "unknown" and not ({"ref", "value", "evidence"} & fact.keys()), fact
        assert any(s in fact["reason"] for s in ("unsupported", "ambiguous", "missing", "overflow")), fact
        return None
    loc = [[dep + ".py", line], ["x.py", 1], ["x.py", 2]]
    assert fact["status"] == "verified" and fact["value"] == expected and fact["evidence"] == loc, fact
    audit = call(c, "a", fact["ref"])
    assert (audit["status"], audit["symbol"], audit["value"], audit["ref"]) == ("audit", "x.V", expected, fact["ref"])
    assert audit["scope"] == "static_integer_expression"
    assert [e["role"] for e in audit["evidence"]] == ["assignment", "import", "assignment"]
    for e, (file, ln), sym in zip(audit["evidence"], loc, [dep+".M", "x.K", "x.V"]):
        raw = (root / file).read_bytes()
        start = sum(map(len, raw.splitlines(keepends=True)[:ln-1]))
        source = raw.splitlines()[ln-1]
        assert (e["symbol"], e["relative_path"], e["line"], e["end_line"]) == (sym, file, ln, ln)
        assert (e["start_byte"], e["end_byte"]) == (start, start + len(source))
        assert e["source"].encode() == source and e["digest"] == blake3(raw).hexdigest()
    return fact["ref"]


def exercise(mode, scoped, seed, count, sink):
    totals = Counter()
    with tempfile.TemporaryDirectory(dir=ROOT / "target") as td:
        folder = Path(td)
        root = folder / "src"
        root.mkdir()
        x = root / "x.py"
        x.write_bytes(b"K = 30\nV = K * 60\n")
        with client(folder, mode, scoped) as c:
            handle = call(c, "f", "x.V")["ref"]
            x.write_bytes(COLLISION.encode())
            bad = call(c, "f", "x.V")
            assert bad["status"] == "unknown" and not ({"ref","value","evidence"} & bad.keys())
            assert call(c, "a", handle)["status"] == "unknown"
            totals["collision_rejected"] += 1
            previous = None
            for i, case, dep, definition, line, expected in history(seed, count):
                f = root / (dep + ".py")
                if definition is None:
                    f.unlink(missing_ok=True)
                else:
                    f.write_bytes((definition + "\n").encode())
                x.write_bytes(f"from {dep} import M as K\nV = K * 60\n# edit {i}\n".encode())
                if previous:
                    assert call(c, "a", previous)["status"] == "unknown"
                    totals["expired"] += 1
                previous = check(c, root, dep, line, expected)
                totals["verified" if previous else "unknown"] += 1
                sink.write(json.dumps([mode, scoped, seed, i, case, expected, bool(previous)]) + "\n")
    return totals


def main():
    if not __debug__:
        raise RuntimeError("assertions must be enabled")
    parser = arguments(__doc__)
    parser.add_argument("--legacy-binary", type=Path, help="Trusted pre-fix release MCP executable")
    parser.add_argument("--smoke", action="store_true")
    args = parser.parse_args()
    seeds, count = (SEEDS[:1], 10) if args.smoke else (SEEDS, 200)
    out = new_run("mixed", dict(seeds=seeds, steps=count, model_calls=0), args.out)
    if args.legacy_binary:
        write(out / "migration.json", migration(args.legacy_binary.resolve()))
    results = []
    with (out / "checks.jsonl").open("x", encoding="utf-8") as sink:
        for mode in MODES:
            for scoped in [False, True]:
                total = Counter()
                for seed in seeds:
                    total.update(exercise(mode, scoped, seed, count, sink))
                results.append(dict(mode=mode, scoped=scoped, **total))
                print(results[-1], flush=True)
    write(out / "summary.json", results)


if __name__ == "__main__":
    main()
