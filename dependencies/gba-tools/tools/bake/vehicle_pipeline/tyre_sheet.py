"""Assemble the tyre sprite parts (tyre_sprites_bpy.py renders) for one type:

    python -B scripts/tyre_sheet.py <type> [...]

Checks: every cell's silhouette against the spun source tyre (independent numpy raster,
same 4x supersampling and 50 % rule; goal 0.90); the tyre's own mirror symmetry about its
mid-plane (cell at yaw y vs the flip of 360 - y; when every pair passes, yaws 180..360 are
dropped and drawn flipped); and that the left-hand tyres are the mirror image of the
right-hand one (so they use the flipped cells). Outputs sprites/<type>_tyre16.png,
_tyre24.png, _tyre.json (cells, anchor = tyre centre, spin, lookup, the tyre positions
from the source) and review/<type>_tyres.png.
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
import sprite_sheet as SS  # noqa: E402

from pipeline_config import WORK as ROOT
GOAL = 0.90


def tyres(src):
    out = []
    for pi, (g, region) in enumerate(src['parts']):
        if region != 'tire':
            continue
        vs = sorted({i for t in src['tris'] if src['part'][t['v'][0]] == pi for i in t['v']})
        A = np.array([src['pos'][i] for i in vs])
        c = (A.min(0) + A.max(0)) / 2
        out.append(dict(piece=pi, centre=c, verts=A - c, side='right' if c[0] > 0 else 'left'))
    return out


def build(key):
    wd = ROOT / 'work' / 'sprites' / ('%s_tyre' % key)
    meta = json.loads((wd / 'cells.json').read_text())
    src = json.loads((ROOT / 'work' / 'src' / ('%s.json' % key)).read_text())
    pi = meta['piece']
    centre = np.array(meta['centre'])
    ftris = [t for t in src['tris'] if src['part'][t['v'][0]] == pi]
    vs = sorted({i for t in ftris for i in t['v']})
    remap = {o: n for n, o in enumerate(vs)}
    P0 = np.array([src['pos'][o] for o in vs]) - centre
    T = [[remap[i] for i in t['v']] for t in ftris]
    k = meta['super']
    R = meta['radius']
    spins = meta['spins']

    def spun(i):
        a = -i * 2 * math.pi / spins
        ca, sa = math.cos(a), math.sin(a)
        return P0 @ np.array([[1, 0, 0], [0, ca, -sa], [0, sa, ca]]).T
    px_of, op_of, iou_of = {}, {}, {}
    for c in meta['cells']:
        px, op = SS.downsample(Image.open(wd / c['frame_file']), c['size'], k)
        ref = SS.project_mask(spun(c['spin']), T, c, R, c['size'], k, np.zeros(3))
        iou_of[c['index']] = float((ref & op).sum()) / max(1, float((ref | op).sum()))
        px_of[c['index']], op_of[c['index']] = px, op
    by = {(c['size'], c['yaw'], c['pitch'], c['spin']): c for c in meta['cells']}
    # mirror about the tyre's own mid-plane: view at y vs flip of the view at 360 - y; the
    # spin turns the other way in the mirror, so frame s pairs with frame (-s) mod spins
    sym = []
    for c in meta['cells']:
        if 180 < c['yaw'] < 360:
            m = by[(c['size'], 360 - c['yaw'], c['pitch'], (-c['spin']) % spins)]
            ref = SS.project_mask(spun(c['spin']), T, c, R, c['size'], k, np.zeros(3))
            b = op_of[m['index']][:, ::-1]
            sym.append(float((ref & b).sum()) / max(1, float((ref | b).sum())))
    mirror = bool(sym) and min(sym) >= GOAL
    keep = [c for c in meta['cells'] if not (mirror and 180 < c['yaw'] < 360)]
    # left tyres = the mirror image of the right one?
    tl = tyres(src)
    right = [t for t in tl if t['piece'] == pi][0]
    lr = []
    for t in tl:
        if t['side'] == 'left':
            mv = right['verts'] * np.array([-1, 1, 1])
            d = max(float(np.min(np.linalg.norm(t['verts'] - p, axis=1))) for p in mv)
            lr.append(round(d, 4))
    out = dict(key=key, source_piece=pi, source='source tyre piece %d (%s) with its base map %s' % (pi, meta['part'], meta['bases']),
               radius_wu=round(R, 4), anchor='cell centre = the tyre centre',
               orientation=('camera in the vehicle frame as the vehicle sprites (yaw 0 = from the front, pitch + = above); '
                            'spin s = the tyre turned by -s x %g deg about the axle (x), i.e. rolling forward' % (360 / spins)),
               mirror=dict(self_symmetric=mirror, min_iou=round(min(sym), 4) if sym else None,
                           left_is_mirror_of_right_max_vertex_gap_wu=max(lr) if lr else None,
                           rule=('left-hand tyres: the right-hand cells flipped horizontally, at yaw 360 - y and spin -s. '
                                 + ('Yaws 180..360 of a tyre: the flip of 360 - y.' if mirror else ''))),
               tyres=[dict(piece=t['piece'], side=t['side'], centre=[round(float(x), 4) for x in t['centre']]) for t in tl],
               sheets={}, cells=[])
    for size in sorted({c['size'] for c in keep}):
        group = [c for c in keep if c['size'] == size]
        cols = spins
        rows = (len(group) + cols - 1) // cols
        sheet = np.zeros((rows * size, cols * size, 4), dtype=np.uint8)
        name = '%s_tyre%d.png' % (key, size)
        for n, c in enumerate(group):
            x, y = (n % cols) * size, (n // cols) * size
            sheet[y:y + size, x:x + size] = px_of[c['index']]
            out['cells'].append(dict(index=c['index'], sheet=name, x=x, y=y, w=size, h=size, yaw=c['yaw'], pitch=c['pitch'],
                                     spin=c['spin'], anchor=[size / 2, size / 2], px_per_wu=round(size / (2 * R), 4),
                                     iou=round(iou_of[c['index']], 4)))
        Image.fromarray(sheet, 'RGBA').save(SS.SPR / name)
        out['sheets'][name] = dict(cell=size, cells=len(group), rom_bytes_4bpp=len(group) * size * size // 2,
                                   rom_bytes_8bpp=len(group) * size * size)
    out['rom'] = dict(total_4bpp=sum(s['rom_bytes_4bpp'] for s in out['sheets'].values()),
                      total_8bpp=sum(s['rom_bytes_8bpp'] for s in out['sheets'].values()))
    iv = [iou_of[c['index']] for c in keep]
    out['fidelity'] = dict(goal=GOAL, min=round(min(iv), 4), mean=round(float(np.mean(iv)), 4))
    (SS.SPR / ('%s_tyre.json' % key)).write_text(json.dumps(out, indent=1))
    # review: 24 px cells, pitch 0 and 30, all kept yaws (rows) x spins (columns), x4
    cs = [c for c in out['cells'] if c['w'] == 24]
    sheets = {n: Image.open(SS.SPR / n).convert('RGBA') for n in out['sheets']}
    yaws = sorted({c['yaw'] for c in cs})
    W = 220 + spins * (24 * 4 + 4) * 2
    H = 40 + len(yaws) * (24 * 4 + 4)
    rv = Image.new('RGB', (W, H), (24, 24, 32))
    dr = ImageDraw.Draw(rv)
    dr.text((6, 4), '%s tyre sprite part: %d cells, IoU vs source tyre min %.3f, ROM %d KB at 4 bpp; columns: spin 0..%d at pitch 0, then pitch 30' % (
        key, len(out['cells']), out['fidelity']['min'], out['rom']['total_4bpp'] // 1024, spins - 1), fill=(255, 255, 255))
    for yi, yv in enumerate(yaws):
        y = 30 + yi * (24 * 4 + 4)
        dr.text((6, y + 40), 'yaw %g' % yv, fill=(200, 200, 200))
        for pj, p in enumerate((0, 30)):
            for s in range(spins):
                c = [q for q in cs if q['yaw'] == yv and q['pitch'] == p and q['spin'] == s][0]
                im = sheets[c['sheet']].crop((c['x'], c['y'], c['x'] + 24, c['y'] + 24))
                bg = Image.new('RGBA', im.size, (48, 48, 56, 255))
                bg.alpha_composite(im)
                rv.paste(bg.convert('RGB').resize((96, 96), Image.NEAREST), (220 + (pj * spins + s) * 100, y))
    rv.save(ROOT / 'review' / ('%s_tyres.png' % key))
    print('%s tyre: %d cells kept (self-mirror %s, min %.3f), left = mirror(right) gap %s wu, IoU min %.3f, ROM %d KB 4bpp' % (
        key, len(keep), mirror, out['mirror']['min_iou'] or 0, out['mirror']['left_is_mirror_of_right_max_vertex_gap_wu'],
        out['fidelity']['min'], out['rom']['total_4bpp'] // 1024))


if __name__ == '__main__':
    for kk in sys.argv[1:]:
        build(kk)
