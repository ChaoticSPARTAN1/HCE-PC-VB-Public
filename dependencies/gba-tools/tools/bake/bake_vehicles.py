"""Vehicle meshes for the 3D vehicle renderer: each vehicle's lowest-LOD model
from the owned caches, reduced by quadric edge collapse per part (keeping UV
seams and outlines), with one 64x64 texture page per base map (UVs wrap per
page, as the renderer samples) and a baked per-triangle light. The triangle
budgets are checked against the source for silhouette fidelity by
tools/bake/vehicle_fidelity.py (round 3).

    python -B tools/bake/bake_vehicles.py [key ...]

Outputs (assets-local/baked/vehicles/, retail-derived, local only):
<key>.json (vertices, triangles with page and part, groups, pivot) and
<key>_atlas.png (the 64x64 pages stacked vertically).

Basis: vehicle-local, engine axes at yaw 0: x = right (-Halo Y), y = up
(Halo Z), z = forward (Halo X); source units. Group 0 is the hull; group 1
turns with the turret / gun (yaw about the cooked pivot).
"""
import heapq
import json
import math
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from PIL import Image  # noqa: E402

import halo  # noqa: E402
from common import out_path, write_json  # noqa: E402
import bake_scenery  # noqa: E402  (bake_shader_texture: soso base maps)

# key: (cache, model tag, target triangles, turret node names)
VEHICLES = {
    'warthog':  ('bloodgulch', 'vehicles\\warthog\\warthog', 200,
                 ('frame gun mount base', 'frame gun', 'frame chain', 'frame barrels')),
    'ghost':    ('bloodgulch', 'vehicles\\ghost\\ghost', 120, ()),
    'scorpion': ('bloodgulch', 'vehicles\\scorpion\\scorpion_mp\\scorpion_mp', 200,
                 ('frame turret rotator', 'frame turret', 'frame aiming gun', 'frame cannon')),
    'banshee':  ('deathisland', 'vehicles\\banshee\\banshee', 160, ()),
    'rwarthog': ('deathisland', 'vehicles\\rwarthog\\rwarthog', 200,
                 ('frame gun mount base', 'frame gun', 'frame rocket pod', 'frame launcher', 'frame barrels')),
    'turret':   ('deathisland', 'vehicles\\c gun turret\\c gun turret', 140, ('frame turret', 'frame turret end')),
}
# Round 3 perf option: HCE_NEAR_TRIS=100 caps the near meshes' target; HCE_VEH_SUBDIR writes them
# beside the default bake (tools/cook_vehicles.py reads the same variable).
NEAR_CAP = int(os.environ.get('HCE_NEAR_TRIS', '0') or 0)
SUBDIR = os.environ.get('HCE_VEH_SUBDIR', 'vehicles')
SKIP_GROUPS = ('schi', 'sgla', 'sotr', 'scex')        # lights, glass, beams: not drawn
SUN = (0.3, 0.2, 0.93)
FAR_TRIS = 64                    # far LOD (render.arm.c: beyond VEH_LOD_FAR)
PAGE = 64                        # texture page (the renderer's 64x64 texture, wrapping)
MAX_PAGES = 4                    # per vehicle; further base maps share the last page in cells
# Atlas cells (x, y, w, h) in a 64x64 page, biggest first; shaders by triangle count.
CELLS = [(0, 0, 64, 32), (0, 32, 32, 32), (32, 32, 32, 16), (32, 48, 16, 16),
         (48, 48, 8, 8), (56, 48, 8, 8), (48, 56, 8, 8), (56, 56, 8, 8)]


def norm(v):
    l = math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2]) or 1.0
    return (v[0] / l, v[1] / l, v[2] / l)


def sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def plane_q(n, d, w):
    a, b, c = n
    return [w * x for x in (a * a, a * b, a * c, a * d, b * b, b * c, b * d, c * c, c * d, d * d)]


def q_add(p, q):
    return [x + y for x, y in zip(p, q)]


def q_err(q, v):
    x, y, z = v
    return (q[0] * x * x + 2 * q[1] * x * y + 2 * q[2] * x * z + 2 * q[3] * x + q[4] * y * y +
            2 * q[5] * y * z + 2 * q[6] * y + q[7] * z * z + 2 * q[8] * z + q[9])


def decimate(pos, part, tris, target, strict_uv=True):
    """Quadric edge collapse onto an endpoint, within one part (a group x region: hull,
    tyres, turret...). tris: [(i, j, k, uv_i, uv_j, uv_k)], raw (wrapping) UVs per corner.
    A collapse a -> b is allowed only when every face kept around a can take b's UV from
    the faces the collapse removes (same UV chart: UV seams are kept), and no kept face
    flips. Open (boundary) edges carry a strong plane so outlines stay."""
    faces = [list(t) for t in tris]
    alive = [True] * len(faces)
    vfaces = [set() for _ in pos]
    for fi, f in enumerate(faces):
        for i in f[:3]:
            vfaces[i].add(fi)
    Q = [[0.0] * 10 for _ in pos]
    edge_count = {}
    for f in faces:
        a, b, c = (pos[i] for i in f[:3])
        n = cross(sub(b, a), sub(c, a))
        area = math.sqrt(dot(n, n))
        if area <= 1e-12:
            continue
        n = (n[0] / area, n[1] / area, n[2] / area)
        q = plane_q(n, -dot(n, a), area)
        for i in f[:3]:
            Q[i] = q_add(Q[i], q)
        for e in ((f[0], f[1]), (f[1], f[2]), (f[2], f[0])):
            k = (min(e), max(e))
            edge_count[k] = edge_count.get(k, 0) + 1
    for (i, j), cnt in edge_count.items():      # open edges: keep the silhouette
        if cnt == 1:
            for fi in vfaces[i] & vfaces[j]:
                f = faces[fi]
                a, b, c = (pos[k] for k in f[:3])
                fn = norm(cross(sub(b, a), sub(c, a)))
                en = norm(cross(sub(pos[j], pos[i]), fn))
                q = plane_q(en, -dot(en, pos[i]), 4.0 * dot(sub(pos[j], pos[i]), sub(pos[j], pos[i])) + 1e-6)
                Q[i] = q_add(Q[i], q); Q[j] = q_add(Q[j], q)
    stamp = [0] * len(pos)

    def push(heap, i, j):
        if part[i] != part[j]:
            return
        q = q_add(Q[i], Q[j])
        heapq.heappush(heap, (q_err(q, pos[j]), stamp[i], stamp[j], i, j))
        heapq.heappush(heap, (q_err(q, pos[i]), stamp[j], stamp[i], j, i))

    heap = []
    for (i, j) in edge_count:
        push(heap, i, j)
    count = len(faces)
    removed = [False] * len(pos)
    while count > target and heap:
        cost, si, sj, a, b = heapq.heappop(heap)       # collapse a onto b
        if removed[a] or removed[b] or si != stamp[a] or sj != stamp[b]:
            continue
        # UV charts: map a's corner UV to b's from the faces that go away
        uvmap = {}
        for fi in vfaces[a]:
            f = faces[fi]
            if b in f[:3]:
                uvmap[tuple(f[3 + f.index(a, 0, 3)])] = f[3 + f.index(b, 0, 3)]
        ok = bool(uvmap)
        for fi in vfaces[a]:
            if not ok:
                break
            f = faces[fi]
            if b in f[:3]:
                continue
            if tuple(f[3 + f.index(a, 0, 3)]) not in uvmap:
                if strict_uv:
                    ok = False
                    break
                uvmap[tuple(f[3 + f.index(a, 0, 3)])] = f[3 + f.index(a, 0, 3)]   # far LOD: across a seam, keep the UV
            p = [pos[k] for k in f[:3]]
            n0 = cross(sub(p[1], p[0]), sub(p[2], p[0]))
            p = [pos[b] if k == a else pos[k] for k in f[:3]]
            n1 = cross(sub(p[1], p[0]), sub(p[2], p[0]))
            if dot(n0, n1) <= 0.3 * math.sqrt(dot(n0, n0) * dot(n1, n1)):
                ok = False
        if not ok:
            continue
        for fi in list(vfaces[a]):
            f = faces[fi]
            if b in f[:3]:
                alive[fi] = False
                count -= 1
                for k in f[:3]:
                    vfaces[k].discard(fi)
            else:
                ia = f.index(a, 0, 3)
                f[3 + ia] = uvmap[tuple(f[3 + ia])]
                f[ia] = b
                vfaces[b].add(fi)
        vfaces[a] = set()
        removed[a] = True
        Q[b] = q_add(Q[a], Q[b])
        stamp[b] += 1
        nb = set()
        for fi in vfaces[b]:
            nb.update(faces[fi][:3])
        nb.discard(b)
        for k in nb:
            stamp[k] += 1
        for k in nb:
            push(heap, b, k)
    return [faces[i] for i in range(len(faces)) if alive[i]]


def base_image(cache, s):
    """A shader's base map at full resolution (soso), else bake_scenery's texture."""
    if s.group_name == 'soso':
        base = cache.dependency(s.address + cache.fields('ShaderModel')['base map'])
        if base is not None:
            return cache.image(base, 0).convert('RGB'), base.name
    im, info = bake_scenery.bake_shader_texture(cache, s)
    return im.convert('RGB'), info.get('base_map') or s.name


def source(key,lod='super low'):
    """The lowest-LOD model in engine-local axes: welded positions with their part
    (group, region), triangles with raw corner UVs (they wrap) and shader, and every
    used base map (full resolution). Shared with tools/bake/vehicle_fidelity.py."""
    cname, model, target, turret_nodes = VEHICLES[key]
    cache = halo.Cache(cname)
    tag = cache.tag('mode', model)
    nodes = cache.model_nodes(tag)
    names = [n['name'] for n in nodes]
    world = halo.hierarchy(nodes, [(n['rotation'], n['translation'], 1.0) for n in nodes])
    parts = cache.model(model, lod=lod)
    posed = halo.skin_parts(parts, halo.bind_pose(cache, tag))
    tnodes = [names.index(n) for n in turret_nodes if n in names]
    pivot = halo.transform_point(world[tnodes[0]], (0.0, 0.0, 0.0)) if tnodes else (0.0, 0.0, 0.0)
    pos, part, index, tris, bases, base_of = [], [], {}, [], {}, {}
    parts_seen = []
    for raw, p in zip(parts, posed):
        s = raw['shader']
        if s.group_name in SKIP_GROUPS:
            continue
        if s.name not in base_of:
            im, bname = base_image(cache, s)
            base_of[s.name] = bname
            bases.setdefault(bname, im)
        ids = []
        for v, rv in zip(p['vertices'], raw['vertices']):
            a, b, word = rv[8], rv[9], rv[10]
            w = (word & 32767) / 32767 - (1 if word & 32768 else 0)
            node = (a if w >= 0.5 or b < 0 else b) // 3
            pk = (1 if node in tnodes else 0, raw.get('region', ''))
            if pk not in parts_seen:
                parts_seen.append(pk)
            lp = (-v[1], v[2], v[0])                     # Halo model -> engine-local (right, up, forward)
            k = (round(lp[0], 4), round(lp[1], 4), round(lp[2], 4), pk)
            if k not in index:
                index[k] = len(pos)
                pos.append(lp)
                part.append(parts_seen.index(pk))
            ids.append(index[k])
        for t in raw['triangles']:
            i, j, k = (ids[c] for c in t)
            if len({i, j, k}) == 3:
                tris.append((i, j, k) + tuple((p['vertices'][c][6], p['vertices'][c][7]) for c in t) + (base_of[s.name],))
    # parts: connected pieces within a group x region (each tyre, the hull, the gun...), so a
    # small piece is never eaten whole by its neighbours' budget
    par = list(range(len(pos)))

    def root(x):
        while par[x] != x:
            par[x] = par[par[x]]
            x = par[x]
        return x
    for t in tris:
        for a, b in ((t[0], t[1]), (t[1], t[2])):
            ra, rb = root(a), root(b)
            if ra != rb:
                par[ra] = rb
    comp = {}
    pieces = []
    for i in range(len(pos)):
        key2 = (part[i], root(i))
        if key2 not in comp:
            comp[key2] = len(pieces)
            pieces.append(parts_seen[part[i]])
        part[i] = comp[key2]
    return dict(cache=cname, model=model, pos=pos, part=part, parts=pieces, tris=tris, bases=bases,
                pivot=(-pivot[1], pivot[2], pivot[0]))


def pages_for(src):
    """One 64x64 page per base map (UVs wrap at 64 in the renderer, so tiled UVs stay
    tiled), biggest first, up to MAX_PAGES; the rest share the last page in cells
    (only bases whose UVs fit one tile). Returns page images, and per base:
    (page, cell or None, integer UV offset)."""
    count = {}
    span = {}
    for t in src['tris']:
        b = t[6]
        count[b] = count.get(b, 0) + 1
        us = [c[0] for c in t[3:6]]; vs = [c[1] for c in t[3:6]]
        lo = span.get(b, (9e9, 9e9, -9e9, -9e9))
        span[b] = (min(lo[0], *us), min(lo[1], *vs), max(lo[2], *us), max(lo[3], *vs))
    order = sorted(count, key=lambda b: -count[b])
    own = order if len(order) <= MAX_PAGES else order[:MAX_PAGES - 1]
    rest = [b for b in order if b not in own]
    place = {}
    pages = []
    for b in own:
        pages.append(src['bases'][b].resize((PAGE, PAGE), Image.BOX))
        place[b] = (len(pages) - 1, None, (math.floor(span[b][0] + 1e-4), math.floor(span[b][1] + 1e-4)))
    if rest:
        shared = Image.new('RGB', (PAGE, PAGE), (96, 96, 96))
        for b, cell in zip(rest, CELLS):
            x, y, w, h = cell
            shared.paste(src['bases'][b].resize((w, h), Image.BOX), (x, y))
            place[b] = (len(pages), cell, (math.floor(span[b][0] + 1e-4), math.floor(span[b][1] + 1e-4)))
        pages.append(shared)
    return pages, place


def corner_uv(uv, place):
    page, cell, (ou, ov) = place
    u, v = uv[0] - ou, uv[1] - ov
    if cell is None:
        return [round(u * PAGE, 3), round(v * PAGE, 3)]
    x, y, w, h = cell
    u = min(1.0, max(0.0, u)); v = min(1.0, max(0.0, v))
    return [round(x + 0.5 + u * (w - 1), 3), round(y + 0.5 + v * (h - 1), 3)]


def make(src, key, target, strict_uv=True):
    """The reduced mesh (record as written to <key>.json) for a triangle budget: each
    part gets its share of the budget (at least 8, never more than it has)."""
    pos, part = src['pos'], src['part']
    pages, place = pages_for(src)
    # per corner: page-local UVs; the decimation keys charts on the raw UVs
    by_part = {}
    for t in src['tris']:
        by_part.setdefault(part[t[0]], []).append(t)
    faces = []
    total = len(src['tris'])
    for pk, ts in sorted(by_part.items()):
        budget = max(min(len(ts), 4), min(len(ts), int(round(target * len(ts) / total))))
        dec = decimate(pos, part, [t[:3] + tuple(tuple(c) for c in t[3:6]) for t in ts], budget, strict_uv)
        for f in dec:
            faces.append(f + [part[f[0]]])
    group = [src['parts'][p][0] for p in range(len(src['parts']))]
    used = sorted({i for f in faces for i in f[:3]}, key=lambda i: (group[part[i]], i))
    remap = {o: n for n, o in enumerate(used)}
    verts = [[round(c, 4) for c in pos[o]] for o in used]
    groups = [group[part[o]] for o in used]
    sun = norm((-SUN[1], SUN[2], SUN[0]))
    # each kept face's base map: the one of a source face on its chart (its corner UVs come from them)
    uvbase = {}
    for t in src['tris']:
        for c in t[3:6]:
            uvbase.setdefault((round(c[0], 5), round(c[1], 5), part[t[0]]), t[6])
    out_tris = []
    for f in faces:
        i, j, k = remap[f[0]], remap[f[1]], remap[f[2]]
        a, b, c = verts[i], verts[j], verts[k]
        n = cross(sub(b, a), sub(c, a))
        if dot(n, n) <= 1e-14:
            continue
        n = norm(n)
        bname = uvbase.get((round(f[3][0], 5), round(f[3][1], 5), f[6]))
        pl = place[bname]
        light = min(1.0, 0.42 + 0.58 * max(0.0, dot(n, sun)) + 0.1 * max(0.0, n[1]))
        out_tris.append(dict(v=[i, j, k], uv=[corner_uv(f[3], pl), corner_uv(f[4], pl), corner_uv(f[5], pl)], page=pl[0],
                             n=[round(x, 4) for x in n], light=round(light, 3), group=groups[i], part=f[6]))
    return dict(verts=verts, groups=groups, tris=out_tris), pages


def finish(rec, src, key, far_of=None):
    verts, out_tris, groups = rec['verts'], rec['tris'], rec['groups']
    cen = [sum(v[i] for v in verts) / len(verts) for i in range(3)]
    out = sum(1 for t in out_tris if dot(t['n'], sub(verts[t['v'][0]], cen)) > 0)
    flip = out < len(out_tris) / 2 if far_of is None else far_of
    if flip:
        for t in out_tris:
            t['v'] = [t['v'][0], t['v'][2], t['v'][1]]
            t['uv'] = [t['uv'][0], t['uv'][2], t['uv'][1]]
            t['n'] = [-x for x in t['n']]
    lo = [min(v[i] for v in verts) for i in range(3)]
    hi = [max(v[i] for v in verts) for i in range(3)]
    return dict(key=key, cache=src['cache'], model=src['model'], lod='super low', source_triangles=len(src['tris']),
                triangles=len(out_tris), vertices=len(verts), turret_vertices=sum(groups), pivot=[round(c, 4) for c in src['pivot']],
                bounds=[lo, hi], flipped=flip, verts=verts, tris=out_tris, pages=0,
                parts=['%d:%s' % p for p in src['parts']])


LIFT_MAX = float(os.environ.get('HCE_VEH_LIFT', '1.0'))


def lift(pages):
    """Round 1 lifted the dark base maps to a mean luminance of 110 (gain up to 2.2). The
    round 3 fidelity check showed that this washes out the colours (Covenant purple turned
    pink, the Rocket Warthog's black grey), so the gain is capped at LIFT_MAX, 1.0 by default:
    the base maps' own colours."""
    px = [c for p in pages for c in p.getdata()]
    mean = sum(0.3 * r + 0.59 * g + 0.11 * b for r, g, b in px) / len(px)
    gain = min(LIFT_MAX, max(1.0, 110.0 / max(mean, 1.0)))
    return [p.point(lambda c: min(255, int(c * gain))) for p in pages]


def bake(key, far=False, target=None, src=None):
    src = src or source(key)
    if target is None:
        tuned = out_path('%s/targets.json' % SUBDIR)   # tools/bake/vehicle_fidelity.py tune: budgets that pass the IoU checks
        tuned = json.loads(tuned.read_text()).get(key) if tuned.is_file() else None
        if tuned:
            target = tuned[1 if far else 0]
        else:
            target = FAR_TRIS if far else (min(VEHICLES[key][2], NEAR_CAP) if NEAR_CAP else VEHICLES[key][2])
    rec, pages = make(src, key, target, strict_uv=not far)
    far_of = json.loads(out_path('%s/%s.json' % (SUBDIR, key)).read_text())['flipped'] if far else None
    rec = finish(rec, src, key, far_of)
    pages = lift(pages)
    rec['pages'] = len(pages)
    write_json('%s/%s%s.json' % (SUBDIR, key, '_far' if far else ''), rec)
    if not far:
        atlas = Image.new('RGB', (PAGE, PAGE * len(pages)))
        for k, p in enumerate(pages):
            atlas.paste(p, (0, k * PAGE))
        atlas.save(out_path('%s/%s_atlas.png' % (SUBDIR, key)))   # pages stacked vertically
    print('%-9s %s%s: %d -> %d tris, %d verts (%d turret), %d pages, bounds %s..%s%s' % (
        key, src['cache'], ' far' if far else '', len(src['tris']), rec['triangles'], rec['vertices'], rec['turret_vertices'],
        len(pages), [round(x, 2) for x in rec['bounds'][0]], [round(x, 2) for x in rec['bounds'][1]],
        ' (winding flipped)' if rec['flipped'] else ''))
    return rec


if __name__ == '__main__':
    for k in (sys.argv[1:] or list(VEHICLES)):
        s = source(k)
        bake(k, src=s)
        bake(k, far=True, src=s)
