#!/usr/bin/env python3
"""One-off edit of bspc.py: split oversized polygons into convex fans instead of
stopping, and add an entry point that takes faces directly."""
import os

path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "bspc.py")
s = open(path).read()

old = """        if len(ids) < 3:
            return False
        if len(ids) > MAX_VERTS:
            raise SystemExit("polygon exceeds %d vertices" % MAX_VERTS)
        indices.extend(ids)
        polys.append((first, len(ids), poly["shade"]))
        return True
"""
new = """        if len(ids) < 3:
            return 0
        # A convex polygon with too many corners becomes a fan of smaller convex
        # pieces: same surface, same shade, nothing dropped.
        pieces = 0
        start = 1
        while start < len(ids) - 1:
            stop = min(start + MAX_VERTS - 2, len(ids) - 1)
            piece = [ids[0]] + ids[start:stop + 1]
            polys.append((len(indices), len(piece), poly["shade"]))
            indices.extend(piece)
            pieces += 1
            start = stop
        return pieces
"""
assert old in s
s = s.replace(old, new)

old = """        node["nf"] = sum(1 for p in node["on_front"] if add_poly(p))
        node["nb"] = sum(1 for p in node["on_back"] if add_poly(p))
"""
new = """        node["nf"] = sum(add_poly(p) for p in node["on_front"])
        node["nb"] = sum(add_poly(p) for p in node["on_back"])
"""
assert old in s
s = s.replace(old, new)

old = """        first = len(indices)
        ids = []
"""
new = """        ids = []
"""
assert old in s
s = s.replace(old, new)

old = """def main():
    ap = argparse.ArgumentParser()"""
new = """def compile_faces(faces, path, seed=1, sample=24, weight=6):
    \"\"\"faces: list of (points, shade). Returns emit()'s counts plus the node count.\"\"\"
    sys.setrecursionlimit(20000)
    polys = []
    for pts, shade in faces:
        normal = face_normal(pts)
        if normal is not None:
            polys.append({"v": pts, "n": normal, "shade": shade})
    nodes = []
    root = build(polys, random.Random(seed), nodes, sample, weight)
    return emit(nodes, root, path) + (len(nodes),)


def main():
    ap = argparse.ArgumentParser()"""
assert old in s
s = s.replace(old, new)
open(path, "w").write(s)
print("patched")
