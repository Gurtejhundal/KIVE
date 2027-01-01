"""On-demand limit probes. These are separate from the paired selection history."""
import json
import subprocess
import sys
from pathlib import Path
import m41

out = Path(sys.argv[1])
out.mkdir(exist_ok=True, parents=True)
with m41.m4.fixture(False) as root:
    for i in range(1,2500):
        (root/f"m{i}.py").write_bytes(f"V{i} = 1\n".encode())
    records = []
    for func,n in [(m41.fan_in,750),(m41.chained,2500)]:
        expected = func(root,n)
        cmd=m41.command(root,"fresh","scoped",False)+["inspect-fact","app.VALUE"]
        result=subprocess.run(cmd,capture_output=True,timeout=60)
        body=json.loads(result.stdout)
        assert (n==750 and body["status"]=="unknown" and "value" not in body) or (
            n==2500 and body.get("value")==expected)
        records.append(dict(modules=n,shape=func.__name__,status=body["status"],
                            reason=body.get("reason"),value=body.get("value"),expected=expected))
    (out/"limits.json").write_text(json.dumps(records,indent=2)+"\n")
m41.scale(15000,"sparse")
m41.save(out)
