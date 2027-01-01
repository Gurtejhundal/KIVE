"""Release strategy experiments. See docs/benchmarks/m4.1-results.md."""
import argparse
from contextlib import ExitStack, contextmanager
import csv
import itertools
import json
import math
import os
from pathlib import Path
import platform
import random
import statistics
import subprocess as sp
import time

from blake3 import blake3
import m4

ROOT = m4.ROOT
ARMS = ("fresh", "persistent", "auto")
SEEDS = (156139, 864197)
FACT = m4.FACT
ROWS = []
ORDER = random.Random(413701)


def command(root, arm, scope, mcp):
    exe = "kive-mcp" if mcp else "kive"
    args = [m4.RELEASE/(exe+(".exe" if os.name == "nt" else "")),
            "--root", root, "--large-workspace", "--max-bytes", "4194304",
            "--metrics" if mcp else "--stats", "--strategy", arm]
    if scope == "scoped":
        args.append("--scoped")
    if arm != "fresh":
        args.extend(["--db", root.parent/f"{scope}-{arm}.sqlite"])
    return args


class Server(m4.Server):
    def __init__(self, root, arm, scope):
        start = time.perf_counter_ns()
        self.proc = sp.Popen(command(root, arm, scope, True), stdin=sp.PIPE, stdout=sp.PIPE)
        self.ids = itertools.count(1)
        self.send("initialize", dict(protocolVersion="2025-11-25", capabilities={},
                  clientInfo=dict(name="m41", version="1")), 0)
        assert self.receive()[1]["protocolVersion"] == "2025-11-25"
        self.send("notifications/initialized", {})
        self.init_ns = time.perf_counter_ns()-start


@contextmanager
def group(root, scope="scoped", cli=False):
    with ExitStack() as stack:
        sessions = {a: None if cli else stack.enter_context(Server(root, a, scope))
                    for a in ARMS}

        def compare(case, step, expected, symbol=FACT, seed=0, coverage=0):
            reference = None
            for order, arm in enumerate(ORDER.sample(ARMS, len(ARMS))):
                result, row = measure(root, arm, scope, sessions[arm], symbol)
                if expected is None:
                    assert result["status"] == "unknown" and "value" not in result and "evidence" not in result
                else:
                    assert result["status"] == "verified" and result["symbol"] == symbol, (case, result.get("reason"))
                    assert result["value"] == expected and result["evidence"], (case, step, result)
                    assert result["scope"] == "static_integer_expression"
                    sources = {}
                    for e in result["evidence"]:
                        path = e["relative_path"]
                        assert Path(path).name == path == e["symbol"].split(".")[0]+".py"
                        if path not in sources:
                            data = (root/path).read_bytes()
                            sources[path] = data, blake3(data).hexdigest()
                        data, digest = sources[path]
                        a, b = e["start_byte"], e["end_byte"]
                        assert e["source"] == data[a:b].decode() and digest == e["digest"]
                        assert e["line"] == data[:a].count(b"\n")+1
                        assert e["end_line"] == data[:b].count(b"\n")+1
                if reference is not None:
                    assert reference == result, (case, arm, step)
                reference = result
                ROWS.append(dict(case=case, step=step, seed=seed, coverage=coverage, symbol=symbol,
                                 order=order, scope=scope, arm=arm, **row))
            return reference
        yield compare


def measure(root, arm, scope, server, symbol):
    init = 0
    if server:
        init, server.init_ns = server.init_ns, 0
        cpu0, _ = m4.usage(server.proc)
        start = time.perf_counter_ns()
        seq = server.submit(symbol)
        received, response = server.receive()
        ns = time.perf_counter_ns()-start
        assert seq == received
        cpu, peak = m4.usage(server.proc)
        if cpu is not None:
            cpu -= cpu0
        result = response["structuredContent"]
        assert json.loads(response["content"][0]["text"]) == result
        diag = result.pop("diagnostics")
        stats = diag["stats"]
        assert diag["mode"] == stats["execution"]["selected"]
    else:
        args = command(root, arm, scope, False) + ["inspect-fact", symbol]
        start = time.perf_counter_ns()
        with sp.Popen(args, stdout=sp.PIPE, stderr=sp.PIPE) as proc:
            out, err = proc.communicate(timeout=180)
            ns = time.perf_counter_ns()-start
            cpu, peak = m4.usage(proc)
            assert proc.returncode in (0, 1), err[:300]
            result, stats = json.loads(out), json.loads(err)
    decision = stats.pop("execution")
    assert decision.pop("scope") == scope and decision.pop("requested") == arm
    assert decision["selected"] in (("fresh", "persistent") if arm == "auto" else [arm])
    assert stats["io"]["scoped"] == (scope == "scoped")
    stats.update(stats.pop("io"))
    return result, dict(transport="mcp" if server else "cli", init_ns=init, wall_ns=ns,
                        cpu_ms=cpu, peak_kib=peak, status=result["status"], value=result.get("value"),
                        **decision, **{k: v for k, v in stats.items() if type(v) is int})


def replay(n, scope):
    case = f"mixed{n}"
    with m4.fixture() as root, group(root, scope, n == 100) as compare:
        compare(case+"_seed", 0, 1800)
        with (ROOT/"docs/benchmarks/m4/edits.csv").open() as stream:
            edits = [r for r in csv.DictReader(stream) if r["case"] == case]
        assert len(edits) == n
        for r in edits:
            step, edit, minutes, factor = (int(r[k]) for k in ("step", "edit", "minutes", "factor"))
            module = r["module"]
            assert module in ("defaults","settings")
            decl = {3: f"MINUTES = {minutes-1} + 1", 4: "MINUTES = getenv('LIMIT')",
                    5: "from session import TTL_SECONDS\nMINUTES = TTL_SECONDS",
                    6: "MINUTES = 15\nMINUTES = 30"}.get(edit, f"MINUTES = {minutes}")
            prefix = f"# café {step}\r\n" if edit == 7 else ""
            session = f"from {module} import MINUTES\nTTL_SECONDS = MINUTES * {factor}\n"
            (root/"session.py").write_bytes(session.encode())
            path = root/(module+".py")
            path.write_bytes(f"{prefix}{decl}\nTHEME = 'theme{step}'\n".encode())
            if edit == 8:
                path.unlink()
            expected = None if edit in (4,5,6,8) else minutes*factor
            body = compare(case, step, expected, seed=m4.SEED)
            if expected is not None:
                assert [(e["symbol"], e["source"]) for e in body["evidence"]] == [
                    (module+".MINUTES", decl), ("session.MINUTES", session.splitlines()[0]),
                    (FACT, session.splitlines()[1])]
    print(case, scope, flush=True)


def scale(size, shape):
    with m4.fixture(False) as root:
        for i in range(size):
            pos = i % 10
            inputs = {"independent": [], "sparse": [0] if pos else [], "dense": range(pos)}[shape]
            imports = "".join(f"from m{i-pos+j} import V{j}\n" for j in inputs)
            expr = " + ".join(f"V{j}" for j in inputs) or "1"
            (root/f"m{i}.py").write_bytes(f"{imports}V{pos} = {expr}\n".encode())
        with group(root) as compare:
            for i in range(1+(5 if size==10000 else 10)):
                label = "index" if not i else "repeat"
                compare(f"{size}_{shape}_{label}", i, 256 if shape=="dense" else 1, "m9.V9",
                        coverage={"independent":1, "sparse":2, "dense":10}[shape]/size)
    print(size, shape, flush=True)


def balanced(names):
    if len(names)==1:
        return names[0]
    half = len(names)//2
    return f"({balanced(names[:half])}+{balanced(names[half:])})"


def fan_in(root, count):
    inputs = [f"V{i}" for i in range(1, count)]
    imports = "".join(f"from m{i} import V{i}\n" for i in range(1,count))
    expr = balanced(inputs) if inputs else "1"
    (root/"app.py").write_bytes(f"{imports}VALUE = {expr}\n".encode())
    return max(1, count-1)


def chained(root, count):
    # Bound fan-in while increasing closure size. Each imported name is
    # re-exported along a disjoint flat chain to one literal.
    length = math.ceil((count-1)/120)
    inputs = []
    imports = []
    for i in range(1, count, length):
        inputs.append(f"V{i}")
        imports.append(f"from m{i} import V{i}\n")
        for j in range(i, min(i+length,count)):
            text = (f"from m{j+1} import V{i}\n" if j+1 < min(i+length,count)
                    else f"V{i} = 1\n")
            (root/f"m{j}.py").write_bytes(text.encode())
    (root/"app.py").write_bytes(("".join(imports)+f"VALUE = {balanced(inputs)}\n").encode())
    return len(inputs)


def wide(size):
    with m4.fixture(False) as root:
        for i in range(1, size):
            (root/f"m{i}.py").write_bytes(f"V{i} = 1\n".encode())
        counts = sorted({max(1, round(size*p/100)) for p in (1,10,25,50,75,100)})
        for count in counts:
            if count>2500:
                continue
            expected = fan_in(root, count) if count<=500 else chained(root,count)
            # Separate histories and empty databases per coverage point.
            with group(root) as compare:
                for i in range(1+(4 if count>100 else 8)):
                    label = "warm" if i else "cold"
                    body = compare(f"wide_{size}_{count}_{label}",i,expected,"app.VALUE",coverage=count/size)
                    assert len({e["relative_path"] for e in body["evidence"]}) == count
            for arm in ("persistent","auto"):
                db = root.parent/f"scoped-{arm}.sqlite"
                if db.exists():
                    db.rename(root.parent/f"{arm}-{count}.sqlite")
            print("coverage",size,count,flush=True)


def heldout(seed):
    rng = random.Random(seed)
    with m4.fixture(False) as root, group(root) as compare:
        for i in range(1, 101):
            (root/f"m{i}.py").write_bytes(f"V{i} = 1\n".encode())
        for i in range(40):
            (root/f"chain{i}.py").write_bytes(
                (f"from chain{i+1} import X\n" if i<39 else "X = 31\n").encode())
        for i in range(15):
            compare("deep40", i, 31, "chain0.X", seed)
        for i in range(40):
            j = rng.randint(1,100)
            compare("random", i, 1, f"m{j}.V{j}", seed)
        for i in range(30):
            n = (2, 95, 2)[i//10]
            if i % 10 == 0:
                value = fan_in(root,n)
            compare("transition", i, value, "app.VALUE", seed, n/101)
        for size in (25, 250, 850, 2400):
            extra = "".join(f"A{j} = {rng.randrange(10000)}\n" for j in range(size))
            path = root/f"heavy{size}.py"
            for i in range(44):
                if i == 0 or 16<=i<28 or i==36:
                    value = rng.randint(10,99)
                    path.write_bytes(f"{extra}X = {value}\n".encode())
                compare(f"parse_{size}", i, value, f"heavy{size}.X", seed)
        for i in range(24):
            if i in (0,8,16):
                extra = "".join(f"A{j} = {j}\n" for j in range(2100 if i==8 else 1))
                (root/"growth.py").write_bytes(f"{extra}X = 42\n".encode())
            compare("growth", i,42,"growth.X",seed)
        # New configurations kept separate from the pilot and transition cases.
        for size in (120, 640, 1200, 3000):
            path = root/f"hold{size}.py"
            extra = "".join(f"V{j} = {rng.randint(1,99)} + 7\n" for j in range(size))
            for i in range(54):
                if i==0 or rng.random() < (0.08 if i<36 else 0.6):
                    value = rng.randrange(10,100)
                    path.write_bytes(f"{extra}X = {value}\n".encode())
                compare(f"hold_{size}",i,value,f"hold{size}.X",seed)
    print("held out",seed,flush=True)

def save(out):
    with (out/"raw.csv").open("w",newline="",encoding="utf8") as f:
        writer = csv.DictWriter(f, list(ROWS[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(ROWS)


def main():
    if not __debug__:
        raise RuntimeError("enable Python assertions")
    parser=argparse.ArgumentParser()
    parser.add_argument("--out",type=Path,default=ROOT/"target/m41")
    parser.add_argument("--suite",choices=["all","replay","scale","heldout","wide"],default="all")
    args=parser.parse_args()
    out=args.out
    out.mkdir(parents=True,exist_ok=True)
    meta=dict(platform=platform.platform(), processor=platform.processor(), cpus=os.cpu_count(),
              python=platform.python_version(), rust=sp.check_output(["rustc","-Vv"],text=True),
              original=m4.SEED, heldout=SEEDS,order=413701,suite=args.suite)
    (out/"host.json").write_text(json.dumps(meta,indent=2)+"\n")
    with m4.fixture() as root:
        for cli in (True,False):
            with group(root,cli=cli) as compare:
                for i in range(3):
                    compare("warmup_cli" if cli else "warmup_mcp",i,1800)
    if args.suite in ("all","replay"):
        for n in (100,1000):
            for scope in ("full","scoped"):
                replay(n,scope)
                save(out)
    if args.suite in ("all","heldout"):
        for seed in SEEDS:
            heldout(seed)
            save(out)
    if args.suite in ("all","scale"):
        for size in (10,100,1000,10000):
            for shape in ("independent","sparse","dense"):
                scale(size,shape)
                save(out)
    if args.suite in ("all","wide"):
        for size in (10,100,1000,10000):
            wide(size)
            save(out)
    print(len(ROWS), "results",flush=True)


if __name__=="__main__":
    main()
