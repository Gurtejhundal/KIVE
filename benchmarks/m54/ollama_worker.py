"""Isolated local Ollama worker-reset orchestrator & atomic budget ledger for M5.4.

Hard limits enforced on every HTTP inference call:
- max_calls = 400 (includes smoke, sacrificial probes, priming calls, failures, retries)
- max_minutes = 60.0 (monotonic live inference wall clock)
- Localhost only (OLLAMA_NO_CLOUD=1, zero paid APIs, zero remote endpoints)
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parent.parent
DEFAULT_OLLAMA_EXE = REPO_ROOT / "target" / "ollama-local" / "ollama.exe"
DEFAULT_OLLAMA_MODELS = REPO_ROOT / "target" / "ollama-local" / "models"


class BudgetExceededError(RuntimeError):
    """Raised when the hard 400-call or 60-minute M5.4 budget is reached."""


class BudgetLedger:
    """Persistent single-writer ledger accounting for every live Ollama HTTP call."""

    def __init__(
        self,
        ledger_path: Path,
        max_calls: int = 400,
        max_minutes: float = 60.0,
        milestone: str = "M5.4",
    ) -> None:
        self.ledger_path = ledger_path
        self.max_calls = max_calls
        self.max_minutes = max_minutes
        self.milestone = milestone
        self.ledger_path.parent.mkdir(parents=True, exist_ok=True)
        self.calls_log = self.ledger_path.parent / "calls.jsonl"
        if ledger_path.is_file():
            self.data = json.loads(ledger_path.read_text(encoding="utf-8"))
            if self.data.get("milestone") != milestone:
                raise ValueError(f"ledger milestone mismatch: {self.data.get('milestone')} != {milestone}")
        else:
            self.data = {
                "milestone": milestone,
                "max_calls": max_calls,
                "max_minutes": max_minutes,
                "calls_made": 0,
                "calls_by_kind": {},
                "elapsed_live_seconds": 0.0,
                "total_prompt_eval_tokens": 0,
                "total_cached_prompt_tokens": 0,
                "total_eval_tokens": 0,
                "stopped_reason": None,
            }
            self._save()

    def _save(self) -> None:
        tmp = self.ledger_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, indent=2) + "\n", encoding="utf-8")
        tmp.replace(self.ledger_path)

    def remaining_calls(self) -> int:
        return self.max_calls - int(self.data["calls_made"])

    def check_available(self, needed: int = 1) -> None:
        if self.data["calls_made"] + needed > self.max_calls:
            self.data["stopped_reason"] = f"max_calls_reached:{self.data['calls_made']}/{self.max_calls}"
            self._save()
            raise BudgetExceededError(self.data["stopped_reason"])
        if self.data["elapsed_live_seconds"] >= self.max_minutes * 60.0:
            self.data["stopped_reason"] = f"max_minutes_reached:{self.data['elapsed_live_seconds']:.1f}s"
            self._save()
            raise BudgetExceededError(self.data["stopped_reason"])

    def record(self, kind: str, wall_s: float, resp: dict[str, Any], meta: dict[str, Any] | None = None) -> int:
        self.data["calls_made"] += 1
        self.data["elapsed_live_seconds"] = round(float(self.data["elapsed_live_seconds"]) + wall_s, 4)
        by_kind = self.data["calls_by_kind"]
        by_kind[kind] = int(by_kind.get(kind, 0)) + 1
        p_tok = int(resp.get("prompt_eval_count") or 0)
        c_tok = int(resp.get("prompt_eval_cached_count") or 0)
        e_tok = int(resp.get("eval_count") or 0)
        self.data["total_prompt_eval_tokens"] += p_tok
        self.data["total_cached_prompt_tokens"] += c_tok
        self.data["total_eval_tokens"] += e_tok
        self._save()
        entry = {
            "call_index": self.data["calls_made"],
            "kind": kind,
            "wall_ms": round(wall_s * 1000.0, 2),
            "prompt_eval_count": resp.get("prompt_eval_count"),
            "prompt_eval_cached_count": resp.get("prompt_eval_cached_count"),
            "eval_count": resp.get("eval_count"),
            "load_duration_ms": round((resp.get("load_duration") or 0) / 1e6, 2),
            "prompt_eval_duration_ms": round((resp.get("prompt_eval_duration") or 0) / 1e6, 2),
            "eval_duration_ms": round((resp.get("eval_duration") or 0) / 1e6, 2),
            "total_duration_ms": round((resp.get("total_duration") or 0) / 1e6, 2),
            "done_reason": resp.get("done_reason"),
            **(meta or {}),
        }
        with self.calls_log.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, sort_keys=True) + "\n")
        return int(self.data["calls_made"])


class IsolatedOllamaWorker:
    """Spawns and terminates a fresh single-slot localhost Ollama server process."""

    def __init__(
        self,
        model: str = "qwen2.5-coder:3b",
        port: int = 11439,
        ollama_exe: Path = DEFAULT_OLLAMA_EXE,
        models_dir: Path = DEFAULT_OLLAMA_MODELS,
        num_ctx: int = 8192,
    ) -> None:
        self.model = model
        self.port = port
        self.base_url = f"http://127.0.0.1:{port}"
        self.ollama_exe = ollama_exe
        self.models_dir = models_dir
        self.num_ctx = num_ctx
        self.proc: subprocess.Popen[bytes] | None = None
        self.model_digest: str | None = None
        self.runtime_version: str | None = None
        self.worker_generation = 0

    def start_fresh(self, timeout_s: float = 30.0) -> None:
        self.stop()
        env = os.environ.copy()
        env["OLLAMA_HOST"] = f"127.0.0.1:{self.port}"
        env["OLLAMA_MODELS"] = str(self.models_dir.resolve())
        env["OLLAMA_NO_CLOUD"] = "1"
        env["OLLAMA_NUM_PARALLEL"] = "1"
        env["OLLAMA_MAX_LOADED_MODELS"] = "1"
        env["OLLAMA_KEEP_ALIVE"] = "5m"
        self.proc = subprocess.Popen(
            [str(self.ollama_exe), "serve"],
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        self.worker_generation += 1
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            if self.proc.poll() is not None:
                raise RuntimeError(f"ollama serve exited early with {self.proc.returncode}")
            try:
                ver = self._get_json("/api/version", timeout=2.0)
                tags = self._get_json("/api/tags", timeout=2.0)
                self.runtime_version = ver.get("version")
                for m in tags.get("models", []):
                    if m.get("name") == self.model:
                        self.model_digest = m.get("digest")
                        break
                if self.model_digest is None:
                    raise RuntimeError(f"model {self.model!r} not found in local Ollama store")
                return
            except urllib.error.URLError:
                time.sleep(0.25)
        self.stop()
        raise TimeoutError(f"ollama serve did not become ready within {timeout_s}s")

    def stop(self) -> None:
        if self.proc is not None and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=10.0)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(timeout=5.0)
        self.proc = None

    def __enter__(self) -> IsolatedOllamaWorker:
        self.start_fresh()
        return self

    def __exit__(self, *_: Any) -> None:
        self.stop()

    def _get_json(self, path: str, timeout: float = 10.0) -> dict[str, Any]:
        with urllib.request.urlopen(f"{self.base_url}{path}", timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def chat(
        self,
        ledger: BudgetLedger,
        messages: list[dict[str, str]],
        kind: str,
        num_predict: int = 128,
        temperature: float = 0.0,
        seed: int = 5402027,
        timeout: float = 180.0,
        meta: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any], float]:
        ledger.check_available(1)
        payload = {
            "model": self.model,
            "messages": messages,
            "stream": False,
            "keep_alive": "5m",
            "options": {
                "temperature": temperature,
                "seed": seed,
                "num_ctx": self.num_ctx,
                "num_predict": num_predict,
            },
        }
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            f"{self.base_url}/api/chat",
            data=data,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        t0 = time.monotonic()
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                parsed = json.loads(resp.read().decode("utf-8"))
        except Exception as exc:
            wall_s = time.monotonic() - t0
            ledger.record(kind, wall_s, {}, {**(meta or {}), "error": str(exc)[:200]})
            raise
        wall_s = time.monotonic() - t0
        ledger.record(
            kind,
            wall_s,
            parsed,
            {
                "worker_gen": self.worker_generation,
                "prompt_sha256": hashlib.sha256(
                    json.dumps(messages, sort_keys=True).encode("utf-8")
                ).hexdigest()[:16],
                **(meta or {}),
            },
        )
        return parsed, wall_s


def verify_cold_worker_experimentally(
    worker: IsolatedOllamaWorker,
    ledger: BudgetLedger,
    probe_prompt: str = "Reply with only OK.",
) -> tuple[bool, dict[str, Any]]:
    """Run a sacrificial probe on a separate fresh worker, then restart a clean target worker."""
    worker.start_fresh()
    msgs = [{"role": "user", "content": probe_prompt}]
    # First call on sacrificial worker populates KV cache; confirm second call hits cache,
    # proving our server actually caches prefixes, then kill and restart fresh for the target.
    p1, w1 = worker.chat(ledger, msgs, kind="sacrificial_probe_cold", num_predict=8)
    p2, w2 = worker.chat(ledger, msgs, kind="sacrificial_probe_warm", num_predict=8)
    c1 = p1.get("prompt_eval_cached_count")
    c2 = p2.get("prompt_eval_cached_count")
    passed = (c1 == 0) and (isinstance(c2, int) and c2 > 0)
    # Restart a completely fresh target worker process for actual benchmark calls.
    worker.start_fresh()
    receipt = {
        "sacrificial_passed": passed,
        "probe_cold_cached": c1,
        "probe_cold_load_ms": round((p1.get("load_duration") or 0) / 1e6, 2),
        "probe_cold_wall_ms": round(w1 * 1000.0, 2),
        "probe_warm_cached": c2,
        "probe_warm_wall_ms": round(w2 * 1000.0, 2),
        "runtime_version": worker.runtime_version,
        "model_digest": worker.model_digest,
    }
    return passed, receipt
