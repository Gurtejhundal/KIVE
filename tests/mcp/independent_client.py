"""Portable end-to-end validation of `kive-mcp` using the official Python MCP SDK.

Tested dependency version:
    mcp==2.4.1 (MIT) on Python >= 3.10 (validated locally on CPython 3.12.16)

Usage (from the repository root after `cargo build --workspace --locked --offline`):
    uv run --no-project --with mcp==2.4.1 python tests/mcp/independent_client.py

Or with an isolated virtual environment:
    python3 -m venv .venv
    .venv/bin/pip install "mcp==2.4.1"
    .venv/bin/python tests/mcp/independent_client.py

Optional flags:
    --bin-dir PATH   Directory containing `kive` and `kive-mcp` (default: target/debug)
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import shutil
import subprocess
import tempfile
from importlib.metadata import version as pkg_version
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import get_default_environment, stdio_client
from mcp.shared.exceptions import MCPError

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURES = REPO_ROOT / "fixtures" / "m1"
EXE_SUFFIX = ".exe" if os.name == "nt" else ""


def strip_diag(obj: object) -> object:
    if isinstance(obj, dict):
        return {k: v for k, v in obj.items() if k != "diagnostics"}
    return obj


def run_cli(
    kive_cli: Path,
    root: Path,
    db: Path | None,
    args: list[str],
    fresh: bool = False,
) -> tuple[int, dict, dict]:
    cmd = [str(kive_cli), "--root", str(root)]
    if db is not None:
        cmd += ["--db", str(db)]
    if fresh:
        cmd.append("--fresh")
    cmd += ["--stats"] + args
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", check=False)
    body = json.loads(proc.stdout)
    stats = json.loads(proc.stderr)
    return proc.returncode, body, stats


def parse_tool_result(result) -> tuple[dict, bool, str]:
    is_error = bool(result.is_error)
    text = result.content[0].text
    parsed = json.loads(text)
    assert result.structured_content == parsed, (
        f"structured_content mismatch: {result.structured_content} vs {parsed}"
    )
    return parsed, is_error, text


async def open_and_run(params: StdioServerParameters, fn):
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            init = await session.initialize()
            return init, await fn(session, init)


async def run_validation(bin_dir: Path, scoped: bool = False) -> dict:
    kive_mcp = bin_dir / f"kive-mcp{EXE_SUFFIX}"
    kive_cli = bin_dir / f"kive{EXE_SUFFIX}"
    if not kive_mcp.is_file() or not kive_cli.is_file():
        raise SystemExit(
            f"Missing binaries in {bin_dir}. Run `cargo build --workspace --locked --offline` first."
        )

    mcp_ver = pkg_version("mcp")
    default_env = get_default_environment()
    report: dict = {
        "client_sdk": f"python mcp {mcp_ver}",
        "os": os.name,
        "checks": [],
        "windows_userdomain_in_default_mcp_env": (
            "USERDOMAIN" in default_env if os.name == "nt" else None
        ),
    }

    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        src = tmp_path / "src"
        shutil.copytree(FIXTURES, src)
        db = tmp_path / "knowledge.sqlite"

        # Forward USERDOMAIN on Windows when testing CLI <-> MCP scope sharing.
        shared_env = dict(default_env)
        if os.name == "nt" and "USERDOMAIN" in os.environ:
            shared_env["USERDOMAIN"] = os.environ["USERDOMAIN"]

        params = StdioServerParameters(
            command=str(kive_mcp),
            args=["--root", str(src), "--db", str(db), "--max-bytes", "8192"] + (["--scoped"] if scoped else []),
            env=shared_env,
        )

        # Session 1: initialize, discover, source retrieval, provenance, fact, CLI parity.
        async def session1(session: ClientSession, init) -> None:
            report["server_name"] = init.server_info.name
            report["server_version"] = init.server_info.version
            report["negotiated_protocol_version"] = init.protocol_version
            assert init.server_info.name == "kive-mcp"
            assert str(src) not in (init.instructions or "")

            listed = await session.list_tools()
            tool_names = [t.name for t in listed.tools]
            assert tool_names == ["find_source", "inspect_fact", "inspect_provenance"], tool_names
            for tool in listed.tools:
                assert tool.annotations is not None
                assert tool.annotations.read_only_hint is True
                assert tool.annotations.destructive_hint is False
                assert tool.annotations.idempotent_hint is True
                assert tool.annotations.open_world_hint is False
                assert tool.input_schema["type"] == "object"
                assert tool.output_schema is not None and tool.output_schema["type"] == "object"
            report["discovered_tools"] = tool_names
            report["checks"].append("init_and_tool_discovery")

            # Provenance before DB exists must not create DB file.
            prov0, err, _ = parse_tool_result(
                await session.call_tool("inspect_provenance", {"symbol": "session.TTL_SECONDS"})
            )
            assert not err and prov0["cache_state"] == "not_initialized"
            assert not db.exists()
            report["checks"].append("provenance_before_db_no_create")

            # find_source depth 0 and 1 parity with CLI.
            for depth in (0, 1):
                res, err, _ = parse_tool_result(
                    await session.call_tool("find_source", {"query": "payment", "depth": depth})
                )
                assert not err and res["status"] == "source"
                rc, cli_body, _ = run_cli(
                    kive_cli,
                    src,
                    None,
                    ["find-source", "payment", "--depth", str(depth)],
                    fresh=True,
                )
                assert rc == 0 and strip_diag(res) == cli_body
            report["checks"].append("find_source_cli_parity")

            # inspect_fact parity with CLI.
            fact1, err, _ = parse_tool_result(
                await session.call_tool("inspect_fact", {"symbol": "session.TTL_SECONDS"})
            )
            assert not err and fact1["status"] == "verified" and fact1["value"] == 1800
            rc, cli_body, _ = run_cli(
                kive_cli, src, None, ["inspect-fact", "session.TTL_SECONDS"], fresh=True
            )
            assert rc == 0 and strip_diag(fact1) == cli_body
            if scoped:
                assert fact1["diagnostics"]["stats"]["io"]["scoped"]
                assert fact1["diagnostics"]["stats"]["files_read"] == 4
            report["initial_fact"] = {
                "value": fact1["value"],
                "parses": fact1["diagnostics"]["stats"]["parses"],
                "arithmetic": fact1["diagnostics"]["stats"]["arithmetic"],
                "evidence_count": len(fact1["evidence"]),
            }
            report["checks"].append("inspect_fact_initial_and_cli_parity")

            # CLI reuses MCP-populated SQLite DB when scope env matches.
            rc, cli_warm, cli_stats = run_cli(
                kive_cli, src, db, ["inspect-fact", "session.TTL_SECONDS"]
            )
            assert rc == 0 and cli_warm == strip_diag(fact1)
            assert cli_stats["parses"] == 0 and cli_stats["reused_facts"] == 3, cli_stats
            report["checks"].append("mcp_to_cli_sqlite_reuse")

            # Provenance shows edges without exposing cached integer values.
            prov1, err, _ = parse_tool_result(
                await session.call_tool("inspect_provenance", {"symbol": "settings.MINUTES"})
            )
            assert not err and prov1["cache_state"] == "present"
            assert prov1["symbol_provenance"]["transitive_dependents"] == [
                "session.MINUTES",
                "session.TTL_SECONDS",
            ]
            assert "value" not in prov1["symbol_provenance"]
            report["checks"].append("provenance_edges_no_cached_value")

            # Serialized payload context budget enforcement.
            tight, err, tight_text = parse_tool_result(
                await session.call_tool(
                    "inspect_fact", {"symbol": "session.TTL_SECONDS", "max_bytes": 180}
                )
            )
            assert err and tight["status"] == "unknown" and "value" not in tight
            assert len(tight_text.encode("utf-8")) <= 180
            report["checks"].append("context_budget_enforcement")

            # Protocol errors: max_bytes above server cap and unknown tool.
            got_cap_err = False
            try:
                await session.call_tool(
                    "inspect_fact", {"symbol": "session.TTL_SECONDS", "max_bytes": 9000}
                )
            except MCPError as exc:
                got_cap_err = exc.code == -32602
            assert got_cap_err

            got_tool_err = False
            try:
                await session.call_tool("cache_reset", {})
            except MCPError as exc:
                got_tool_err = exc.code == -32601
            assert got_tool_err
            report["checks"].append("structured_protocol_errors")

        await open_and_run(params, session1)

        # Session 2: restart reuse, modification detection, rename, delete, concurrency.
        async def session2(session: ClientSession, _init) -> None:
            warm, err, _ = parse_tool_result(
                await session.call_tool("inspect_fact", {"symbol": "session.TTL_SECONDS"})
            )
            assert not err and warm["value"] == 1800
            assert warm["diagnostics"]["stats"]["parses"] == 0
            assert warm["diagnostics"]["stats"]["reused_facts"] == 3
            assert warm["diagnostics"]["stats"]["arithmetic"] == 0
            report["restart_reuse"] = warm["diagnostics"]["stats"]
            report["checks"].append("persistent_reuse_after_restart")

            # Modify source: read-only provenance detection, then live refresh via inspect_fact.
            (src / "settings.py").write_text("# modified\nMINUTES = 45\n", encoding="utf-8")
            prov_mod, err, _ = parse_tool_result(
                await session.call_tool("inspect_provenance", {"symbol": "session.TTL_SECONDS"})
            )
            assert not err and prov_mod["modified_modules"] == ["settings"]
            assert prov_mod["symbol_provenance"]["affected_by_changes"] is True
            assert "value" not in prov_mod["symbol_provenance"]

            updated, err, _ = parse_tool_result(
                await session.call_tool("inspect_fact", {"symbol": "session.TTL_SECONDS"})
            )
            assert not err and updated["value"] == 2700
            assert updated["evidence"][0]["line"] == 2
            rc, cli_updated, _ = run_cli(
                kive_cli, src, None, ["inspect-fact", "session.TTL_SECONDS"], fresh=True
            )
            assert rc == 0 and strip_diag(updated) == cli_updated
            report["modified_fact"] = {
                "value": updated["value"],
                "line": updated["evidence"][0]["line"],
                "changed_modules": updated["diagnostics"]["stats"]["changed_modules"],
                "parses": updated["diagnostics"]["stats"]["parses"],
                "arithmetic": updated["diagnostics"]["stats"]["arithmetic"],
            }
            report["checks"].append("detect_source_modification_and_cli_parity")

            # Concurrent requests via asyncio.gather.
            results = await asyncio.gather(
                session.call_tool("inspect_fact", {"symbol": "session.TTL_SECONDS"}),
                session.call_tool("find_source", {"query": "payment", "depth": 1}),
                session.call_tool("inspect_provenance", {}),
                session.call_tool("inspect_fact", {"symbol": "session.TTL_SECONDS"}),
            )
            parsed = [parse_tool_result(r) for r in results]
            assert parsed[0][0]["value"] == 2700 and not parsed[0][1]
            assert parsed[1][0]["status"] == "source" and not parsed[1][1]
            assert parsed[2][0]["status"] == "provenance" and not parsed[2][1]
            assert parsed[3][0]["value"] == 2700 and not parsed[3][1]
            report["checks"].append("concurrent_requests")

            # Rename settings.py -> defaults.py (un-updated import -> Unknown).
            (src / "settings.py").rename(src / "defaults.py")
            miss, err, _ = parse_tool_result(
                await session.call_tool("inspect_fact", {"symbol": "session.TTL_SECONDS"})
            )
            assert err and miss["status"] == "unknown" and "value" not in miss

            # Update import -> defaults.py (value preserved, evidence updated).
            (src / "session.py").write_text(
                "from defaults import MINUTES\nTTL_SECONDS = MINUTES * 60\n",
                encoding="utf-8",
            )
            ren_ok, err, _ = parse_tool_result(
                await session.call_tool("inspect_fact", {"symbol": "session.TTL_SECONDS"})
            )
            assert not err and ren_ok["value"] == 2700
            assert ren_ok["evidence"][0]["relative_path"] == "defaults.py"

            # Delete defaults.py -> Unknown.
            (src / "defaults.py").unlink()
            deleted, err, _ = parse_tool_result(
                await session.call_tool("inspect_fact", {"symbol": "session.TTL_SECONDS"})
            )
            assert err and deleted["status"] == "unknown" and "value" not in deleted
            report["checks"].append("renamed_and_deleted_dependencies")

        await open_and_run(params, session2)

        # Verify restart reuse under default sanitized MCP environment.
        db_default = tmp_path / "default_env.sqlite"
        params_default = StdioServerParameters(
            command=str(kive_mcp),
            args=["--root", str(src), "--db", str(db_default), "--max-bytes", "8192"] + (["--scoped"] if scoped else []),
        )
        (src / "settings.py").write_text("MINUTES = 30\n", encoding="utf-8")
        (src / "session.py").write_text(
            "from settings import MINUTES\nTTL_SECONDS = MINUTES * 60\n",
            encoding="utf-8",
        )

        async def seed_default(session: ClientSession, _init) -> None:
            fact, err, _ = parse_tool_result(
                await session.call_tool("inspect_fact", {"symbol": "session.TTL_SECONDS"})
            )
            assert not err and fact["value"] == 1800

        async def reuse_default(session: ClientSession, _init) -> None:
            fact, err, _ = parse_tool_result(
                await session.call_tool("inspect_fact", {"symbol": "session.TTL_SECONDS"})
            )
            assert not err and fact["value"] == 1800
            assert fact["diagnostics"]["stats"]["parses"] == 0
            assert fact["diagnostics"]["stats"]["reused_facts"] == 3
            report["checks"].append("default_sanitized_env_restart_reuse")

        await open_and_run(params_default, seed_default)
        await open_and_run(params_default, reuse_default)

        if (
            os.name == "nt"
            and "USERDOMAIN" in os.environ
            and "USERDOMAIN" not in default_env
        ):
            if scoped:
                _, _, same = run_cli(
                    kive_cli, src, db_default, ["--scoped", "inspect-fact", "session.TTL_SECONDS"]
                )
                assert same["parses"] == 0 and same["reused_facts"] == 3, same
            _, _, cli_sep_stats = run_cli(
                kive_cli, src, db_default, ["inspect-fact", "session.TTL_SECONDS"]
            )
            report["windows_default_env_cli_parses"] = cli_sep_stats["parses"]
            # The first full scan must additionally parse billing and rates
            # if the database has only handled scoped facts so far.
            assert cli_sep_stats["parses"] == (2 if scoped else 0), cli_sep_stats
            assert cli_sep_stats["reused_facts"] == 3, cli_sep_stats
            report["checks"].append("windows_sid_reuse_sanitized_environment")

    return report


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Validate kive-mcp using the official Python MCP SDK."
    )
    parser.add_argument(
        "--bin-dir",
        type=Path,
        default=REPO_ROOT / "target" / "debug",
        help="Directory containing compiled kive and kive-mcp binaries (default: target/debug).",
    )
    parser.add_argument("--scoped", action="store_true", help="Compare scoped MCP with full CLI")
    args = parser.parse_args()
    report = asyncio.run(run_validation(args.bin_dir.resolve(), args.scoped))
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
