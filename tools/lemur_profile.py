#!/usr/bin/env python3
"""Sampling profiler: stop the CPU repeatedly over the GDB port and count the
function each stop lands in."""
import argparse
import bisect
import collections
import os
import struct
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from lemur_run import Gdb, ROOT


def symbols(elf):
    nm = os.path.join(ROOT, "tools-local", "vuengine-tools", "win", "gcc", "bin", "v810-nm.exe")
    out = subprocess.check_output([nm, "-n", elf], text=True)
    rows = []
    for line in out.splitlines():
        parts = line.split()
        if len(parts) == 3 and parts[1] in "tTdD":
            rows.append((int(parts[0], 16), parts[2]))
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("rom")
    ap.add_argument("elf")
    ap.add_argument("--samples", type=int, default=300)
    ap.add_argument("--warm", type=float, default=3)
    ap.add_argument("--port", type=int, default=8812)
    args = ap.parse_args()
    table = symbols(args.elf)
    keys = [r[0] for r in table]
    lemur = os.path.join(ROOT, "tools-local", "lemur-0.16.1", "lemur.exe")
    process = subprocess.Popen([lemur, "-d", str(args.port), os.path.abspath(args.rom)])
    counts = collections.Counter()
    pcs = collections.Counter()
    try:
        deadline = time.time() + 30
        while True:
            try:
                gdb = Gdb(args.port)
                break
            except OSError:
                if time.time() > deadline:
                    sys.exit("no debug port")
                time.sleep(0.5)
        gdb.sock.sendall(b"+")
        gdb.ask("?")
        gdb.run()
        time.sleep(args.warm)
        for _ in range(args.samples):
            gdb.stop()
            # Lemur answers single-register reads only; register 45 is the PC.
            pc = struct.unpack("<I", bytes.fromhex(gdb.ask("p2d").decode()))[0]
            at = bisect.bisect_right(keys, pc) - 1
            counts[table[at][1] if at >= 0 else "?"] += 1
            pcs[pc] += 1
            gdb.run()
            time.sleep(0.03)
    finally:
        process.terminate()
    total = sum(counts.values())
    for name, n in counts.most_common(14):
        print("%5.1f%% %s" % (100 * n / total, name))
    print("hot addresses:", [("%x" % a, n) for a, n in pcs.most_common(8)])


if __name__ == "__main__":
    main()
