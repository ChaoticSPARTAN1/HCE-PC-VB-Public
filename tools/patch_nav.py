#!/usr/bin/env python3
"""One-off edit of arena_lib.py: finer, evenly spread navigation nodes."""
import os

path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "arena_lib.py")
s = open(path).read()

old = """    def build_nav(self, limit=120):"""
new = """    def build_nav(self, limit=170):"""
assert old in s
s = s.replace(old, new)

old = """            for i in range(nx):
                for j in range(nz):
                    x, z = (i + 0.5) * cell, (j + 0.5) * cell
"""
new = """            for i in range(nx):
                for j in range(nz):
                    x, z = (i + 0.5) * w / nx, (j + 0.5) * d / nz
"""
assert old in s
s = s.replace(old, new)

old = """            cell *= 1.25
"""
new = """            cell *= 1.12
"""
assert old in s
s = s.replace(old, new)
open(path, "w").write(s)
print("patched")
