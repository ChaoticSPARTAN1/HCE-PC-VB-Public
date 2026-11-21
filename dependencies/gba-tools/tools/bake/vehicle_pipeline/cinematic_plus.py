"""CINEMATIC+: the round-3 CINEMATIC decimation (bake_vehicles.make, imported read-only)
re-run with a higher triangle floor for each visible part whose own silhouette in the
CINEMATIC is below 0.90 (fidelity.part_scores: 2x size, gated parts only). A weak part's
pieces get budgets raised step by step, up to their source count, until the part reaches
0.92, as long as the whole vehicle grows by at most MAX_EXTRA (15 %). Everything else is
the round-3 bake: same strict-UV quadric decimation, same pages and atlas.

    python -B scripts/cinematic_plus.py <type> [...]

Writes out/<type>_cinematic.json (+ _far.json, a copy of the round-3 far LOD) and
work/cinematic_plus/<type>.json (per-part before / after, budgets). The HIGH / MEDIUM part
gates then use these values (fidelity.py reads out/<type>_cinematic.json when present).
"""
import json
import os
import shutil
import sys
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
from pipeline_config import WORK as ROOT
sys.path.insert(0, str(HERE))
import fidelity as F  # noqa: E402
import silfit  # noqa: E402
from cinematic_wraith import bv_source  # noqa: E402

BV = F.VF.BV
WEAK, LIFT, MAX_EXTRA = 0.90, 0.92, 0.15


def make_with(src, key, target, overrides):
    """bake_vehicles.make with per-piece budgets: the decimator is wrapped so that a piece in
    `overrides` gets that budget instead of its proportional share."""
    orig = BV.decimate

    def dec(pos, part, tris, budget, strict_uv=True):
        pc = part[tris[0][0]] if tris else -1
        return orig(pos, part, tris, overrides.get(pc, budget), strict_uv)
    BV.decimate = dec
    try:
        rec, pages = BV.make(src, key, target, strict_uv=True)
    finally:
        BV.decimate = orig
    return rec, pages


def piece_budget(src, target, pc):
    n = sum(1 for t in src['tris'] if src['part'][t[0]] == pc)
    return n, max(min(n, 4), min(n, int(round(target * n / len(src['tris'])))))


def run(key):
    srcjson = json.loads((F.SRC / ('%s.json' % key)).read_text())
    src = bv_source(srcjson)
    src_all, imgs, pieces, _ = F.source(key, pieces=True)
    ext = F.ext_of(src_all)
    cin = json.loads((F.CIN / ('%s.json' % key)).read_text())
    target = (cin.get('tuned') or {}).get('near')
    if target is None:
        from pipeline_config import BAKED
        tj = BAKED / 'vehicles' / 'targets.json'
        target = json.loads(tj.read_text())[key][0]
    base_rec, _ = make_with(src, key, target, {})
    base = BV.finish(base_rec, src, key)
    before, _ = F.part_scores(srcjson, src_all, pieces, base, set(), ext)
    names, layer_of, _ = silfit.part_groups(srcjson, {})
    weak = [n for n, d in before.items() if d['scored'] and d['min'] < WEAK]
    overrides = {}
    limit = int(len(base['tris']) * (1 + MAX_EXTRA))
    log = []
    rec = base
    after = before
    for n in sorted(weak, key=lambda n: before[n]['min']):
        pcs = [pc for pc, li in layer_of.items() if names[li] == n]
        lifted = False
        for frac in (0.1, 0.2, 0.3, 0.45, 0.6, 0.8, 1.0):
            trial = dict(overrides)
            for pc in pcs:
                tot, b = piece_budget(src, target, pc)
                trial[pc] = max(trial.get(pc, b), b + int(round((tot - b) * frac)))
            r, _ = make_with(src, key, target, trial)
            r = BV.finish(r, src, key)
            if len(r['tris']) > limit:
                log.append('%s: %d tris at %.0f%% of the missing source tris would exceed +%.0f%%' % (n, len(r['tris']), frac * 100, MAX_EXTRA * 100))
                break
            sc, _ = F.part_scores(srcjson, src_all, pieces, r, set(), ext)
            overrides, rec, after = trial, r, sc
            if sc[n]['min'] >= LIFT:
                lifted = True
                break
        log.append('%s: %.3f -> %.3f (%s)' % (n, before[n]['min'], after[n]['min'], 'lifted' if lifted else 'not lifted'))
    rec['pages'] = cin.get('pages', 1)
    rec['tier'] = 'cinematic+'
    rec['cinematic_plus'] = dict(target=target, piece_budgets={str(k): v for k, v in overrides.items()},
                                 base_triangles=len(base['tris']), triangles=len(rec['tris']))
    F.OUT.mkdir(parents=True, exist_ok=True)
    (F.OUT / ('%s_cinematic.json' % key)).write_text(json.dumps(rec, indent=1))
    shutil.copy2(F.CIN / ('%s_far.json' % key), F.OUT / ('%s_cinematic_far.json' % key))
    od = ROOT / 'work' / 'cinematic_plus'
    od.mkdir(parents=True, exist_ok=True)
    rep = dict(key=key, base_triangles=len(base['tris']), triangles=len(rec['tris']),
               extra=round(len(rec['tris']) / len(base['tris']) - 1, 4), weak=weak, log=log,
               parts={n: dict(before=before[n]['min'], after=after[n]['min'], visible=before[n]['visible'],
                              mean_px=before[n]['mean_px']) for n in before if before[n]['scored']})
    (od / ('%s.json' % key)).write_text(json.dumps(rep, indent=1))
    print(key, '%d -> %d tris (+%.1f%%)' % (len(base['tris']), len(rec['tris']), 100 * rep['extra']), '; '.join(log) or 'no weak part')


if __name__ == '__main__':
    for k in sys.argv[1:]:
        run(k)
