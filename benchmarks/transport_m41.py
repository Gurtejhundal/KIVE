"""Pre-selector release stdio round trips. Run from the repo root."""
import argparse
import csv
import time
from pathlib import Path
import m4


def main():
    p = argparse.ArgumentParser()
    p.add_argument("bin_dir", type=Path)
    p.add_argument("out", type=Path)
    args = p.parse_args()
    m4.RELEASE = args.bin_dir.resolve()
    with m4.fixture() as root:
        for mode in m4.MODES:
            start = time.perf_counter_ns()
            with m4.Server(root, mode) as server:
                init = time.perf_counter_ns()-start
                for i in range(21):
                    seq = next(server.ids)
                    tick = time.perf_counter_ns()
                    server.send("ping", {}, seq)
                    assert server.receive()[0] == seq
                    ping = time.perf_counter_ns()-tick
                    for size in [1, 8]:
                        m4.measure(root, mode, "pipeline", i, 1800, server=server, batch=size)
                        m4.ROWS[-1].update(ping_ns=ping, init_ns=init)
    with args.out.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, list(m4.ROWS[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(m4.ROWS)


if __name__ == "__main__":
    main()
