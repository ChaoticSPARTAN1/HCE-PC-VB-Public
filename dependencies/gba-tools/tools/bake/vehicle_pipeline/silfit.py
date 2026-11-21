"""Silhouette fitting for a decimated vehicle mesh (pure numpy; runs inside Blender or
plain Python). After the collapse decimation, the kept vertices are nudged so that the
low mesh's silhouettes match the source's in the fidelity views: 16 yaws x 3 pitches,
orthographic, pixel-centre coverage (the same rules as vehicle_fidelity.render), on a
grid finer than the near size so the fit is not tuned to one pixel phase.

Objective: sum over views of (1 - IoU)^power (pushes the worst views first). Moves:
axis steps, mirrored for symmetric vertex pairs (x -> -x) so the result stays
symmetric; refused when a face would flip (the GBA culls back faces by the stored
normal) or a vertex would leave a ball of radius max_move around its decimated spot.
All in engine-local axes (x right, y up, z forward).
"""
import math

import numpy as np

YAWS = [i * 2 * math.pi / 16 for i in range(16)]
PITCHES = [math.radians(a) for a in (5, 30, 60)]
NEAR_PPU = 86 / 4.5


def view_basis(yaw, pitch):
    d = np.array([math.sin(yaw) * math.cos(pitch), math.sin(pitch), math.cos(yaw) * math.cos(pitch)])
    right = np.array([math.cos(yaw), 0.0, -math.sin(yaw)])
    up = np.cross(d, right)
    return right, up


def cover(sx, sy, W, H):
    """Pixel-centre coverage of one 2D triangle: (y0, x0, bool block) or None."""
    x0, x1 = int(max(0, math.floor(sx.min()))), int(min(W - 1, math.ceil(sx.max())))
    y0, y1 = int(max(0, math.floor(sy.min()))), int(min(H - 1, math.ceil(sy.max())))
    if x0 > x1 or y0 > y1:
        return None
    area = (sx[1] - sx[0]) * (sy[2] - sy[0]) - (sx[2] - sx[0]) * (sy[1] - sy[0])
    if abs(area) < 1e-9:
        return None
    X = np.arange(x0, x1 + 1)[None, :] + 0.5
    Y = np.arange(y0, y1 + 1)[:, None] + 0.5
    w0 = ((sx[1] - X) * (sy[2] - Y) - (sx[2] - X) * (sy[1] - Y)) / area
    w1 = ((sx[2] - X) * (sy[0] - Y) - (sx[0] - X) * (sy[2] - Y)) / area
    inside = (w0 >= 0) & (w1 >= 0) & (1 - w0 - w1 >= 0)
    return y0, x0, inside


class Views:
    """Silhouette views for the fit. grids: [(scale, dx, dy, weight)]: the 48 fidelity views
    (16 yaws x 3 pitches) on a pixel grid of scale x the near size, shifted by (dx, dy)
    pixels, with a weight. The first grid is the reported one (the fidelity check's own
    grid is (1, 0, 0)); further grids (a half-pixel-shifted near grid, a 2x grid) keep the
    fit from tuning itself to one pixel phase. below_w: 16 views from 30 degrees below
    on the first grid's scale (the fidelity check never looks from below, the game can)."""
    def __init__(self, src_pos, src_tris, ext, ppu, below_w=0.0, grids=((1.0, 0.0, 0.0, 1.0),), parts=()):
        """parts: [(source tris of the part, weight, grids)]: the part's own silhouette views
        (layer = the part's index), scored against the source part alone."""
        self.basis, self.ppu, self.off, self.W, self.H, self.weight, self.layer = [], [], [], [], [], [], []
        stris = []

        def add_grid(sc, dx, dy, w, layer, below, tris):
            size = int(2 * ext * ppu * sc) + 2
            sets = [(p, w) for p in PITCHES]
            if below > 0:
                sets.append((math.radians(-30), below))
            for p, ww in sets:
                for y in YAWS:
                    self.basis.append(view_basis(y, p))
                    self.ppu.append(ppu * sc)
                    self.off.append((dx, dy))
                    self.W.append(size)
                    self.H.append(size)
                    self.weight.append(ww)
                    self.layer.append(layer)
                    stris.append(tris)
        for gi, (sc, dx, dy, w) in enumerate(grids):
            add_grid(sc, dx, dy, w, -1, below_w if gi == 0 else 0.0, src_tris)
        for li, (ptris, pw, pgrids) in enumerate(parts):
            for (sc, dx, dy, w) in pgrids:
                add_grid(sc, dx, dy, w * pw, li, 0.0, ptris)
        self.weight = np.array(self.weight)
        self.main = 16 * len(PITCHES)
        self.idx_all = [k for k, l in enumerate(self.layer) if l < 0]
        self.idx_layer = {}
        for k, l in enumerate(self.layer):
            if l >= 0:
                self.idx_layer.setdefault(l, []).append(k)
        self.S = [self.mask(src_pos, stris[k], k) for k in range(len(self.basis))]

    def views_for(self, layers):
        ks = list(self.idx_all)
        for l in sorted(layers):
            ks += self.idx_layer.get(l, [])
        return ks

    def project(self, P, k):
        r, u = self.basis[k]
        dx, dy = self.off[k]
        return P @ r * self.ppu[k] + self.W[k] / 2 + dx, self.H[k] / 2 - P @ u * self.ppu[k] + dy

    def mask(self, pos, tris, k):
        P = np.asarray(pos, dtype=np.float64)
        sx, sy = self.project(P, k)
        m = np.zeros((self.H[k], self.W[k]), dtype=bool)
        for t in tris:
            c = cover(sx[list(t)], sy[list(t)], self.W[k], self.H[k])
            if c is not None:
                y0, x0, blk = c
                m[y0:y0 + blk.shape[0], x0:x0 + blk.shape[1]] |= blk
        return m


def iou_all(views, pos, tris):
    out = []
    for k in range(len(views.basis)):
        m = views.mask(pos, tris, k)
        s = views.S[k]
        u = (m | s).sum()
        out.append(1.0 if u == 0 else float((m & s).sum()) / float(u))
    return out


class Fitter:
    def __init__(self, views, pos, tris, power=3.0, max_move=0.12, flip_dot=0.3, mirror_eps=2e-3, frozen=(), vlayer=None,
                 no_slivers=True):
        self.v = views
        self.no_slivers = no_slivers
        self.vlayer = vlayer if vlayer is not None else [-1] * len(pos)
        self.P = np.array(pos, dtype=np.float64)
        self.P0 = self.P.copy()
        self.T = [list(t) for t in tris]
        self.power = power
        self.max_move = max_move
        self.flip_dot = flip_dot
        self.frozen = set(frozen)
        n = len(self.P)
        self.fan = [[] for _ in range(n)]
        for ti, t in enumerate(self.T):
            for i in t:
                self.fan[i].append(ti)
        self.N0 = [self.normal(t) for t in self.T]
        # mirror partners (x -> -x)
        self.mate = [-1] * n
        for i in range(n):
            if abs(self.P[i, 0]) < mirror_eps:
                self.mate[i] = i
                continue
            d = np.abs(self.P[:, 0] + self.P[i, 0]) + np.abs(self.P[:, 1] - self.P[i, 1]) + np.abs(self.P[:, 2] - self.P[i, 2])
            j = int(np.argmin(d))
            if d[j] < mirror_eps and j != i:
                self.mate[i] = j
        K = len(views.basis)
        self.C = [np.zeros((views.H[k], views.W[k]), dtype=np.int16) for k in range(K)]
        for k in range(K):
            sx, sy = views.project(self.P, k)
            lk = views.layer[k]
            for t in self.T:
                if lk >= 0 and self.vlayer[t[0]] != lk:
                    continue
                c = cover(sx[t], sy[t], views.W[k], views.H[k])
                if c is not None:
                    y0, x0, blk = c
                    self.C[k][y0:y0 + blk.shape[0], x0:x0 + blk.shape[1]] += blk
        self.I = np.array([float(((self.C[k] > 0) & views.S[k]).sum()) for k in range(K)])
        self.U = np.array([float(((self.C[k] > 0) | views.S[k]).sum()) for k in range(K)])

    def normal(self, t, P=None):
        P = self.P if P is None else P
        a, b, c = P[t[0]], P[t[1]], P[t[2]]
        return np.cross(b - a, c - a)

    SLIVER_ASPECT, SLIVER_LEN = 0.05, 0.15

    def sliver(self, t, P=None):
        """A long thin triangle (a spike / collapsed sliver): aspect (4 sqrt3 area / sum of
        squared edges) < 0.05 with an edge of 0.15 wu or more (~3 px at the near size)."""
        P = self.P if P is None else P
        a, b, c = P[t[0]], P[t[1]], P[t[2]]
        e = (b - a, c - b, a - c)
        s2 = float(sum(x @ x for x in e))
        if s2 <= 0:
            return True
        asp = 4 * math.sqrt(3) * 0.5 * float(np.linalg.norm(np.cross(e[0], -e[2]))) / s2
        return asp < self.SLIVER_ASPECT and max(float(x @ x) for x in e) >= self.SLIVER_LEN ** 2

    def J(self, I, U):
        return float(np.sum(self.v.weight * (1.0 - I / np.maximum(U, 1)) ** self.power))

    def ious(self):
        return self.I / np.maximum(self.U, 1)

    def try_move(self, moves):
        """moves: {vertex: new position}. Returns (J_new, patch) or None if refused."""
        P1 = self.P.copy()
        for i, p in moves.items():
            if np.linalg.norm(p - self.P0[i]) > self.max_move:
                return None
            P1[i] = p
        tris = sorted({ti for i in moves for ti in self.fan[i]})
        for ti in tris:
            n0, n1 = self.N0[ti], self.normal(self.T[ti], P1)
            l0, l1 = np.linalg.norm(n0), np.linalg.norm(n1)
            if l1 < 1e-10 or (l0 > 1e-10 and float(n0 @ n1) < self.flip_dot * l0 * l1):
                return None
            if self.no_slivers and self.sliver(self.T[ti], P1) and not self.sliver(self.T[ti]):
                return None
        v = self.v
        I1, U1 = self.I.copy(), self.U.copy()
        patch = []
        layers = {self.vlayer[self.T[ti][0]] for ti in tris} - {-1}
        for k in v.views_for(layers):
            lk = v.layer[k]
            ktris = [ti for ti in tris if lk < 0 or self.vlayer[self.T[ti][0]] == lk]
            if not ktris:
                continue
            vs = sorted({i for ti in ktris for i in self.T[ti]})
            ox, oy = v.project(self.P[vs], k)
            nx, ny = v.project(P1[vs], k)
            x0 = int(max(0, math.floor(min(ox.min(), nx.min()))))
            x1 = int(min(v.W[k] - 1, math.ceil(max(ox.max(), nx.max()))))
            y0 = int(max(0, math.floor(min(oy.min(), ny.min()))))
            y1 = int(min(v.H[k] - 1, math.ceil(max(oy.max(), ny.max()))))
            if x0 > x1 or y0 > y1:
                continue
            blk = self.C[k][y0:y1 + 1, x0:x1 + 1].astype(np.int16)
            old = blk > 0
            sxo, syo = v.project(self.P, k)
            sxn, syn = v.project(P1, k)
            for ti in ktris:
                t = self.T[ti]
                c = cover(sxo[t], syo[t], v.W[k], v.H[k])
                if c is not None:
                    cy, cx, b = c
                    blk[cy - y0:cy - y0 + b.shape[0], cx - x0:cx - x0 + b.shape[1]] -= b
                c = cover(sxn[t], syn[t], v.W[k], v.H[k])
                if c is not None:
                    cy, cx, b = c
                    blk[cy - y0:cy - y0 + b.shape[0], cx - x0:cx - x0 + b.shape[1]] += b
            new = blk > 0
            S = v.S[k][y0:y1 + 1, x0:x1 + 1]
            I1[k] += float((new & S).sum() - (old & S).sum())
            U1[k] += float((new | S).sum() - (old | S).sum())
            patch.append((k, y0, x0, blk))
        return self.J(I1, U1), (P1, I1, U1, patch)

    def commit(self, patch):
        P1, I1, U1, blocks = patch
        self.P, self.I, self.U = P1, I1, U1
        for k, y0, x0, blk in blocks:
            self.C[k][y0:y0 + blk.shape[0], x0:x0 + blk.shape[1]] = blk

    def moves_for(self, i, d):
        m = self.mate[i]
        if m == i:
            d = np.array([0.0, d[1], d[2]])
            if not d.any():
                return None
            return {i: self.P[i] + d}
        out = {i: self.P[i] + d}
        if m >= 0:
            out[m] = self.P[m] + np.array([-d[0], d[1], d[2]])
        return out

    def run(self, steps=(0.04, 0.02, 0.01, 0.005), sweeps=6, log=None):
        J = self.J(self.I, self.U)
        dirs = [np.array(x, dtype=np.float64) for x in
                ((1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1))]
        done = set()
        for st in steps:
            for sw in range(sweeps):
                improved = 0
                order = sorted(range(len(self.P)), key=lambda i: -len(self.fan[i]))
                seen = set()
                for i in order:
                    if i in seen or i in self.frozen or not self.fan[i]:
                        continue
                    seen.add(i)
                    if self.mate[i] >= 0:
                        seen.add(self.mate[i])
                    best = None
                    for d in dirs:
                        mv = self.moves_for(i, d * st)
                        if mv is None:
                            continue
                        r = self.try_move(mv)
                        if r is not None and r[0] < J - 1e-9 and (best is None or r[0] < best[0]):
                            best = r
                    if best is not None:
                        self.commit(best[1])
                        J = best[0]
                        improved += 1
                if log:
                    io = self.ious()[:self.v.main]
                    log('fit step %.3f sweep %d: %d moves, J %.4f, IoU min %.3f mean %.3f' % (st, sw, improved, J, io.min(), io.mean()))
                if not improved:
                    break
        del done
        return self.P


# ---------------------------------------------------------------------------
# Silhouette-driven decimation

def _quadrics(P, T):
    Q = np.zeros((len(P), 4, 4))
    for t in T:
        a, b, c = P[t[0]], P[t[1]], P[t[2]]
        n = np.cross(b - a, c - a)
        ar = np.linalg.norm(n)
        if ar < 1e-12:
            continue
        n = n / ar
        v = np.append(n, -n @ a)
        q = 0.5 * ar * np.outer(v, v)
        for i in t:
            Q[i] += q
    return Q


class Decimator(Fitter):
    """Edge collapses chosen by their true silhouette cost. Candidates come in quadric
    (QEM) order; each is scored by the change of the fit objective over all views
    (incremental coverage counts) plus qem_w x its normalised quadric error. A candidate
    that changes no silhouette pixel is taken at once, otherwise the best of the first
    `pool`. Mirror pairs collapse together (symmetry kept). Kept vertices are source
    vertices or edge midpoints; Fitter.run follows."""

    def __init__(self, views, pos, tris, qem_w=1.0, pool=12, floors=None, vpiece=None, keep_pieces=(), keep_full=(), **kw):
        super().__init__(views, pos, tris, **kw)
        self.keep_full = set(keep_full)            # pieces never collapsed (thin barrels: params)
        # visible pieces are never removed completely (the disfigurement check: every
        # visible part is still present)
        self.vpiece = vpiece
        self.keep_pieces = set(keep_pieces)
        self.pcount = {}
        if vpiece is not None:
            for t in self.T:
                self.pcount[vpiece[t[0]]] = self.pcount.get(vpiece[t[0]], 0) + 1
        self.floors = floors or {}                 # part layer -> minimum triangles
        self.lcount = {}
        for t in self.T:
            l = self.vlayer[t[0]]
            self.lcount[l] = self.lcount.get(l, 0) + 1
        self.alive = [True] * len(self.T)
        self.Q = _quadrics(self.P, self.T)
        self.qem_w = qem_w
        self.pool = pool
        L = [np.linalg.norm(self.P[t[0]] - self.P[t[1]]) for t in self.T]
        self.qscale = 1.0 / max(1e-12, float(np.median(L)) ** 4)

    def count(self):
        return sum(self.alive)

    def nbrs(self, v):
        s = set()
        for ti in self.fan[v]:
            s.update(self.T[ti])
        s.discard(v)
        return s

    def edges(self):
        e = set()
        for ti, t in enumerate(self.T):
            if self.alive[ti]:
                for a, b in ((t[0], t[1]), (t[1], t[2]), (t[2], t[0])):
                    e.add((min(a, b), max(a, b)))
        return e

    def qcost(self, a, b, p):
        h = np.append(p, 1.0)
        return float(h @ (self.Q[a] + self.Q[b]) @ h) * self.qscale

    def plan(self, a, b, where):
        """Merges [(gone, kept, position)] for collapsing edge (a, b), mirrored."""
        pa, pb = self.P[a], self.P[b]
        p = pb if where == 'b' else pa if where == 'a' else 0.5 * (pa + pb)
        g, k = (b, a) if where == 'a' else (a, b)
        mg, mk = self.mate[g], self.mate[k]
        if mg < 0 or mk < 0:                           # no mirror partner: plain collapse
            return [(g, k, p)]
        if mg == g and mk == k:                        # both on the mirror plane
            q = p.copy(); q[0] = 0.0
            return [(g, k, q)]
        if mg == k:                                    # the edge crosses the plane: onto the plane
            q = 0.5 * (pa + pb); q[0] = 0.0
            return [(g, k, q)]
        if mg == g:                                    # a plane vertex would leave the plane
            return None
        if mk == k:                                    # both sides fold onto a plane vertex
            if where == 'mid':
                return None
            return [(g, k, pb if where == 'b' else pa), (mg, k, pb if where == 'b' else pa)]
        return [(g, k, p), (mg, mk, p * np.array([-1.0, 1.0, 1.0]))]

    def apply_plan(self, plan):
        P1 = self.P.copy()
        remap = {}
        for g, k, p in plan:
            if g == k or g in remap:
                return None
            remap[g] = k
            P1[k] = p
        moved = {k for _, k, _ in plan} | set(remap)
        tris = sorted({ti for v in moved for ti in self.fan[v] if self.alive[ti]})
        changed = {}
        for ti in tris:
            t = [remap.get(i, i) for i in self.T[ti]]
            changed[ti] = None if len(set(t)) < 3 else t
        for g, k, _ in plan:                           # link condition, per merge
            shared = [ti for ti in self.fan[g] if self.alive[ti] and k in self.T[ti]]
            if not shared:
                return None
            opp = set()
            for ti in shared:
                opp.update(self.T[ti])
            opp -= {g, k}
            if (self.nbrs(g) & self.nbrs(k)) != opp:
                return None
        keys = set()
        for ti, t in changed.items():                  # no flips, no duplicate faces
            if t is None:
                continue
            n0 = self.normal(self.T[ti])
            n1 = self.normal(t, P1)
            l0, l1 = np.linalg.norm(n0), np.linalg.norm(n1)
            if l1 < 1e-10 or (l0 > 1e-10 and float(n0 @ n1) < self.flip_dot * l0 * l1):
                return None
            if float(self.N0[ti] @ n1) < 0.0:
                return None
            if self.no_slivers and self.sliver(t, P1) and not self.sliver(self.T[ti]):
                return None
            kk = tuple(sorted(t))
            if kk in keys:
                return None
            keys.add(kk)
        others = set()
        for ti, t in changed.items():
            if t is None:
                continue
            for v in t:
                for tj in self.fan[v]:
                    if self.alive[tj] and tj not in changed:
                        others.add(tuple(sorted(self.T[tj])))
        if keys & others:
            return None
        return P1, changed

    def delta(self, P1, changed):
        v = self.v
        I1, U1 = self.I.copy(), self.U.copy()
        patch = []
        layers = {self.vlayer[self.T[ti][0]] for ti in changed} - {-1}
        for k in v.views_for(layers):
            lk = v.layer[k]
            kch = {ti: t for ti, t in changed.items() if lk < 0 or self.vlayer[self.T[ti][0]] == lk}
            if not kch:
                continue
            verts = sorted({i for ti in kch for i in self.T[ti]})
            sxo, syo = v.project(self.P, k)
            sxn, syn = v.project(P1, k)
            x0 = int(max(0, math.floor(min(sxo[verts].min(), sxn[verts].min()))))
            x1 = int(min(v.W[k] - 1, math.ceil(max(sxo[verts].max(), sxn[verts].max()))))
            y0 = int(max(0, math.floor(min(syo[verts].min(), syn[verts].min()))))
            y1 = int(min(v.H[k] - 1, math.ceil(max(syo[verts].max(), syn[verts].max()))))
            if x0 > x1 or y0 > y1:
                continue
            blk = self.C[k][y0:y1 + 1, x0:x1 + 1].copy()
            old = blk > 0
            for ti, t in kch.items():
                c = cover(sxo[self.T[ti]], syo[self.T[ti]], v.W[k], v.H[k])
                if c is not None:
                    cy, cx, b = c
                    blk[cy - y0:cy - y0 + b.shape[0], cx - x0:cx - x0 + b.shape[1]] -= b
                if t is not None:
                    c = cover(sxn[t], syn[t], v.W[k], v.H[k])
                    if c is not None:
                        cy, cx, b = c
                        blk[cy - y0:cy - y0 + b.shape[0], cx - x0:cx - x0 + b.shape[1]] += b
            new = blk > 0
            S = v.S[k][y0:y1 + 1, x0:x1 + 1]
            I1[k] += float((new & S).sum() - (old & S).sum())
            U1[k] += float((new | S).sum() - (old | S).sum())
            patch.append((k, y0, x0, blk))
        return I1, U1, patch

    def commit_collapse(self, plan, P1, changed, I1, U1, patch):
        self.P, self.I, self.U = P1, I1, U1
        for k, y0, x0, blk in patch:
            self.C[k][y0:y0 + blk.shape[0], x0:x0 + blk.shape[1]] = blk
        for ti, t in changed.items():
            for i in self.T[ti]:
                if ti in self.fan[i]:
                    self.fan[i].remove(ti)
            if t is None:
                self.alive[ti] = False
                l = self.vlayer[self.T[ti][0]]
                self.lcount[l] = self.lcount.get(l, 0) - 1
                if self.vpiece is not None:
                    pc = self.vpiece[self.T[ti][0]]
                    self.pcount[pc] = self.pcount.get(pc, 0) - 1
            else:
                self.T[ti] = t
                for i in t:
                    self.fan[i].append(ti)
        for g, k, _ in plan:
            self.Q[k] = self.Q[k] + self.Q[g]
            self.fan[g] = []
        if len(plan) == 1:
            g, k, p = plan[0]
            if self.mate[g] == k or (self.mate[k] == k):
                self.mate[k] = k if abs(p[0]) < 1e-9 else self.mate[k]

    def components(self):
        par = {}

        def root(x):
            while par.setdefault(x, x) != x:
                par[x] = par[par[x]]
                x = par[x]
            return x
        for ti, t in enumerate(self.T):
            if self.alive[ti]:
                for a, b in ((t[0], t[1]), (t[1], t[2])):
                    ra, rb = root(a), root(b)
                    if ra != rb:
                        par[ra] = rb
        comp = {}
        for ti, t in enumerate(self.T):
            if self.alive[ti]:
                comp.setdefault(root(t[0]), []).append(ti)
        return list(comp.values())

    def refit(self, steps, sweeps, log=None):
        self.N0 = [self.normal(t) if self.alive[ti] else np.zeros(3) for ti, t in enumerate(self.T)]
        self.P0 = self.P.copy()
        self.run(steps=steps, sweeps=sweeps, log=log)

    def run_decimate(self, target, log=None, drop_pieces=0, fit_every=0.0, fit_steps=(0.02, 0.01)):
        """Collapse to `target` triangles. drop_pieces > 0: a connected piece of at most that
        many triangles may also be removed whole when that costs least per triangle.
        fit_every (0..1): a short fitting pass each time the count falls by that fraction."""
        J = self.J(self.I, self.U)
        n_iter = 0
        mark = self.count() * (1.0 - fit_every) if fit_every else -1
        while self.count() > target:
            if fit_every and self.count() <= mark:
                self.refit(fit_steps, 2)
                J = self.J(self.I, self.U)
                mark = self.count() * (1.0 - fit_every)
            piece = None
            if drop_pieces:
                for comp in self.components():
                    if len(comp) > drop_pieces or len(comp) > self.count() - target + 4:
                        continue
                    if self.floors.get(self.vlayer[self.T[comp[0]][0]], 0) > 0:
                        continue
                    if self.vpiece is not None and self.vpiece[self.T[comp[0]][0]] in self.keep_pieces:
                        continue
                    changed = {ti: None for ti in comp}
                    I1, U1, patch = self.delta(self.P.copy(), changed)
                    dJ = self.J(I1, U1) - J
                    sc = dJ / len(comp)
                    if piece is None or sc < piece[0]:
                        piece = (sc, [], self.P.copy(), changed, I1, U1, patch)
            cands = []
            for a, b in self.edges():
                if self.keep_full and self.vpiece is not None and self.vpiece[a] in self.keep_full:
                    continue
                for where in ('a', 'b', 'mid'):
                    pa = self.P[b] if where == 'b' else self.P[a] if where == 'a' else 0.5 * (self.P[a] + self.P[b])
                    cands.append((self.qcost(a, b, pa), a, b, where))
            cands.sort(key=lambda c: c[0])
            best = None
            tried = 0
            for qc, a, b, where in cands:
                plan = self.plan(a, b, where)
                if plan is None:
                    continue
                r = self.apply_plan(plan)
                if r is None:
                    continue
                P1, changed = r
                nrem = sum(1 for t in changed.values() if t is None)
                if not nrem:
                    continue
                lrem = {}
                for ti, t in changed.items():
                    if t is None:
                        l = self.vlayer[self.T[ti][0]]
                        lrem[l] = lrem.get(l, 0) + 1
                if any(self.lcount.get(l, 0) - n < self.floors.get(l, 0) for l, n in lrem.items()):
                    continue
                if self.keep_pieces:
                    prem = {}
                    for ti, t in changed.items():
                        if t is None:
                            pc = self.vpiece[self.T[ti][0]]
                            prem[pc] = prem.get(pc, 0) + 1
                    if any(pc in self.keep_pieces and self.pcount.get(pc, 0) - n < 1 for pc, n in prem.items()):
                        continue
                I1, U1, patch = self.delta(P1, changed)
                dJ = self.J(I1, U1) - J
                score = (dJ + self.qem_w * 1e-4 * qc) / nrem
                if best is None or score < best[0]:
                    best = (score, plan, P1, changed, I1, U1, patch)
                tried += 1
                if dJ <= 0.0 or tried >= self.pool:
                    break
            if piece is not None and (best is None or piece[0] < best[0]):
                best = piece
            if best is None:
                if log:
                    log('decimation stuck at %d tris' % self.count())
                break
            self.commit_collapse(*best[1:])
            J = self.J(self.I, self.U)
            n_iter += 1
            if log and n_iter % 25 == 0:
                io = self.ious()[:self.v.main]
                log('collapse %d: %d tris, IoU min %.3f mean %.3f' % (n_iter, self.count(), io.min(), io.mean()))
        self.N0 = [self.normal(t) if self.alive[ti] else np.zeros(3) for ti, t in enumerate(self.T)]
        self.P0 = self.P.copy()
        return self

    def result(self):
        tris = [t for ti, t in enumerate(self.T) if self.alive[ti]]
        used = sorted({i for t in tris for i in t})
        r = {o: n for n, o in enumerate(used)}
        return self.P[used], [[r[i] for i in t] for t in tris]


DEFAULT_GRIDS = ((1.0, 0.0, 0.0, 1.0), (1.0, 0.5, 0.5, 0.5), (2.0, 0.0, 0.0, 0.5))
PART_GRIDS = ((2.0, 0.0, 0.0, 1.0),)
PART_MIN_TRIS = 8


def part_groups(src, opts):
    """Part layers for the per-part silhouette check: the turret group (gun, rocket pod,
    mortar) of each region is one part (its assembly); every other connected source piece
    with at least PART_MIN_TRIS triangles is its own part (each tyre, wheel, wing...); the
    smaller pieces of one group x region form one part. Pieces of dropped regions are left
    out. Returns (names, piece -> layer, part -> source tris)."""
    drop = set(opts.get('drop', []))
    cnt = {}
    for t in src['tris']:
        p = src['part'][t['v'][0]]
        cnt[p] = cnt.get(p, 0) + 1
    names, layer_of = [], {}
    for p in sorted(cnt):
        g, region = src['parts'][p]
        key = '%d:%s' % (g, region)
        if key in drop:
            continue
        if g == 1:                         # the turret / gun / pod assembly is judged as one part
            nm = '%s assembly' % key
        else:
            nm = '%s#%d' % (key, p) if cnt[p] >= opts.get('part_min_tris', PART_MIN_TRIS) else '%s small' % key
        if nm not in names:
            names.append(nm)
        layer_of[p] = names.index(nm)
    ptris = [[t['v'] for t in src['tris'] if layer_of.get(src['part'][t['v'][0]]) == li] for li in range(len(names))]
    return names, layer_of, ptris


def part_visibility(pos, tris, tri_layer, ext, scale=2.0):
    """Per part layer: the share of its own silhouette pixels where it is the front-most
    surface of the whole source (z-buffer over the 48 fidelity views on the scale x near
    grid), and the mean silhouette area in pixels. A part hidden inside or behind the rest
    of the vehicle has a low share: its own outline is not part of what is seen."""
    P = np.asarray(pos, dtype=np.float64)
    ppu = NEAR_PPU * scale
    size = int(2 * ext * ppu) + 2
    own, front, area = {}, {}, {}
    for p in PITCHES:
        for y in YAWS:
            r, u = view_basis(y, p)
            d = np.cross(r, u)
            sx, sy, sz = P @ r * ppu + size / 2, size / 2 - P @ u * ppu, P @ d
            zb = np.full((size, size), -1e9)
            idb = np.full((size, size), -2, dtype=np.int32)
            cov = {}
            for t, l in zip(tris, tri_layer):
                c = cover(sx[t], sy[t], size, size)
                if c is None:
                    continue
                y0, x0, blk = c
                h, w = blk.shape
                X = np.arange(x0, x0 + w)[None, :] + 0.5
                Y = np.arange(y0, y0 + h)[:, None] + 0.5
                a, b, cc = t
                area_ = (sx[b] - sx[a]) * (sy[cc] - sy[a]) - (sx[cc] - sx[a]) * (sy[b] - sy[a])
                w0 = ((sx[b] - X) * (sy[cc] - Y) - (sx[cc] - X) * (sy[b] - Y)) / area_
                w1 = ((sx[cc] - X) * (sy[a] - Y) - (sx[a] - X) * (sy[cc] - Y)) / area_
                z = w0 * sz[a] + w1 * sz[b] + (1 - w0 - w1) * sz[cc]
                zs = zb[y0:y0 + h, x0:x0 + w]
                win = blk & (z > zs)
                zs[win] = z[win]
                idb[y0:y0 + h, x0:x0 + w][win] = l
                if l >= 0:
                    m = cov.setdefault(l, np.zeros((size, size), dtype=bool))
                    m[y0:y0 + h, x0:x0 + w] |= blk
            for l, m in cov.items():
                own[l] = own.get(l, 0) + int(m.sum())
                front[l] = front.get(l, 0) + int((idb == l).sum())
                area[l] = area.get(l, 0) + int(m.sum())
    n = len(PITCHES) * len(YAWS)
    return {l: dict(visible=front[l] / max(1, own[l]), mean_px=area[l] / n) for l in own}


def make_views(pos, tris, opts, src=None):
    """Views from a parameter dict: grids (default: the near grid, the near grid shifted half
    a pixel, the 2x grid), below_w; with src and opts['part_weight'] > 0, each part's own
    views (PART_GRIDS) too. ext as vehicle_fidelity (1.15 x the largest coordinate).
    Returns (views, ext, part names, vertex -> layer)."""
    ext = float(max(abs(c) for t in tris for i in t for c in pos[i])) * 1.15
    grids = tuple(tuple(g) for g in opts.get('grids', DEFAULT_GRIDS))
    parts, names, vlayer = (), [], None
    if src is not None and opts.get('part_weight', 0) > 0:
        names, layer_of, ptris = part_groups(src, opts)
        # only parts that are seen get their own silhouette term: visible share of their
        # outline >= part_min_visible and mean silhouette >= part_min_px pixels (2x size)
        tl = [layer_of.get(src['part'][t[0]], -1) for t in tris]
        vis = part_visibility(pos, tris, tl, ext)
        seen = [li for li in range(len(names)) if vis.get(li, {}).get('visible', 0) >= opts.get('part_min_visible', 0.5)
                and vis.get(li, {}).get('mean_px', 0) >= opts.get('part_min_px', 100)]
        pg = tuple(tuple(g) for g in opts.get('part_grids', PART_GRIDS))
        parts = [(ptris[li], float(opts['part_weight']), pg) for li in seen]
        remap = {li: n for n, li in enumerate(seen)}
        names = [names[li] for li in seen]
        vlayer = [remap.get(layer_of.get(src['part'][i], -1), -1) for i in range(len(pos))]
    views = Views(pos, tris, ext, NEAR_PPU, below_w=opts.get('below_w', 0.5), grids=grids, parts=parts)
    for k, l in enumerate(views.layer):                     # part views too small to judge
        if l >= 0 and views.S[k].sum() < opts.get('part_min_view_px', 16):
            views.weight[k] = 0.0
    return views, ext, names, vlayer
