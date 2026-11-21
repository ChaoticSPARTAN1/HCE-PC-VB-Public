#!/usr/bin/env python3
"""Print the timing a benchmark or game ROM left in its status block."""
import json
import sys

s = json.load(open(sys.argv[1] if len(sys.argv) > 1 else "build/bench/r.json"))["status"]
print("frames %d  last frame %.1f ms  render %.1f ms  worst render %.1f ms  mode %d" % (
    s[1], s[2] / 10, s[4] / 10, s[5] / 10, s[6]))
print("render time by 10 ms bucket:", s[9:25])
