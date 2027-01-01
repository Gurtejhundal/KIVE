"""End-to-end strategy demonstration with the independent Python SDK."""
import argparse
import asyncio
from pathlib import Path
import shutil
import tempfile

from jsonschema import validate
from mcp import StdioServerParameters
from independent_client import (EXE_SUFFIX, FIXTURES, REPO_ROOT, open_and_run,
                                parse_tool_result, run_cli, strip_diag)


async def main(bin_dir: Path):
    release = bin_dir
    symbol = "session.TTL_SECONDS"
    with tempfile.TemporaryDirectory(dir=REPO_ROOT/"target") as temp:
        root = Path(temp)/"src"
        shutil.copytree(FIXTURES, root)
        db = Path(temp)/"facts.sqlite"
        cli = release/("kive"+EXE_SUFFIX)
        def params(strategy):
            return StdioServerParameters(command=str(release/("kive-mcp"+EXE_SUFFIX)),
                                         args=["--root",str(root),"--db",str(db),"--scoped",
                                               "--metrics","--strategy",strategy])

        schema = {}

        async def query(client, label, expected, strategy="auto"):
            body, error, _ = parse_tool_result(await client.call_tool("inspect_fact", {"symbol":symbol}))
            validate(body, schema)
            _, fresh, _ = run_cli(cli, root, None, ["--scoped","inspect-fact",symbol], fresh=True)
            assert strip_diag(body) == fresh and error == (expected is None)
            assert body.get("value") == expected
            stats = body["diagnostics"]["stats"]
            d = stats["execution"]
            assert d["requested"] == strategy and d["scope"] == "scoped"
            assert d["selected"] == body["diagnostics"]["mode"]
            if expected is None:
                assert "evidence" not in body and "value" not in body
            print(label, d["selected"], d["reason"], body.get("value","Unknown"),
                  "parses", stats["parses"], "reuse", stats["reused_facts"])
            return stats

        async def adaptive(client, init):
            tools = (await client.list_tools()).tools
            schema.update(next(t.output_schema for t in tools if t.name == "inspect_fact"))
            print(init.protocol_version, [t.name for t in tools])
            await query(client,"cold",1800)
            await query(client,"repeat",1800)
            extra = "".join(f"V{i} = {i}\n" for i in range(3500))
            path = root/"settings.py"
            path.write_bytes((extra+"MINUTES = 30\n").encode())
            for i in range(5):
                await query(client,f"expensive-{i}",1800)
            path.write_bytes(b"# moved\nMINUTES = 45\n")
            await query(client,"edited",2700)
            await query(client,"after-edit",2700)
            path.unlink()
            await query(client,"deleted",None)
            path.write_bytes(b"MINUTES = 35\n")
            await query(client,"restored",2100)
            batch = await asyncio.gather(*(client.call_tool("inspect_fact", {"symbol":symbol})
                                           for _ in range(8)))
            for reply in batch:
                body, error, _ = parse_tool_result(reply)
                assert not error and body["value"] == 2100
            tight, error, _ = parse_tool_result(await client.call_tool(
                "inspect_fact", {"symbol":symbol,"max_bytes":180}))
            assert error and tight["status"]=="unknown" and "value" not in tight

        async def restart(client, init):
            stats = await query(client,"restart",2100)
            assert stats["execution"]["observations"] == 0

        async def required(client, init):
            await query(client,"required",2100,"persistent")
            _, body, stats = run_cli(cli,root,db,
                                     ["--strategy","persistent","--scoped","inspect-fact",symbol])
            assert body["value"]==2100 and stats["parses"]==0 and stats["reused_facts"]==3

        _, body, stats = run_cli(cli,root,db,["--strategy","auto","--scoped","inspect-fact",symbol])
        assert body["value"] == 1800 and stats["execution"]["selected"] == "fresh"
        print("CLI auto",body["value"],stats["execution"]["reason"])
        await open_and_run(params("auto"),adaptive)
        await open_and_run(params("auto"),restart)
        await open_and_run(params("persistent"),required)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run M4.1 adaptive MCP SDK demo.")
    parser.add_argument("--bin-dir", type=Path, default=REPO_ROOT / "target" / "release")
    args = parser.parse_args()
    asyncio.run(main(args.bin_dir.resolve()))
