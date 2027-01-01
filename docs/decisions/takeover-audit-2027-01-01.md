# Takeover audit findings and proposed changes (2027-01-01)

**Mode:** Audit and planning only. Zero Rust implementation files, Cargo manifests, lockfiles, tests, or historical benchmark archives were modified during this takeover.

All findings below were verified directly against the working tree at `HEAD 58774bf` (plus uncommitted local M3, M3-audit, M4, and M4.1 changes).

## Summary of findings

No **Critical** correctness defect or stale-answer exploit was reproduced inside KIVE's documented threat model and verification scope.

### High
1. **Unapplied — None newly confirmed.** The two High issues recorded in [../m3-audit.md](../m3-audit.md) were independently verified as fixed in source and passing regression tests:
   - Hard-link rejection on opened handles (`workspace.rs::single_link`) and DB/sidecar preflight (`store.rs::validate_regular` for main DB, `-journal`, `-wal`, `-shm`).
   - Canonical root comparison on every MCP `call_tool` dispatch (`crates/mcp/src/server.rs:283`).
   - *Residual risk (inherent to mutable paths):* TOCTOU window between `validate_regular` and SQLite's own open, and between root check and file reads on adversarial parent directory swaps. Documented; not fixable purely without pinned immutable inputs or OS directory-fd capabilities.

### Medium
1. **M4.1 `auto` regresses on held-out histories and stays behind `persistent` — verified from archived raw data (`docs/benchmarks/m4.1/raw.csv`, 10,455 rows).**
   - Held-out `n=432`: `auto` median `4.27 ms` vs fixed `persistent` `3.84 ms` (+11.2% median gap), cumulative `3,102.1 ms` vs `3,004.4 ms` (+3.3%), accuracy `80.8%` (`83` slower choices, `63` switches).
   - **Root cause in `strategy.rs:66-85, 124-126`:** When an edit occurs while `persistent`, `observe()` resets `parse_ns = 0` and `same = 0`, forcing two full fresh parses before re-entry; and the hardcoded `1.4 ms` setup + `1.5 ms` entry barrier + `P/4` decode ratio are calibrated to one Ryzen 7 Windows host rather than measured per-host decode cost.
   - **Proposal:** Do **not** tune coefficients on held-out M4.1 seeds (`156139`, `864197`). Keep `--strategy auto` experimental and opt-in; keep default `full` / mandatory `persistent` when `--db` is set.
2. **Global writer semaphore serializes `auto` calls even when `fresh` is selected (`crates/mcp/src/server.rs:103-112, 138-140, 174-176`).**
   - `Session::db()` returns `Some(...)` for `--strategy auto --db ...`, so `writer_permit()` acquires the single global permit before `Session::query` decides whether SQLite will be touched. Under concurrent MCP load, `auto` serializes independent fresh reads.
   - **Proposal (after review):** Expose a read-only peek or split selection outside `spawn_blocking` so `writer_permit()` is acquired only when `persistent` is actually chosen—taking care not to regress race behavior or permit retention on cancellation.
3. **Cross-platform CI gap (M3, M4, M4.1 unverified on Linux and macOS).**
   - Only Windows (`x86_64-pc-windows-gnu`, Rust `1.101.0`) has run locally. Unix `O_NOFOLLOW`/`O_NONBLOCK`, `nlink()`, `geteuid()`, and `stdio_pipes()` non-blocking Linux FIFO reopening have not executed on Linux/macOS CI for M3/M4/M4.1.
   - `.github/workflows/rust.yml` also does not run `cargo build --release --workspace --locked` or Python MCP client tests (`tests/mcp/*`).
   - **Proposal:** After authorization to commit/push, run full GitHub Actions matrix (Ubuntu, Windows, macOS) and consider adding an opt-in or separate workflow job for `independent_client.py` and `audit_client.py` with pinned versions.

### Low
1. **Stale/minor doc inconsistencies:**
   - `tests/mcp/README.md` refers to `"both MCP clients"` in `AGENTS.md`, while `tests/mcp/` now has 4 scripts (`independent_client.py`, `audit_client.py`, `demo.py`, `adaptive.py`).
   - `docs/m3.md` line 66 notes `"local Windows run (2027-01-01...): ... all 14 checks passed"` without noting the later audit update added `audit_client.py` and switched the 14th check name to `windows_sid_reuse_sanitized_environment`.
   - `docs/m3.md` notes `"Cross-platform CI validation on Linux and macOS has not run for M3 yet"` (accurate, applies equally to M4 and M4.1).
2. **`strategy.rs` history key omits `branch` (`crates/engine/src/strategy.rs:195-210`).**
   - Switching Git branches inside one long-lived MCP server can briefly reuse a parse-cost estimate from the previous branch (never affects correctness).
   - **Proposal (optional):** Include branch label in key only if persistent branch switching inside one server becomes a real workload; otherwise document.
3. **Case-insensitive directory conflict blind spot on Windows (`crates/engine/src/workspace.rs:212-218`).**
   - `selected()` matches competing directory names case-sensitively (`cmp(module)`), so `Base/` alongside `base.py` on Windows is not flagged (note Python 3 itself matches `.py` module names case-sensitively). Documented as low-priority parity detail.
4. **Scoped discovery can hit `MAX_VISITS` slightly earlier than `verifier.rs` (`crates/engine/src/scoped.rs:64-73`).**
   - `pending.len() + expr.names.len() > remaining` counts queued duplicate references against `remaining` before deduplicating via `seen`, which is conservatively safe (fails closed with `Unknown`) and could theoretically disagree with full mode right at the 4,096-visit boundary.
5. **Cancellation error code (`crates/mcp/src/server.rs:300`).**
   - Cancelled requests return `McpError::internal_error` (`-32603`) instead of suppressing the response or returning `-32800`. Safe and tested by `audit_client.py`; verify client compatibility before changing.
6. **Manual `outputSchema` in `crates/mcp/src/server.rs:437-465`.**
   - `execution` and `io` sub-objects omit `required` arrays; `audit_client.py` validates current outputs, though missing fields would not be rejected by schema alone.
7. **CLI vs MCP startup check asymmetry on `--strategy auto --db nonexistent_dir/db.sqlite`.**
   - CLI succeeds on `cold_start` (never touches `db`), whereas MCP fails fast at startup in `configure()` (`validate_cache_path`). Reasonable for a long-lived server, worth keeping documented.
8. **`--scoped` forces `stats.io` serialization in MCP (`crates/engine/src/lib.rs:233`).**
   - `stats.io.enabled = options.metrics || options.scoped` enlarges every scoped MCP payload (counting against `max_bytes`) even without `--metrics`. Intentional per existing `crates/mcp/src/main.rs:34` comment; document clearly for M5 budget parity between Arms B/C/D!
9. **Local `Cargo.lock` / `.gitignore` note on `tests/mcp/audit_client.py`.**
   - `audit_client.py` hardcodes `target/debug/kive-mcp`, so `--scoped --strategy persistent --metrics` exercises the debug binary rather than `target/release`. Adding an optional `--bin-dir` flag would align it with `independent_client.py`.
10. **Windows `validate_regular` uses `.read(true)` open (`crates/engine/src/store.rs:58-64`).**
    - Transient exclusive sharing holds (e.g., AV scanner) could trigger `"cannot inspect cache file"` instead of retrying. Low likelihood; note under Windows operational behavior.

## Proposed action sequence (awaiting maintainer approval)

No Rust edits will be made until approved. Recommended sequence:
1. Decide whether to accept the current M3-audit, M4, and M4.1 Rust code as-is for logical-commit staging and Linux/macOS CI validation (recommended before touching `server.rs` or `strategy.rs`).
2. Keep M4.1 `auto` unchanged (do not tune on held-out seeds); optionally apply the Low/Medium `server.rs` fixes (writer-permit acquisition after `auto` decision, `outputSchema` `required` fields, `--bin-dir` on `audit_client.py`) in a separate reviewed commit.
3. Proceed to offline M5 runner skeleton only (`benchmarks/m5/` with mock adapter, per [../m5-plan.md](../m5-plan.md)) before requesting any paid API pilot authorization.
