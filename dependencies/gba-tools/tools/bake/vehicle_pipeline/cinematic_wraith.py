"""The Wraith's CINEMATIC tier with the round-3 method itself (bake_vehicles.make / finish /
pages_for / lift, imported read-only) on the Wraith source from pc_source.py, the near
budget tuned as vehicle_fidelity.tune does (smallest budget whose every near view reaches
IoU 0.95; far LOD 0.85). Writes work/cinematic/wraith.json, wraith_far.json,
wraith_atlas.png (base maps) and wraith_atlas_refl.png (with the derived reflection term).

    python -B scripts/cinematic_wraith.py
"""
import json
import os
import sys
from pathlib import Path

import numpy as np
from PIL import Image

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
from pipeline_config import WORK as ROOT
from pipeline_config import PROJECT as PROJ
sys.path.insert(0, str(PROJ / 'tools' / 'bake'))
import bake_vehicles as BV  # noqa: E402
import vehicle_fidelity as VF  # noqa: E402

KEY = 'wraith'
NEAR_GOAL, FAR_GOAL = 0.95, 0.85
BUDGETS = (200, 240, 280, 320, 360, 400, 460, 520, 600, 700, 800, 900, 1000)


def bv_source(rec, refl=False):
    sdir = ROOT / 'work' / 'src'
    bases = {b['name']: Image.open(sdir / (b.get('file_refl') if refl and b.get('file_refl') else b['file'])).convert('RGB')
             for b in rec['bases']}
    names = [b['name'] for b in rec['bases']]
    tris = [tuple(t['v']) + tuple(tuple(c) for c in t['uv']) + (names[t['base']],) for t in rec['tris']]
    return dict(cache=rec['cache'], model=rec['model'], pos=[tuple(p) for p in rec['pos']], part=rec['part'],
                parts=[tuple(p) for p in rec['parts']], tris=tris, bases=bases, pivot=tuple(rec['pivot']))


def main():
    rec = json.loads((ROOT / 'work' / 'src' / ('%s.json' % KEY)).read_text())
    src = bv_source(rec)
    stris = [([src['pos'][i] for i in t[:3]], None, None, 1.0) for t in src['tris']]
    ext = float(np.abs(np.array([p for t in stris for p in t[0]])).max()) * 1.15
    sz = lambda ppu: (int(2 * ext * ppu) + 2,) * 2
    n = len(src['tris'])
    found = {}
    for far, ppu, goal in ((False, VF.NEAR_PPU, NEAR_GOAL), (True, VF.FAR_PPU, FAR_GOAL)):
        best = n
        for T in sorted({min(n, b) for b in BUDGETS} | {n}):
            r, _ = BV.make(src, KEY, T, strict_uv=not far)
            sc = VF.score(stris, VF.gba_tris(r), ppu, sz(ppu))
            print(KEY, 'far' if far else 'near', T, '->', len(r['tris']), 'IoU min %.3f' % sc['min'], flush=True)
            if sc['min'] >= goal:
                best = T
                break
        found['far' if far else 'near'] = best
    out = ROOT / 'work' / 'cinematic'
    out.mkdir(parents=True, exist_ok=True)
    near, pages = BV.make(src, KEY, found['near'], strict_uv=True)
    near = BV.finish(near, src, KEY)
    near['pages'] = len(pages)
    near['tuned'] = found
    far, _ = BV.make(src, KEY, found['far'], strict_uv=False)
    far = BV.finish(far, src, KEY, near['flipped'])
    far['pages'] = len(pages)
    (out / ('%s.json' % KEY)).write_text(json.dumps(near, indent=1))
    (out / ('%s_far.json' % KEY)).write_text(json.dumps(far, indent=1))
    for refl, name in ((False, '%s_atlas.png' % KEY), (True, '%s_atlas_refl.png' % KEY)):
        pg, _ = BV.pages_for(bv_source(rec, refl))
        pg = BV.lift(pg)
        at = Image.new('RGB', (BV.PAGE, BV.PAGE * len(pg)))
        for k, p in enumerate(pg):
            at.paste(p, (0, k * BV.PAGE))
        at.save(out / name)
    print('CINEMATIC', KEY, 'near', len(near['tris']), 'far', len(far['tris']), 'pages', len(pages), found)


if __name__ == '__main__':
    main()
