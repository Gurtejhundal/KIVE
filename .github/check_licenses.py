"""Check all locked registry packages against the reviewed terms and notices."""

import json
import subprocess
from pathlib import Path

REVIEWED = {
    "MIT", "MIT OR Apache-2.0", "Apache-2.0 OR MIT", "MIT/Apache-2.0",
    "Apache-2.0",
    "Unlicense OR MIT", "Unlicense/MIT", "Zlib",
    "Zlib OR Apache-2.0 OR MIT",
    "MIT OR Apache-2.0 OR LGPL-2.1-or-later",
    "Apache-2.0 WITH LLVM-exception OR Apache-2.0 OR MIT",
    "(MIT OR Apache-2.0) AND Unicode-3.0",
    "CC0-1.0 OR Apache-2.0 OR Apache-2.0 WITH LLVM-exception",
    "CC0-1.0 OR MIT-0 OR Apache-2.0",
}

metadata = json.loads(subprocess.check_output(
    ["cargo", "metadata", "--locked", "--offline", "--format-version", "1"]
))
notices = Path("licenses/THIRD-PARTY.txt").read_text(encoding="utf-8").splitlines()
packages = [p for p in metadata["packages"] if p["source"]]
for package in packages:
    label = f"{package['name']} {package['version']}"
    if package["license"] not in REVIEWED:
        raise SystemExit(f"Review license for {label}")
    if not any(line.startswith(label + " / ") for line in notices):
        raise SystemExit(f"Missing attribution for {label}")
print(f"Reviewed license expressions and notice entries for {len(packages)} packages")
