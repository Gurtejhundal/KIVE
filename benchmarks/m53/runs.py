"""Exclusive local research artifacts. Never infer a clean source tree from HEAD."""
import argparse
import atexit
import hashlib
import json
import os
import platform
import re
import subprocess
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BINARY = ROOT / "target" / "release" / ("kive-mcp.exe" if os.name == "nt" else "kive-mcp")


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write(path, data):
    with path.open("x", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
        f.write("\n")


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT, text=True, stderr=subprocess.PIPE).strip()


def new_run(kind, config, out=None, binary=BINARY):
    out = Path(out) if out else ROOT / "target" / "m531" / (kind + "-" + uuid.uuid4().hex)
    out.mkdir(parents=True, exist_ok=False)
    # Include untracked benchmark/test sources in the identity of local revisions.
    roots = ("Cargo.lock", "Cargo.toml", "crates", "benchmarks", "fixtures", "tests")
    if (ROOT / ".git").exists():
        files = git("ls-files", "-c", "-o", "--exclude-standard", "--", *roots).splitlines()
        commit, dirty = git("rev-parse", "HEAD"), bool(git("status", "--porcelain"))
    else:
        # An exported source snapshot has no independently observable Git identity.
        commit = dirty = None
        files = [f.relative_to(ROOT).as_posix() for name in roots
                 for f in ([ROOT / name] if (ROOT / name).is_file() else (ROOT / name).rglob("*"))
                 if "__pycache__" not in f.parts and not f.is_symlink()]
    sources = {name: sha(ROOT / name) for name in sorted(files) if (ROOT / name).is_file()}
    meta = dict(milestone="M5.3.1", kind=kind, run_id=uuid.uuid4().hex,
                utc=datetime.now(timezone.utc).isoformat(), base_commit=commit,
                dirty=dirty, source_files=sources,
                source_sha256=hashlib.sha256(json.dumps(sources, sort_keys=True).encode()).hexdigest(),
                platform=platform.platform(), cpu=platform.processor(), logical_cpus=os.cpu_count(),
                python=sys.version, config=config, binary_sha256=sha(binary) if binary else None)
    write(out / "run.json", meta)
    return out


def arguments(description):
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("--out", type=Path, help="New directory only")
    return parser


def model_stage(stage, config):
    """One exclusive stage per experiment. Both stages share a bounded ledger."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--run-id", required=True, help="Same ID for ablation and benchmark")
    run_id = parser.parse_args().run_id
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", run_id):
        parser.error("invalid run ID")
    parent = ROOT / "target" / "m531" / ("model-" + run_id)
    parent.mkdir(parents=True, exist_ok=True)
    lock = parent / "writer.lock"
    lock.touch(exist_ok=False)
    atexit.register(lock.unlink, missing_ok=True)
    out = new_run(stage, {**config, "experiment_id": run_id}, parent / stage)
    print(f"New stage: {out}")
    return out, parent / "budget.json"


def ledger_for(api, out, path):
    meta = json.loads((out / "run.json").read_bytes())
    identity = dict(experiment=out.parent.name, model=api.EXPECTED_DIGEST,
                    source=meta["source_sha256"], binary=meta["binary_sha256"], commit=meta["base_commit"])
    return api.BudgetLedger(path, 500, 90.0, milestone="M5.3.1", identity=identity)


def preflight(api, out):
    version = api._api("version")["version"]
    tags = api._api("tags")["models"]
    matches = [m for m in tags if m["name"] == api.MODEL_NAME and m["digest"] == api.EXPECTED_DIGEST]
    if len(matches) != 1 or not version:
        raise RuntimeError("model or runtime identity not confirmed")
    write(out / "runtime.json", dict(version=version, model=api.MODEL_NAME, digest=matches[0]["digest"],
                                     quantization=matches[0].get("details", {}).get("quantization_level")))


def chat(api, ledger, payload):
    """Count attempted calls before dispatch, including failures before trace construction."""
    ledger.record_chat_call()
    with (ledger.path.parent / "attempts.jsonl").open("a", encoding="utf-8") as sink:
        event = dict(number=ledger.calls_used,
                     request_sha256=hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest())
        sink.write(json.dumps(dict(event, state="started")) + "\n")
        sink.flush()
        try:
            result = api._api("chat", payload)
        except Exception as exc:
            sink.write(json.dumps(dict(event, state="failed", error=type(exc).__name__)) + "\n")
            raise
        sink.write(json.dumps(dict(event, state="received", stop=result.get("done_reason"))) + "\n")
        return result
