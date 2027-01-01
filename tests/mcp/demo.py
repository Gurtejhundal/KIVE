"""Release demo. Writes only a temporary fixture and its external SQLite cache."""
import argparse
import asyncio
from pathlib import Path
import shutil
import tempfile

from mcp import StdioServerParameters

from independent_client import (EXE_SUFFIX, FIXTURES, REPO_ROOT, open_and_run, parse_tool_result,
                                run_cli, strip_diag)


async def main(bin_dir: Path):
    release = bin_dir
    symbol = "session.TTL_SECONDS"
    with tempfile.TemporaryDirectory(dir=REPO_ROOT/"target") as work:
        root = Path(work)/"src"
        shutil.copytree(FIXTURES, root)
        db = Path(work)/"cache.sqlite"
        params = StdioServerParameters(command=str(release/("kive-mcp"+EXE_SUFFIX)),
                                       args=["--root", str(root), "--db", str(db), "--scoped"])

        async def query(client, label, expected):
            result = await client.call_tool("inspect_fact", {"symbol": symbol})
            body, error, _ = parse_tool_result(result)
            _, fresh, _ = run_cli(release/("kive"+EXE_SUFFIX), root, None,
                                  ["inspect-fact", symbol], fresh=True)
            assert strip_diag(body) == fresh and body.get("value") == expected
            assert error == (expected is None)
            stats = body["diagnostics"]["stats"]
            location = "-"
            if expected is not None:
                e = body["evidence"][0]
                location = f'{e["relative_path"]}:{e["line"]} {e["digest"][:10]}'
            print(f'{label:13} {str(body.get("value", "Unknown")):8} {stats["files_read"]:5} '
                  f'{stats["parses"]:6} {stats["reused_facts"]:5} {stats["arithmetic"]:5}  {location}')
            return stats

        async def demo(client, init):
            print(init.server_info.name, init.protocol_version,
                  ", ".join(t.name for t in (await client.list_tools()).tools))
            print("step          result   reads parses reuse arith  first evidence")
            await query(client, "initial", 1800)
            await query(client, "repeat", 1800)
            (root/"rates.py").write_bytes(b"N = 2\n")
            await query(client, "unrelated", 1800)
            (root/"settings.py").write_bytes(b"MINUTES = 45\n")
            await query(client, "relevant", 2700)
            (root/"settings.py").write_bytes(b"# moved\nMINUTES = 45\n")
            await query(client, "comment", 2700)
            path = root/"defaults.py"
            path.write_bytes(b"MINUTES = 45\n")
            (root/"session.py").write_bytes(b"from defaults import MINUTES\nTTL_SECONDS = MINUTES * 60\n")
            await query(client, "replacement", 2700)
            path.unlink()
            await query(client, "deletion", None)
            path.write_bytes(b"MINUTES = 35\n")
            await query(client, "recovery", 2100)

        async def restart(client, _init):
            stats = await query(client, "restart", 2100)
            assert stats["parses"] == 0 and stats["reused_facts"] == 3

        await open_and_run(params, demo)
        await open_and_run(params, restart)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run M4 live MCP SDK demo.")
    parser.add_argument("--bin-dir", type=Path, default=REPO_ROOT / "target" / "release")
    args = parser.parse_args()
    asyncio.run(main(args.bin_dir.resolve()))
