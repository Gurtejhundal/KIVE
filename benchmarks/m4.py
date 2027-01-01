"""KIVE M4. Run from repository root after cargo build --release --workspace --locked."""
import argparse
import contextlib
import csv
import ctypes as ct
import itertools
import json
import math
import os
from pathlib import Path
import platform
import sqlite3
import statistics
import subprocess as sp
import tempfile
import threading
import time

from blake3 import blake3

ROOT = Path(__file__).resolve().parents[1]
RELEASE = ROOT / "target/release"
SEED = 5368945
FACT = "session.TTL_SECONDS"
MODES = ["fresh", "full", "scoped"]
ROWS = []
TRACE = []


def usage(proc):
    if os.name != "nt":
        return None, None
    # Child process, including startup for CLI. Peak is lifetime working set.
    kernel = ct.WinDLL("kernel32", use_last_error=True)
    handle = ct.c_void_p(int(proc._handle))
    times = [ct.c_uint64() for _ in range(4)]
    if not kernel.GetProcessTimes(handle, *(ct.byref(t) for t in times)):
        raise ct.WinError()
    class Counters(ct.Structure):
        _fields_ = [("size", ct.c_uint32), ("faults", ct.c_uint32), ("mem", ct.c_size_t * 8)]
    info = Counters()
    info.size = ct.sizeof(info)
    if not kernel.K32GetProcessMemoryInfo(handle, ct.byref(info), info.size):
        raise ct.WinError()
    return (times[2].value + times[3].value) / 10000, info.mem[0] // 1024


def command(root, mode, mcp=False):
    exe = ("kive-mcp" if mcp else "kive") + (".exe" if os.name == "nt" else "")
    args = [RELEASE/exe, "--root", root, "--large-workspace", "--max-bytes", "4194304"]
    if mode != "fresh":
        args.extend(["--db", root.parent/(mode+".sqlite")])
    if mode == "scoped":
        args.append("--scoped")
    return args


class Server:
    def __init__(self, root, mode):
        self.proc = sp.Popen(command(root, mode, True)+["--metrics"], stdin=sp.PIPE, stdout=sp.PIPE)
        self.ids = itertools.count(1)
        self.send("initialize", dict(protocolVersion="2025-11-25", capabilities={},
                  clientInfo=dict(name="kive-bench", version="1")), 0)
        assert self.receive()[1]["protocolVersion"] == "2025-11-25"
        self.send("notifications/initialized", {})

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.proc.stdin.close()
        assert self.proc.wait(timeout=20) == 0
        self.proc.stdout.close()

    def send(self, method, params, seq=None):
        msg = dict(method=method, jsonrpc="2.0", params=params)
        if seq is not None:
            msg["id"] = seq
        self.proc.stdin.write(json.dumps(msg).encode()+b"\n")
        self.proc.stdin.flush()

    def receive(self):
        msg = json.loads(self.proc.stdout.readline())
        return msg["id"], msg["result"]

    def submit(self, symbol):
        seq = next(self.ids)
        self.send("tools/call", dict(name="inspect_fact", arguments=dict(symbol=symbol)), seq)
        return seq


def measure(root, mode, case, step, expected, symbol=FACT, server=None, batch=1, versions=None):
    if server:
        cpu0, _ = usage(server.proc)
        start = time.perf_counter_ns()
        ids = {server.submit(symbol) for _ in range(batch)}
        replies = [server.receive() for _ in ids]
        elapsed = (time.perf_counter_ns()-start)/1e6
        cpu, peak = usage(server.proc)
        if cpu is not None:
            cpu -= cpu0
        assert ids == {seq for seq, reply in replies}
        bodies = [r["structuredContent"] for _, r in replies]
        stats = [b.pop("diagnostics")["stats"] for b in bodies]
    else:
        args = command(root, mode) + ["--stats", "inspect-fact", symbol]
        start = time.perf_counter_ns()
        with sp.Popen(args, stdout=sp.PIPE, stderr=sp.PIPE) as proc:
            out, err = proc.communicate(timeout=180)
            elapsed = (time.perf_counter_ns()-start)/1e6
            cpu, peak = usage(proc)
            assert proc.returncode in (0, 1), err[:300]
            bodies, stats = [json.loads(out)], [json.loads(err)]
    for body in bodies:
        if body["status"] == "unknown":
            assert expected is None or versions, (case, mode, step, body)
            assert "value" not in body and "evidence" not in body
            continue
        assert body["status"] == "verified" and body["symbol"] == symbol
        assert body["value"] in (versions or {expected}), (case, step, body)
        assert body["evidence"]
        for e in body["evidence"]:
            name = e["relative_path"]
            assert name == e["symbol"].split(".")[0]+".py" and Path(name).name == name
            data = (versions[body["value"]] if versions and name == "settings.py"
                    else (root/name).read_bytes())
            assert blake3(data).hexdigest() == e["digest"]
            start, end = e["start_byte"], e["end_byte"]
            assert data[start:end].decode() == e["source"]
            assert data[:start].count(b"\n")+1 == e["line"]
            assert data[:end].count(b"\n")+1 == e["end_line"]
    assert all(b == bodies[0] for b in bodies)
    body = bodies[0]
    row = dict(case=case, step=step, mode=mode, transport="mcp" if server else "cli",
               batch=batch, wall_ms=round(elapsed, 5), cpu_ms=cpu, peak_kib=peak,
               status=body["status"], value=body.get("value"),
               evidence=body.get("evidence", [{}])[0].get("digest", "")[:12])
    for stat in stats:
        stat.update(stat.pop("io"))
        for k, v in stat.items():
            if type(v) is int:
                row[k] = row.get(k, 0)+v
    ROWS.append(row)
    return body


def compare(root, case, step, expected, symbol=FACT, servers=None, **kwargs):
    modes = MODES[step % 3:] + MODES[:step % 3]
    answers = [measure(root, m, case, step, expected, symbol, (servers or {}).get(m), **kwargs)
               for m in modes]
    assert answers[0] == answers[1] == answers[2], (case, step, answers)
    return answers[0]


@contextlib.contextmanager
def fixture(seed=True):
    with tempfile.TemporaryDirectory(dir=ROOT/"target") as tmp:
        root = Path(tmp)/"src"
        root.mkdir()
        (root/".git").mkdir()
        (root/".git/HEAD").write_bytes(b"ref: refs/heads/main\n")
        if seed:
            for f in (ROOT/"fixtures/m1").glob("*.py"):
                (root/f.name).write_bytes(f.read_bytes().replace(b"\r\n", b"\n"))
        yield root


@contextlib.contextmanager
def sessions(root):
    with contextlib.ExitStack() as stack:
        yield {m: stack.enter_context(Server(root, m)) for m in MODES}


def mixed(n, mcp):
    state = SEED
    def draw(limit):
        nonlocal state
        state = (6364136223846793005 * state + 1442695040888963407) % (1 << 64)
        return (state >> 32) % limit

    case = f"mixed{n}"
    minutes, module, factor = 30, "settings", 60
    with fixture() as root, (sessions(root) if mcp else contextlib.nullcontext()) as servers:
        compare(root, case+"_seed", 0, 1800, servers=servers)
        for r in range(n//10):
            edits = list(range(10))
            for i in range(9, 0, -1):
                j = draw(i+1)
                edits[i], edits[j] = edits[j], edits[i]
            for index, edit in enumerate(edits):
                step = r*10+index+1
                if edit == 0:
                    minutes = 10+draw(80)
                if edit == 1:
                    factor = 1+draw(120)
                if edit == 2:
                    module = "defaults" if module == "settings" else "settings"
                decl = {3: f"MINUTES = {minutes-1} + 1", 4: "MINUTES = getenv('LIMIT')",
                        5: "from session import TTL_SECONDS\nMINUTES = TTL_SECONDS",
                        6: "MINUTES = 15\nMINUTES = 30"}.get(edit, f"MINUTES = {minutes}")
                prefix = f"# café {step}\r\n" if edit == 7 else ""
                settings = f"{prefix}{decl}\nTHEME = 'theme{step}'\n"
                session = f"from {module} import MINUTES\nTTL_SECONDS = MINUTES * {factor}\n"
                (root/"session.py").write_bytes(session.encode())
                path = root/(module+".py")
                path.write_bytes(settings.encode())
                if edit == 8:
                    path.unlink()
                expected = None if edit in (4, 5, 6, 8) else minutes*factor
                TRACE.append(dict(case=case, step=step, edit=edit, module=module,
                                  minutes=minutes, factor=factor, expected=expected))
                answer = compare(root, case, step, expected, servers=servers)
                if expected:
                    assert answer["scope"] == "static_integer_expression"
                    assert [(e["symbol"], e["role"], e["source"], e["line"])
                            for e in answer["evidence"]] == [
                        (module+".MINUTES", "assignment", decl.splitlines()[0], 2 if prefix else 1),
                        ("session.MINUTES", "import", session.splitlines()[0], 1),
                        (FACT, "assignment", session.splitlines()[1], 2),
                    ]
    print(case, "passed", flush=True)


def scale(size, shape):
    with fixture(False) as root:
        # Groups of ten. Independent leaves, two-node chains, or complete DAGs.
        for i in range(size):
            pos = i % 10
            inputs = {"independent": [], "sparse": [0] if pos else [], "dense": range(pos)}[shape]
            imports = "".join(f"from m{i-pos+j} import V{j}\n" for j in inputs)
            expr = " + ".join(f"V{j}" for j in inputs) or "1"
            (root/f"m{i}.py").write_bytes(f"{imports}V{pos} = {expr}\n".encode())
        with sessions(root) as servers:
            for i in range(1+ (5 if size == 10000 else 10)):
                label = "index" if i == 0 else "repeat"
                compare(root, f"{size}_{shape}_{label}", i, 256 if shape == "dense" else 1,
                        "m9.V9", servers)
    print(size, shape, "passed", flush=True)


def scenarios():
    for i in range(1, 11):
        with fixture() as root:
            compare(root, "cold_cli", i, 1800)
            compare(root, "restart_cli", i, 1800)
            with sessions(root) as servers:
                compare(root, "restart_mcp", i, 1800, servers=servers)
                def query(label, expected):
                    compare(root, label, i, expected, servers=servers)
                query("repeat", 1800)
                (root/"rates.py").write_bytes(b"RATE = 2\n")
                query("unrelated", 1800)
                path = root/"settings.py"
                path.write_bytes(b"MINUTES = 45\n")
                query("constant", 2700)
                path.write_bytes(b"# moved\nMINUTES = 45\n")
                query("comment", 2700)
                path.write_bytes(b"# moved\nMINUTES=45\n")
                query("format", 2700)
                path.write_bytes(b"MINUTES = 44 + 1\n")
                query("equivalent", 2700)
                (root/"defaults.py").write_bytes(b"MINUTES = 45\n")
                (root/"session.py").write_bytes(b"from defaults import MINUTES\nTTL_SECONDS = MINUTES * 60\n")
                query("replacement", 2700)
                path = root/"defaults.py"
                path.unlink()
                query("deleted", None)
                path.write_bytes(b"MINUTES = 35\n")
                query("recovery", 2100)
                path.rename(root/"old.py")
                query("rename", None)
                path.write_bytes(b"MINUTES = 35\n")
                query("new_candidate", 2100)
                path.write_bytes(b"MINUTES = 36\n")
                query("same_size", 2160)
                before = path.stat()
                path.write_bytes(b"MINUTES = 37\n")
                os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
                assert path.stat().st_mtime_ns == before.st_mtime_ns
                query("preserved_time", 2220)
                # No watcher installed. Deliberately deliver zero notifications.
                path.write_bytes(b"MINUTES = 38\n")
                query("no_event", 2280)
                for j in range(64):
                    path.write_bytes(f"MINUTES = {j}\n".encode())
                query("burst_no_events", 3780)
                (root/".git/HEAD").write_bytes(b"ref: refs/heads/other\n")
                query("branch", 3780)
                compare(root, "concurrent8", i, 3780, servers=servers, batch=8)
                for m in MODES[1:]:
                    with contextlib.closing(sqlite3.connect(root.parent/(m+".sqlite"))) as db:
                        db.execute("UPDATE facts SET value=0")
                        db.commit()
                for m in MODES:
                    measure(root, m, "corrupt", i, 3780 if m == "fresh" else None, server=servers[m])
            for m in MODES[1:]:
                (root.parent/(m+".sqlite")).rename(root.parent/(m+".bad"))
            compare(root, "rebuilt_cli", i, 3780)
    print("scenarios passed", flush=True)


def race():
    versions = {n*60: f"MINUTES = {n}\n".encode() for n in (30, 45)}
    with fixture() as root, sessions(root) as servers:
        path = root/"settings.py"
        path.write_bytes(versions[1800])
        stop = threading.Event()
        counts = []
        def edit():
            tmp = root.parent/"next"
            for data in itertools.cycle(versions.values()):
                if stop.is_set():
                    return
                tmp.write_bytes(data)
                try:
                    os.replace(tmp, path)
                    counts.append(1)
                except PermissionError:
                    pass
                time.sleep(.001)
        thread = threading.Thread(target=edit)
        thread.start()
        try:
            for i in range(50):
                for m in MODES:
                    measure(root, m, "writer", i, None, server=servers[m], versions=versions)
        finally:
            stop.set()
            thread.join()
        assert len(counts) > 1
        path.write_bytes(versions[2700])
        compare(root, "settled", 1, 2700, servers=servers)
        return len(counts)


def summary(rows):
    groups = {}
    for row in rows:
        groups.setdefault(row["case"], {}).setdefault(row["mode"], []).append(row)
    def summarize(group):
        def vals(k):
            return sorted(float(x[k]) for x in group if x[k] not in ("", None))
        times = vals("wall_ms")
        peaks = vals("peak_kib")
        result = dict(n=len(group), median_ms=statistics.median(times),
                      p95_ms=times[math.ceil(.95*len(times))-1],
                      peak_kib=max(peaks, default=None),
                      median_peak_kib=statistics.median(peaks) if peaks else None,
                      verified=sum(x["status"]=="verified" for x in group))
        result["unknown"] = len(group)-result["verified"]
        # MCP JSON field order differs from CLI. Never select counters by position.
        labels = {"case", "mode", "step", "transport", "batch", "wall_ms",
                  "peak_kib", "status", "value", "evidence"}
        for k in sorted(group[0].keys() - labels):
            result[k] = round(sum(vals(k)), 5) if vals(k) else None
        return result
    return {case: {m: summarize(rows) for m, rows in group.items()} for case, group in groups.items()}


def save(out):
    for name, data in [("raw", ROWS), ("edits", TRACE)]:
        if data:
            with (out/(name+".csv")).open("w", newline="", encoding="utf8") as stream:
                writer = csv.DictWriter(stream, list(data[0]), lineterminator="\n")
                writer.writeheader()
                writer.writerows(data)
    (out/"summary.json").write_text(json.dumps(summary(ROWS), indent=2)+"\n")


def main():
    if not __debug__:
        raise RuntimeError("benchmarks require Python assertions")
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, default=ROOT/"target/m4")
    parser.add_argument("--summarize", action="store_true", help="Regenerate summary from raw CSV only")
    args = parser.parse_args()
    out = args.out
    out.mkdir(parents=True, exist_ok=True)
    if args.summarize:
        with (out/"raw.csv").open(encoding="utf8", newline="") as stream:
            result = summary(list(csv.DictReader(stream)))
        (out/"summary.json").write_text(json.dumps(result, indent=2)+"\n")
        return
    with fixture() as root, sessions(root) as servers:
        for i in range(3):
            compare(root, "warmup_cli", i, 1800)
            compare(root, "warmup_mcp", i, 1800, servers=servers)
    mixed(100, False)
    mixed(1000, True)
    assert TRACE[:100] == [dict(t, case="mixed100") for t in TRACE[100:200]]
    save(out)
    scenarios()
    writes = race()
    meta = dict(platform=platform.platform(), processor=platform.processor(), cpus=os.cpu_count(),
                python=platform.python_version(), rust=sp.check_output(["rustc","-Vv"], text=True),
                seed=SEED, successful_replacements=writes)
    (out/"host.json").write_text(json.dumps(meta, indent=2)+"\n")
    save(out)
    for size in (10, 100, 1000, 10000):
        for shape in ("independent", "sparse", "dense"):
            scale(size, shape)
            save(out)


if __name__ == "__main__":
    main()
