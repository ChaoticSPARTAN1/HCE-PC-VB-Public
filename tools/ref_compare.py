#!/usr/bin/env python3
"""Independent check of the engine: floating-point z-buffer render of the
ORIGINAL unsplit OBJ, compared pixel by pixel with the engine's output.

Shares nothing with the engine beyond the camera convention and dither rule,
so BSP ordering, splitting, clipping and coverage errors all show up here.
"""
import argparse
import math
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from bspc import load_obj  # noqa: E402

W, H, F, NEAR = 384, 224, 192.0, 0.25


def basis(yaw, pitch):
    a = yaw * 2 * math.pi / 1024
    b = pitch * 2 * math.pi / 1024
    sy, cy, sp, cp = math.sin(a), math.cos(a), math.sin(b), math.cos(b)
    return (np.array([cy, 0, -sy]), np.array([-sy * sp, cp, -cy * sp]),
            np.array([sy * cp, sp, cy * cp]))


def clip_near(pts):
    out = []
    for i in range(len(pts)):
        p, q = pts[i], pts[(i + 1) % len(pts)]
        if p[2] >= NEAR:
            out.append(p)
        if (p[2] < NEAR) != (q[2] < NEAR):
            t = (NEAR - p[2]) / (q[2] - p[2])
            out.append(p + (q - p) * t)
    return out


def render(polys, eye, right, up, fwd):
    depth = np.full((H, W), np.inf)
    level = np.zeros((H, W), dtype=np.int8)
    xs = np.arange(W) + 0.5
    ys = np.arange(H) + 0.5
    for poly in polys:
        if np.dot(eye - poly["p0"], poly["n"]) <= 0:
            continue
        rel = poly["v"] - eye
        view = np.stack([rel @ right, rel @ up, rel @ fwd], axis=1)
        pts = clip_near(list(view))
        if len(pts) < 3:
            continue
        pts = np.array(pts)
        sx = 192 + pts[:, 0] * F / pts[:, 2]
        sy = 112 - pts[:, 1] * F / pts[:, 2]
        inv = 1.0 / pts[:, 2]
        if sx.max() < 0 or sx.min() > W or sy.max() < 0 or sy.min() > H:
            continue
        x0, x1 = max(0, int(sx.min())), min(W, int(sx.max()) + 2)
        y0, y1 = max(0, int(sy.min())), min(H, int(sy.max()) + 2)
        gx, gy = np.meshgrid(xs[x0:x1], ys[y0:y1])
        for i in range(1, len(pts) - 1):
            ax, ay, bx, by, cx, cy = sx[0], sy[0], sx[i], sy[i], sx[i + 1], sy[i + 1]
            area = (bx - ax) * (cy - ay) - (by - ay) * (cx - ax)
            if abs(area) < 1e-9:
                continue
            w1 = ((gx - ax) * (cy - ay) - (gy - ay) * (cx - ax)) / area
            w2 = ((bx - ax) * (gy - ay) - (by - ay) * (gx - ax)) / area
            w0 = 1 - w1 - w2
            inside = (w0 >= 0) & (w1 >= 0) & (w2 >= 0)
            coverage = poly["style"]
            if coverage:
                inside &= (gx.astype(np.int32) & 3) < coverage
            z = 1.0 / (w0 * inv[0] + w1 * inv[i] + w2 * inv[i + 1] + 1e-12)
            region = depth[y0:y1, x0:x1]
            win = inside & (z < region)
            region[win] = z[win]
            level[y0:y1, x0:x1][win] = poly["shade"]
    return level


def expected_pixels(level):
    yy, xx = np.mgrid[0:H, 0:W]
    return (level >> 1) + ((level & 1) & ((xx ^ yy) & 1))


def read_pgm(path):
    with open(path, "rb") as f:
        data = f.read()
    return np.frombuffer(data[-W * H:], dtype=np.uint8).reshape(H, W).astype(np.int8)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("obj")
    ap.add_argument("cameras")
    ap.add_argument("outdir")
    ap.add_argument("--limit", type=float, default=0.5, help="max mismatch percent")
    args = ap.parse_args()

    polys = load_obj(args.obj)
    for p in polys:
        p["v"] = np.array(p["v"])
        p["p0"] = p["v"][0]
        p["n"] = np.array(p["n"])

    worst, failed = 0.0, 0
    with open(args.cameras) as f:
        cams = [line.split() for line in f if line.strip()]
    for i, c in enumerate(cams):
        pos = np.array([float(c[0]), float(c[1]), float(c[2])])
        right, up, fwd = basis(int(c[3]), int(c[4]))
        half = float(c[5])
        row = []
        for tag, eye in (("L", pos - right * half), ("R", pos + right * half)):
            ref = expected_pixels(render(polys, eye, right, up, fwd))
            got = read_pgm(os.path.join(args.outdir, "cam%02d_%s.pgm" % (i, tag)))
            # Coverage and shade: compare the raw pixel value.
            miss = 100.0 * np.count_nonzero(ref != got) / (W * H)
            row.append(miss)
            worst = max(worst, miss)
            failed += miss > args.limit
        print("cam %02d  L %.3f%%  R %.3f%%" % (i, row[0], row[1]))
    print("worst mismatch %.3f%%, images over %.2f%%: %d of %d"
          % (worst, args.limit, failed, len(cams) * 2))
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
