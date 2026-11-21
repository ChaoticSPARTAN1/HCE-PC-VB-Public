#!/usr/bin/env python3
"""Run any ROM in Lemur over its GDB port and collect what it did.

Runs for --seconds of wall time, then reads the status block the ROM keeps at
a fixed WRAM address (see game/status.h) and saves both displayed framebuffers
as a PNG. Optional --press holds pad bits by writing the ROM's test-input word.
"""
import argparse
import json
import os
import socket
import struct
import subprocess
import sys
import time

import numpy as np
from PIL import Image

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
W, H = 384, 224
FB_BYTES = W * 64
BANKS = {"L0": 0x0, "L1": 0x8000, "R0": 0x10000, "R1": 0x18000}
SHADES = np.array([0, 85, 170, 255], dtype=np.uint8)


class Gdb:
    def __init__(self, port):
        self.sock = socket.create_connection(("127.0.0.1", port), timeout=30)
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

    def write(self, address, data):
        reply = self.ask("M%x,%x:%s" % (address, len(data), data.hex()))
        if reply != b"OK":
            raise IOError("write %#x failed: %r" % (address, reply[:16]))


def to_image(data):
    words = np.frombuffer(data, dtype="<u4").reshape(W, 16)[:, :14]
    rows = np.arange(H)
    return ((words[:, rows >> 4] >> ((rows & 15) * 2)) & 3).astype(np.uint8).T


def save_png(path, gdb, banks):
    images = [SHADES[to_image(gdb.read(BANKS[b], FB_BYTES))] for b in banks]
    canvas = np.concatenate(images, axis=1)
    rgb = np.zeros(canvas.shape + (3,), dtype=np.uint8)
    rgb[..., 0] = canvas
    Image.fromarray(rgb).save(path)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("rom")
    ap.add_argument("--seconds", type=float, default=20)
    ap.add_argument("--port", type=int, default=8811)
    ap.add_argument("--status", type=lambda s: int(s, 0), default=None,
                    help="WRAM address of the status block")
    ap.add_argument("--words", type=int, default=32, help="status words to read")
    ap.add_argument("--sram", type=int, default=0, help="SRAM bytes to dump")
    ap.add_argument("--png", default=None)
    ap.add_argument("--banks", default="L0,R0")
    ap.add_argument("--json", default=None)
    args = ap.parse_args()

    lemur = os.path.join(ROOT, "tools-local", "lemur-0.16.1", "lemur.exe")
    process = subprocess.Popen([lemur, "-d", str(args.port), os.path.abspath(args.rom)])
    result = {"rom": args.rom, "seconds": args.seconds}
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
        time.sleep(args.seconds)
        gdb.stop()
        if args.status is not None:
            data = gdb.read(args.status, args.words * 4)
            result["status"] = list(struct.unpack("<%dI" % args.words, data))
        if args.sram:
            result["sram"] = gdb.read(0x06000000, args.sram).hex()
        if args.png:
            save_png(args.png, gdb, args.banks.split(","))
    finally:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
    text = json.dumps(result)
    if args.json:
        with open(args.json, "w") as f:
            f.write(text)
    print(text[:2000])


if __name__ == "__main__":
    main()
