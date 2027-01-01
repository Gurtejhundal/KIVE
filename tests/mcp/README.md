# Independent MCP client check

[independent_client.py](independent_client.py) validates the compiled `kive-mcp` stdio server using the official Python MCP SDK (`mcp`) independently of `rmcp` and Rust's test harness. It is intentionally kept outside the Cargo workspace and CI offline suite because it installs an external Python package.

## Dependency version

- Python `>= 3.10` (validated locally on CPython `3.12.16`)
- `mcp==2.4.1` (MIT; pulls in standard Pydantic/AnyIO/HTTP/pywin32 dependencies via pip/uv)

## Run with `uv`

Build the Rust binaries first, then run from the repository root:

```sh
cargo build --workspace --locked --offline
uv run --no-project --with mcp==2.4.1 python tests/mcp/independent_client.py
```

## Run with `venv` and `pip`

POSIX:

```sh
cargo build --workspace --locked --offline
python3 -m venv .venv
.venv/bin/pip install "mcp==2.4.1"
.venv/bin/python tests/mcp/independent_client.py
```

Windows PowerShell:

```powershell
cargo build --workspace --locked --offline
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install "mcp==2.4.1"
.\.venv\Scripts\python.exe tests/mcp/independent_client.py
```

Pass `--bin-dir /path/to/binaries` if testing a different build profile (for example, `target/release`). `independent_client.py` and `audit_client.py` default to `target/debug`; `demo.py` and `adaptive.py` default to `target/release`. Each script copies `fixtures/m1` into an isolated temporary directory, leaves the repository untouched, and prints a JSON summary of every check.

## Audit, scoped and compact checks

```sh
uv run --no-project --python 3.12 --with mcp==2.4.1 python tests/mcp/independent_client.py --scoped
uv run --no-project --python 3.12 --with jsonschema==4.26.0 python tests/mcp/audit_client.py
uv run --no-project --python 3.12 --with jsonschema==4.26.0 python tests/mcp/audit_client.py --scoped --metrics
uv run --no-project --python 3.12 --with jsonschema==4.26.0 python tests/mcp/audit_client.py --scoped --strategy persistent --metrics
uv run --no-project --python 3.12 --with jsonschema==4.26.0 python tests/mcp/audit_client.py --compact
```

`audit_client.py`, `demo.py`, and `adaptive.py` all accept `--bin-dir`. In M4.2, `--compact` reduces tool-schema and default response bytes while preserving all authoritative evidence fields; note that compact wire/payload byte counts are **not** measured AI token reductions.

The scoped SDK run compares MCP with full CLI output. The sanitized Windows environment omits USERDOMAIN. SID partitioning allows zero same-policy parses with or without forwarding that variable. The first full CLI query additionally parses rates and billing when only scoped facts have been requested. The separate raw client validates both schemas and actual UTF-8 size, cancellation under contention, conflict detection, positional edges, bounded protocol errors, root substitution and EOF.

## M4.1 SDK exercise

Build the locked release workspace. Run `uv run --no-project --python 3.12 --with mcp==2.4.1 --with jsonschema==4.26.0 python tests/mcp/adaptive.py` to compare a live auto server against scoped fresh CLI results, test a restart, concurrent calls, output schemas, a tight budget and explicit persistence. Timing-dependent decisions are displayed. Pure Rust tests cover deterministic model inputs. Run the existing wire suite with `--scoped --strategy persistent --metrics` for the extended schema.
