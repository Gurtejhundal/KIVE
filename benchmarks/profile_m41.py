"""Instrument an isolated copy of the pre-M4.1 CLI. Never patch the input checkout."""
import argparse
import csv
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]


def instrument(src):
    engine = src/"crates/engine/src"
    cli = src/"crates/cli/src/main.rs"
    names = []

    def mark(file, label, expr):
        path = cli if file == "cli" else engine/(file+".rs")
        code = path.read_text()
        assert expr in code, (path, expr)
        if label not in names:
            names.append(label)
        prefix = "kive_core" if file == "cli" else "crate"
        code = code.replace(expr, "{let _guard = "+prefix+"::Span::start(" +
                            str(names.index(label))+"); "+expr+"}")
        path.write_text(code)

    for name, expr in {
        "args": "Cli::parse()",
        "json": "serde_json::to_vec_pretty(&response)",
    }.items():
        mark("cli", name, expr)
    for name, expr in {
        "canonicalize": "root.canonicalize()",
        "open_sql": "store::open(&root, path)",
        "begin": "Store::begin(conn, &root, branch)",
        "publish": "store.publish(&facts)",
        "commit": "store.tx.commit()",
        "parse": "reader::Analysis::parse(parser, name, source)",
        "read_analysis": "store.analysis(name, digest)",
        "save_analysis": "store\n                .save_analysis(name, digest, &analysis)",
        "hash": "blake3::hash(source.as_bytes()).to_hex().to_string()",
        "verify_inclusive": "verifier::inspect(&catalog, symbol, cache.as_ref(), &mut facts, stats)",
        "discovery_inclusive": "scoped::index(\n                target,\n                view,\n                &mut snapshot,\n                &mut touched,\n                cache.as_ref(),\n                stats,\n            )",
    }.items():
        mark("lib", name, expr)
    for file in ("scoped", "lib"):
        path = engine/(file+".rs")
        import re
        for call in re.findall(r"store\s*\.invalidate\(.*\)", path.read_text()):
            mark(file, "invalidate", call)
    mark("scoped", "digests", "store.digest(&module)")
    mark("store", "digests", "rows.collect()")
    for name, expr in {
        "resolve": "symbols.unique(name)", "arithmetic": "evaluate(program, &inputs, self.stats)",
        "evidence": "symbols.excerpt(module, name, binding, role)",
        "candidate": "store.candidate(&key)",
    }.items():
        mark("verifier", name, expr)
    for name, expr in [
        ("open_file", "options.open(path)"), ("metadata", "file.metadata()"),
        ("metadata", "single_link(&file)"), ("metadata", "fs::symlink_metadata(&path)"),
        ("metadata", "fs::symlink_metadata(&git)"),
        ("metadata", "fs::symlink_metadata(self.root.join(name))"),
        ("read_file", "file.take(MAX_FILE + 1)\n        .read_to_end(&mut bytes)"),
    ]:
        mark("workspace", name, expr)
    path = engine/"workspace.rs"
    code = path.read_text()
    mark("workspace", "enumerate", code[code.index("for (index, entry)"):code.index("        Ok(Self {", code.index("for (index, entry)"))])
    path = engine/"lib.rs"
    code = path.read_text()
    i = code.index("let check = if stats.io.scoped")
    mark("lib", "validation_inclusive", code[i+12:code.index(";\n        stats.io.validation_reads", i)])
    path.write_text(path.read_text()+"""
use std::sync::atomic::{AtomicU64,Ordering::Relaxed};
static TIMES: [AtomicU64;32]=[const {AtomicU64::new(0)};32];
pub struct Span(usize,std::time::Instant);
impl Span { pub fn start(i:usize)->Self {Self(i,std::time::Instant::now())} }
impl Drop for Span {fn drop(&mut self){ TIMES[self.0].fetch_add(self.1.elapsed().as_nanos() as u64,Relaxed); }}
pub fn times()->[u64;32]{std::array::from_fn(|i| TIMES[i].load(Relaxed))}
""")
    cli.write_text(cli.read_text().replace("    let cli = ", "    let start=std::time::Instant::now(); let cli = ")
                   .replace("    output.push", '    eprintln!("{} {:?} {}",start.elapsed().as_nanos(), kive_core::times(), COUNT.load(Relaxed)); output.push')+"""
use std::alloc::{GlobalAlloc,Layout,System};
use std::sync::atomic::{AtomicUsize,Ordering::Relaxed};
struct Count;
static COUNT:AtomicUsize=AtomicUsize::new(0);
unsafe impl GlobalAlloc for Count {
 unsafe fn alloc(&self, l:Layout)->*mut u8 {COUNT.fetch_add(1,Relaxed);System.alloc(l)}
 unsafe fn dealloc(&self,p:*mut u8,l:Layout){System.dealloc(p,l)}
}
#[global_allocator] static ALLOC:Count=Count;
""")
    return names


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("baseline", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(dir=ROOT/"target") as temp:
        src = Path(temp)
        for name in ["Cargo.toml","Cargo.lock"]:
            shutil.copy(args.baseline/name, src/name)
        shutil.copytree(args.baseline/"crates", src/"crates")
        names = instrument(src)
        subprocess.run(["cargo","build","--release","--locked","--offline","-p","kive-cli",
                        "--target-dir",ROOT/"target/profile41"], cwd=src, check=True)
        exe = ROOT/"target/profile41/release"/("kive.exe" if os.name=="nt" else "kive")
        root = src/"src"
        shutil.copytree(ROOT/"fixtures/m1", root)
        (root/".git").mkdir()
        (root/".git/HEAD").write_bytes(b"ref: refs/heads/main\n")
        rows = []
        for shape in ["tiny", "heavy"]:
            extra = "".join(f"Z{n} = {n}\n" for n in range(1500 if shape=="heavy" else 0))
            for mode in ["fresh","full","fresh_scoped","scoped"]:
                cmd = [exe,"--root",root]
                if not mode.startswith("fresh"):
                    cmd += ["--db",src/(shape+mode+".db")]
                if "scoped" in mode:
                    cmd.append("--scoped")
                for i in range(25):
                    x = 30 if i <= 12 else 30+i
                    (root/"settings.py").write_bytes((extra+f"MINUTES = {x}\n").encode())
                    start = time.perf_counter_ns()
                    proc = subprocess.run(cmd+["inspect-fact","session.TTL_SECONDS"],capture_output=True,check=True)
                    wall = time.perf_counter_ns()-start
                    assert json.loads(proc.stdout)["value"] == x*60
                    first, rest = proc.stderr.decode().strip().split(" ",1)
                    timers, alloc = rest.rsplit(" ",1)
                    rows.append(dict(shape=shape, mode=mode, step=i,
                                     phase="cold" if not i else ("repeat" if i<=12 else "edit"),
                                     wall=wall, main=int(first), allocations=int(alloc),
                                     **dict(zip(names,json.loads(timers)))))
        with args.out.open("w", newline="") as f:
            writer=csv.DictWriter(f,list(rows[0]),lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)


if __name__ == "__main__":
    main()
