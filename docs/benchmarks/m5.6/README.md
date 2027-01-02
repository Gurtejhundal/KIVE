# M5.6 Matched Eight-Repository Evaluation (`python-flat-v5`)

**Branch:** `m5.6-selective-verification` (local, **unpushed & unmerged**) · **Verifier policy:** `python-flat-v5/ts-0.27.3/python-0.25.0/selective-v1` · **Binary:** `target/release/kive-mcp` · **Execution:** Offline only (`0` target Python executions, `0` LLM calls, `0` downloads, `\$0` paid APIs).

Raw sanitized outputs: [data/coverage_eval.json](data/coverage_eval.json) · [data/live_plan.json](data/live_plan.json) · [MANIFEST.json](MANIFEST.json).

---

## 1. Matched Before-and-After Comparison (8 Unmodified Pinned Repos, 66 Non-Test `.py` Files)

Source discovery (`find_source`) and verified knowledge (`inspect_fact`) are kept **strictly separate**. Unmodified upstream repositories are kept **strictly separate** from derived overlays.

| Metric | M5.4 (`python-flat-v3`) | M5.5 (`python-flat-v4`) | M5.6 (`python-flat-v5` Selective) |
|---|---:|---:|---:|
| Non-test `.py` files | `66` | `66` | `66` |
| `KI-21` false `sensitive` drops | `11 / 66` (`16.7%`) | `0 / 66` (`0.0%`) | **`0 / 66` (`0.0%`)** *(after hardening)* |
| Source discovery at repo root (`find_source`) | `0 / 8` | `24 / 24` *(sampled)* | **`24 / 24` (`100.0%`)** |
| Constant symbols probed (`inspect_fact`) | `17` *(sampled)* | `35` *(capped `facts[:8]`/repo)* | **`57`** *(all top-level pure constants)* |
| Verified — full-module (`static_*`) | `0` | `8` | **`11 / 57` (`19.3%`)** (`2/66` files) |
| Verified — selective (`selective_static_*`) | n/a | n/a | **`0 / 57` (`0.0%`)** |
| False verified conclusions | `0` | `0` | **`0`** |
| `unknown` (conservative abstention) | `17` | `27` | **`46 / 57` (`80.7%`)** |
| `restricted` (false drops on real code) | `11` *(silent)* | `0` | **`0`** |
| Stale knowledge reuse | `0` | `0` | **`0`** |

> **Note on `8` vs `11`:** M5.5 probed at most `8` constants per repo (`facts[:8]`), capping `requests/src/requests/__version__.py` below its full `10` constants. M5.6 probes **all `57`** top-level pure constant bindings across all `66` files, yielding all `10` `requests.__version__` constants plus `dotenv.version.__version__` (`11/57`).

---

## 2. Exact Conservative Abstention Taxonomy (`46 / 57` Upstream Symbols)

| Abstention Reason Class | Symbols | Share | Representative Real-World Cause |
|---|---:|---:|---|
| `top_level_future_import_statement` | `21` | `45.7%` | Files starting with `from __future__ import annotations` that also contain `if`/`try`/`assert`/calls (`tomli/_parser.py`, `tomli/_re.py`, `requests/{__init__,auth,compat,utils}.py`, `click/{_winconsole,core,shell_completion,termui}.py`). Notably, `tomli.__all__` and `tomli.__version__` passed `tomli/__init__.py` as `selective_eligible` and were stopped by `check_imports_pure("tomli._parser")`! |
| `dynamic_namespace_hazard` | `15` | `32.6%` | `bottle.py` (`exec`, `eval`, `compile`, `__import__`, `setattr`), `six.py` (`exec`, `globals`, `setattr`, `delattr`, `__import__`), `requests/{adapters,models}.py` (`setattr`). |
| `top_level_expression_statement` | `8` | `17.4%` | `six/documentation/conf.py` (`sys.path.append(...)` / `sys.path.pop()`). |
| `non_static_assignment` | `2` | `4.3%` | `iniconfig/src/iniconfig/_parse.py` (`_OTHER_LINE_SEPARATORS = re.compile(...)`). |

---

## 3. Engine Processing Time (Release Binary, `--scoped --large-workspace`)

| Operation | Probes | Mean (ms) | Median (ms) | Max (ms) |
|---|---:|---:|---:|---:|
| `inspect_fact` | `57` | `43.756` | `27.910` | `154.636` |
| `find_source` | `24` | `110.121` | `83.827` | `359.817` |

*(Timings include full directory enumeration on Windows per query across complete upstream repository trees; see `KI-06`.)*

---

## 4. Key Root Probes & Separate Derived Mixed-Module Overlay

- **Key root probes (`5/5` passed):** `bottle.Bottle` (`source`, `--max-bytes 32768`), `six.PY3` (`source`), `itsdangerous.signer.Signer` (`source`), `requests.__version__.__build__` (`verified`, `144386`), `dotenv.version.__version__` (`verified`, `"1.2.5"`).
- **Separate derived mixed-module overlay (`derived_mixed_overlay`, `9/9` passed, `0` stale reuse):** tests `mixapp.cfg.TIMEOUT` alongside pure `float`/`list`/`dict` siblings, pure zero-base `class Schema`, `def bump()` mutating unrelated `global MUT`, multi-name import from `pure.py`, equal-value rewrite, value edit, import side-effect invalidation (`setup()` added to `pure.py`), delete/restore, and cross-session SQLite restart reuse (`parses == 0`).

---

## 5. Honest Research Takeaway

Selective symbol-level verification **works cleanly** when mixed modules contain genuinely side-effect-free siblings (`9/9` overlay, `4/4` adversarial Rust tests) — yet adds **`0/57`** verified symbols on unmodified general-purpose Python libraries under strict zero-execution soundness. Real upstream Python modules rarely separate constants from import-time control flow, external imports, regex compilation, or dynamic helpers (for instance, `click._winconsole.PyBUF_SIMPLE` literally depends on `assert sys.platform == "win32"`). Refusing to assume unrelated-looking statements are harmless preserves KIVE's zero-false-verified guarantee.
