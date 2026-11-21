"""Blender (bpy) vehicle remesh: HIGH / MEDIUM detail tiers from the source model.

Steps per vehicle (each a function, runnable headless or one at a time through the
Blender MCP add-on socket):

  build_source(key)        source mesh (work/src/<key>.json from extract_source.py) with its
                           own UVs and base-map materials; turret pivot empty
  build_cinematic(key)     the round-3 CINEMATIC mesh, for side-by-side viewing only
  make_tier(key, tier)     per-segment collapse decimation to the tier budget (params)
  uv_tier(key, tier)       new UVs: smart-project + pack per 64x64 page
  bake_tier(key, tier)     selected-to-active EMIT bake of the source base colour onto the new UVs
  export_tier(key, tier)   out/<key>_<tier>.json (+ _far.json) and out/<key>_<tier>_atlas.png
  finish(key)              display materials, split hull / turret under the pivot, save blend/<key>.blend

Everything a vehicle needs is in params/<key>.json; nothing is edited by hand.

Axes: the engine's vehicle-local (x right, y up, z forward) maps to Blender (X, Y, Z) =
(x, -z, y) (a rotation, so windings are kept); the export maps back.
"""
import json
import math
import os
from pathlib import Path

import bpy
import bmesh
import numpy as np

from pipeline_config import WORK as ROOT
SRC = ROOT / 'work' / 'src'
CIN = ROOT / 'work' / 'cinematic'
OUT = ROOT / 'out'
BLEND = ROOT / 'blend'
VIEW = ROOT / 'view'
PARAMS = ROOT / 'params'
PAGE = 64
SUN = (0.3, 0.2, 0.93)               # bake_vehicles.SUN (Halo axes)
TIERS = ('high', 'medium', 'low')


def log(*a):
    print('[vehremesh]', *a, flush=True)


def e2b(p):
    return (p[0], -p[2], p[1])


def b2e(p):
    return (p[0], p[2], -p[1])


def load_params(key):
    return json.loads((PARAMS / ('%s.json' % key)).read_text())


def load_src(key):
    return json.loads((SRC / ('%s.json' % key)).read_text())


def seg_key(src, part_index, split):
    g, region = src['parts'][part_index]
    name = '%d:%s' % (g, region)
    if name in split:
        return '%s#%d' % (name, part_index)
    return name


def collection(name):
    c = bpy.data.collections.get(name)
    if c is None:
        c = bpy.data.collections.new(name)
        bpy.context.scene.collection.children.link(c)
    return c


def remove_object(name):
    o = bpy.data.objects.get(name)
    if o is not None:
        me = o.data if o.type == 'MESH' else None
        bpy.data.objects.remove(o, do_unlink=True)
        if me is not None and me.users == 0:
            bpy.data.meshes.remove(me)


def reset_scene():
    bpy.ops.wm.read_homefile(use_empty=True)
    sc = bpy.context.scene
    sc.render.engine = 'CYCLES'
    sc.cycles.device = 'CPU'
    sc.unit_settings.system = 'NONE'
    try:
        sc.view_settings.view_transform = 'Standard'
    except TypeError:
        pass


# ---------------------------------------------------------------- source

def src_material(key, src, b):
    name = 'SRC_%s_%d' % (key, b)
    m = bpy.data.materials.get(name)
    if m is not None:
        return m
    m = bpy.data.materials.new(name)
    try:
        m.use_nodes = True
    except AttributeError:
        pass
    nt = m.node_tree
    nt.nodes.clear()
    # Covenant vehicles: the base map with the derived reflection term (extract_source.reflect_term)
    img = bpy.data.images.load(str(SRC / (src['bases'][b].get('file_refl') or src['bases'][b]['file'])), check_existing=True)
    tex = nt.nodes.new('ShaderNodeTexImage')
    tex.image = img
    tex.extension = 'REPEAT'            # the source UVs wrap (tyres, treads)
    tex.interpolation = 'Linear'
    em = nt.nodes.new('ShaderNodeEmission')
    out = nt.nodes.new('ShaderNodeOutputMaterial')
    nt.links.new(tex.outputs['Color'], em.inputs['Color'])
    nt.links.new(em.outputs['Emission'], out.inputs['Surface'])
    return m


def build_source(key):
    """The source model as SRC_<key>: one object, source UVs (v flipped to Blender's
    bottom-up convention), one material per base map, face attribute 'part'."""
    src = load_src(key)
    remove_object('SRC_%s' % key)
    me = bpy.data.meshes.new('SRC_%s' % key)
    verts = [e2b(p) for p in src['pos']]
    faces = [t['v'] for t in src['tris']]
    me.from_pydata(verts, [], faces)
    uvl = me.uv_layers.new(name='src')
    for mi in range(len(src['bases'])):
        me.materials.append(src_material(key, src, mi))
    pa = me.attributes.new('part', 'INT', 'FACE')
    for f, t in zip(me.polygons, src['tris']):
        f.material_index = t['base']
        pa.data[f.index].value = src['part'][t['v'][0]]
        for li, (u, v) in zip(f.loop_indices, t['uv']):
            uvl.data[li].uv = (u, 1.0 - v)
    me.update()
    ob = bpy.data.objects.new('SRC_%s' % key, me)
    collection(key + '_source').objects.link(ob)
    piv = bpy.data.objects.get('PIVOT_%s' % key) or bpy.data.objects.new('PIVOT_%s' % key, None)
    piv.empty_display_type = 'ARROWS'
    piv.empty_display_size = 0.3
    piv.location = e2b(src['pivot'])
    if piv.name not in collection(key + '_source').objects:
        collection(key + '_source').objects.link(piv)
    log(key, 'source', len(me.polygons), 'tris,', len(src['bases']), 'base maps')
    return ob


def build_cinematic(key, offset=0.0):
    """The round-3 mesh (work/cinematic/<key>.json) with its atlas, for viewing."""
    p = OUT / ('%s_cinematic.json' % key)          # CINEMATIC+ (cinematic_plus.py) when made
    p = p if p.is_file() else CIN / ('%s.json' % key)
    if not p.is_file():
        return None
    rec = json.loads(p.read_text())
    remove_object('CINEMATIC_%s' % key)
    me = bpy.data.meshes.new('CINEMATIC_%s' % key)
    me.from_pydata([e2b(v) for v in rec['verts']], [], [t['v'] for t in rec['tris']])
    uvl = me.uv_layers.new(name='atlas')
    npg = max(1, rec.get('pages', 1))
    for f, t in zip(me.polygons, rec['tris']):
        pg = t.get('page', 0)
        for li, (u, v) in zip(f.loop_indices, t['uv']):
            uvl.data[li].uv = (u / PAGE, 1.0 - (pg + v / PAGE) / npg)  # wrapping is lost here: display only
    ap = CIN / ('%s_atlas_refl.png' % key)
    me.materials.append(atlas_material('CIN_%s' % key, ap if ap.is_file() else CIN / ('%s_atlas.png' % key)))
    ob = bpy.data.objects.new('CINEMATIC_%s' % key, me)
    ob.location.x = offset
    collection(key + '_cinematic').objects.link(ob)
    return ob


def atlas_material(name, path):
    m = bpy.data.materials.get(name) or bpy.data.materials.new(name)
    try:
        m.use_nodes = True
    except AttributeError:
        pass
    nt = m.node_tree
    nt.nodes.clear()
    tex = nt.nodes.new('ShaderNodeTexImage')
    img = bpy.data.images.load(str(path), check_existing=False)
    img.reload()
    tex.image = img
    tex.interpolation = 'Closest'
    tex.extension = 'REPEAT'
    em = nt.nodes.new('ShaderNodeEmission')
    out = nt.nodes.new('ShaderNodeOutputMaterial')
    nt.links.new(tex.outputs['Color'], em.inputs['Color'])
    nt.links.new(em.outputs['Emission'], out.inputs['Surface'])
    return m


# ---------------------------------------------------------------- remesh

def tier_name(key, tier):
    return '%s_%s' % (key.upper(), tier.upper())


def segment_mesh(src, faces_idx, name):
    used = sorted({i for fi in faces_idx for i in src['tris'][fi]['v']})
    remap = {o: n for n, o in enumerate(used)}
    me = bpy.data.meshes.new(name)
    me.from_pydata([e2b(src['pos'][o]) for o in used], [], [[remap[i] for i in src['tris'][fi]['v']] for fi in faces_idx])
    me.update()
    return me


def protect_group(ob, angle_deg, extra=()):
    """Vertex group 'keep': vertices on open edges or on edges sharper than angle_deg
    (weight 1), used inverted by the Decimate modifier so these collapse last."""
    me = ob.data
    bm = bmesh.new()
    bm.from_mesh(me)
    keep = set()
    lim = math.radians(angle_deg)
    for e in bm.edges:
        if len(e.link_faces) != 2 or e.calc_face_angle(0.0) >= lim:
            keep.update(v.index for v in e.verts)
    bm.free()
    vg = ob.vertex_groups.get('keep') or ob.vertex_groups.new(name='keep')
    if keep:
        vg.add(sorted(keep), 1.0, 'REPLACE')
    return len(keep)


def decimated(ob, ratio, sym, protect=None):
    mod = ob.modifiers.get('dec') or ob.modifiers.new('dec', 'DECIMATE')
    mod.decimate_type = 'COLLAPSE'
    mod.ratio = ratio
    mod.use_collapse_triangulate = True
    mod.use_symmetry = bool(sym)
    mod.symmetry_axis = 'X'
    if protect:
        mod.vertex_group = 'keep'
        mod.invert_vertex_group = True
        mod.vertex_group_factor = float(protect)
    dg = bpy.context.evaluated_depsgraph_get()
    me = bpy.data.meshes.new_from_object(ob.evaluated_get(dg))
    return me


def tri_count(me):
    return sum(len(p.vertices) - 2 for p in me.polygons)



# ---------------------------------------------------------------- silhouette-preserving QEM

def view_dirs():
    """The fidelity views (16 yaws x 3 pitches, from above) plus their mirror from below,
    as Blender-space unit vectors toward the camera."""
    out = []
    for p in (5, 30, 60, -30):
        for i in range(16):
            y = i * 2 * math.pi / 16
            pr = math.radians(p)
            out.append(e2b((math.sin(y) * math.cos(pr), math.sin(pr), math.cos(y) * math.cos(pr))))
    return np.array(out)


def _plane_q(n, d, w):
    a, b, c = n
    v = np.array([a, b, c, d])
    return w * np.outer(v, v)


def qem_decimate(pos, tris, target, crease_deg=40.0, crease_w=1.0, boundary_w=4.0, rim_w=4.0, flip_dot=0.2):
    """Edge collapse onto an endpoint (the kept vertices are source vertices, so outline
    points stay exactly where the source has them), area-weighted plane quadrics plus
    constraint planes along open and crease edges (dihedral >= crease_deg), and a cost
    factor 1 + rim_w * (share of the views in which the moving vertex is on the
    silhouette rim). Collapses that flip a face or break the link condition are refused.
    pos: [(x,y,z)], tris: [(i,j,k)]. Returns the kept triangles (indices into pos)."""
    P = np.asarray(pos, dtype=np.float64)
    F = [list(t) for t in tris]
    nv = len(P)
    alive = [True] * len(F)
    vf = [set() for _ in range(nv)]
    for fi, f in enumerate(F):
        for i in f:
            vf[i].add(fi)
    Q = np.zeros((nv, 4, 4))
    fn = []
    for f in F:
        a, b, c = P[f]
        n = np.cross(b - a, c - a)
        ar = np.linalg.norm(n)
        n = n / ar if ar > 1e-12 else np.zeros(3)
        fn.append(n)
        if ar > 1e-12:
            q = _plane_q(n, -n @ a, ar * 0.5)
            for i in f:
                Q[i] += q
    edges = {}
    for fi, f in enumerate(F):
        for a, b in ((f[0], f[1]), (f[1], f[2]), (f[2], f[0])):
            edges.setdefault((min(a, b), max(a, b)), []).append(fi)
    lim = math.cos(math.radians(crease_deg))
    for (i, j), fs in edges.items():
        if len(fs) == 2 and float(fn[fs[0]] @ fn[fs[1]]) > lim:
            continue
        w = boundary_w if len(fs) == 1 else crease_w
        e = P[j] - P[i]
        L2 = float(e @ e)
        for fi in fs:
            en = np.cross(e, fn[fi])
            l = np.linalg.norm(en)
            if l < 1e-12:
                continue
            en /= l
            q = _plane_q(en, -en @ P[i], w * L2)
            Q[i] += q
            Q[j] += q
    # rim share per vertex
    D = view_dirs()
    rim = np.zeros(nv)
    if rim_w:
        FN = np.array(fn)
        side = FN @ D.T > 0                       # faces x views: front facing
        for v in range(nv):
            fs = list(vf[v])
            if not fs:
                continue
            s = side[fs]
            rim[v] = float(np.mean(s.any(axis=0) & ~s.all(axis=0)))
    import heapq
    stamp = [0] * nv
    heap = []

    def cost(a, b):
        q = Q[a] + Q[b]
        h = np.append(P[b], 1.0)
        return float(h @ q @ h) * (1.0 + rim_w * rim[a])

    def push(i, j):
        heapq.heappush(heap, (cost(i, j), stamp[i], stamp[j], i, j))
        heapq.heappush(heap, (cost(j, i), stamp[j], stamp[i], j, i))
    for (i, j) in edges:
        push(i, j)
    count = len(F)
    removed = [False] * nv

    def nbrs(v):
        s = set()
        for fi in vf[v]:
            s.update(F[fi])
        s.discard(v)
        return s
    while count > target and heap:
        c, si, sj, a, b = heapq.heappop(heap)
        if removed[a] or removed[b] or si != stamp[a] or sj != stamp[b]:
            continue
        shared = [fi for fi in vf[a] if b in F[fi]]
        if not shared:
            continue
        opp = set()
        for fi in shared:
            opp.update(F[fi])
        opp -= {a, b}
        if (nbrs(a) & nbrs(b)) != opp:            # link condition: no non-manifold fold
            continue
        ok = True
        for fi in vf[a]:
            if fi in shared:
                continue
            f = F[fi]
            p0 = P[f]
            n0 = np.cross(p0[1] - p0[0], p0[2] - p0[0])
            p1 = np.array([P[b] if k == a else P[k] for k in f])
            n1 = np.cross(p1[1] - p1[0], p1[2] - p1[0])
            l0, l1 = np.linalg.norm(n0), np.linalg.norm(n1)
            if l1 < 1e-12 or (l0 > 1e-12 and float(n0 @ n1) <= flip_dot * l0 * l1):
                ok = False
                break
        if not ok:
            continue
        for fi in list(vf[a]):
            f = F[fi]
            if fi in shared:
                alive[fi] = False
                count -= 1
                for k in f:
                    vf[k].discard(fi)
            else:
                f[f.index(a)] = b
                vf[b].add(fi)
        vf[a] = set()
        removed[a] = True
        Q[b] += Q[a]
        rim[b] = max(rim[b], rim[a])
        stamp[b] += 1
        for k in nbrs(b):
            stamp[k] += 1
        for k in nbrs(b):
            push(b, k)
    return [F[i] for i in range(len(F)) if alive[i]]


def qem_mesh(src, faces_idx, budget, name, opts):
    used = sorted({i for fi in faces_idx for i in src['tris'][fi]['v']})
    remap = {o: n for n, o in enumerate(used)}
    pos = [e2b(src['pos'][o]) for o in used]
    tris = [[remap[i] for i in src['tris'][fi]['v']] for fi in faces_idx]
    kept = qem_decimate(pos, tris, budget, **opts) if budget < len(tris) else tris
    vu = sorted({i for f in kept for i in f})
    r2 = {o: n for n, o in enumerate(vu)}
    me = bpy.data.meshes.new(name)
    me.from_pydata([pos[o] for o in vu], [], [[r2[i] for i in f] for f in kept])
    me.update()
    return me


def silhouette_tier(key, tier, P, T, src, names, split):
    """method 'silhouette' (silfit.py): the whole vehicle at once, so the budget goes where
    the outline needs it; collapses never cross parts (the source welds per part), so
    hull, turret, tyres stay separate pieces. Then the silhouette fit."""
    import silfit
    S = dict(P.get('silhouette', {}))
    S.update(T.get('silhouette', {}))
    sprite_parts = set(P.get('sprite_parts', []))          # drawn as sprites (tyres): not in the mesh
    drop = set(T.get('drop', [])) | sprite_parts
    S['drop'] = sorted(drop)
    pos = src['pos']
    key_of = lambda t: '%d:%s' % tuple(src['parts'][src['part'][t[0]]])
    tris = [t['v'] for t in src['tris'] if key_of(t['v']) not in sprite_parts]      # the silhouette to match
    used = [t for t in tris if key_of(t) not in drop]
    views, ext, pnames, vlayer = silfit.make_views(pos, tris, S, src=src)
    floors = {}
    if pnames:
        cnt = {}
        for t in used:
            cnt[vlayer[t[0]]] = cnt.get(vlayer[t[0]], 0) + 1
        fr = float(S.get('floor_frac', 0.25))
        for li, nm in enumerate(pnames):
            n = cnt.get(li, 0)
            f = S.get('floors', {}).get(nm)
            floors[li] = min(n, int(f) if f is not None else (int(math.ceil(fr * n)) if not nm.endswith('small') else 0))
            if S.get('floor_mode') == 'proportional' and not nm.endswith('small'):
                # each judged part keeps at least its proportional share of the tier budget
                # (the round-3 allocation), so the outline objective cannot starve it
                floors[li] = max(floors[li], min(n, int(math.ceil(n * T['target'] / max(1, len(used))))))
    vpiece = src['part']
    pvis = silfit.part_visibility(pos, tris, [vpiece[t[0]] for t in tris], ext)
    keep = {pc for pc, v in pvis.items() if v['visible'] >= 0.5}
    gnames, glayer, _ = silfit.part_groups(src, dict(drop=sorted(drop)))     # as fidelity groups them
    gvis = silfit.part_visibility(pos, tris, [glayer.get(vpiece[t[0]], -1) for t in tris], ext)
    keep |= {pc for pc, l in glayer.items() if gvis.get(l, {}).get('visible', 0) >= 0.5}
    d = silfit.Decimator(views, pos, used, qem_w=S.get('qem_w', 1.0), pool=S.get('pool', 24),
                         max_move=S.get('max_move', 0.12), vlayer=vlayer, floors=floors, vpiece=vpiece, keep_pieces=keep,
                         keep_full=set(P.get('keep_pieces_full', [])) | set(T.get('keep_pieces_full_extra', [])))
    d.run_decimate(T['target'], log=lambda *a: log(key, tier, *a), drop_pieces=S.get('drop_pieces', 0),
                   fit_every=S.get('fit_every', 0.15))
    alive = [t for ti, t in enumerate(d.T) if d.alive[ti]]
    fit = silfit.Fitter(views, d.P, alive, max_move=S.get('max_move', 0.12), vlayer=vlayer)
    Pf = fit.run(steps=tuple(S.get('fit_steps', (0.04, 0.02, 0.01, 0.005))), sweeps=S.get('fit_sweeps', 4),
                 log=lambda *a: log(key, tier, *a))
    io = fit.ious()[:views.main]
    log(key, tier, 'silhouette fit: %d tris, near-grid IoU min %.3f mean %.3f' % (len(alive), io.min(), io.mean()))
    if pnames:
        allio = fit.ious()
        worst = sorted((min([allio[k] for k in views.idx_layer[li] if views.weight[k] > 0] or [1.0]), nm) for li, nm in enumerate(pnames) if li in views.idx_layer)[:4]
        log(key, tier, 'worst parts (2x grid IoU):', ', '.join('%s %.3f' % (nm, v) for v, nm in worst))
    vu = sorted({i for t in alive for i in t})
    r = {o: n for n, o in enumerate(vu)}
    bm = bmesh.new()
    seg_l = bm.faces.layers.int.new('seg')
    grp_l = bm.faces.layers.int.new('group')
    pc_l = bm.faces.layers.int.new('piece')
    bv = [bm.verts.new(e2b(Pf[o])) for o in vu]
    for t in alive:
        try:
            f = bm.faces.new([bv[r[i]] for i in t])
        except ValueError:
            continue
        sk = seg_key(src, src['part'][t[0]], split)
        f[seg_l] = names.index(sk)
        f[grp_l] = int(sk.split(':')[0])
        f[pc_l] = src['part'][t[0]]
    return bm


def make_tier(key, tier, params=None):
    """Decimate each segment (group x region, or one connected piece where params split it)
    to its share of the tier budget, then join them into <KEY>_<TIER> with face
    attributes 'seg' (index into the segment list) and 'group' (0 hull, 1 turret)."""
    P = params or load_params(key)
    T = P['tiers'][tier]
    src = load_src(key)
    split = set(P.get('split', []))
    drop = set(T.get('drop', []))
    segs = {}
    for fi, t in enumerate(src['tris']):
        segs.setdefault(seg_key(src, src['part'][t['v'][0]], split), []).append(fi)
    names = sorted(segs)
    w = T.get('weights', {})

    def weight(n):
        base = n.split('#')[0]
        return float(w.get(n, w.get(base, 1.0)))
    live = [n for n in names if n not in drop and n.split('#')[0] not in drop]
    tot = sum(weight(n) * len(segs[n]) for n in live)
    sym = T.get('symmetry', P.get('symmetry', True))
    pieces = []
    tmp_col = collection('tmp')
    report = []
    method = T.get('method', P.get('method', 'silhouette'))
    if method == 'silhouette':
        bm_sil = silhouette_tier(key, tier, P, T, src, names, split)
        report = 'silhouette'
        live = []
    for n in live:
        nsrc = len(segs[n])
        mn = int(T.get('min', {}).get(n, T.get('min', {}).get(n.split('#')[0], T.get('min_tris', 4))))
        budget = max(min(nsrc, mn), min(nsrc, int(round(T['target'] * weight(n) * nsrc / tot))))
        if method == 'qem':
            opts = dict(P.get('qem', {}))
            opts.update(T.get('qem', {}))
            best = qem_mesh(src, segs[n], budget, 'seg_' + n, opts)
            pieces.append((n, best))
            report.append((n, nsrc, budget, tri_count(best)))
            continue
        me = segment_mesh(src, segs[n], 'seg_' + n)
        ob = bpy.data.objects.new('seg_' + n, me)
        tmp_col.objects.link(ob)
        prot = T.get('protect_factor', P.get('protect_factor', 0))
        if prot:
            protect_group(ob, T.get('protect_angle', P.get('protect_angle', 45)))
        if budget >= nsrc:
            best = bpy.data.meshes.new_from_object(ob)
        else:
            lo, hi = 0.0, 1.0
            best = None
            for _ in range(14):                       # largest ratio whose result fits the budget
                r = 0.5 * (lo + hi)
                cand = decimated(ob, r, sym, prot)
                if tri_count(cand) <= budget:
                    if best is not None:
                        bpy.data.meshes.remove(best)
                    best, lo = cand, r
                else:
                    bpy.data.meshes.remove(cand)
                    hi = r
            if best is None:
                best = decimated(ob, 0.0, sym, prot)
        bpy.data.objects.remove(ob, do_unlink=True)
        bpy.data.meshes.remove(me)
        bm = bmesh.new()
        bm.from_mesh(best)
        bmesh.ops.triangulate(bm, faces=bm.faces[:])
        bmesh.ops.dissolve_degenerate(bm, dist=1e-5, edges=bm.edges[:])
        bmesh.ops.triangulate(bm, faces=bm.faces[:])
        bm.to_mesh(best)
        bm.free()
        pieces.append((n, best))
        report.append((n, nsrc, budget, tri_count(best)))
    # join
    name = tier_name(key, tier)
    remove_object(name)
    bm = bm_sil if method == 'silhouette' else bmesh.new()
    seg_l = bm.faces.layers.int.get('seg') or bm.faces.layers.int.new('seg')
    grp_l = bm.faces.layers.int.get('group') or bm.faces.layers.int.new('group')
    for si, (n, me) in enumerate(pieces):
        off = len(bm.verts)
        vmap = [bm.verts.new(v.co) for v in me.vertices]
        for p in me.polygons:
            try:
                f = bm.faces.new([vmap[i] for i in p.vertices])
            except ValueError:
                continue
            f[seg_l] = names.index(n)
            f[grp_l] = int(n.split(':')[0])
        bpy.data.meshes.remove(me)
        del off
    bm.verts.ensure_lookup_table()
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    ob = bpy.data.objects.new(name, me)
    ob['segments'] = json.dumps(names)
    ob['tier'] = tier
    ob.location.x = layout_step(key) * (2 + TIERS.index(tier))
    collection(key + '_' + tier).objects.link(ob)
    log(key, tier, 'target', T['target'], '->', len(me.polygons), 'tris', report)
    return ob


# ---------------------------------------------------------------- UVs

def set_active(ob):
    for o in bpy.context.view_layer.objects:
        o.select_set(False)
    bpy.context.view_layer.objects.active = ob
    ob.select_set(True)


def page_of_segment(P, T, seg):
    pm = T.get('page_of', P.get('page_of', {}))
    return int(pm.get(seg, pm.get(seg.split('#')[0], pm.get('*', 0))))


def island_faces(me, eps=1e-5):
    """UV islands of the 'tier' layer: faces joined across edges whose two UVs match."""
    uvd = me.uv_layers['tier'].data
    par = list(range(len(me.polygons)))

    def root(x):
        while par[x] != x:
            par[x] = par[par[x]]
            x = par[x]
        return x
    edge = {}
    for f in me.polygons:
        li = list(f.loop_indices)
        vs = list(f.vertices)
        for k in range(len(vs)):
            a, b = vs[k], vs[(k + 1) % len(vs)]
            ua, ub = uvd[li[k]].uv, uvd[li[(k + 1) % len(vs)]].uv
            key = (min(a, b), max(a, b))
            ends = {a: (ua[0], ua[1]), b: (ub[0], ub[1])}
            if key in edge:
                g, e2 = edge[key]
                if all(abs(ends[v][0] - e2[v][0]) < eps and abs(ends[v][1] - e2[v][1]) < eps for v in ends):
                    par[root(f.index)] = root(g)
            else:
                edge[key] = (f.index, ends)
    out = {}
    for f in me.polygons:
        out.setdefault(root(f.index), []).append(f.index)
    return list(out.values())


def uv_tier(key, tier, params=None):
    """Fresh UVs: per page, smart-project the page's faces (clean islands, low stretch)
    and pack them into the page with a margin; material_index = page."""
    P = params or load_params(key)
    T = P['tiers'][tier]
    ob = bpy.data.objects[tier_name(key, tier)]
    me = ob.data
    names = json.loads(ob['segments'])
    seg_a = me.attributes['seg'].data
    pages = int(T.get('pages', 1))
    U = P.get('uv', {})
    auto = T.get('page_of', P.get('page_of', 'auto')) == 'auto'
    for uvl in list(me.uv_layers):
        me.uv_layers.remove(uvl)
    me.uv_layers.new(name='tier')
    set_active(ob)

    def select_faces(flags):
        bpy.ops.object.mode_set(mode='OBJECT')
        for f in me.polygons:
            f.select = flags[f.index]
        bpy.ops.object.mode_set(mode='EDIT')

    def project():
        bpy.ops.uv.smart_project(angle_limit=math.radians(U.get('angle_limit', 60.0)),
                                 island_margin=U.get('margin', 0.03), area_weight=0.0,
                                 correct_aspect=True, scale_to_bounds=False)
    bpy.ops.object.mode_set(mode='EDIT')
    if auto:
        # one smart projection, then whole islands to pages, biggest first onto the emptiest page
        select_faces([True] * len(me.polygons))
        project()
        bpy.ops.object.mode_set(mode='OBJECT')
        isl = island_faces(me)
        load = [0.0] * pages
        fpage = [0] * len(me.polygons)
        for faces in sorted(isl, key=lambda fs: -sum(me.polygons[i].area for i in fs)):
            pg = min(range(pages), key=lambda k: load[k])
            load[pg] += sum(me.polygons[i].area for i in faces)
            for i in faces:
                fpage[i] = pg
        bpy.ops.object.mode_set(mode='EDIT')
    else:
        fpage = [min(pages - 1, page_of_segment(P, T, names[seg_a[i].value])) for i in range(len(me.polygons))]
    for pg in range(pages):
        select_faces([fpage[i] == pg for i in range(len(me.polygons))])
        if not auto:
            project()
        bpy.ops.uv.select_all(action='SELECT')
        bpy.ops.uv.pack_islands(rotate=True, margin=U.get('margin', 0.03), shape_method=U.get('shape', 'CONCAVE'))
    bpy.ops.object.mode_set(mode='OBJECT')
    for f in me.polygons:
        f.material_index = fpage[f.index]
    bpy.ops.object.mode_set(mode='OBJECT')
    # stretch report: UV area / 3D area ratio spread per face
    uvd = me.uv_layers['tier'].data
    ratios = []
    for f in me.polygons:
        a3 = f.area
        uv = [uvd[li].uv for li in f.loop_indices]
        a2 = abs((uv[1][0] - uv[0][0]) * (uv[2][1] - uv[0][1]) - (uv[2][0] - uv[0][0]) * (uv[1][1] - uv[0][1])) / 2
        if a3 > 1e-9:
            ratios.append(a2 / a3)
    ratios.sort()
    med = ratios[len(ratios) // 2] if ratios else 0
    log(key, tier, 'uv', pages, 'pages; texel density median %.1f texels/wu' % (math.sqrt(med) * PAGE if med else 0))
    return ob


# ---------------------------------------------------------------- bake

def bake_tier(key, tier, params=None):
    """Selected-to-active bake (Cycles EMIT: the source base colour, no lighting) from
    SRC_<key> onto each page image at res x res, then box-filtered to 64x64."""
    P = params or load_params(key)
    T = P['tiers'][tier]
    B = P.get('bake', {})
    res = int(B.get('res', 256))
    ob = bpy.data.objects[tier_name(key, tier)]
    srco = bpy.data.objects['SRC_%s' % key]
    pages = int(T.get('pages', 1))
    me = ob.data
    while len(me.materials) < pages:
        me.materials.append(None)
    imgs = []
    for pg in range(pages):
        iname = 'BAKE_%s_%s_%d' % (key, tier, pg)
        img = bpy.data.images.get(iname)
        if img is not None:
            bpy.data.images.remove(img)
        img = bpy.data.images.new(iname, res, res, alpha=False, float_buffer=False)
        img.generated_color = (0.0, 0.0, 0.0, 1.0)
        mname = 'BAKEMAT_%s_%s_%d' % (key, tier, pg)
        m = bpy.data.materials.get(mname) or bpy.data.materials.new(mname)
        try:
            m.use_nodes = True
        except AttributeError:
            pass
        nt = m.node_tree
        nt.nodes.clear()
        tex = nt.nodes.new('ShaderNodeTexImage')
        tex.image = img
        out = nt.nodes.new('ShaderNodeOutputMaterial')
        em = nt.nodes.new('ShaderNodeEmission')
        nt.links.new(tex.outputs['Color'], em.inputs['Color'])
        nt.links.new(em.outputs['Emission'], out.inputs['Surface'])
        nt.nodes.active = tex
        me.materials[pg] = m
        imgs.append(img)
    sc = bpy.context.scene
    sc.cycles.samples = int(B.get('samples', 16))
    sc.cycles.use_denoising = False
    sc.render.bake.use_selected_to_active = True
    for o in bpy.context.view_layer.objects:
        o.select_set(False)
    srco.hide_render = False
    srco.select_set(True)
    ob.select_set(True)
    bpy.context.view_layer.objects.active = ob
    keep_loc = ob.location.copy()             # bake in place: the tier sits on the source
    ob.location = srco.location
    bpy.context.view_layer.update()
    bpy.ops.object.bake(type='EMIT', use_selected_to_active=True, cage_extrusion=float(B.get('extrusion', 0.03)),
                        max_ray_distance=float(B.get('max_ray', 0.12)), margin=int(B.get('margin_px', 8)),
                        margin_type='EXTEND', use_clear=True, target='IMAGE_TEXTURES', uv_layer='tier')
    ob.location = keep_loc
    bpy.context.view_layer.update()
    k = res // PAGE
    out = []
    for img in imgs:
        a = np.array(img.pixels[:], dtype=np.float32).reshape(res, res, 4)[::-1, :, :3]   # top row first
        a = a.reshape(PAGE, k, PAGE, k, 3).mean(axis=(1, 3))
        out.append(a)
    log(key, tier, 'baked', pages, 'pages at', res)
    return out


def save_atlas(pages, path):
    a = np.concatenate(pages, axis=0)                 # pages stacked vertically, page 0 on top
    h = a.shape[0]
    name = 'ATLAS_' + path.stem
    img = bpy.data.images.get(name)
    if img is not None:
        bpy.data.images.remove(img)
    img = bpy.data.images.new(name, PAGE, h, alpha=False, float_buffer=False)
    px = np.ones((h, PAGE, 4), dtype=np.float32)
    px[..., :3] = np.clip(np.round(a * 255.0) / 255.0, 0, 1)
    img.pixels[:] = px[::-1].ravel()
    img.filepath_raw = str(path)
    img.file_format = 'PNG'
    img.save()
    return img


# ---------------------------------------------------------------- export

def norm(v):
    l = math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2]) or 1.0
    return (v[0] / l, v[1] / l, v[2] / l)


def sprite_part_info(src, P):
    """Parts drawn as sprites instead of mesh (tyres): per source piece its centre, radius
    and axle (engine axes), for attaching the tyre sprite (sprites/<type>_tyre.json)."""
    out = []
    sp = set(P.get('sprite_parts', []))
    if not sp:
        return out
    for pi, (g, region) in enumerate(src['parts']):
        if '%d:%s' % (g, region) not in sp:
            continue
        vs = sorted({i for t in src['tris'] if src['part'][t['v'][0]] == pi for i in t['v']})
        if not vs:
            continue
        A = np.array([src['pos'][i] for i in vs])
        c = (A.min(0) + A.max(0)) / 2
        ext = A.max(0) - A.min(0)
        axle = int(np.argmin(ext))
        out.append(dict(part='%d:%s' % (g, region), piece=pi, centre=[round(float(x), 4) for x in c],
                        radius=round(float(max(ext[i] for i in range(3) if i != axle) / 2), 4),
                        width=round(float(ext[axle]), 4), axle='xyz'[axle], group=g))
    return out


def export_tier(key, tier, pages_px, params=None):
    """The tier in the round-3 JSON format (bake_vehicles.finish), plus 'tier' fields."""
    P = params or load_params(key)
    T = P['tiers'][tier]
    src = load_src(key)
    ob = bpy.data.objects[tier_name(key, tier)]
    me = ob.data
    names = json.loads(ob['segments'])
    seg_a = me.attributes['seg'].data
    grp_a = me.attributes['group'].data
    uvd = me.uv_layers['tier'].data
    # vertices: per (blender vertex, group); hull first, then the turret group
    vg = {}
    for f in me.polygons:
        g = grp_a[f.index].value
        for vi in f.vertices:
            vg.setdefault((g, vi), None)
    order = sorted(vg, key=lambda k: (k[0], k[1]))
    remap = {k: n for n, k in enumerate(order)}
    verts = [[round(c, 4) for c in b2e(me.vertices[vi].co)] for (g, vi) in order]
    groups = [g for (g, vi) in order]
    sun = norm((-SUN[1], SUN[2], SUN[0]))
    tris = []
    for f in me.polygons:
        g = grp_a[f.index].value
        ids = [remap[(g, vi)] for vi in f.vertices]
        a, b, c = (verts[i] for i in ids)
        n = (
            (b[1] - a[1]) * (c[2] - a[2]) - (b[2] - a[2]) * (c[1] - a[1]),
            (b[2] - a[2]) * (c[0] - a[0]) - (b[0] - a[0]) * (c[2] - a[2]),
            (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]))
        if n[0] * n[0] + n[1] * n[1] + n[2] * n[2] <= 1e-14:
            continue
        n = norm(n)
        light = min(1.0, 0.42 + 0.58 * max(0.0, n[0] * sun[0] + n[1] * sun[1] + n[2] * sun[2]) + 0.1 * max(0.0, n[1]))
        uv = [[round(uvd[li].uv[0] * PAGE, 3), round((1.0 - uvd[li].uv[1]) * PAGE, 3)] for li in f.loop_indices]
        tris.append(dict(v=ids, uv=uv, page=f.material_index, n=[round(x, 4) for x in n], light=round(light, 3),
                         group=g, part=seg_a[f.index].value,
                         piece=me.attributes['piece'].data[f.index].value if 'piece' in me.attributes else -1))
    cen = [sum(v[i] for v in verts) / len(verts) for i in range(3)]
    outward = sum(1 for t in tris if sum(t['n'][i] * (verts[t['v'][0]][i] - cen[i]) for i in range(3)) > 0)
    flip = outward < len(tris) / 2
    if flip:
        for t in tris:
            t['v'] = [t['v'][0], t['v'][2], t['v'][1]]
            t['uv'] = [t['uv'][0], t['uv'][2], t['uv'][1]]
            t['n'] = [-x for x in t['n']]
    lo = [min(v[i] for v in verts) for i in range(3)]
    hi = [max(v[i] for v in verts) for i in range(3)]
    rec = dict(key=key, tier=tier, cache=src['cache'], model=src['model'], lod='super low',
               source_triangles=len(src['tris']), triangles=len(tris), vertices=len(verts),
               turret_vertices=sum(groups), pivot=[round(c, 4) for c in src['pivot']], bounds=[lo, hi],
               flipped=flip, verts=verts, tris=tris, pages=len(pages_px), parts=names,
               tier_params=dict(target=T['target'], pages=T.get('pages', 1)),
               node_pivots=src.get('node_pivots', {}), seats=[m for m in src.get('markers', []) if m.get('seat')],
               sprite_parts=sprite_part_info(src, P),
               generator='private/blender-vehicles/scripts/remesh_%s.py (Blender %s)' % (key, bpy.app.version_string))
    OUT.mkdir(parents=True, exist_ok=True)
    base = '%s_%s' % (key, tier)
    (OUT / (base + '.json')).write_text(json.dumps(rec, indent=1))
    far = dict(rec, far_of='self')                  # the tier mesh is below the round-3 far budgets: it is its own far LOD
    (OUT / (base + '_far.json')).write_text(json.dumps(far, indent=1))
    save_atlas(pages_px, OUT / (base + '_atlas.png'))
    log(key, tier, 'exported', len(tris), 'tris', len(verts), 'verts (%d turret)' % sum(groups), len(pages_px), 'pages',
        '(winding flipped)' if flip else '')
    return rec


# ---------------------------------------------------------------- display + save

def layout_step(key):
    xs = [p[0] for p in load_src(key)['pos']]
    return (max(xs) - min(xs)) * 1.6 + 0.4


def snapshot(key, stage):
    """Save the current state as view/<key>.blend (a copy: the session keeps working)
    so the live Blender session can show it; stage is recorded in the scene."""
    bpy.context.scene['stage'] = stage
    if bpy.data.objects.get('CINEMATIC_%s' % key) is None:
        build_cinematic(key, offset=layout_step(key))
    frame_views([o for o in bpy.data.objects if o.type == 'MESH' and not o.name.startswith('seg_')])
    VIEW.mkdir(parents=True, exist_ok=True)
    from scene_checkpoint import save
    save(VIEW,key+'_'+stage,copy=True)
    log(key, 'snapshot', stage)


def display_tier(key, tier):
    """The baked atlas on the tier object (nearest filtering, as on the GBA), through a
    display UV layer that moves each page's UVs into the stacked atlas."""
    ob = bpy.data.objects[tier_name(key, tier)]
    rec = json.loads((OUT / ('%s_%s.json' % (key, tier))).read_text())
    npg = rec['pages']
    me = ob.data
    uvd = me.uv_layers['tier'].data
    disp = me.uv_layers.get('atlas') or me.uv_layers.new(name='atlas')
    for f in me.polygons:
        for li in f.loop_indices:
            u, v = uvd[li].uv
            disp.data[li].uv = (u, (npg - 1 - f.material_index + v) / npg)
    m = atlas_material('TIER_%s_%s' % (key, tier), OUT / ('%s_%s_atlas.png' % (key, tier)))
    me.materials.clear()
    me.materials.append(m)
    disp.active_render = True
    me.uv_layers.active = disp


def finish(key, tiers=TIERS, spacing=None):
    """Lay the objects out side by side (source | CINEMATIC | HIGH | MEDIUM), give the tiers
    their baked atlas (nearest filtering, as on the GBA), split hull and turret of each
    tier under a per-tier pivot empty, save blend/<key>.blend."""
    src = load_src(key)
    xs = [p[0] for p in src['pos']]
    step = spacing or layout_step(key)
    build_cinematic(key, offset=step)
    for ti, tier in enumerate(tiers):
        ob = bpy.data.objects.get(tier_name(key, tier))
        if ob is None:
            continue
        display_tier(key, tier)
        me = ob.data
        piv = bpy.data.objects.new('PIVOT_%s_%s' % (key, tier), None)
        piv.empty_display_type = 'ARROWS'
        piv.empty_display_size = 0.3
        piv.location = e2b(src['pivot'])
        piv.location.x += step * (2 + TIERS.index(tier))
        collection(key + '_' + tier).objects.link(piv)
        ob.location.x = step * (2 + TIERS.index(tier))
        if any(a.value for a in me.attributes['group'].data):
            set_active(ob)
            bpy.ops.object.mode_set(mode='EDIT')
            bpy.ops.mesh.select_all(action='DESELECT')
            bpy.ops.object.mode_set(mode='OBJECT')
            for f in me.polygons:
                f.select = me.attributes['group'].data[f.index].value == 1
            bpy.ops.object.mode_set(mode='EDIT')
            bpy.ops.mesh.separate(type='SELECTED')
            bpy.ops.object.mode_set(mode='OBJECT')
            tur = [o for o in bpy.context.selected_objects if o != ob][0]
            tur.name = tier_name(key, tier) + '_TURRET'
            mw = tur.matrix_world.copy()
            tur.parent = piv
            tur.matrix_world = mw
    tmp = bpy.data.collections.get('tmp')
    if tmp is not None:
        for o in list(tmp.objects):
            bpy.data.objects.remove(o, do_unlink=True)
        bpy.data.collections.remove(tmp)
    obs = [o for o in bpy.data.objects if o.type == 'MESH']
    frame_views(obs)
    VIEW.mkdir(parents=True, exist_ok=True)
    from scene_checkpoint import save
    path=save(VIEW,key)
    (VIEW/(key+'_latest.json')).write_text(json.dumps(dict(checkpoint=str(path)))+'\n')
    log(key, 'saved', path)


def frame_views(obs):
    """Every 3D viewport: Material Preview, framed on the objects from a 3/4 view."""
    from mathutils import Vector, Euler
    pts = [o.matrix_world @ Vector(c) for o in obs for c in o.bound_box]
    if not pts:
        return
    lo = Vector([min(p[i] for p in pts) for i in range(3)])
    hi = Vector([max(p[i] for p in pts) for i in range(3)])
    for scr in bpy.data.screens:
        for area in scr.areas:
            if area.type != 'VIEW_3D':
                continue
            for sp in area.spaces:
                if sp.type == 'VIEW_3D':
                    sp.shading.type = 'MATERIAL'
                    r3 = sp.region_3d
                    r3.view_perspective = 'PERSP'
                    r3.view_location = (lo + hi) / 2
                    r3.view_rotation = Euler((math.radians(62), 0, math.radians(20))).to_quaternion()
                    r3.view_distance = (hi - lo).length * 0.9


def export_geom(key, tier, path):
    ob = bpy.data.objects[tier_name(key, tier)]
    me = ob.data
    g = me.attributes['group'].data
    rec = dict(verts=[list(b2e(v.co)) for v in me.vertices],
               tris=[dict(v=list(f.vertices), group=g[f.index].value) for f in me.polygons])
    Path(path).write_text(json.dumps(rec))


def run(key, tiers=TIERS, reset=True):
    P = load_params(key)
    if reset:
        reset_scene()
    build_source(key)
    snapshot(key, 'source')
    for tier in tiers:
        make_tier(key, tier, P)
        snapshot(key, 'remesh %s' % tier)
        uv_tier(key, tier, P)
        px = bake_tier(key, tier, P)
        export_tier(key, tier, px, P)
        display_tier(key, tier)
        bpy.context.view_layer.objects.active = None
        snapshot(key, 'uv+bake %s' % tier)
    finish(key, tiers)
