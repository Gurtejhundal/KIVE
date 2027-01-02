# KIVE M5.5 — Before-vs-After Real-Repository Coverage Evaluation

**Branch:** `m5.5-capability-expansion` (local, **unpushed & unmerged**) · **Policy:** `python-flat-v4/ts-0.27.3/python-0.25.0/values-v1` · **Raw data:** [coverage_eval.json](data/coverage_eval.json) · **Manifest:** [MANIFEST.json](MANIFEST.json).

Offline deterministic evaluation only (zero LLM calls, zero downloads, zero paid APIs, zero target Python execution).

---

## 1. Before (`M5.4`, `python-flat-v3`) vs After (`M5.5`, `python-flat-v4` + `KI-21`)

Same **8 pinned unmodified open-source Python repositories** (`66` non-test `.py` files):

| Metric (Unmodified Repos at Root `.`) | M5.4 (`v3` baseline) | **M5.5 (`v4` + `KI-21`)** | Change |
|---|---:|---:|---|
| Files silently dropped by `sensitive(&text)` (`KI-21`) | `11 / 66` (`16.7%`) | **`0 / 66` (`0.0%`)** | **`-11` false exclusions eliminated** |
| `find_source` sampled probes at repo root `.` | `0 / 8` (`0.0%`) | **`24 / 24` (`100%`)** *(Note: `bottle.Bottle` needs `--max-bytes 32768`, verified line `585` / `24,489 B`)* | Nested `src/` + `KI-21` unlocked root discovery |
| `inspect_fact` verified exact on unmodified repos | `0 / 17` probes (`0 / 66` files) | **`8` exact verified facts** (`2` full modules: `requests.__version__`, `dotenv.version`) | First genuine unmodified upstream verifications |
| False verified conclusions | `0` | **`0`** | Preserved |
| Stale knowledge reuse (derived overlay + tests) | `0` | **`0`** | Preserved |
| `restricted` false positives on ordinary library code | `11 / 66` silent drops | **`0` false positives** (explicit `Response::Restricted` for real secrets) | Safe + discoverable |

### Key M5.4 Showcase Probes Directly at Repo Root `.`

| Repo | Op | Query | M5.4 (`v3`) | **M5.5 (`v4` + `KI-21`)** | Match AST Oracle? |
|---|---|---|---|---|---|
| `bottle` | `s` | `bottle.Bottle` | `unknown` (`sensitive` excluded!) | `source` line `585` (`24,489 B` w/ `--max-bytes 32768`; default `16K` reports exact budget error) | **Yes** |
| `six` | `s` | `six.PY3` | `unknown` (`sensitive` excluded!) | **`source`** | **Yes** |
| `itsdangerous` | `s` | `itsdangerous.signer.Signer` | `unknown` (`sensitive` excluded!) | **`source`** | **Yes** |
| `requests` | `f` | `requests.__version__.__build__` | `unknown` (`expected a decimal integer`) | **`verified`: `144386` (`0x023402`)** | **Yes** |
| `python-dotenv` | `f` | `dotenv.version.__version__` | `unknown` (`unsupported integer expression`) | **`verified`: `"1.2.5"`** | **Yes** |

---

## 2. Incremental Capability Ablation (`66` Non-Test `.py` Files)

| Progressive Capability Stage | Files Fully Static-Eligible | Delta | Examples Unlocked |
|---|---:|---:|---|
| `v3` baseline (flat decimal `int` only) | `0 / 66` | — | None |
| `+ hex/bin/oct + leading docstring` | `0 / 66` | `0` | Still blocked by `str`/`bool` in metadata files |
| `+ str / bool / tuple / AnnAssign` | **`2 / 66` (`3.03%`)** | **`+2`** | `python-dotenv/src/dotenv/version.py`, `requests/src/requests/__version__.py` (`8` exact facts verified!) |
| `+ undecorated def coexistence` | **`3 / 66` (`4.55%`)** | **`+1`** | Additional `click` utility module (still `class`/top-level control-flow gated elsewhere) |

*(Note: Honest negative finding — expanding scalar/docstring/def rules safely without building a Python interpreter lifts full-file static verification from `0%` to `3.0–4.5%` on general-purpose libraries, while `find_source` jumps to `100%` of sampled root probes. The remaining `~95%` of library files legitimately contain `class` bodies, `if`/`try` guards, runtime calls, mutable `list`/`dict`/`set`, or multi-name/wildcard imports.)*

---

## 3. Separate Derived `src/`-Package Overlay (`derived_package_overlay`)

Strictly separated from unmodified upstream metrics (`coverage_eval.json -> derived_package_overlay`):
- `src/app/__init__.py` (`"""App config."""`, `PORT_HEX = 0x1f90`, `ENABLED = True`, `VERSION = "2.1.0"`)
- `src/app/limits.py` (`from . import PORT_HEX`, `from . import ENABLED`, `MAX_WAIT = 0o74`, `PAIR = (PORT_HEX, ENABLED)`)
- `src/app/net/http.py` (`from ..limits import MAX_WAIT`, `from .. import VERSION`, `TAG = "http-" + VERSION`, `TIMEOUT = MAX_WAIT * 2`)
- **Result: `6 / 6` checks passed (`overlay_ok: true`, `0` stale):** `TAG = "http-2.1.0"`, `TIMEOUT = 120`, `PAIR = {"type":"tuple","items":[8080,true]}`, equal-value rewrite (`0o74 → 60` ⇒ `120`), dependency edit (`60 → 30` ⇒ `60`), deleted dependency ⇒ `unknown`.

---

## 4. Validation Ledger

- `cargo fmt --all -- --check`: **PASSED**
- `cargo clippy --workspace --all-targets --locked --offline -- -D warnings`: **PASSED**
- `cargo test --workspace --locked --offline`: **`70 passed, 0 failed, 1 ignored`** (`profile_m532`) — includes new `sensitive` unit tests (2) and `v4_capabilities` integration tests (3)
- `cargo build --workspace --release --locked --offline`: **PASSED**
- `.github/check_licenses.py`: **`128` registry packages reviewed, PASSED** (zero new dependencies)
- Independent MCP validation clients (`target/release`): **`8 / 8` PASSED** (`independent_client` default & `--scoped`, `audit_client` default / `--scoped --metrics` / `--scoped --strategy persistent --metrics` / `--compact`, `demo.py`, `adaptive.py`)
- `benchmarks/m55/test_m55_harness.py` (`KI-22`): **PASSED** (zero cross-arm prompt leak, loop guard, failure attribution)
- `benchmarks/m5/test_budget_safety.py`: **PASSED**
- *Expected historical-baseline note:* `benchmarks/m54/test_m54.py` fails on its frozen `v3` oracle expecting `req_ver.__build__ = 0x023402` to return `unknown`, because `python-flat-v4` now legitimately verifies `0x023402` as `144386`. Do **not** alter historical M5.4 artifacts.
