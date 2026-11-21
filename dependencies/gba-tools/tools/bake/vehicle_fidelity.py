"""Vehicle mesh fidelity: the baked GBA meshes (tools/bake/bake_vehicles.py) against the
source models' lowest LOD, for shape (silhouette IoU from 16 yaws x 3 pitches) and
texture (source-textured vs GBA-textured renders).

    python -B tools/bake/vehicle_fidelity.py [key ...]        (keys: bake_vehicles.VEHICLES)

Sizes: 'near' is the in-game size of a vehicle 4.5 wu away (the harness look
distance; 120 px across at focal 86: 86 / 4.5 = 19.1 px per wu), '2x' twice that,
'far' the size at the near/far LOD switch (8 wu: 10.75 px per wu, scored against
the far mesh). Orthographic views; pixel-centre coverage, as the GBA rasteriser.
The GBA render uses the atlas quantised to a map palette (the first map that
places the type) and the per-triangle light levels of tools/cook_vehicles.py.

Outputs (retail-derived, local only): shots/r3/fidelity/<key>.png (sheet) and
<key>.json (IoU per view, worst view, triangle counts) under the given out dir
(HCE_FIDELITY_OUT, default ../shots/r3/fidelity).
"""
import json
import math
import os
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import halo  # noqa: E402
import bake_scenery  # noqa: E402
import bake_vehicles as BV  # noqa: E402
from common import out_path  # noqa: E402

ROOT = HERE.parents[1]
GEN = ROOT / 'build' / 'gen'
OUT = Path(os.environ.get('HCE_FIDELITY_OUT') or (ROOT.parent / 'shots' / 'r3' / 'fidelity'))
NEAR_PPU = 86 / 4.5
FAR_PPU = 86 / 8.0
YAWS = [i * 2 * math.pi / 16 for i in range(16)]
PITCHES = [math.radians(a) for a in (5, 30, 60)]
PALETTE_MAP = dict(warthog='bloodgulch', ghost='bloodgulch', scorpion='bloodgulch', banshee='gephyrophobia',
                   rwarthog='dangercanyon', turret='gephyrophobia', warthog_mp='dangercanyon', ghost_pc='dangercanyon')
LIGHT_LEVELS = 16


def source_mesh(key):
    """bake_vehicles.source as render triangles: positions, raw UVs (wrapping), base map."""
    src = BV.source(BV_KEY(key))
    images = {b: np.asarray(im, dtype=np.float32) for b, im in src['bases'].items()}
    tris = [dict(p=[src['pos'][i] for i in t[:3]], uv=list(t[3:6]), shader=t[6], group=src['parts'][src['part'][t[0]]][0])
            for t in src['tris']]
    return tris, images


def baked_mesh(key, far=False):
    sub = os.environ.get('HCE_VEH_SUBDIR', 'vehicles')
    rec = json.loads(out_path('%s/%s%s.json' % (sub, BV_KEY(key), '_far' if far else '')).read_text())
    atlas = Image.open(out_path('%s/%s_atlas.png' % (sub, BV_KEY(key)))).convert('RGB')
    return rec, atlas


def BV_KEY(key):
    return {'warthog_mp': 'warthog', 'ghost_pc': 'ghost'}.get(key, key)


def quantise(atlas, mapname):
    """The atlas as tools/cook_vehicles.py cooks it for the map (palette indices, dithered) in RGB."""
    mdir = GEN / 'maps' / mapname
    pal = json.loads((mdir / 'world_palette.json').read_text())
    meta = json.loads((mdir / 'world_palette_meta.json').read_text())
    sys.path.insert(0, str(ROOT / 'tools'))
    import cook_vehicles
    idx = cook_vehicles.quantise_dither(atlas, pal, meta.get('tex0', 1))
    out = Image.new('RGB', atlas.size)
    out.putdata([tuple(pal[i][:3]) for i in idx])
    return out


def view_basis(yaw, pitch):
    """Camera looking at the origin from yaw (about up, 0 = from the front) and pitch above."""
    d = np.array([math.sin(yaw) * math.cos(pitch), math.sin(pitch), math.cos(yaw) * math.cos(pitch)])   # toward the camera
    right = np.array([math.cos(yaw), 0.0, -math.sin(yaw)])
    up = np.cross(d, right)
    return right, up, d


def render(tris, yaw, pitch, ppu, size, tex=None, light=None):
    """Orthographic render: coverage mask, and (tex) colour. tris: list of (P[3x3], UV[3x2] in texture px
    or None, shader key, light). Returns mask (bool HxW) and rgb (HxWx3 or None)."""
    W, H = size
    right, up, d = view_basis(yaw, pitch)
    zbuf = np.full((H, W), -1e9, dtype=np.float32)
    rgb = np.zeros((H, W, 3), dtype=np.float32) if tex is not None else None
    mask = np.zeros((H, W), dtype=bool)
    ys, xs = np.mgrid[0:H, 0:W]
    px_c, py_c = xs + 0.5, ys + 0.5
    for P, UV, sk, lt in tris:
        P = np.asarray(P, dtype=np.float64)
        sx = P @ right * ppu + W / 2
        sy = H / 2 - P @ up * ppu
        sz = P @ d
        x0, x1 = int(max(0, math.floor(sx.min()))), int(min(W - 1, math.ceil(sx.max())))
        y0, y1 = int(max(0, math.floor(sy.min()))), int(min(H - 1, math.ceil(sy.max())))
        if x0 > x1 or y0 > y1:
            continue
        area = (sx[1] - sx[0]) * (sy[2] - sy[0]) - (sx[2] - sx[0]) * (sy[1] - sy[0])
        if abs(area) < 1e-9:
            continue
        X, Y = px_c[y0:y1 + 1, x0:x1 + 1], py_c[y0:y1 + 1, x0:x1 + 1]
        w0 = ((sx[1] - X) * (sy[2] - Y) - (sx[2] - X) * (sy[1] - Y)) / area
        w1 = ((sx[2] - X) * (sy[0] - Y) - (sx[0] - X) * (sy[2] - Y)) / area
        w2 = 1 - w0 - w1
        inside = (w0 >= 0) & (w1 >= 0) & (w2 >= 0)
        if not inside.any():
            continue
        z = w0 * sz[0] + w1 * sz[1] + w2 * sz[2]
        zb = zbuf[y0:y1 + 1, x0:x1 + 1]
        win = inside & (z > zb)
        mask[y0:y1 + 1, x0:x1 + 1] |= inside
        if tex is None or not win.any():
            continue
        zb[win] = z[win]
        img = tex[sk]
        th, tw = img.shape[:2]
        u = w0 * UV[0][0] + w1 * UV[1][0] + w2 * UV[2][0]
        v = w0 * UV[0][1] + w1 * UV[1][1] + w2 * UV[2][1]
        ti = np.mod(np.floor(u).astype(np.int64), tw)
        tj = np.mod(np.floor(v).astype(np.int64), th)
        col = img[tj, ti] * lt
        rgb[y0:y1 + 1, x0:x1 + 1][win] = col[win]
    return mask, rgb


def face_light(P):
    a, b, c = (np.asarray(x, dtype=np.float64) for x in P)
    n = np.cross(b - a, c - a)
    l = np.linalg.norm(n)
    if l <= 1e-12:
        return 1.0
    n /= l
    sun = np.array(BV.norm((-BV.SUN[1], BV.SUN[2], BV.SUN[0])))
    lt = min(1.0, 0.42 + 0.58 * max(0.0, float(n @ sun)) + 0.1 * max(0.0, n[1]))
    return lt


def iou(a, b):
    u = (a | b).sum()
    return 1.0 if u == 0 else float((a & b).sum()) / float(u)


def score(src, red, ppu, size):
    rows = []
    for pi, pitch in enumerate(PITCHES):
        for yi, yaw in enumerate(YAWS):
            ma, _ = render(src, yaw, pitch, ppu, size)
            mb, _ = render(red, yaw, pitch, ppu, size)
            rows.append(dict(yaw=round(math.degrees(yaw), 1), pitch=round(math.degrees(pitch)), iou=round(iou(ma, mb), 4),
                             src_px=int(ma.sum()), gba_px=int(mb.sum())))
    worst = min(rows, key=lambda r: r['iou'])
    return dict(min=worst['iou'], mean=round(sum(r['iou'] for r in rows) / len(rows), 4), worst=worst, views=rows)


def run(key):
    src_tris, images = source_mesh(key)
    rec, atlas = baked_mesh(key)
    far_rec, _ = baked_mesh(key, far=True)
    qatlas = np.asarray(quantise(atlas, PALETTE_MAP[key]), dtype=np.float32)
    npg = max(1, qatlas.shape[0] // 64)
    pages = {('page', k): qatlas[k * 64:(k + 1) * 64] for k in range(npg)}
    src = [(t['p'], [(u * images[t['shader']].shape[1], v * images[t['shader']].shape[0]) for u, v in t['uv']], t['shader'],
            face_light(t['p'])) for t in src_tris]

    def gba(r):
        V = r['verts']
        return [([V[i] for i in t['v']], t['uv'], ('page', t.get('page', 0)),
                 max(1, min(LIGHT_LEVELS - 1, int(round(t['light'] * (LIGHT_LEVELS - 1))))) / (LIGHT_LEVELS - 1)) for t in r['tris']]
    red, redf = gba(rec), gba(far_rec)
    allp = np.array([p for t in src_tris for p in t['p']])
    ext = float(np.abs(allp).max()) * 1.15
    sz = lambda ppu: (int(2 * ext * ppu) + 2, int(2 * ext * ppu) + 2)
    res = dict(key=key, source_triangles=len(src_tris), near_triangles=len(rec['tris']), far_triangles=len(far_rec['tris']),
               near=score(src, red, NEAR_PPU, sz(NEAR_PPU)), x2=score(src, red, 2 * NEAR_PPU, sz(2 * NEAR_PPU)),
               far=score(src, redf, FAR_PPU, sz(FAR_PPU)))
    # sheet: 4 views, each: source textured | GBA textured | silhouette difference, at 4x near (texture legible)
    big = 4 * NEAR_PPU
    S = sz(big)
    tex = dict(images)
    tex.update(pages)
    views = [(math.radians(35), PITCHES[1]), (math.radians(145), PITCHES[1]), (math.radians(270), PITCHES[0]), (math.radians(0), PITCHES[2])]
    W, H = S
    sheet = Image.new('RGB', (3 * W + 16, len(views) * (H + 4) + 70), (24, 24, 32))
    dr = ImageDraw.Draw(sheet)
    for vi, (yaw, pitch) in enumerate(views):
        ma, ca = render(src, yaw, pitch, big, S, tex)
        mb, cb = render(red, yaw, pitch, big, S, tex)
        y = 66 + vi * (H + 4)
        for k, (m, c) in enumerate(((ma, ca), (mb, cb))):
            img = np.where(m[..., None], np.clip(c, 0, 255), 40).astype(np.uint8)
            sheet.paste(Image.fromarray(img), (k * (W + 8), y))
        diff = np.zeros((H, W, 3), dtype=np.uint8)
        diff[ma & mb] = (150, 150, 150)
        diff[ma & ~mb] = (230, 40, 40)
        diff[~ma & mb] = (40, 120, 255)
        sheet.paste(Image.fromarray(diff), (2 * (W + 8), y))
    dr.text((4, 2), '%s: source super-low LOD %d tris | GBA near %d tris, far %d tris' % (
        key, res['source_triangles'], res['near_triangles'], res['far_triangles']), fill=(255, 255, 255))
    dr.text((4, 16), 'silhouette IoU (48 views) near %.3f min / %.3f mean; 2x %.3f / %.3f; far LOD %.3f / %.3f' % (
        res['near']['min'], res['near']['mean'], res['x2']['min'], res['x2']['mean'], res['far']['min'], res['far']['mean']), fill=(255, 255, 255))
    dr.text((4, 30), 'worst near view yaw %s pitch %s' % (res['near']['worst']['yaw'], res['near']['worst']['pitch']), fill=(255, 255, 255))
    dr.text((4, 46), 'left: source (base maps, full res)   middle: GBA mesh + atlas (palette %s)   right: red source only, blue GBA only'
            % PALETTE_MAP[key], fill=(200, 200, 200))
    OUT.mkdir(parents=True, exist_ok=True)
    sheet.save(OUT / ('%s.png' % key))
    small = {k: (v if k not in ('near', 'x2', 'far') else {kk: vv for kk, vv in v.items() if kk != 'views'}) for k, v in res.items()}
    (OUT / ('%s.json' % key)).write_text(json.dumps(res, indent=1))
    print(json.dumps(small))
    return res


NEAR_GOAL = 0.95                 # silhouette IoU, every one of the 48 views, at the near size
FAR_GOAL = 0.85                  # far LOD: the main form


def gba_tris(r):
    V = r['verts']
    return [([V[i] for i in t['v']], t['uv'], ('page', t.get('page', 0)),
             max(1, min(LIGHT_LEVELS - 1, int(round(t['light'] * (LIGHT_LEVELS - 1))))) / (LIGHT_LEVELS - 1)) for t in r['tris']]


def tune(key):
    """Smallest triangle budgets whose reduced meshes pass: near (strict UV charts) every
    view >= NEAR_GOAL at the near size; far >= FAR_GOAL at the LOD-switch size."""
    src = BV.source(key)
    stris = [([src['pos'][i] for i in t[:3]], None, None, 1.0) for t in src['tris']]
    allp = np.array([p for t in stris for p in t[0]])
    ext = float(np.abs(allp).max()) * 1.15
    sz = lambda ppu: (int(2 * ext * ppu) + 2, int(2 * ext * ppu) + 2)
    n = len(src['tris'])
    found = {}
    for far, ppu, goal in ((False, NEAR_PPU, NEAR_GOAL), (True, FAR_PPU, FAR_GOAL)):
        best = None
        for T in sorted({min(n, x) for x in (48, 64, 80, 100, 120, 140, 160, 180, 200, 230, 260, 300, 340, 400, 460, 520, 600, 700, n)}):
            rec, _ = BV.make(src, key, T, strict_uv=not far)
            sc = score(stris, gba_tris(rec), ppu, sz(ppu))
            print(key, 'far' if far else 'near', 'budget', T, '->', len(rec['tris']), 'tris, IoU min %.3f mean %.3f' % (sc['min'], sc['mean']), flush=True)
            if sc['min'] >= goal:
                best = T
                break
        found['far' if far else 'near'] = best if best is not None else n
    return [found['near'], found['far']]


if __name__ == '__main__':
    if sys.argv[1:2] == ['tune']:
        keys = sys.argv[2:] or list(BV.VEHICLES)
        path = out_path('%s/targets.json' % os.environ.get('HCE_VEH_SUBDIR', 'vehicles'))
        targets = json.loads(path.read_text()) if path.is_file() else {}
        for k in keys:
            targets[k] = tune(k)
            path.write_text(json.dumps(targets, indent=1))
        print(json.dumps(targets))
        sys.exit(0)
    keys = sys.argv[1:] or ['warthog', 'warthog_mp', 'rwarthog', 'ghost', 'ghost_pc', 'scorpion', 'banshee', 'turret']
    for k in keys:
        run(k)
