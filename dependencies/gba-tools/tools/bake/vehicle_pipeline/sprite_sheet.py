"""Assemble the far-distance sprite sheets from the Blender cell renders (sprites_bpy.py),
check each cell's silhouette against the CINEMATIC mesh, and write the lookup tables.

    python -B scripts/sprite_sheet.py <type> [...]

Per cell: the SUPER x render is box-filtered to the cell size; a pixel is opaque when at
least half of it is covered (GBA sprites have 1-bit transparency); its colour is the mean of
the covered sub-pixels (true colour; 4 bpp per-sheet palettes are made at cook time).

ROM savings:
  * mirror symmetry: when the horizontal flip of the cell at 360 - y passes the silhouette goal
    against the mesh at yaw y for every y in (180, 360) (mean colour difference <= 12), only yaws
    0..180 are stored; the rest are drawn flipped (roll -r);
  * turret types (Scorpion, Shade): the upright main set is hull-only cells plus turret-only
    cells (yaw relative to the turret) composited at the pivot, instead of hull x turret
    combinations; the composite is checked against the mesh with the turret turned.

Outputs (sprites/):
  <type>_far.png      48 px cells       <type>_far24.png    24 px cells
  <type>_far.json     cells (part, orientation, anchor, turret_anchor, seats, IoU), mirror and
                      composite checks, ROM bytes, and the orientation -> nearest cell tables
review/<type>_sprites.png  a review sheet
"""
import json
import math
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import silfit  # noqa: E402

from pipeline_config import WORK as ROOT
SPR = ROOT / 'sprites'
GOAL = 0.90
COLS = 16


def basis(yaw, pitch, roll):
    y, p, r = math.radians(yaw), math.radians(pitch), math.radians(roll)
    d = np.array([math.sin(y) * math.cos(p), math.sin(p), math.cos(y) * math.cos(p)])
    right = np.array([math.cos(y), 0.0, -math.sin(y)])
    up = np.cross(d, right)
    cr, sr = math.cos(r), math.sin(r)
    return cr * right + sr * up, -sr * right + cr * up, d


def turret_pose(rec, ty):
    V = np.array(rec['verts'], dtype=np.float64)
    if not ty:
        return V
    n = len(V)
    g = np.array([0] * (n - rec['turret_vertices']) + [1] * rec['turret_vertices'])
    piv = np.array(rec['pivot'])
    a = math.radians(ty)
    ca, sa = math.cos(a), math.sin(a)
    q = V - piv
    rot = np.stack([q[:, 0] * ca + q[:, 2] * sa, q[:, 1], -q[:, 0] * sa + q[:, 2] * ca], -1) + piv
    V[g == 1] = rot[g == 1]
    return V


def mesh_mask(V, tris, c, radius, size, centre):
    r, u, _ = basis(c['yaw'], c['pitch'], c['roll'])
    V = V - centre
    ppu = size / (2 * radius)
    sx = V @ r * ppu + size / 2
    sy = size / 2 - V @ u * ppu
    m = np.zeros((size, size), dtype=bool)
    for t in tris:
        cv = silfit.cover(sx[t], sy[t], size, size)
        if cv is not None:
            y0, x0, blk = cv
            m[y0:y0 + blk.shape[0], x0:x0 + blk.shape[1]] |= blk
    return m


def project_mask(V, tris, c, radius, size, k, centre):
    """Independent reference: numpy pixel-centre raster at k x, reduced by the 50 % rule."""
    return mesh_mask(V, tris, c, radius, size * k, centre).reshape(size, k, size, k).mean(axis=(1, 3)) >= 0.5


def downsample(img, size, k):
    a = np.asarray(img.convert('RGBA'), dtype=np.float32) / 255.0
    a = a.reshape(size, k, size, k, 4)
    al = a[..., 3]
    cov = al.mean(axis=(1, 3))
    rgb = (a[..., :3] * al[..., None]).sum(axis=(1, 3)) / np.maximum(al.sum(axis=(1, 3)), 1e-6)[..., None]
    opaque = cov >= 0.5
    out = np.zeros((size, size, 4), dtype=np.uint8)
    out[..., :3] = np.clip(np.round(rgb * 255), 0, 255).astype(np.uint8)
    out[..., 3] = np.where(opaque, 255, 0)
    out[~opaque, :3] = 0
    return out, opaque


def rel_frame(yaw, pitch, roll):
    r, u, d = basis(yaw, pitch, roll)
    return np.stack([r, u, d], 0)


def lookup(cands):
    """Nearest cell (smallest rotation angle between camera frames) on a grid of
    yaw 0..348.75 step 11.25 (32), pitch -90..90 step 15 (13), roll -165..180 step 15 (24).
    cands: [(cell index, flip, yaw, pitch, roll)] (flip 1: the cell drawn mirrored).
    table[yaw_i][pitch_i][roll_i] = cell index * 2 + flip."""
    F = np.stack([rel_frame(y, p, r) for _, _, y, p, r in cands])
    code = np.array([i * 2 + f for i, f, _, _, _ in cands])
    yaws = [i * 11.25 for i in range(32)]
    pitches = [-90 + 15 * i for i in range(13)]
    rolls = [-165 + 15 * i for i in range(24)]
    table = []
    for y in yaws:
        row = []
        for p in pitches:
            col = []
            for r in rolls:
                tr = np.einsum('nij,ij->n', F, rel_frame(y, p, r))     # trace = 1 + 2 cos(angle)
                col.append(int(code[int(np.argmax(tr))]))
            row.append(col)
        table.append(row)
    return dict(yaw=yaws, pitch=pitches, roll=rolls, table=table)


def seat_list(seats, part, ctr, r, u, d, ppu, size):
    st = []
    for m in seats:
        if (part == 'turret') != (m['group'] == 1) and part != 'full':
            continue                                   # hull cells: hull seats; turret cells: turret seats
        p = np.array(m['pos']) - ctr
        st.append(dict(name=m['name'], x=round(float(p @ r * ppu + size / 2), 2),
                       y=round(float(size / 2 - p @ u * ppu), 2), depth=round(float(p @ d), 4)))
    return st


def build(key):
    wd = ROOT / 'work' / 'sprites' / key
    meta = json.loads((wd / 'cells.json').read_text())
    plus = ROOT / 'out' / ('%s_cinematic.json' % key)
    rec = json.loads((plus if plus.is_file() else ROOT / 'work' / 'cinematic' / ('%s.json' % key)).read_text())
    src = json.loads((ROOT / 'work' / 'src' / ('%s.json' % key)).read_text())
    seats = [m for m in src.get('markers', []) if m['seat']]
    seen = set()
    seats = [m for m in seats if not (m['name'] in seen or seen.add(m['name']))]
    tris_all = [t['v'] for t in rec['tris']]
    tris_hull = [t['v'] for t in rec['tris'] if t['group'] == 0]
    tris_tur = [t['v'] for t in rec['tris'] if t['group'] == 1]
    cells = meta['cells']
    radius = meta['radius']
    centre = np.array(meta['centre'])
    pivot = np.array(rec['pivot'])
    k = meta['super']
    V0 = np.array(rec['verts'], dtype=np.float64)
    px_of, op_of, iou_of = {}, {}, {}
    for c in cells:
        px, opaque = downsample(Image.open(wd / c['frame_file']), c['size'], k)
        tr = tris_hull if c['part'] == 'hull' else tris_tur if c['part'] == 'turret' else tris_all
        ref = project_mask(V0, tr, c, radius * c['size'] / c.get('scale_size', c['size']), c['size'], k,
                           pivot if c['part'] == 'turret' else centre)
        un = (ref | opaque).sum()
        iou_of[c['index']] = 1.0 if un == 0 else float((ref & opaque).sum()) / float(un)
        px_of[c['index']], op_of[c['index']] = px, opaque
    by = {(c['size'], c['part'], c['yaw'], c['pitch'], c['roll']): c for c in cells}
    for c in cells:
        c.setdefault('scale_size', c['size'])
    # mirror check: every cell at yaw y in (180, 360) would be replaced by the horizontal flip
    # of the cell at 360 - y (roll -r); the replacement must pass the silhouette goal against
    # the dropped cell's own mesh reference, and match its colours
    sym_iou, sym_diff = {}, {}
    for c in cells:
        if not (180 < c['yaw'] < 360):
            continue
        r2 = -c['roll'] if c['roll'] not in (0, 180) else c['roll']
        m = by[(c['size'], c['part'], 360 - c['yaw'], c['pitch'], r2)]
        tr = tris_hull if c['part'] == 'hull' else tris_tur if c['part'] == 'turret' else tris_all
        ref = project_mask(V0, tr, c, radius * c['size'] / c.get('scale_size', c['size']), c['size'], k,
                           pivot if c['part'] == 'turret' else centre)
        b = op_of[m['index']][:, ::-1]
        sym_iou.setdefault(c['part'], []).append(float((ref & b).sum()) / max(1, float((ref | b).sum())))
        both = op_of[c['index']] & b
        if both.any():
            pa = px_of[c['index']][..., :3].astype(np.float32)
            pb = px_of[m['index']][:, ::-1, :3].astype(np.float32)
            sym_diff.setdefault(c['part'], []).append(float(np.abs(pa[both] - pb[both]).mean()))
    # decided per part (full / hull / turret)
    mirror_of = {pt: bool(v) and min(v) >= GOAL and float(np.mean(sym_diff.get(pt, [0]))) <= 12.0 for pt, v in sym_iou.items()}
    mirror = any(mirror_of.values())
    keep = [c for c in cells if not (mirror_of.get(c['part']) and 180 < c['yaw'] < 360)]
    SPR.mkdir(parents=True, exist_ok=True)
    out = dict(key=key, source='CINEMATIC mesh (%s) + its atlas %s' % ('out/%s_cinematic.json, CINEMATIC+' % key if plus.is_file() else 'work/cinematic/%s.json' % key, Path(meta['atlas']).name),
               renderer='Blender %s, orthographic, %dx supersampled, 1-bit alpha at 50%% coverage; true colour (4 bpp per-sheet '
                        'palettes are made at cook time)' % (meta['engine'], k),
               radius=round(radius, 4), centre=meta['centre'], pivot=rec['pivot'],
               anchor=('per cell: pixel of the mesh origin (vehicle-local 0,0,0); "full"/"hull" cells are centred on the '
                       'bounding-box centre, "turret" cells on the turret pivot (cell centre = pivot)'),
               orientation=('cell (yaw, pitch, roll) = the camera in the vehicle frame: d = R_veh^T * (camera - vehicle) '
                            'normalised (engine axes x right, y up, z forward); yaw = atan2(d.x, d.z), pitch = asin(d.y); '
                            'roll = signed angle about d from the cell camera up (cross(d, (cos yaw, 0, -sin yaw))) to '
                            'R_veh^T * camera_up.'),
               mirror=dict(used=mirror, by_part={pt: dict(used=mirror_of[pt], min_silhouette_iou=round(min(v), 4),
                                                          mean_colour_diff=round(float(np.mean(sym_diff.get(pt, [0]))), 2))
                                                 for pt, v in sym_iou.items()},
                           rule=('yaw y in (180, 360) = the cell at 360 - y with roll -r, drawn flipped horizontally '
                                 '(anchor x -> w - anchor x); used when every flipped replacement passes the silhouette '
                                 'goal against the replaced view mesh reference and the mean colour difference is <= 12')),
               composite=None, sheets={}, cells=[], seats=[m['name'] for m in seats])
    by_size = {}
    for c in keep:
        by_size.setdefault(c['size'], []).append(c)
    for size, group in sorted(by_size.items(), reverse=True):
        rows = (len(group) + COLS - 1) // COLS
        sheet = np.zeros((rows * size, COLS * size, 4), dtype=np.uint8)
        name = '%s_far.png' % key if size == 48 else '%s_far%d.png' % (key, size)
        for n, c in enumerate(group):
            ppu = c.get('scale_size', size) / (2 * radius)
            x, y = (n % COLS) * size, (n // COLS) * size
            sheet[y:y + size, x:x + size] = px_of[c['index']]
            r, u, d = basis(c['yaw'], c['pitch'], c['roll'])
            ctr = pivot if c['part'] == 'turret' else centre
            ax, ay = float(-ctr @ r * ppu + size / 2), float(size / 2 + ctr @ u * ppu)
            cd = dict(index=c['index'], sheet=name, x=x, y=y, w=size, h=size, part=c['part'], yaw=c['yaw'], pitch=c['pitch'],
                      roll=c['roll'], set=c['set'], anchor=[round(ax, 2), round(ay, 2)], px_per_wu=round(ppu, 4),
                      iou=round(iou_of[c['index']], 4), opaque_px=int(op_of[c['index']].sum()),
                      seats=seat_list(seats, c['part'], ctr, r, u, d, ppu, size))
            if c['part'] == 'hull':
                pp = pivot - centre
                cd['turret_anchor'] = [round(float(pp @ r * ppu + size / 2), 2), round(float(size / 2 - pp @ u * ppu), 2)]
            out['cells'].append(cd)
        Image.fromarray(sheet, 'RGBA').save(SPR / name)
        out['sheets'][name] = dict(cell=size, cells=len(group), width=COLS * size, height=rows * size,
                                   rom_bytes_8bpp=len(group) * size * size, rom_bytes_4bpp=len(group) * size * size // 2)
    out['cells'].sort(key=lambda c: c['index'])

    def cands(filt):
        res = []
        for c in keep:
            if filt(c):
                res.append((c['index'], 0, c['yaw'], c['pitch'], c['roll']))
                if mirror_of.get(c['part']) and 0 < c['yaw'] < 180:
                    res.append((c['index'], 1, 360 - c['yaw'], c['pitch'], -c['roll'] if c['roll'] not in (0, 180) else c['roll']))
        return res
    out['lookup'] = {'note': ('table[yaw_i][pitch_i][roll_i] -> cell index * 2 + flip; nearest by rotation angle. For the '
                              'turret types the upright cells are "hull" cells: draw the "turret" cell from turret_lookup '
                              'with its centre at the hull cell turret_anchor, on top.'),
                     '48': lookup(cands(lambda c: c['size'] == 48 and c['part'] != 'turret')),
                     '24': lookup(cands(lambda c: c['size'] == 24 and c['part'] != 'turret'))}
    comp_ious = []
    if any(c['part'] == 'turret' for c in cells):
        tl = {}
        for size in (48, 24):
            ent = {}
            for c in keep:
                if c['part'] == 'turret' and c.get('scale_size') == size:
                    ent['%g/%d' % (c['yaw'], c['pitch'])] = c['index'] * 2
                    if mirror_of.get('turret') and 0 < c['yaw'] < 180:
                        ent['%g/%d' % (360 - c['yaw'], c['pitch'])] = c['index'] * 2 + 1
            tl[str(size)] = ent
        out['turret_lookup'] = dict(note=('"<camera yaw - turret yaw, nearest 22.5>/<pitch -12|0|12>" -> turret cell index * 2 + '
                                          'flip; turret yaw = the turret about the pivot, relative to the hull'), **tl)
        tby = {(c['scale_size'], c['yaw'], c['pitch']): c for c in cells if c['part'] == 'turret'}
        for c in cells:
            if c['part'] != 'hull':
                continue
            size = c['size']
            ppu = size / (2 * radius)
            r, u, _ = basis(c['yaw'], c['pitch'], 0)
            pp = pivot - centre
            tx, ty = pp @ r * ppu + size / 2, size / 2 - pp @ u * ppu
            for tau in range(0, 360, 45):
                t = tby.get((size, (c['yaw'] - tau) % 360, c['pitch']))
                if t is None:
                    continue
                comp = op_of[c['index']].copy()
                ts = t['size']
                dx, dy = int(round(tx - ts / 2)), int(round(ty - ts / 2))
                ys, xs = np.nonzero(op_of[t['index']])
                ys, xs = ys + dy, xs + dx
                ok = (ys >= 0) & (ys < size) & (xs >= 0) & (xs < size)
                comp[ys[ok], xs[ok]] = True
                ref = project_mask(turret_pose(rec, tau), tris_all, c, radius, size, k, centre)
                comp_ious.append(float((ref & comp).sum()) / max(1, float((ref | comp).sum())))
        out['composite'] = dict(min_iou=round(min(comp_ious), 4), mean_iou=round(float(np.mean(comp_ious)), 4),
                                checked=len(comp_ious),
                                rule=('hull cell, then the turret cell drawn on top with its centre at the hull cell '
                                      'turret_anchor (rounded to whole pixels); checked for turret yaws 0, 45, ... 315'))
    iv = [iou_of[c['index']] for c in keep] + comp_ious
    out['fidelity'] = dict(goal=GOAL, min=round(min(iv), 4), mean=round(float(np.mean(iv)), 4),
                           below_goal=[dict(index=c['index'], iou=round(iou_of[c['index']], 4)) for c in keep
                                       if iou_of[c['index']] < GOAL][:40],
                           by_size={str(s): dict(min=round(min(iou_of[c['index']] for c in keep if c['size'] == s), 4))
                                    for s in by_size})
    out['rom'] = dict(total_8bpp=sum(s['rom_bytes_8bpp'] for s in out['sheets'].values()),
                      total_4bpp=sum(s['rom_bytes_4bpp'] for s in out['sheets'].values()))
    (SPR / ('%s_far.json' % key)).write_text(json.dumps(out, indent=1))
    review_sheet(key, out)
    print('%s: %d cells kept of %d (mirror %s), IoU min %.3f%s, ROM %d KB at 8bpp / %d KB at 4bpp' % (
        key, len(keep), len(cells), {pt: (v['used'], v['min_silhouette_iou']) for pt, v in out['mirror']['by_part'].items()},
        out['fidelity']['min'], (', composite min %.3f' % out['composite']['min_iou']) if out['composite'] else '',
        out['rom']['total_8bpp'] // 1024, out['rom']['total_4bpp'] // 1024))
    return out


def review_sheet(key, out):
    """review/<key>_sprites.png: the stored cells of each set (x3 nearest)."""
    sheets = {n: Image.open(SPR / n).convert('RGBA') for n in out['sheets']}
    rows = []

    def cell_img(c, scale=3):
        im = sheets[c['sheet']].crop((c['x'], c['y'], c['x'] + c['w'], c['y'] + c['h']))
        bg = Image.new('RGBA', im.size, (48, 48, 56, 255))
        bg.alpha_composite(im)
        return bg.convert('RGB').resize((c['w'] * scale, c['h'] * scale), Image.NEAREST)
    cs_ = out['cells']
    sel = [('48 px %s, pitch %d' % (('hull' if any(c['part'] == 'hull' for c in cs_) else 'full'), p),
            [c for c in cs_ if c['w'] == 48 and c['pitch'] == p and c['roll'] == 0 and c['part'] != 'turret']) for p in (12, 0, -12)]
    sel += [('48 px turret, pitch %d' % p, [c for c in cs_ if c['w'] == 48 and c['pitch'] == p and c['part'] == 'turret']) for p in (12, 0)]
    sel += [('24 px, pitch %d' % p, [c for c in cs_ if c['w'] == 24 and c['pitch'] == p and c['roll'] == 0 and c['part'] != 'turret'])
            for p in (90, 60, 30, -30, -60, -90)]
    for r in sorted({c['roll'] for c in cs_ if c['roll']}):
        sel.append(('24 px, roll %d, pitch 0' % r, [c for c in cs_ if c['w'] == 24 and c['pitch'] == 0 and c['roll'] == r]))
    for label, cs in sel:
        if cs:
            rows.append((label, [cell_img(c) for c in sorted(cs, key=lambda c: c['yaw'])], cs))
    W = 16 * (48 * 3 + 4) + 180
    H = 56 + sum(r[1][0].height + 6 for r in rows)
    sheet = Image.new('RGB', (W, H), (24, 24, 32))
    dr = ImageDraw.Draw(sheet)
    f = out['fidelity']
    dr.text((6, 4), '%s far sprites: %d stored cells, silhouette IoU vs CINEMATIC mesh min %.3f mean %.3f (goal %.2f)%s; ROM %d KB at 4 bpp (%d KB at 8 bpp)' % (
        key, len(cs_), f['min'], f['mean'], f['goal'],
        (', composite hull+turret min %.3f' % out['composite']['min_iou']) if out['composite'] else '',
        out['rom']['total_4bpp'] // 1024, out['rom']['total_8bpp'] // 1024), fill=(255, 255, 255))
    dr.text((6, 20), 'columns: camera yaw (0 = front)%s. True colour, 1-bit alpha, x3 nearest.' % (
        ', mirrored parts store 0..180 (%s)' % ', '.join(pt for pt, v in out['mirror']['by_part'].items() if v['used'])
        if out['mirror']['used'] else ', 0..337.5'), fill=(200, 200, 200))
    y = 40
    for label, ims, cs in rows:
        dr.text((6, y + 4), label, fill=(220, 220, 220))
        dr.text((6, y + 18), 'IoU min %.3f' % min(c['iou'] for c in cs), fill=(160, 160, 160))
        x = 180
        for im in ims:
            sheet.paste(im, (x, y))
            x += im.width + 4
        y += ims[0].height + 6
    (ROOT / 'review').mkdir(parents=True, exist_ok=True)
    sheet.save(ROOT / 'review' / ('%s_sprites.png' % key))


if __name__ == '__main__':
    for k in sys.argv[1:]:
        build(k)
