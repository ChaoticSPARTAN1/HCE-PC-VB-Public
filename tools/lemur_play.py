#!/usr/bin/env python3
"""Play the real ROM in Lemur: press buttons over the debug port, go through the
menus into a match, and report what the V810 actually did.

Button presses go through the status block's test_pad word, which replaces the
controller reading, so the ROM runs its normal input path.
"""
import argparse
import json
import os
import struct
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from lemur_run import Gdb, ROOT, save_png

PAD_A, PAD_R, PAD_LU, PAD_LD, PAD_LR, PAD_START = 0x4, 0x10, 0x800, 0x400, 0x100, 0x1000
PAD_RR = 0x80
TEST_PAD = 32          # byte offset of test_pad in the status block
WORDS = 34
MODES = {0: "menu", 1: "match", 2: "pause", 3: "over"}


def status_address(elf):
    nm = os.path.join(ROOT, "tools-local", "vuengine-tools", "win", "gcc", "bin", "v810-nm.exe")
    for line in subprocess.check_output([nm, elf], text=True).splitlines():
        if line.endswith("_status_block"):
            return int(line.split()[0], 16)
    sys.exit("no status block in " + elf)


class Session:
    def __init__(self, gdb, address):
        self.gdb, self.address = gdb, address

    def status(self):
        self.gdb.stop()
        data = self.gdb.read(self.address, WORDS * 4)
        self.gdb.run()
        return struct.unpack("<%dI" % WORDS, data)

    def pad(self, value):
        self.gdb.stop()
        self.gdb.write(self.address + TEST_PAD, struct.pack("<I", value))
        self.gdb.run()

    def press(self, value, hold=0.35, gap=0.35):
        self.pad(value)
        time.sleep(hold)
        self.pad(0)
        time.sleep(gap)

    def shot(self, path):
        self.gdb.stop()
        save_png(path + "_bank0.png", self.gdb, ["L0", "R0"])
        save_png(path + "_bank1.png", self.gdb, ["L1", "R1"])
        self.gdb.run()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rom", default="build/game/ironlight.vb")
    ap.add_argument("--elf", default="build/game/ironlight.elf")
    ap.add_argument("--arena-steps", type=int, default=0, help="presses of right on the arena row")
    ap.add_argument("--seconds", type=float, default=20)
    ap.add_argument("--out", default="build/game/lemur")
    ap.add_argument("--port", type=int, default=8815)
    args = ap.parse_args()

    address = status_address(args.elf)
    lemur = os.path.join(ROOT, "tools-local", "lemur-0.16.1", "lemur.exe")
    process = subprocess.Popen([lemur, "-d", str(args.port), os.path.abspath(args.rom)])
    result = {"rom": args.rom}
    try:
        deadline = time.time() + 30
        while True:
            try:
                gdb = Gdb(args.port)
                break
            except OSError:
                if time.time() > deadline or process.poll() is not None:
                    sys.exit("Lemur debug port did not open")
                time.sleep(0.5)
        gdb.sock.sendall(b"+")
        gdb.ask("?")
        gdb.run()
        s = Session(gdb, address)
        time.sleep(1.5)
        first = s.status()
        result["boot"] = {"magic": hex(first[0]), "frames": first[1], "mode": MODES.get(first[6])}
        s.shot(args.out + "_title")
        s.press(PAD_A)          # title to main menu
        s.press(PAD_A)          # main menu to local match
        for _ in range(args.arena_steps):
            s.press(PAD_LR, 0.25, 0.25)
        s.press(PAD_START)      # start the match
        time.sleep(1.0)
        started = s.status()
        result["after_menus"] = {"mode": MODES.get(started[6]), "arena": started[7]}
        if started[6] != 1:
            print(json.dumps(result, indent=1))
            sys.exit("did not reach a match")

        # Reset the timing record, then play: walk, turn and fire.
        s.gdb.stop()
        s.gdb.write(address + 20, struct.pack("<I", 0))
        s.gdb.write(address + 36, b"\0" * 64)
        before = struct.unpack("<I", s.gdb.read(address + 4, 4))[0]
        s.gdb.run()
        began = time.time()
        s.pad(PAD_LU | PAD_RR | PAD_R)
        time.sleep(args.seconds)
        s.pad(0)
        elapsed = time.time() - began
        end = s.status()
        s.shot(args.out + "_match")
        frames = end[1] - before
        hist = list(end[9:25])
        total = sum(hist) or 1
        result["play"] = {
            "seconds": round(elapsed, 1), "frames": frames, "fps": round(frames / elapsed, 2),
            "worst_frame_ms": end[5] / 10, "last_frame_ms": end[2] / 10,
            "last_sim_ms": end[3] / 10, "last_render_ms": end[4] / 10,
            "frame_ms_histogram": {"%d-%d" % (i * 10, i * 10 + 10): n for i, n in enumerate(hist) if n},
            "share_at_15fps_or_better": round(sum(hist[:7]) / total, 3),
        }
    finally:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
    with open(args.out + ".json", "w") as f:
        json.dump(result, f, indent=1)
    print(json.dumps(result, indent=1))


if __name__ == "__main__":
    main()
