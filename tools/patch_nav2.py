#!/usr/bin/env python3
"""One-off edit of arena_lib.py: navigation always covers ramps and items, however
coarse the grid has to get, and nodes link by distance instead of grid neighbours."""
import os

path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "arena_lib.py")
s = open(path).read()
a = s.index("    def build_nav(self, limit=170):")
b = s.index("    def spawn_anchor(self, nodes):")
s = s[:a] + '''    def seed_nodes(self):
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

''' + s[b:]
open(path, "w").write(s)
print("patched")
