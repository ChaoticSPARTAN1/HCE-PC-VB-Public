"""Tier fidelity (plain Python): source vs CINEMATIC vs HIGH vs MEDIUM, with the
project's own checker (vehicle_fidelity.py, imported read-only: same renderer, same
48 views = 16 yaws x 3 pitches, same near size, same palette quantisation and light levels).

    python -B scripts/fidelity.py [key ...]        keys incl. warthog_mp, ghost_pc (same meshes, PC-map palette)
    python -B scripts/fidelity.py --sheet          fidelity/all_tiers.png from the stored results

Outputs: fidelity/<key>.png (sheet), fidelity/<key>.json (IoU per tier and view), and
fidelity/summary.json. Goals: HIGH >= 0.92 and MEDIUM >= 0.88 in every near view.
"""
import json
import math
import os
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
from pipeline_config import WORK as ROOT
from pipeline_config import PROJECT as PROJ
sys.path.insert(0, str(PROJ / 'tools' / 'bake'))
import vehicle_fidelity as VF  # noqa: E402

SRC = ROOT / 'work' / 'src'
CIN = ROOT / 'work' / 'cinematic'
OUT = ROOT / 'out'
FID = ROOT / 'fidelity'
GOAL = dict(cinematic=0.95, high=0.95, medium=0.95, low=0.95)
TIERS = ('cinematic', 'high', 'medium', 'low')
MESH_OF = {'warthog_mp': 'warthog', 'ghost_pc': 'ghost'}
ALL = ['warthog', 'warthog_mp', 'rwarthog', 'ghost', 'ghost_pc', 'scorpion', 'banshee', 'turret', 'wraith']
# the Wraith is in no multiplayer map: quantised with a Covenant map's palette (the Banshee's)
PALETTE = dict(VF.PALETTE_MAP, wraith='gephyrophobia')
fallback=os.environ.get('HCE_BV_DEFAULT_PALETTE')
if fallback:
    PALETTE={key:palette if (VF.GEN/'maps'/palette/'world_palette.json').is_file() else fallback for key,palette in PALETTE.items()}


def source(key, pieces=False):
    s = json.loads((SRC / ('%s.json' % key)).read_text())
    imgs = {b: np.asarray(Image.open(SRC / bb['file']).convert('RGB'), dtype=np.float32) for b, bb in enumerate(s['bases'])}
    tris = []
    for t in s['tris']:
        P = [s['pos'][i] for i in t['v']]
        im = imgs[t['base']]
        tris.append((P, [(u * im.shape[1], v * im.shape[0]) for u, v in t['uv']], t['base'], VF.face_light(P)))
    if pieces:
        return tris, imgs, [s['part'][t['v'][0]] for t in s['tris']], s
    return tris, imgs


def tri_aspect(a, b, c):
    """4 sqrt(3) area / sum of squared edges: 1 for an equilateral triangle, 0 for a sliver."""
    a, b, c = (np.asarray(x, dtype=np.float64) for x in (a, b, c))
    e = [b - a, c - b, a - c]
    s2 = sum(float(x @ x) for x in e)
    ar = 0.5 * float(np.linalg.norm(np.cross(e[0], -e[2])))
    return 4 * math.sqrt(3) * ar / s2 if s2 > 0 else 0.0, math.sqrt(max(float(x @ x) for x in e))


SLIVER_ASPECT, SLIVER_LEN = 0.05, 0.15      # a sliver/spike: aspect < 0.05 with an edge >= 0.15 wu (~3 px near)
AREA_TOL = 0.15


def disfigurement(srcjson, src, pieces, rec, sp, parts, ext, cin=None):
    """The disfigurement check (MEDIUM / LOW-mesh must pass; reported for every tier):
    present: every visible part (>= 50 % of its outline front-most) still has triangles;
    floor: no gated part below PART_FLOOR; area: no gated part's mean silhouette area (2x)
    off the source part's by more than AREA_TOL; slivers: no more long thin triangles
    (aspect < SLIVER_ASPECT with an edge >= SLIVER_LEN wu) than the source has; holes: no
    more open edges than the source pieces kept; flips: no triangle facing against the
    nearest source triangle of its piece; pivot: the turret pivot and the turret group kept."""
    import silfit
    names, layer_of, _ = silfit.part_groups(srcjson, dict(drop=['%d:%s' % tuple(srcjson['parts'][q]) for q in sp]))
    tpiece = [t.get('piece', t.get('part', -1)) for t in rec['tris']]
    present_layers = {layer_of.get(pc, -9) for pc in tpiece}
    out = {}
    missing = [n for n, d in parts.items() if d['visible'] >= PART_MIN_VISIBLE and names.index(n) not in present_layers]
    out['present'] = dict(ok=not missing, missing=missing)
    low = [(n, d['min']) for n, d in parts.items() if d['scored'] and d['min'] < PART_FLOOR]
    out['floor'] = dict(ok=not low, below=low)
    ppu = 2 * VF.NEAR_PPU
    size = (int(2 * ext * ppu) + 2,) * 2
    V = rec['verts']
    keep = [i for i, pc in enumerate(pieces) if pc not in sp]
    worst_area = (0.0, None)
    for n, d in parts.items():
        if not d['scored']:
            continue
        li = names.index(n)
        stris = [src[i] for i in keep if layer_of.get(pieces[i], -1) == li]
        ttris = [([V[k] for k in t['v']], None, None, 1.0) for t, pc in zip(rec['tris'], tpiece) if layer_of.get(pc, -2) == li]
        sa = ta = 0
        for p in VF.PITCHES:
            for y in VF.YAWS[::2]:
                sa += VF.render(stris, y, p, ppu, size)[0].sum()
                ta += VF.render(ttris, y, p, ppu, size)[0].sum() if ttris else 0
        ch = abs(ta / max(1, sa) - 1.0)
        d['area_change'] = round(float(ch), 4)
        if ch >= worst_area[0]:
            worst_area = (ch, n)
    out['area'] = dict(ok=bool(worst_area[0] <= AREA_TOL), worst=round(float(worst_area[0]), 4), part=worst_area[1])
    P = srcjson['pos']

    def slivers(tris):
        return sum(1 for a, b, c in tris if (lambda r: r[0] < SLIVER_ASPECT and r[1] >= SLIVER_LEN)(tri_aspect(a, b, c)))
    s_sl = slivers([[P[i] for i in srcjson['tris'][j]['v']] for j in keep])
    t_sl = slivers([[V[k] for k in t['v']] for t in rec['tris']])
    c_sl = cin['slivers']['tier'] if cin else s_sl
    out['slivers'] = dict(ok=t_sl <= max(s_sl, c_sl), tier=t_sl, source=s_sl, cinematic=c_sl)

    def open_edges(tris):
        ec = {}
        for t in tris:
            for a, b in ((t[0], t[1]), (t[1], t[2]), (t[2], t[0])):
                k = (min(a, b), max(a, b))
                ec[k] = ec.get(k, 0) + 1
        return sum(1 for v in ec.values() if v == 1)
    # the source welds per part, so its open edges are its real boundaries
    s_open = open_edges([srcjson['tris'][j]['v'] for j in keep])
    t_open = open_edges([t['v'] for t in rec['tris']])
    out['holes'] = dict(ok=t_open <= s_open, tier_open_edges=t_open, source_open_edges=s_open)
    # flips: tier normal against the nearest source triangle (centroid) of the same piece
    by_piece = {}
    for j in keep:
        pc = pieces[j]
        a, b, c = (np.array(P[i]) for i in srcjson['tris'][j]['v'])
        n = np.cross(b - a, c - a)
        l = np.linalg.norm(n)
        if l > 1e-12:
            by_piece.setdefault(pc, []).append(((a + b + c) / 3, n / l))
    flips = agree = 0
    for t, pc in zip(rec['tris'], tpiece):
        cands = by_piece.get(pc)
        if not cands:
            continue
        a, b, c = (np.array(V[k]) for k in t['v'])
        n = np.cross(b - a, c - a)
        l = np.linalg.norm(n)
        if l < 1e-12:
            continue
        if 0.5 * l < (1.0 / VF.NEAR_PPU) ** 2:      # under one pixel at the near size: not visible as a flip
            continue
        cen = (a + b + c) / 3
        C = np.array([q[0] for q in cands])
        N = np.array([q[1] for q in cands])
        d2 = ((C - cen) ** 2).sum(1)
        r2 = max(0.05 ** 2, 0.25 * max(float(((a - b) ** 2).sum()), float(((b - c) ** 2).sum()), float(((c - a) ** 2).sum())))
        near_ = d2 <= r2
        if not near_.any():
            near_ = d2 <= d2.min() + 1e-12
        avg = N[near_].mean(0)                    # the local source surface direction
        if np.linalg.norm(avg) < 0.3:             # thin double-walled plates: no defined side
            continue
        dd = float(n / l @ (avg / np.linalg.norm(avg)))
        if dd < -0.2:
            flips += 1
        elif dd > 0.2:
            agree += 1
    # the record may store the source winding reversed (bake_vehicles.finish flip rule): the
    # flipped faces are the minority orientation
    bad = flips if agree >= flips else agree
    # the source shells are not consistently wound everywhere (the round-3 CINEMATIC counts
    # some too): a tier may not have more than the CINEMATIC
    # tolerance: the local-surface test itself flags faces on the source's own inconsistently
    # wound pieces (the round-3 CINEMATIC shows them); a tier may exceed the CINEMATIC by at
    # most max(2, 1 % of its triangles)
    c_fl = cin['flips']['count'] if cin else bad
    tol = max(2, int(0.01 * len(rec['tris'])))
    out['flips'] = dict(ok=bad <= c_fl + tol, count=bad, cinematic=c_fl, tolerance=tol)
    nt = sum(1 for t in rec['tris'] if t.get('group') == 1)
    ns = sum(1 for j in keep if srcjson['parts'][pieces[j]][0] == 1)
    piv_ok = max(abs(a - b) for a, b in zip(rec.get('pivot', [0, 0, 0]), srcjson['pivot'])) < 1e-3
    out['pivot'] = dict(ok=piv_ok and (ns == 0 or nt > 0), turret_tris=nt, pivot=rec.get('pivot'))
    out['ok'] = bool(all(v['ok'] for v in out.values() if isinstance(v, dict)))
    return out


def tier_rec(key, tier):
    if tier == 'cinematic':
        a = CIN / ('%s_atlas_refl.png' % key)      # Covenant: with the derived reflection term (extract_source)
        a = a if a.is_file() else CIN / ('%s_atlas.png' % key)
        plus = OUT / ('%s_cinematic.json' % key)      # CINEMATIC+ (cinematic_plus.py: weak parts lifted)
        recp = plus if plus.is_file() else CIN / ('%s.json' % key)
        return json.loads(recp.read_text()), Image.open(a).convert('RGB')
    return (json.loads((OUT / ('%s_%s.json' % (key, tier))).read_text()),
            Image.open(OUT / ('%s_%s_atlas.png' % (key, tier))).convert('RGB'))


def pages_of(atlas, mapname, tag):
    q = np.asarray(VF.quantise(atlas, mapname), dtype=np.float32)
    return {(tag, 'page', k): q[k * 64:(k + 1) * 64] for k in range(max(1, q.shape[0] // 64))}


def gba(rec, tag):
    V = rec['verts']
    return [([V[i] for i in t['v']], t['uv'], (tag, 'page', t.get('page', 0)),
             max(1, min(VF.LIGHT_LEVELS - 1, int(round(t['light'] * (VF.LIGHT_LEVELS - 1))))) / (VF.LIGHT_LEVELS - 1))
            for t in rec['tris']]


def ext_of(src):
    return float(np.abs(np.array([p for t in src for p in t[0]])).max()) * 1.15


PART_GOAL = dict(cinematic=0.92, high=0.92, medium=0.85, low=0.80)
PART_RELAX = dict(cinematic=0.0, high=0.02, medium=0.06, low=0.10)   # goal = min(goal, CINEMATIC part - relax)
PART_FLOOR = 0.80              # disfigurement: no gated part below this, in any tier
PART_MIN_VISIBLE = 0.5          # parts mostly hidden by the rest of the vehicle are not scored
PART_MIN_PX = 16                # views where the source part covers fewer pixels (2x size) are skipped
PART_MIN_MEAN_PX = 100          # parts smaller than this mean silhouette (2x size) are listed, not gated


def part_scores(srcjson, src, pieces, rec, sp, ext):
    """Each part's own silhouette (silfit.part_groups: every piece of >= 8 tris, the small
    pieces of a group x region together) against the tier's triangles of the same pieces,
    16 yaws x 3 pitches at 2x the near size. Parts whose visible share (front-most pixels
    of their silhouette, z-buffered against the whole source) is under PART_MIN_VISIBLE are
    listed but not scored; views where the source part covers < PART_MIN_PX are skipped."""
    import silfit
    names, layer_of, _ = silfit.part_groups(srcjson, dict(drop=['%d:%s' % tuple(srcjson['parts'][q]) for q in sp]))
    keep = [i for i, pc in enumerate(pieces) if pc not in sp]
    tl = [layer_of.get(pieces[i], -1) for i in keep]
    vis = silfit.part_visibility([], [], [], ext) if False else None
    P = srcjson['pos']
    vis = silfit.part_visibility(P, [srcjson['tris'][i]['v'] for i in keep], tl, ext)
    tpiece = [t.get('piece', t.get('part', -1)) for t in rec['tris']]
    V = rec['verts']
    ppu = 2 * VF.NEAR_PPU
    size = (int(2 * ext * ppu) + 2,) * 2
    out = {}
    for li, nm in enumerate(names):
        v = vis.get(li, dict(visible=0.0, mean_px=0))
        stris = [src[i] for i in keep if layer_of.get(pieces[i], -1) == li]
        ttris = [([V[k] for k in t['v']], None, None, 1.0) for t, pc in zip(rec['tris'], tpiece) if layer_of.get(pc, -2) == li]
        ious = []
        if v['visible'] >= PART_MIN_VISIBLE and v['mean_px'] >= PART_MIN_MEAN_PX:
            for p in VF.PITCHES:
                for y in VF.YAWS:
                    ma, _ = VF.render(stris, y, p, ppu, size)
                    if ma.sum() < PART_MIN_PX:
                        continue
                    mb, _ = VF.render(ttris, y, p, ppu, size) if ttris else (np.zeros_like(ma), None)
                    ious.append(VF.iou(ma, mb))
        out[nm] = dict(visible=round(v['visible'], 3), mean_px=round(v['mean_px'], 1), scored=bool(ious),
                       min=round(min(ious), 4) if ious else None, tris=len(ttris), source_tris=len(stris))
    scored = [(d['min'], n) for n, d in out.items() if d['scored']]
    worst = min(scored) if scored else (None, None)
    return out, worst


def part_gate(parts, tier, cin):
    """A scored part passes at the tier's part goal, or (where the accepted CINEMATIC itself
    is below that goal) at the CINEMATIC part's IoU - 0.02. Returns (pass, worst margin, name)."""
    worst = (9.0, None)
    for n, d in parts.items():
        if not d['scored']:
            continue
        goal = PART_GOAL[tier]
        c = cin.get(n) if cin else None
        if tier != 'cinematic' and c and c.get('scored') and c['min'] is not None:
            goal = min(goal, c['min'] - PART_RELAX[tier])
        d['goal'] = round(goal, 4)
        worst = min(worst, (d['min'] - goal, n))
    return worst[0] >= 0 if worst[1] else True, (round(worst[0], 4) if worst[1] else None), worst[1]


def run(key, sheet=True):
    mk = MESH_OF.get(key, key)
    src_all, imgs, pieces, srcjson = source(mk, pieces=True)
    src = src_all
    ext = ext_of(src)
    sz = lambda ppu: (int(2 * ext * ppu) + 2, int(2 * ext * ppu) + 2)
    tex = dict(imgs)
    meshes = {}
    res = dict(key=key, mesh=mk, palette=PALETTE[key], source_triangles=len(src), tiers={})
    for tier in TIERS:
        if tier != 'cinematic' and not (OUT / ('%s_%s.json' % (mk, tier))).is_file():
            continue
        rec, atlas = tier_rec(mk, tier)
        tex.update(pages_of(atlas, PALETTE[key], tier))
        # tiers with sprite parts (tyres): the mesh is scored against the source without them;
        # the sheets draw the source tyre geometry in their place (what the tyre sprites show)
        sp = {q['piece'] for q in rec.get('sprite_parts', [])}
        src_t = [t for t, pc in zip(src_all, pieces) if pc not in sp]
        meshes[tier] = gba(rec, tier) + [t for t, pc in zip(src_all, pieces) if pc in sp]
        mesh_only = gba(rec, tier)
        near = VF.score(src_t, mesh_only, VF.NEAR_PPU, sz(VF.NEAR_PPU))
        x2 = VF.score(src_t, mesh_only, 2 * VF.NEAR_PPU, sz(2 * VF.NEAR_PPU))
        parts, (pw, pn) = part_scores(srcjson, src_all, pieces, rec, sp, ext)
        pok, pmargin, pmn = part_gate(parts, tier, res['tiers'].get('cinematic', {}).get('parts'))
        dis = disfigurement(srcjson, src_all, pieces, rec, sp, parts, ext, res['tiers'].get('cinematic', {}).get('disfigurement'))
        res['tiers'][tier] = dict(triangles=len(rec['tris']), vertices=len(rec['verts']), pages=rec.get('pages', 1),
                                  near_min=near['min'], near_mean=near['mean'], worst=near['worst'],
                                  x2_min=x2['min'], x2_mean=x2['mean'], goal=GOAL[tier],
                                  part_worst=pw, part_worst_name=pn, part_goal=PART_GOAL[tier], parts=parts,
                                  part_pass=pok, part_margin=pmargin, part_margin_name=pmn, disfigurement=dis,
                                  sprite_parts=sorted(sp),
                                  passed=near['min'] >= GOAL[tier] and (pok or tier == 'cinematic') and (dis['ok'] or tier in ('cinematic', 'high')),
                                  views=near['views'])
    FID.mkdir(parents=True, exist_ok=True)
    (FID / ('%s.json' % key)).write_text(json.dumps(res, indent=1))
    if sheet:
        make_sheet(key, src, meshes, tex, ext, res)
    print('%-10s src %3d | ' % (key, len(src)) + ' | '.join(
        '%s %3d tris %d pg IoU %.3f part %s %s%s' % (t, r['triangles'], r['pages'], r['near_min'],
                                                     ('%.3f' % r['part_worst']) if r['part_worst'] is not None else '-',
                                                     r['part_worst_name'], '' if r['passed'] else ' FAIL')
        for t, r in res['tiers'].items()), flush=True)
    return res


def textured(tris, yaw, pitch, ppu, S, tex, bg=40):
    m, c = VF.render(tris, yaw, pitch, ppu, S, tex)
    return np.where(m[..., None], np.clip(c, 0, 255), bg).astype(np.uint8), m


def make_sheet(key, src, meshes, tex, ext, res):
    """4 views (rows) x source | CINEMATIC | HIGH | MEDIUM textured at 4x near, then
    each tier's silhouette difference against the source at the near size (x4 nearest)."""
    big = 4 * VF.NEAR_PPU
    S = (int(2 * ext * big) + 2, int(2 * ext * big) + 2)
    W, H = S
    views = [(math.radians(35), VF.PITCHES[1]), (math.radians(145), VF.PITCHES[1]),
             (math.radians(270), VF.PITCHES[0]), (math.radians(0), VF.PITCHES[2])]
    TL = [t for t in TIERS if t in meshes]
    cols = 1 + 2 * len(TL)
    head = 40 + 13 * len(TL) + 30
    sheet = Image.new('RGB', (cols * (W + 6) + 4, head + len(views) * (H + 6)), (24, 24, 32))
    dr = ImageDraw.Draw(sheet)
    near = VF.NEAR_PPU
    Sn = (int(2 * ext * near) + 2, int(2 * ext * near) + 2)
    for vi, (yaw, pitch) in enumerate(views):
        y = head + vi * (H + 6)
        img, _ = textured(src, yaw, pitch, big, S, tex)
        sheet.paste(Image.fromarray(img), (4, y))
        for ci, tier in enumerate(TL):
            img, _ = textured(meshes[tier], yaw, pitch, big, S, tex)
            sheet.paste(Image.fromarray(img), (4 + (ci + 1) * (W + 6), y))
        ms, _ = VF.render(src, yaw, pitch, near, Sn)
        for ci, tier in enumerate(TL):
            mt, _ = VF.render(meshes[tier], yaw, pitch, near, Sn)
            d = np.zeros(Sn[::-1] + (3,), dtype=np.uint8)
            d[ms & mt] = (150, 150, 150)
            d[ms & ~mt] = (230, 40, 40)
            d[~ms & mt] = (40, 120, 255)
            im = Image.fromarray(d).resize((Sn[0] * 4, Sn[1] * 4), Image.NEAREST).crop((0, 0, W, H))
            sheet.paste(im, (4 + (ci + 1 + len(TL)) * (W + 6), y))
    t = res['tiers']
    dr.text((4, 2), '%s (mesh %s, palette %s): source super-low LOD %d tris' % (key, res['mesh'], res['palette'], res['source_triangles']),
            fill=(255, 255, 255))
    for i, tier in enumerate(TL):
        r = t[tier]
        dis = r.get('disfigurement', {})
        dr.text((4, 16 + 13 * i), '%-9s %3d tris %d pages  near IoU min %.3f (goal %.2f)  2x %.3f  worst part %s %s (margin %s)  disfigurement %s  -> %s' % (
            'LOW-MESH' if tier == 'low' else tier.upper(), r['triangles'], r['pages'], r['near_min'], r['goal'], r['x2_min'],
            r.get('part_margin_name') or '-', ('%.3f' % r['parts'][r['part_margin_name']]['min']) if r.get('part_margin_name') else '',
            ('%+.3f' % r['part_margin']) if r.get('part_margin') is not None else '-',
            'ok' if dis.get('ok') else ','.join(k for k, v in dis.items() if isinstance(v, dict) and not v['ok']),
            'pass' if r['passed'] else 'FAIL'), fill=(255, 255, 255) if r['passed'] else (255, 120, 120))
    y0 = 20 + 13 * len(TL)
    dr.text((4, y0), 'columns: source (full-res base maps) | %s (atlas quantised to the map palette, GBA light levels), 4x near size' % (
        ' | '.join('LOW-MESH' if x == 'low' else x.upper() for x in TL)), fill=(200, 200, 200))
    dr.text((4, y0 + 14), 'then silhouette difference at the near size (x4), same order: red source only, blue tier only', fill=(200, 200, 200))
    sheet.save(FID / ('%s.png' % key))


def contact_sheet(keys=ALL):
    """fidelity/all_tiers.png: every vehicle (rows) in source | CINEMATIC | HIGH | MEDIUM at 2x
    the near size, two views (3/4 front, 3/4 rear), shown x2 nearest for legibility."""
    ppu = 2 * VF.NEAR_PPU
    cells = []
    for key in keys:
        mk = MESH_OF.get(key, key)
        src, imgs, pieces, _ = source(mk, pieces=True)
        tex = dict(imgs)
        ms = {'source': src}
        for tier in [t for t in TIERS if t == 'cinematic' or (OUT / ('%s_%s.json' % (mk, t))).is_file()]:
            rec, atlas = tier_rec(mk, tier)
            tex.update(pages_of(atlas, PALETTE[key], tier))
            sp = {q['piece'] for q in rec.get('sprite_parts', [])}      # tyre sprite parts: shown as the source tyres
            ms[tier] = gba(rec, tier) + [t for t, pc in zip(src, pieces) if pc in sp]
        ext = ext_of(src)
        S = (int(2 * ext * ppu) + 2, int(2 * ext * ppu) + 2)
        r = json.loads((FID / ('%s.json' % key)).read_text())
        row = []
        for col in ('source',) + tuple(t for t in TIERS if t in ms):
            pair = [textured(ms[col], yaw, VF.PITCHES[1], ppu, S, tex, bg=48)[0]
                    for yaw in (math.radians(35), math.radians(215))]
            label = ('source %d' % len(src)) if col == 'source' else '%s %d  IoU %.3f%s' % (
                ('CINEMATIC+' if col == 'cinematic' and (OUT / ('%s_cinematic.json' % mk)).is_file() else ('LOW-MESH' if col == 'low' else col.upper())),
                r['tiers'][col]['triangles'], r['tiers'][col]['near_min'], ' +tyre sprites' if r['tiers'][col].get('sprite_parts') else '')
            row.append((np.concatenate(pair, axis=1), label))
        cells.append((key, row))
    cw = max(c[0].shape[1] for _, row in cells for c in row) * 2
    rh = [max(c[0].shape[0] for c in row) * 2 + 18 for _, row in cells]
    sheet = Image.new('RGB', (110 + max(len(r) for _, r in cells) * (cw + 6), sum(rh) + 24), (20, 20, 26))
    dr = ImageDraw.Draw(sheet)
    dr.text((4, 4), 'Vehicle tiers at 2x near size (shown x2): source | CINEMATIC+ | HIGH | MEDIUM | LOW-MESH (optional); 3/4 front + 3/4 rear, map palette; LOW ships as sprites', fill=(255, 255, 255))
    y = 24
    for (key, row), h in zip(cells, rh):
        dr.text((4, y + h // 2 - 6), key, fill=(255, 255, 255))
        for ci, (img, label) in enumerate(row):
            im = Image.fromarray(img)
            im = im.resize((im.width * 2, im.height * 2), Image.NEAREST)
            x = 110 + ci * (cw + 6)
            sheet.paste(im, (x, y + 16))
            dr.text((x, y + 2), label, fill=(220, 220, 220))
        y += h
    sheet.save(FID / 'all_tiers.png')
    print('wrote', FID / 'all_tiers.png', sheet.size)


if __name__ == '__main__':
    args = sys.argv[1:]
    if args[:1] == ['--sheet']:
        contact_sheet(args[1:] or ALL)
        sys.exit(0)
    nosheet = '--nosheet' in args
    keys = [a for a in args if not a.startswith('--')] or ALL
    summ_p = FID / 'summary.json'
    summ = json.loads(summ_p.read_text()) if summ_p.is_file() else {}
    for k in keys:
        r = run(k, sheet=not nosheet)
        summ[k] = {t: {kk: v for kk, v in d.items() if kk != 'views'} for t, d in r['tiers'].items()}
    FID.mkdir(parents=True, exist_ok=True)
    summ_p.write_text(json.dumps(summ, indent=1))
