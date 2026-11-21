#!/usr/bin/env python3
"""Read benchmark times from a saved SRAM file (either byte stride)."""
import sys

data = open(sys.argv[1], "rb").read()
for stride in (2, 1):
    if data[0:4 * stride:stride] == b"VBE1":
        break
else:
    sys.exit("no VBE1 results in this file: let the first pass finish, then save")
body = data[::stride]
count = body[4]
ticks = [body[5 + i * 2] | (body[6 + i * 2] << 8) for i in range(count)]
for i, t in enumerate(ticks):
    print("cam %02d  %7.1f ms  %5.1f FPS" % (i, t / 10, 10000 / t if t else 0))
ordered = sorted(ticks)
print("median %.1f ms (%.1f FPS), worst %.1f ms (%.1f FPS)" % (
    ordered[count // 2] / 10, 10000 / ordered[count // 2],
    ordered[-1] / 10, 10000 / ordered[-1]))
