#!/usr/bin/env python3
"""Compile an OBJ mesh into a vbe BSP level. Works with any OBJ; faces must be
convex and wound counter-clockwise when seen from the front."""
import argparse
from bisect import bisect_left, bisect_right
import math
import random
import struct
import sys

EPS = 1e-3
MAX_VERTS = 8
LIGHT = (0.4243, 0.8, 0.4243)


def sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def face_normal(verts):
    n = (0.0, 0.0, 0.0)
    for i in range(1, len(verts) - 1):
        c = cross(sub(verts[i], verts[0]), sub(verts[i + 1], verts[0]))
        n = (n[0] + c[0], n[1] + c[1], n[2] + c[2])
    length = math.sqrt(dot(n, n))
    if length < 1e-9:
        return None
    return (n[0] / length, n[1] / length, n[2] / length)


def shade_for(normal):
    """Baked lighting: one of seven levels, 1..6 used so geometry is never black."""
    lit = 0.5 + 0.5 * dot(normal, LIGHT)
    return 1 + min(5, int(lit * 6))


VBE_SHADE_MATERIALS = {f"vbe_shade_{i}" for i in range(1, 7)}


def load_obj(path):
    verts, faces = [], []
    baked_shade, style = None, 0
    with open(path) as f:
        for line in f:
            parts = line.split()
            if not parts:
                continue
            if parts[0] == "v":
                verts.append(tuple(float(p) for p in parts[1:4]))
            elif parts[0] == "usemtl":
                name = parts[1] if len(parts) > 1 else ""
                base, _, encoded = name.partition("_style_")
                baked_shade = int(base[-1]) if base in VBE_SHADE_MATERIALS else None
                style = int(encoded) if baked_shade is not None and encoded else 0
            elif parts[0] == "f":
                faces.append(([int(p.split("/")[0]) - 1 for p in parts[1:]], baked_shade, style))
    polys = []
    for face, baked_shade, style in faces:
        pts = [verts[i] for i in face]
        normal = face_normal(pts)
        if normal is None:
            continue
        shade = shade_for(normal) if baked_shade is None else baked_shade
        polys.append({"v": pts, "n": normal, "shade": shade, "style": style})
    return polys


def split(poly, n, d):
    front, back = [], []
    pts = poly["v"]
    dist = [dot(p, n) - d for p in pts]
    for i, p in enumerate(pts):
        j = (i + 1) % len(pts)
        q, dp, dq = pts[j], dist[i], dist[j]
        if dp >= -EPS:
            front.append(p)
        if dp <= EPS:
            back.append(p)
        if (dp > EPS and dq < -EPS) or (dp < -EPS and dq > EPS):
            t = dp / (dp - dq)
            m = (p[0] + (q[0] - p[0]) * t, p[1] + (q[1] - p[1]) * t, p[2] + (q[2] - p[2]) * t)
            front.append(m)
            back.append(m)
    make = lambda v: {**poly, "v": v}
    return (make(front) if len(front) >= 3 else None, make(back) if len(back) >= 3 else None)


def classify(poly, n, d):
    lo = hi = 0.0
    for p in poly["v"]:
        s = dot(p, n) - d
        lo, hi = min(lo, s), max(hi, s)
    if lo >= -EPS and hi <= EPS:
        return 0
    if lo >= -EPS:
        return 1
    if hi <= EPS:
        return -1
    return 2


def choose(polys, rng, sample, weight):
    pool = polys if len(polys) <= sample else rng.sample(polys, sample)
    best, best_score = None, None
    for cand in pool:
        n = cand["n"]
        d = dot(cand["v"][0], n)
        counts = {0: 0, 1: 0, -1: 0, 2: 0}
        for p in polys:
            counts[classify(p, n, d)] += 1
        score = counts[2] * weight + abs(counts[1] - counts[-1]) - counts[0]
        if best_score is None or score < best_score:
            best, best_score = (n, d), score
    return best


def vertical_split(polys):
    """Find a balanced vertical partition along a source polygon boundary."""
    best = None
    count = len(polys)
    for axis in (0, 2):
        lows = sorted(min(vertex[axis] for vertex in poly["v"]) for poly in polys)
        highs = sorted(max(vertex[axis] for vertex in poly["v"]) for poly in polys)
        coords = sorted(set(lows + highs))
        if len(coords) > 256:
            step = (len(coords) - 1) / 255.0
            coords = [coords[int(round(i * step))] for i in range(256)]
        for coord in coords:
            # The serialized V810 plane and the compiler use the same cut.
            cut = to_fx(coord) / 65536.0
            front = count - bisect_left(lows, cut - EPS)
            back = bisect_right(highs, cut + EPS)
            if min(front, back) * 4 < count:
                continue
            crossings = max(0, count - front - back)
            rank = (12 * crossings + abs(front - back), crossings, axis, cut)
            if best is None or rank < best:
                best = rank
    if best is None:
        return None
    _, _, axis, cut = best
    normal = (1.0, 0.0, 0.0) if axis == 0 else (0.0, 0.0, 1.0)
    return normal, cut


def build(polys, rng, nodes, sample, weight, vertical_threshold=0):
    plane = vertical_split(polys) if vertical_threshold and len(polys) >= vertical_threshold else None
    n, d = plane if plane is not None else choose(polys, rng, sample, weight)
    on_front, on_back, front, back = [], [], [], []
    for p in polys:
        kind = classify(p, n, d)
        if kind == 0:
            (on_front if dot(p["n"], n) > 0 else on_back).append(p)
        elif kind == 1:
            front.append(p)
        elif kind == -1:
            back.append(p)
        else:
            f, b = split(p, n, d)
            if f:
                front.append(f)
            if b:
                back.append(b)
    index = len(nodes)
    node = {"n": n, "d": d, "on_front": on_front, "on_back": on_back}
    nodes.append(node)
    node["front"] = build(front, rng, nodes, sample, weight, vertical_threshold) if front else -1
    node["back"] = build(back, rng, nodes, sample, weight, vertical_threshold) if back else -1
    return index


def to_fx(value):
    return int(round(value * 65536.0))


def emit(nodes, root, path):
    vert_ids, verts, polys, indices = {}, [], [], []
    bounds = [None] * len(nodes)

    def add_poly(poly):
        ids = []
        for p in poly["v"]:
            key = (to_fx(p[0]), to_fx(p[1]), to_fx(p[2]))
            if key not in vert_ids:
                vert_ids[key] = len(verts)
                verts.append(key)
            if not ids or ids[-1] != vert_ids[key]:
                ids.append(vert_ids[key])
        if len(ids) > 1 and ids[0] == ids[-1]:
            ids.pop()
        if len(ids) < 3:
            return 0
        # A convex polygon with too many corners becomes a fan of smaller convex
        # pieces: same surface, same shade, nothing dropped.
        pieces = 0
        start = 1
        while start < len(ids) - 1:
            stop = min(start + MAX_VERTS - 2, len(ids) - 1)
            piece = [ids[0]] + ids[start:stop + 1]
            polys.append((len(indices), len(piece), poly["shade"], poly.get("style", 0)))
            indices.extend(piece)
            pieces += 1
            start = stop
        return pieces

    for node in nodes:
        node["first"] = len(polys)
        node["nf"] = sum(add_poly(p) for p in node["on_front"])
        node["nb"] = sum(add_poly(p) for p in node["on_back"])

    def subtree(i):
        node = nodes[i]
        lo = [1 << 40] * 3
        hi = [-(1 << 40)] * 3
        count = node["nf"] + node["nb"]
        for first, n, _, _ in polys[node["first"]:node["first"] + count]:
            for vid in indices[first:first + n]:
                for axis in range(3):
                    lo[axis] = min(lo[axis], verts[vid][axis])
                    hi[axis] = max(hi[axis], verts[vid][axis])
        for child in (node["front"], node["back"]):
            if child >= 0:
                clo, chi, ccount = subtree(child)
                count += ccount
                for axis in range(3):
                    lo[axis] = min(lo[axis], clo[axis])
                    hi[axis] = max(hi[axis], chi[axis])
        bounds[i] = (lo, hi, count)
        return lo, hi, count

    subtree(root)
    with open(path, "wb") as f:
        f.write(struct.pack("<IIIIIIiI", 0x50534256, 1, len(verts), len(polys),
                            len(indices), len(nodes), root, 0))
        for v in verts:
            f.write(struct.pack("<iii", *v))
        for first, n, shade, style in polys:
            f.write(struct.pack("<IBBH", first, n, shade, style))
        f.write(struct.pack("<%dH" % len(indices), *indices))
        if len(indices) & 1:
            f.write(b"\0\0")
        for i, node in enumerate(nodes):
            lo, hi, count = bounds[i]
            nx, ny, nz = (to_fx(c) for c in node["n"])
            f.write(struct.pack("<iiii", nx, ny, nz, to_fx(node["d"])))
            f.write(struct.pack("<iiiiii", *lo, *hi))
            f.write(struct.pack("<iiIHHI", node["front"], node["back"], node["first"],
                                node["nf"], node["nb"], count))
    return len(verts), len(polys), len(indices)


def compact_nodes(blob, *, packed_bounds=False):
    """Convert version 1 to compact indices and optionally outward-rounded bounds."""
    magic, version, verts, polys, indices, nodes, _, _ = struct.unpack_from("<8I", blob)
    if magic != 0x50534256 or version != 1 or nodes > 0x8000 or polys > 0xFFFF:
        raise ValueError("BSP does not fit the compact node layout")
    start = 32 + verts * 12 + polys * 8 + ((indices * 2 + 3) & ~3)
    wide, compact = struct.Struct("<40siiIHHI"), struct.Struct("<40shhHHHH")
    if len(blob) != start + nodes * wide.size:
        raise ValueError("BSP node data has the wrong size")
    if packed_bounds:
        records = list(struct.iter_unpack("<4i6iiiIHHI", memoryview(blob)[start:]))
        lowest = min(min(row[4:7]) for row in records)
        highest = max(max(row[7:10]) for row in records)
        shift = 0
        while (lowest >> shift) < -32768 or ((highest + (1 << shift) - 1) >> shift) > 32767:
            shift += 1
        step = 1 << shift
        node = struct.Struct("<4i6hhhHHHH")
        packed = bytearray(start + nodes * node.size + 4)
        packed[:start] = blob[:start]
        struct.pack_into("<I", packed, 4, 3)
        struct.pack_into("<I", packed, 28, shift)
        for i, row in enumerate(records):
            lo = (v >> shift for v in row[4:7])
            hi = ((v + step - 1) >> shift for v in row[7:10])
            node.pack_into(packed, start + i * node.size, *row[:4], *lo, *hi, *row[10:])
        root = struct.unpack_from("<i", blob, 24)[0]
        struct.pack_into("<i", packed, len(packed) - 4, records[root][5])
        return packed
    packed = bytearray(start + nodes * compact.size)
    packed[:start] = blob[:start]
    struct.pack_into("<I", packed, 4, 2)
    for i, record in enumerate(wide.iter_unpack(memoryview(blob)[start:])):
        compact.pack_into(packed, start + i * compact.size, *record)
    return packed


def compile_faces(faces, path, seed=1, sample=24, weight=6, *, vertical_threshold=0):
    """Compile (points, shade[, style]) faces and report the output counts."""
    sys.setrecursionlimit(20000)
    polys = []
    for pts, shade, *style in faces:
        normal = face_normal(pts)
        if normal is not None:
            polys.append({"v": pts, "n": normal, "shade": shade, "style": style[0] if style else 0})
    nodes = []
    root = build(polys, random.Random(seed), nodes, sample, weight, vertical_threshold)
    return emit(nodes, root, path) + (len(nodes),)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("obj")
    ap.add_argument("out")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--sample", type=int, default=24, help="splitter candidates per node")
    ap.add_argument("--split-weight", type=int, default=6, help="cost of one split vs imbalance")
    args = ap.parse_args()
    sys.setrecursionlimit(20000)
    polys = load_obj(args.obj)
    nodes = []
    root = build(polys, random.Random(args.seed), nodes, args.sample, args.split_weight)
    verts, out_polys, indices = emit(nodes, root, args.out)
    print("source polys %d -> polys %d, verts %d, indices %d, nodes %d"
          % (len(polys), out_polys, verts, indices, len(nodes)))


if __name__ == "__main__":
    main()
