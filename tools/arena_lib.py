#!/usr/bin/env python3
"""Arena builder: solids in, mesh + collision + navigation out.

Arenas are authored as axis-aligned solids and ramps. One unit is one metre,
x right, y up, z forward. Everything here is original level design; nothing is
read from any other game's data.
"""
import math
from collections import deque

EPS = 1e-4
RAMP_DIRS = {"+x": 1, "-x": 2, "+z": 3, "-z": 4}
STEP = 0.45        # highest ledge an actor walks up
PLAYER_R = 0.35
PLAYER_H = 1.8
CELL = 8.0         # collision grid cell, metres


class Solid:
    def __init__(self, lo, hi, kind=0, tone=0, skip=()):
        self.lo, self.hi, self.kind, self.tone, self.skip = lo, hi, kind, tone, skip

    def top(self, x, z):
        """Surface height over the footprint."""
        if self.kind == 0:
            return self.hi[1]
        lo, hi = self.lo, self.hi
        if self.kind in (1, 2):
            t = (x - lo[0]) / (hi[0] - lo[0])
        else:
            t = (z - lo[2]) / (hi[2] - lo[2])
        t = min(1.0, max(0.0, t))
        if self.kind in (2, 4):
            t = 1.0 - t
        return lo[1] + (hi[1] - lo[1]) * t

    def contains(self, p):
        x, y, z = p
        lo, hi = self.lo, self.hi
        if not (lo[0] + EPS < x < hi[0] - EPS and lo[2] + EPS < z < hi[2] - EPS):
            return False
        return lo[1] + EPS < y < self.top(x, z) - EPS


class Arena:
    def __init__(self, name, title, size, sky=0):
        self.name, self.title = name, title
        self.size = size            # (width, depth)
        self.solids = []
        self.spawns = []            # (x, y, z, yaw, team)
        self.items = []             # (kind, x, y, z)
        self.vehicles = []          # (kind, x, y, z, yaw, team)
        self.beacons = []           # (team, x, y, z)
        self.zones = []             # (x, y, z)
        self.sky = sky

    # ---- authoring -------------------------------------------------------
    def box(self, x0, y0, z0, x1, y1, z1, tone=0):
        lo = (min(x0, x1), min(y0, y1), min(z0, z1))
        hi = (max(x0, x1), max(y0, y1), max(z0, z1))
        self.solids.append(Solid(lo, hi, 0, tone))

    def ramp(self, x0, z0, x1, z1, y0, y1, direction, tone=0):
        lo = (min(x0, x1), y0, min(z0, z1))
        hi = (max(x0, x1), y1, max(z0, z1))
        self.solids.append(Solid(lo, hi, RAMP_DIRS[direction], tone))

    def floor(self, tone=1, thick=1.0):
        w, d = self.size
        self.box(0, -thick, 0, w, 0, d, tone)

    def walls(self, height=6.0, tone=2, thick=1.0):
        w, d = self.size
        self.box(-thick, -1, -thick, 0, height, d + thick, tone)
        self.box(w, -1, -thick, w + thick, height, d + thick, tone)
        self.box(0, -1, -thick, w, height, 0, tone)
        self.box(0, -1, d, w, height, d + thick, tone)

    def spawn(self, x, z, team, yaw=0, y=None):
        self.spawns.append((x, self.ground(x, z) if y is None else y, z, yaw, team))

    def item(self, kind, x, z, y=None):
        self.items.append((kind, x, self.ground(x, z) if y is None else y, z))

    def vehicle(self, kind, x, z, yaw=0, team=2):
        self.vehicles.append((kind, x, self.ground(x, z), z, yaw, team))

    def beacon(self, team, x, z):
        self.beacons.append((team, x, self.ground(x, z), z))

    def zone(self, x, z):
        self.zones.append((x, self.ground(x, z), z))

    def ground(self, x, z, below=1e9):
        best = None
        for s in self.solids:
            if s.lo[0] <= x <= s.hi[0] and s.lo[2] <= z <= s.hi[2]:
                t = s.top(x, z)
                if t <= below and (best is None or t > best):
                    best = t
        return 0.0 if best is None else best

    # ---- mesh ------------------------------------------------------------
    def hidden(self, pts, normal, me):
        """True when every sample just outside the face is inside another solid."""
        n = len(pts)
        cx = sum(p[0] for p in pts) / n
        cy = sum(p[1] for p in pts) / n
        cz = sum(p[2] for p in pts) / n
        samples = [(cx, cy, cz)]
        for p in pts:
            samples.append(((p[0] * 7 + cx) / 8, (p[1] * 7 + cy) / 8, (p[2] * 7 + cz) / 8))
        for q in samples:
            o = (q[0] + normal[0] * 0.02, q[1] + normal[1] * 0.02, q[2] + normal[2] * 0.02)
            if not any(s is not me and s.contains(o) for s in self.solids):
                return False
        return True

    def faces(self):
        """Yields (points, shade): convex, counter-clockwise from the front."""
        out = []
        w, d = self.size
        for s in self.solids:
            (x0, y0, z0), (x1, y1, z1) = s.lo, s.hi
            if s.kind == 0:
                a, b = (x0, y0, z0), (x1, y0, z0)
                c, e = (x1, y0, z1), (x0, y0, z1)
                f, g = (x0, y1, z0), (x1, y1, z0)
                h, i = (x1, y1, z1), (x0, y1, z1)
                quads = [([f, i, h, g], (0, 1, 0)), ([a, f, g, b], (0, 0, -1)),
                         ([c, h, i, e], (0, 0, 1)), ([e, i, f, a], (-1, 0, 0)),
                         ([b, g, h, c], (1, 0, 0)), ([a, b, c, e], (0, -1, 0))]
            else:
                quads = self.ramp_faces(s)
            for pts, n in quads:
                if n[1] < -0.5 and y0 <= 0.0:
                    continue
                if self.hidden(pts, n, s):
                    continue
                out.append((pts, face_shade(n, s.tone)))
        return out

    @staticmethod
    def ramp_faces(s):
        (x0, y0, z0), (x1, y1, z1) = s.lo, s.hi
        lo_hi = {1: ((x0, z0), (x0, z1), (x1, z1), (x1, z0)),
                 2: ((x1, z1), (x1, z0), (x0, z0), (x0, z1)),
                 3: ((x1, z0), (x0, z0), (x0, z1), (x1, z1)),
                 4: ((x0, z1), (x1, z1), (x1, z0), (x0, z0))}[s.kind]
        p, q, r, t = lo_hi            # p,q low edge; r,t high edge
        lp, lq = (p[0], y0, p[1]), (q[0], y0, q[1])
        hr, ht = (r[0], y1, r[1]), (t[0], y1, t[1])
        br, bt = (r[0], y0, r[1]), (t[0], y0, t[1])
        run = math.hypot(r[0] - q[0], r[1] - q[1])
        rise = y1 - y0
        length = math.hypot(run, rise)
        ux, uz = (r[0] - q[0]) / run, (r[1] - q[1]) / run
        top_n = (-ux * rise / length, run / length, -uz * rise / length)
        out = [([lp, lq, hr, ht], top_n)]
        out.append(([br, hr, ht, bt], (ux, 0, uz)))
        out.append(([lq, br, hr], side_normal(lq, br, hr)))
        out.append(([lp, ht, bt], side_normal(lp, ht, bt)))
        return [(fix_winding(pts, n), n) for pts, n in out]

    # ---- navigation ------------------------------------------------------
    def standable(self, x, z):
        """Surface heights an actor can stand on at (x, z)."""
        tops = []
        r = PLAYER_R
        for s in self.solids:
            if s.lo[0] - EPS <= x <= s.hi[0] + EPS and s.lo[2] - EPS <= z <= s.hi[2] + EPS:
                y = s.top(x, z)
                if self.clear(x, y, z, r):
                    tops.append(round(y, 3))
        return sorted(set(tops))

    def clear(self, x, y, z, r):
        foot, head = y + STEP, y + PLAYER_H
        for s in self.solids:
            if x + r <= s.lo[0] or x - r >= s.hi[0] or z + r <= s.lo[2] or z - r >= s.hi[2]:
                continue
            if s.lo[1] >= head:
                continue
            top = s.top(min(max(x, s.lo[0]), s.hi[0]), min(max(z, s.lo[2]), s.hi[2]))
            if top <= foot:
                continue
            return False
        return True

    def line_clear(self, a, b):
        steps = max(2, int(math.dist(a, b) / 0.25))
        for i in range(1, steps):
            t = i / steps
            p = [a[k] + (b[k] - a[k]) * t for k in range(3)]
            for s in self.solids:
                if s.contains(p):
                    return False
        return True

    def seed_nodes(self):
        """Points that must be on the graph: along every ramp, and at every item."""
        seeds = []
        for r in self.solids:
            if r.kind == 0:
                continue
            for t in (0.02, 0.26, 0.5, 0.74, 0.98):
                if r.kind in (1, 2):
                    x = r.lo[0] + (r.hi[0] - r.lo[0]) * t
                    z = (r.lo[2] + r.hi[2]) / 2
                else:
                    x = (r.lo[0] + r.hi[0]) / 2
                    z = r.lo[2] + (r.hi[2] - r.lo[2]) * t
                seeds.append((x, round(r.top(x, z), 3), z))
        for item in self.items:
            seeds.append((item[1], item[2], item[3]))
        return seeds

    def build_nav(self, limit=170):
        w, d = self.size
        cell = 2.0
        seeds = self.seed_nodes()
        while True:
            nodes = list(seeds)
            nx, nz = int(w / cell), int(d / cell)
            for i in range(nx):
                for j in range(nz):
                    x, z = (i + 0.5) * w / nx, (j + 0.5) * d / nz
                    for y in self.standable(x, z):
                        nodes.append((x, y, z))
            reach = max(cell * 1.6, 3.0)
            links = [[] for _ in nodes]
            for a, p in enumerate(nodes):
                for b, q in enumerate(nodes):
                    if a != b and math.dist((p[0], p[2]), (q[0], q[2])) <= reach:
                        if self.walkable(p, q):
                            links[a].append(b)
            keep = largest_component(links, self.spawn_anchor(nodes))
            if len(keep) <= limit:
                break
            cell *= 1.12
        remap = {old: new for new, old in enumerate(keep)}
        kept = [nodes[i] for i in keep]
        adj = [[remap[b] for b in links[i] if b in remap] for i in keep]
        return kept, adj, next_hops(adj)

    def spawn_anchor(self, nodes):
        if not self.spawns or not nodes:
            return 0
        s = self.spawns[0]
        return min(range(len(nodes)), key=lambda i: math.dist(nodes[i], s[:3]))

    def walkable(self, a, b):
        rise = b[1] - a[1]
        if rise > 1.6 or rise < -5.0:
            return False
        mid = (a[0] + b[0]) / 2, (a[2] + b[2]) / 2
        if abs(rise) > STEP:
            on_ramp = any(s.kind and s.lo[0] <= mid[0] <= s.hi[0] and s.lo[2] <= mid[1] <= s.hi[2]
                          for s in self.solids)
            if rise > 0 and not on_ramp:
                return False
        return self.line_clear((a[0], max(a[1], b[1]) + 0.9, a[2]),
                               (b[0], max(a[1], b[1]) + 0.9, b[2]))

    # ---- checks ----------------------------------------------------------
    def check(self, nodes, adj):
        problems = []
        if len(self.spawns) < 4:
            problems.append("fewer than 4 spawns")
        for team in (0, 1):
            if sum(1 for s in self.spawns if s[4] == team) < 2:
                problems.append("team %d has fewer than 2 spawns" % team)
        for s in self.spawns:
            near = min(math.dist(n, s[:3]) for n in nodes)
            if near > 4.5:
                problems.append("spawn %r is %.1fm from navigation" % (s[:3], near))
        for it in self.items:
            near = min(math.dist(n, it[1:4]) for n in nodes)
            if near > 5.0:
                problems.append("item %r is %.1fm from navigation" % (it, near))
        return problems


def side_normal(a, b, c):
    u = [b[i] - a[i] for i in range(3)]
    v = [c[i] - a[i] for i in range(3)]
    n = (u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0])
    length = math.sqrt(sum(k * k for k in n)) or 1.0
    n = tuple(k / length for k in n)
    side = 1.0 if abs(n[0]) + abs(n[2]) >= 0 else -1.0
    return tuple(k * side for k in n)


def fix_winding(pts, n):
    u = [pts[1][i] - pts[0][i] for i in range(3)]
    v = [pts[2][i] - pts[0][i] for i in range(3)]
    c = (u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0])
    if c[0] * n[0] + c[1] * n[1] + c[2] * n[2] < 0:
        return list(reversed(pts))
    return pts


def face_shade(n, tone):
    """Baked light, shade 1..6: tops bright, one wall axis lit, the other dim."""
    base = 3.0 + 2.2 * n[1] + 0.9 * n[0] + 0.45 * n[2]
    return max(1, min(6, int(round(base + (tone - 1) * 0.7))))


def largest_component(links, anchor):
    seen, order = {anchor}, [anchor]
    queue = deque(order)
    undirected = [set() for _ in links]
    for a, out in enumerate(links):
        for b in out:
            undirected[a].add(b)
            undirected[b].add(a)
    while queue:
        a = queue.popleft()
        for b in undirected[a]:
            if b not in seen:
                seen.add(b)
                order.append(b)
                queue.append(b)
    return sorted(order)


def next_hops(adj):
    """table[a][b] = neighbour of a on the shortest path to b (255: none)."""
    n = len(adj)
    rev = [[] for _ in range(n)]
    for a, out in enumerate(adj):
        for b in out:
            rev[b].append(a)
    table = [[255] * n for _ in range(n)]
    for goal in range(n):
        seen = {goal}
        queue = deque([goal])
        while queue:
            b = queue.popleft()
            for a in rev[b]:
                if a not in seen:
                    seen.add(a)
                    table[a][goal] = b
                    queue.append(a)
    return table
