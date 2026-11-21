"""Cook-time render-mesh simplification for the largest outdoor maps.

Death Island and Infinity have about 20K render triangles and 10K distinct
vertex positions; the renderer takes fewer than 16384 triangles (item_ref) and
EWRAM holds about 8.5K transformed vertices. This pass removes the cheapest
vertices by quadric-error half-edge collapse (Garland-Heckbert) until the
triangle count meets the target:

* positions are welded on the Q8 grid the cooker uses;
* feature edges (open edges and T-junctions, material borders) carry heavy
  constraint planes: a vertex on one feature curve may only slide along that
  curve, and feature ends, corners and non-manifold edges never move, so
  silhouettes, holes and material seams keep their lines;
* the error a collapse may add is scaled by the vertex's distance outside the
  playable box (spawns and items plus a margin): flat and gently curved ground
  merges first, and far terrain simplifies before anything near play; when
  the target is not met, the tolerance escalates in steps;
* collapses that flip, squash or needle a triangle are refused;
* every triangle keeps its own texture mapping: the moved corner's UV and
  colours are evaluated from that triangle's affine attribute map, so texture
  continuity is unchanged on planar-mapped terrain.

Collision is not touched (it is a separate mesh), so movement and line of
sight are exact; only the drawn surface is approximated.
"""
import heapq
import math


def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _plane(p0, p1, p2):
    n = _cross(_sub(p1, p0), _sub(p2, p0))
    l = math.sqrt(_dot(n, n))
    if l < 1e-12:
        return None, 0.0
    n = (n[0] / l, n[1] / l, n[2] / l)
    return (n[0], n[1], n[2], -_dot(n, p0)), l / 2


def _quadric(pl, w=1.0):
    a, b, c, d = pl
    return [w * a * a, w * a * b, w * a * c, w * a * d, w * b * b, w * b * c, w * b * d, w * c * c, w * c * d, w * d * d]


def _qadd(dst, q):
    for k in range(10):
        dst[k] += q[k]


def _qeval(q, p):
    x, y, z = p
    return (q[0] * x * x + 2 * q[1] * x * y + 2 * q[2] * x * z + 2 * q[3] * x
            + q[4] * y * y + 2 * q[5] * y * z + 2 * q[6] * y
            + q[7] * z * z + 2 * q[8] * z + q[9])


def _bary(p, a, b, c):
    """Barycentric coordinates of p's projection onto the plane of a, b, c (may lie outside)."""
    v0, v1, v2 = _sub(b, a), _sub(c, a), _sub(p, a)
    d00, d01, d11 = _dot(v0, v0), _dot(v0, v1), _dot(v1, v1)
    d20, d21 = _dot(v2, v0), _dot(v2, v1)
    den = d00 * d11 - d01 * d01
    if abs(den) < 1e-12:
        return None
    v = (d11 * d20 - d01 * d21) / den
    w = (d00 * d21 - d01 * d20) / den
    return (1 - v - w, v, w)


FEATURE_WEIGHT = 4.0
SCALES = (1.0, 1.5, 2.25, 3.4, 5.0, 7.5, 11.0)


def simplify(verts, tris, q8, target_tris, play_box, eps_near=0.04, eps_far_per_unit=0.006,
             eps_max=0.75, min_normal_dot=0.6, attr_clamp=None, log=print):
    """verts: records (x, y, z, attrs...), y up; tris: (a, b, c, mat) into verts.
    play_box: ((x0, z0), (x1, z1)) horizontal box of the playable area.
    attr_clamp: {record index: (lo, hi)} for extrapolated attributes.
    Returns (verts, tris, report); moved corners get appended records."""
    verts = list(verts)
    # --- weld by Q8 position
    pid_of, ppos, corner_pid = {}, [], []
    for v in verts:
        key = (q8(v[0]), q8(v[1]), q8(v[2]))
        if key not in pid_of:
            pid_of[key] = len(ppos)
            ppos.append((key[0] / 256.0, key[1] / 256.0, key[2] / 256.0))
        corner_pid.append(pid_of[key])
    T = [[a, b, c, m] for a, b, c, m in tris if len({corner_pid[a], corner_pid[b], corner_pid[c]}) == 3]
    alive = [True] * len(T)
    n_live = len(T)
    start_tris, start_pos = n_live, len(ppos)
    adj = [set() for _ in ppos]              # pid -> live tri ids
    for ti, t in enumerate(T):
        for r in t[:3]:
            adj[corner_pid[r]].add(ti)

    def pids(ti):
        t = T[ti]
        return corner_pid[t[0]], corner_pid[t[1]], corner_pid[t[2]]

    def edge_key(a, b):
        return (a, b) if a < b else (b, a)

    # --- feature edges: open (T-junction / hole), non-manifold, material border
    edge_tris = {}
    for ti in range(len(T)):
        p = pids(ti)
        for k in range(3):
            edge_tris.setdefault(edge_key(p[k], p[(k + 1) % 3]), []).append(ti)
    feat = [set() for _ in ppos]             # pid -> other ends of its feature edges
    locked = [False] * len(ppos)
    for e, ts in edge_tris.items():
        if len(ts) > 2:
            locked[e[0]] = locked[e[1]] = True
        elif len(ts) == 1 or T[ts[0]][3] != T[ts[1]][3]:
            feat[e[0]].add(e[1]); feat[e[1]].add(e[0])
    for pi in range(len(ppos)):
        if len(feat[pi]) not in (0, 2):      # a feature end or a corner where curves meet
            locked[pi] = True

    # --- quadrics: face planes, plus constraint planes along feature edges
    Q = [[0.0] * 10 for _ in ppos]
    for ti in range(len(T)):
        p = pids(ti)
        pl, _ = _plane(ppos[p[0]], ppos[p[1]], ppos[p[2]])
        if pl is not None:
            q = _quadric(pl)
            for pi in p:
                _qadd(Q[pi], q)
    for e, ts in edge_tris.items():
        if len(ts) == 2 and T[ts[0]][3] == T[ts[1]][3]:
            continue
        a, b = ppos[e[0]], ppos[e[1]]
        d = _sub(b, a)
        for ti in ts[:2]:
            p = pids(ti)
            pl, _ = _plane(ppos[p[0]], ppos[p[1]], ppos[p[2]])
            if pl is None:
                continue
            n = _cross(d, pl[:3])
            l = math.sqrt(_dot(n, n))
            if l < 1e-12:
                continue
            n = (n[0] / l, n[1] / l, n[2] / l)
            q = _quadric((n[0], n[1], n[2], -_dot(n, a)), FEATURE_WEIGHT)
            _qadd(Q[e[0]], q); _qadd(Q[e[1]], q)

    (bx0, bz0), (bx1, bz1) = play_box
    scale = [SCALES[0]]

    def tol(pi):
        x, _, z = ppos[pi]
        dx = max(bx0 - x, 0.0, x - bx1)
        dz = max(bz0 - z, 0.0, z - bz1)
        return min(eps_max, (eps_near + eps_far_per_unit * math.hypot(dx, dz)) * scale[0])

    version = [0] * len(ppos)
    heap = []

    def neighbours(pi):
        out = set()
        for ti in adj[pi]:
            out.update(pids(ti))
        out.discard(pi)
        return out

    def push(pi):
        if locked[pi] or not adj[pi]:
            return
        t2 = tol(pi) ** 2
        best = None
        for qi in (feat[pi] if feat[pi] else neighbours(pi)):
            if not adj[qi]:
                continue
            c = max(0.0, _qeval([Q[pi][k] + Q[qi][k] for k in range(10)], ppos[qi]))
            if c <= t2 and (best is None or c < best[0]):
                best = (c, qi)
        if best:
            heapq.heappush(heap, (best[0] / t2, pi, best[1], version[pi]))

    def try_collapse(pi, qi):
        """Move pid pi onto qi in every live tri; refuse flips, slivers and needles."""
        moves = []
        for ti in adj[pi]:
            p = pids(ti)
            if qi in p:
                continue                     # this tri collapses away
            pts = [ppos[x] for x in p]
            pl0, _ = _plane(*pts)
            k = p.index(pi)
            pts2 = list(pts); pts2[k] = ppos[qi]
            pl1, area = _plane(*pts2)
            if pl0 is None or pl1 is None or area < 1e-4:
                return None
            if _dot(pl0[:3], pl1[:3]) < min_normal_dot:
                return None
            e = max(math.dist(pts2[0], pts2[1]), math.dist(pts2[1], pts2[2]), math.dist(pts2[2], pts2[0]))
            if 2 * area / e < 0.02 * e:
                return None
            moves.append((ti, k))
        return moves

    collapses = 0
    for sc in SCALES:
        if n_live <= target_tris:
            break
        scale[0] = sc
        heap.clear()
        for pi in range(len(ppos)):
            version[pi] += 1
            push(pi)
        while n_live > target_tris and heap:
            _, pi, qi, ver = heapq.heappop(heap)
            if ver != version[pi] or locked[pi] or not adj[pi] or not adj[qi]:
                continue
            npi = neighbours(pi)
            if qi not in npi:
                version[pi] += 1; push(pi)
                continue
            gone = [ti for ti in adj[pi] if qi in pids(ti)]
            # link condition: the only shared neighbours are the edge's opposite vertices
            if len(npi & neighbours(qi)) != len(gone):
                version[pi] += 1
                continue
            moves = try_collapse(pi, qi)
            if moves is None:
                version[pi] += 1
                continue
            for ti in gone:
                for x in pids(ti):
                    adj[x].discard(ti)
                alive[ti] = False
                n_live -= 1
            qpos = ppos[qi]
            for ti, k in moves:              # pi's corners move onto qi, attributes from the tri's own map
                t = T[ti]
                recs = [verts[r] for r in t[:3]]
                bc = _bary(qpos, recs[0][:3], recs[1][:3], recs[2][:3])
                old = recs[k]
                if bc is None:
                    attrs = list(old[3:])
                else:
                    attrs = [bc[0] * recs[0][j] + bc[1] * recs[1][j] + bc[2] * recs[2][j] for j in range(3, len(old))]
                    for j, (lo, hi) in (attr_clamp or {}).items():
                        attrs[j - 3] = min(hi, max(lo, attrs[j - 3]))
                verts.append(tuple(qpos) + tuple(attrs))
                corner_pid.append(qi)
                t[k] = len(verts) - 1
                adj[pi].discard(ti)
                adj[qi].add(ti)
            _qadd(Q[qi], Q[pi])
            if feat[pi]:                     # slid along a feature curve: qi links to pi's other end
                for x in feat[pi]:
                    feat[x].discard(pi)
                    if x != qi:
                        feat[x].add(qi); feat[qi].add(x)
                feat[qi].discard(qi)
                feat[pi] = set()
                if len(feat[qi]) not in (0, 2):
                    locked[qi] = True
            adj[pi] = set()
            collapses += 1
            version[pi] += 1
            for x in neighbours(qi) | {qi}:
                version[x] += 1
                push(x)

    out_tris = [tuple(t) for ti, t in enumerate(T) if alive[ti]]
    used = {corner_pid[r] for t in out_tris for r in t[:3]}
    report = dict(tris_before=start_tris, tris_after=len(out_tris), positions_before=start_pos, positions_after=len(used),
                  collapses=collapses, locked=sum(locked), target=target_tris, reached=len(out_tris) <= target_tris,
                  final_scale=scale[0], eps_near=eps_near * scale[0], eps_far_per_unit=eps_far_per_unit * scale[0], eps_max=eps_max)
    log('simplify: %d -> %d tris, %d -> %d positions (%d collapses, %d locked, tolerance x%.2f: %.3f units near play)%s' % (
        start_tris, len(out_tris), start_pos, len(used), collapses, sum(locked), scale[0], eps_near * scale[0],
        '' if report['reached'] else ' TARGET NOT REACHED'))
    return verts, out_tris, report
