#!/usr/bin/env python3
"""Generate an abstract procedural renderer stress scene and its test cameras.

This is a test fixture, not game content: seeded noise terrain plus boxes,
ramps and bridges, chosen to exercise slopes, overlapping levels, near-plane
crossings and deep occlusion at a polygon count set by --faces.
"""
import argparse
import math
import random

SIZE = 128.0


def height(x, z):
    return (2.5 * math.sin(x * 0.11) * math.cos(z * 0.09) +
            1.2 * math.sin(x * 0.31 + z * 0.17))


class Mesh:
    def __init__(self):
        self.verts, self.faces = [], []

    def face(self, *pts):
        base = len(self.verts) + 1
        self.verts.extend(pts)
        self.faces.append(list(range(base, base + len(pts))))

    def box(self, x0, y0, z0, x1, y1, z1, bottom=False):
        a, b = (x0, y0, z0), (x1, y0, z0)
        c, d = (x1, y0, z1), (x0, y0, z1)
        e, f = (x0, y1, z0), (x1, y1, z0)
        g, h = (x1, y1, z1), (x0, y1, z1)
        self.face(e, h, g, f)  # top
        self.face(a, e, f, b)  # -z
        self.face(c, g, h, d)  # +z
        self.face(d, h, e, a)  # -x
        self.face(b, f, g, c)  # +x
        if bottom:
            self.face(a, b, c, d)

    def ramp(self, x0, z0, x1, z1, y0, rise):
        a, b = (x0, y0, z0), (x1, y0, z0)
        c, d = (x1, y0 + rise, z1), (x0, y0 + rise, z1)
        self.face(a, d, c, b)
        self.face(b, c, (x1, y0, z1))
        self.face(a, (x0, y0, z1), d)
        self.face((x0, y0, z1), (x1, y0, z1), c, d)


def terrain(mesh, cells):
    step = SIZE / cells
    for i in range(cells):
        for j in range(cells):
            x0, z0 = i * step - SIZE / 2, j * step - SIZE / 2
            x1, z1 = x0 + step, z0 + step
            p = lambda x, z: (x, height(x, z), z)
            mesh.face(p(x0, z0), p(x0, z1), p(x1, z1))
            mesh.face(p(x0, z0), p(x1, z1), p(x1, z0))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("obj")
    ap.add_argument("cameras")
    ap.add_argument("--faces", type=int, default=3317)
    ap.add_argument("--seed", type=int, default=7)
    args = ap.parse_args()

    rng = random.Random(args.seed)
    mesh = Mesh()
    cells = int(math.sqrt(args.faces * 0.55 / 2))
    terrain(mesh, cells)

    spots = []
    while len(mesh.faces) < args.faces:
        kind = rng.random()
        x = rng.uniform(-56, 56)
        z = rng.uniform(-56, 56)
        y = height(x, z) - 1.0
        w, l = rng.uniform(1.5, 7), rng.uniform(1.5, 7)
        if kind < 0.62:
            mesh.box(x, y, z, x + w, y + rng.uniform(3, 14), z + l)
            spots.append((x, z))
        elif kind < 0.82:
            mesh.ramp(x, z, x + w, z + l * 2, y + 1.0, rng.uniform(2, 6))
        else:  # raised span with open space beneath it
            top = y + rng.uniform(4, 8)
            mesh.box(x, top, z, x + w * 3, top + 0.6, z + 2.5, bottom=True)
            mesh.box(x, y, z, x + 0.8, top, z + 2.5)
            mesh.box(x + w * 3 - 0.8, y, z, x + w * 3, top, z + 2.5)

    with open(args.obj, "w") as f:
        f.write("# procedural renderer test fixture\n")
        for v in mesh.verts:
            f.write("v %.5f %.5f %.5f\n" % v)
        for face in mesh.faces:
            f.write("f " + " ".join(str(i) for i in face) + "\n")

    eye = 0.1
    cams = []
    for i in range(10):  # ground level, deep occlusion
        x, z = rng.uniform(-50, 50), rng.uniform(-50, 50)
        cams.append((x, height(x, z) + 1.7, z, rng.randrange(1024), rng.randint(-40, 40)))
    for i in range(4):  # high, wide views: the worst case for overdraw
        x, z = rng.uniform(-40, 40), rng.uniform(-40, 40)
        cams.append((x, 30.0, z, rng.randrange(1024), -rng.randint(60, 120) & 1023))
    for x, z in spots[:6]:  # grazing a wall so it really crosses the near plane
        turn = rng.randint(90, 170) * rng.choice((-1, 1))
        cams.append((x - 0.12, height(x, z) + 1.7, z + 1.0, 256 + turn, rng.randint(-20, 20)))
    with open(args.cameras, "w") as f:
        for c in cams:
            f.write("%.4f %.4f %.4f %d %d %.3f\n" % (c[0], c[1], c[2], c[3], c[4] & 1023, eye))
    print("faces %d, cameras %d" % (len(mesh.faces), len(cams)))


if __name__ == "__main__":
    main()
