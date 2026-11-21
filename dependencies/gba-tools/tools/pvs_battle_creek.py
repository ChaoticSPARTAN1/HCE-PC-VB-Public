"""Cluster visibility (PVS) for the Battle Creek render mesh.

Eye points above every walkable floor at each corner and the centre of a
1x1-unit XZ view cell render a small cube map of the render mesh (front faces
only, as in game) with cluster ids; the cell's set is the union over its
points, plus clusters close to an eye. Corners are shared, so positions on a
cell boundary are sampled exactly and interior positions lie between samples
a fraction of a unit apart. Cells with no floor (and anything off the grid)
are left fully visible at runtime. Results are cached by input hash in
build/gen because the sampling takes ~a minute even spread over all cores.

Placed scenery (trees, ferns, fields, flag bases) does not occlude: its
clusters are depth-tested against the BSP-only buffer of each face and kept
when any of their pixels passes. Two-sided scenery skips the front-face test.
"""
import hashlib
import json
import os
from multiprocessing import Pool

import numpy as np

CELL = 1.0            # view cell size (units); runtime shift 8 (256 Q8)
FACE = 96             # cube face resolution
EYES = (0.62, 1.2)    # standing eye, top of a jump
NEAR_KEEP = 3.0       # clusters this close to an eye are always kept
ZN = 0.05

_P = _N = _CL = None
_NOCC = _TWO = 0


def _init(P, N, CL, nocc, two):
    global _P, _N, _CL, _NOCC, _TWO
    _P, _N, _CL, _NOCC, _TWO = P, N, CL, nocc, two


FACES = []
for f in [(1, 0, 0), (-1, 0, 0), (0, 0, 1), (0, 0, -1), (0, 1, 0), (0, -1, 0)]:
    f = np.array(f, float)
    up = np.array([0, 1, 0.]) if abs(f[1]) < 0.5 else np.array([0, 0, 1.])
    r = np.cross(up, f)
    FACES.append((f, r, np.cross(f, r)))


def _raster(zb, idb, xs, ys, zs, cid, test_only=False):
    n = FACE
    x0 = max(int(np.floor(xs.min())), 0); x1 = min(int(np.ceil(xs.max())), n - 1)
    y0 = max(int(np.floor(ys.min())), 0); y1 = min(int(np.ceil(ys.max())), n - 1)
    if x0 > x1 or y0 > y1:
        return
    (ax, bx, cx), (ay, by, cy) = xs, ys
    d = (bx - ax) * (cy - ay) - (cx - ax) * (by - ay)
    if abs(d) < 1e-12:
        return
    gx, gy = np.meshgrid(np.arange(x0, x1 + 1) + 0.5, np.arange(y0, y1 + 1) + 0.5)
    w1 = ((gx - ax) * (cy - ay) - (cx - ax) * (gy - ay)) / d
    w2 = ((bx - ax) * (gy - ay) - (gx - ax) * (by - ay)) / d
    w0 = 1 - w1 - w2
    # Slightly fat coverage so thin slivers through gaps still register.
    m = (w0 >= -0.02) & (w1 >= -0.02) & (w2 >= -0.02)
    if not m.any():
        return
    iz = w0 / zs[0] + w1 / zs[1] + w2 / zs[2]
    depth = 1 / np.maximum(iz, 1e-9)
    sub = zb[y0:y1 + 1, x0:x1 + 1]; sid = idb[y0:y1 + 1, x0:x1 + 1]
    closer = m & (depth < sub)
    if test_only:
        return bool(closer.any())
    sub[closer] = depth[closer]; sid[closer] = cid


def _visible(eye):
    vis = set()
    rel = _P - eye
    front = np.einsum('ij,ij->i', _N, eye - _P[:, 0]) > 0
    front[_TWO:] = True                      # two-sided scenery
    occ = np.zeros(len(front), bool); occ[:_NOCC] = True
    for f, r, u in FACES:
        z = rel @ f; x = rel @ r; y = rel @ u
        zb = np.full((FACE, FACE), np.inf); idb = np.full((FACE, FACE), -1)
        cand = front & (z.max(1) > ZN)
        h = FACE / 2
        tested = set()
        # occluders first (BSP), then the non-occluding scenery as depth tests
        for t in list(np.nonzero(cand & occ)[0]) + list(np.nonzero(cand & ~occ)[0]):
            if not occ[t] and _CL[t] in tested:
                continue
            pz, px, py = z[t], x[t], y[t]
            if pz.min() > ZN:
                polys = [(px, py, pz)]
            else:   # clip against the near plane
                pts = list(zip(px, py, pz)); out = []
                for i in range(3):
                    p, q = pts[i], pts[(i + 1) % 3]
                    if p[2] > ZN:
                        out.append(p)
                    if (p[2] > ZN) != (q[2] > ZN):
                        k = (ZN - p[2]) / (q[2] - p[2])
                        out.append(tuple(p[j] + (q[j] - p[j]) * k for j in range(3)))
                if len(out) < 3:
                    continue
                polys = []
                for i in range(1, len(out) - 1):
                    a, b, c = out[0], out[i], out[i + 1]
                    polys.append((np.array([a[0], b[0], c[0]]), np.array([a[1], b[1], c[1]]), np.array([a[2], b[2], c[2]])))
            for qx, qy, qz in polys:
                if occ[t]:
                    _raster(zb, idb, qx / qz * h + h, qy / qz * h + h, qz, _CL[t])
                elif _raster(zb, idb, qx / qz * h + h, qy / qz * h + h, qz, _CL[t], True):
                    tested.add(int(_CL[t])); break
        vis |= set(np.unique(idb[idb >= 0]).tolist()) | tested
    return vis


def _point_job(eyes):
    vis = set()
    for e in eyes:
        vis |= _visible(np.array(e))
    return sorted(vis)


def compute(rverts, tris, clusters, floor_at, x0, z0, w_units, h_units, cache_dir, occluders=None, two_sided_from=None):
    """rverts: Q8 int triples; tris: (ids, ...) per ordered tri; clusters: flat
    list (min xyz, max xyz, first, count) Q8; floor_at(x, z) -> floor heights."""
    nclus = len(clusters) // 8
    V = np.array(rverts, float) / 256
    ids = np.array([t[0] for t in tris])
    P = V[ids]
    N = np.cross(P[:, 1] - P[:, 0], P[:, 2] - P[:, 0])
    CL = np.zeros(len(tris), int)
    cmin = np.zeros((nclus, 3)); cmax = np.zeros((nclus, 3))
    for c in range(nclus):
        k = clusters[c * 8:c * 8 + 8]
        CL[k[6]:k[6] + k[7]] = c
        cmin[c] = np.array(k[0:3]) / 256; cmax[c] = np.array(k[3:6]) / 256
    gw = int(np.ceil(w_units / CELL)); gh = int(np.ceil(h_units / CELL))

    def eyes_at(x, z):
        return [(x, fy + e, z) for fy in floor_at(x, z) for e in EYES]
    corners = [eyes_at(x0 + cx * CELL, z0 + cz * CELL) for cz in range(gh + 1) for cx in range(gw + 1)]
    centres = [eyes_at(x0 + (cx + 0.5) * CELL, z0 + (cz + 0.5) * CELL) for cz in range(gh) for cx in range(gw)]
    points = corners + centres
    nocc = len(tris) if occluders is None else occluders
    two = len(tris) if two_sided_from is None else two_sided_from
    parts = [rverts, [list(t[0]) for t in tris], clusters, points, CELL, FACE]
    if nocc != len(tris):
        parts += [nocc, two]
    key = hashlib.sha1(json.dumps(parts).encode()).hexdigest()
    cache = os.path.join(cache_dir, 'pvs_cache.json')
    if os.path.exists(cache) and not os.environ.get('PVS_REBUILD'):
        try:
            c = json.load(open(cache))
        except ValueError:                   # a partly written cache: recompute
            c = {}
        if c.get('key') == key:
            return c['gw'], c['gh'], c['sets']
    with Pool(min(32, os.cpu_count() or 4), initializer=_init, initargs=(P, N, CL, nocc, two)) as pool:
        vis = pool.map(_point_job, points, chunksize=4)
    out, raw = [], []
    for cz in range(gh):
        for cx in range(gw):
            pts = [cz * (gw + 1) + cx, cz * (gw + 1) + cx + 1, (cz + 1) * (gw + 1) + cx, (cz + 1) * (gw + 1) + cx + 1,
                   len(corners) + cz * gw + cx]
            eyes = [e for i in pts for e in points[i]]
            if not eyes:
                out.append(None); continue
            u = set()
            for i in pts:
                u |= set(vis[i])
            for e in eyes:
                d = np.maximum(np.maximum(cmin - e, 0), np.maximum(np.array(e) - cmax, 0))
                u |= set(np.nonzero((d * d).sum(1) < NEAR_KEEP ** 2)[0].tolist())
            out.append(sorted(u))
    with open(cache + '.tmp', 'w') as f:
        json.dump(dict(key=key, gw=gw, gh=gh, sets=out), f)
    os.replace(cache + '.tmp', cache)
    return gw, gh, out
