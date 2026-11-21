#!/usr/bin/env python3
"""Run the benchmark ROM in Lemur unattended, over its GDB debug port.

Reads the timing record from SRAM, and samples the displayed framebuffers to
compare them with the host build's frames. The V810 build uses a different
multiply path from the host, so an exact match checks that code as well.
"""
import argparse
import json
import os
import socket
import subprocess
import sys
import time

import numpy as np

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
W, H = 384, 224
FB_BYTES = W * 64
LEFT1, RIGHT1, SRAM = 0x8000, 0x18000, 0x06000000


class Gdb:
    def __init__(self, port):
        self.sock = socket.create_connection(("127.0.0.1", port), timeout=20)
        self.buffer = b""

    def _byte(self):
        while not self.buffer:
            data = self.sock.recv(65536)
            if not data:
                raise ConnectionError("debug port closed")
            self.buffer = data
        value, self.buffer = self.buffer[:1], self.buffer[1:]
        return value

    def send(self, text):
        body = text.encode()
        packet = b"$" + body + b"#" + ("%02x" % (sum(body) & 255)).encode()
        self.sock.sendall(packet)
        while True:
            ack = self._byte()
            if ack == b"+":
                return
            if ack == b"-":
                self.sock.sendall(packet)

    def receive(self):
        while self._byte() != b"$":
            pass
        out = bytearray()
        while True:
            value = self._byte()
            if value == b"#":
                break
            out += value
        self._byte()
        self._byte()
        self.sock.sendall(b"+")
        return bytes(out)

    def ask(self, text):
        self.send(text)
        return self.receive()

    def run(self):
        # The server may not ack until it next stops; receive() skips stray acks.
        self.sock.sendall(b"$c#63")

    def stop(self):
        self.sock.sendall(b"\x03")
        return self.receive()

    def read(self, address, size):
        out = bytearray()
        while size:
            step = min(size, 1024)
            reply = self.ask("m%x,%x" % (address, step))
            if reply.startswith(b"E") or len(reply) != step * 2:
                raise IOError("read %#x failed: %r" % (address, reply[:16]))
            out += bytes.fromhex(reply.decode())
            address += step
            size -= step
        return bytes(out)


def to_image(data):
    words = np.frombuffer(data, dtype="<u4").reshape(W, 16)[:, :14]
    rows = np.arange(H)
    return ((words[:, rows >> 4] >> ((rows & 15) * 2)) & 3).astype(np.uint8).T


def host_frames(cameras):
    frames = {}
    for i in range(cameras):
        for eye in "LR":
            path = os.path.join(ROOT, "build", "host", "frames", "cam%02d_%s.pgm" % (i, eye))
            with open(path, "rb") as f:
                frames[(i, eye)] = np.frombuffer(f.read()[-W * H:], dtype=np.uint8).reshape(H, W)
    return frames


def parse_timing(sram):
    for stride in (2, 1):
        if sram[0:4 * stride:stride] == b"VBE1":
            body = sram[::stride]
            count = body[4]
            return [body[5 + i * 2] | (body[6 + i * 2] << 8) for i in range(count)]
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8810)
    ap.add_argument("--timeout", type=int, default=240)
    ap.add_argument("--samples", type=int, default=60)
    args = ap.parse_args()

    lemur = os.path.join(ROOT, "tools-local", "lemur-0.16.1", "lemur.exe")
    rom = os.path.join(ROOT, "build", "v810", "vbe-bench.vb")
    process = subprocess.Popen([lemur, "-d", str(args.port), rom])
    result = {"rom": rom, "ticks_100us": None, "matches": {}, "unmatched_samples": 0}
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
        print("stop state:", gdb.ask("?")[:24])

        frames = host_frames(20)
        started = time.time()
        samples = 0
        gdb.run()
        while time.time() - started < args.timeout:
            time.sleep(1.5)
            gdb.stop()
            if result["ticks_100us"] is None:
                result["ticks_100us"] = parse_timing(gdb.read(SRAM, 128))
                if result["ticks_100us"]:
                    print("timing record found after %.0fs" % (time.time() - started))
            for eye, address in (("L", LEFT1), ("R", RIGHT1)):
                image = to_image(gdb.read(address, FB_BYTES))
                if not image.any():
                    continue
                samples += 1
                best = min(frames, key=lambda k: np.count_nonzero(frames[k] != image))
                diff = int(np.count_nonzero(frames[best] != image))
                key = "cam%02d_%s" % best
                if best[1] == eye and diff < W * H * 0.02:
                    old = result["matches"].get(key)
                    result["matches"][key] = diff if old is None else min(old, diff)
                else:
                    result["unmatched_samples"] += 1
            gdb.run()
            if result["ticks_100us"] and samples >= args.samples:
                break
        result["samples"] = samples
    finally:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()

    with open(os.path.join(ROOT, "build", "v810", "lemur_results.json"), "w") as f:
        json.dump(result, f, indent=1)
    ticks = result["ticks_100us"]
    if ticks:
        for i, t in enumerate(ticks):
            print("cam %02d  %7.1f ms  %5.1f FPS" % (i, t / 10, 10000 / t if t else 0))
        ordered = sorted(ticks)
        print("median %.1f ms, worst %.1f ms" % (ordered[len(ordered) // 2] / 10, ordered[-1] / 10))
    else:
        print("no timing record within the timeout")
    exact = sum(1 for v in result["matches"].values() if v == 0)
    print("frames matched %d (exact %d), unmatched samples %d of %d" % (
        len(result["matches"]), exact, result["unmatched_samples"], result.get("samples", 0)))
    print("largest difference in pixels:", max(result["matches"].values(), default=None))


if __name__ == "__main__":
    main()
