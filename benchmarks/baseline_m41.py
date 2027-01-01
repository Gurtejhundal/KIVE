"""Run the unmodified M4 workloads against an explicitly supplied M4 binary directory."""
import sys
from pathlib import Path
import m4

if __name__ == "__main__":
    if len(sys.argv) != 3 or not __debug__:
        raise SystemExit("usage: python benchmarks/baseline_m41.py PRE_M41_BIN_DIR OUTPUT_DIR")
    m4.RELEASE = Path(sys.argv[1]).resolve(strict=True)
    sys.argv[1:] = ["--out", sys.argv[2]]
    m4.main()
