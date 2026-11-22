"""Compare an extracted map package with the SNES lane's private intermediates (read-only).

    python -B tools/extract/verify_snes.py [beavercreek]

Checks that assets-local/maps/<map>/ reproduces what tools/cook_battle_creek.py
consumes today: render mesh (vertex/triangle/material counts, positions, uvs,
light, triangle order), collision tables (exact rows), spawns, and pickup
placements/respawn periods. Exits non-zero on any mismatch. Only runs where the
SNES lane's private folder exists (a developer check, not an installer step).
Set HCE_GBA_SNES_INTERMEDIATES to the source directory.
"""
import json
import math
import os
import struct
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.dont_write_bytecode = True
import extract_map  # noqa: E402

SNES = Path(os.environ.get('HCE_GBA_SNES_INTERMEDIATES') or HERE.parents[1] / 'assets-local/inputs/snes')
PICKUPS = SNES / 'claude-features-v25' / 'pickups-v25-data' / 'data.json'


def close(a, b, eps=1e-5):
    return all(abs(x - y) <= eps * max(1.0, abs(y)) for x, y in zip(a, b))


def main(name='beavercreek'):
    src = SNES / name if name == 'beavercreek' else SNES / 'maps' / name / 'source'
    pkg = extract_map.OUT_ROOT / name
    fails = []
    report = {}

    # render mesh: SNES HFXMESH1 is (x, z, y, nx, nz, ny, u, v, r, g, b)
    b = (src / 'render-mesh.bin').read_bytes()
    nv, nt, nm = struct.unpack_from('<3I', b, 8)
    sv = [struct.unpack_from('<11f', b, 20 + i * 44) for i in range(nv)]
    st = [struct.unpack_from('<4I', b, 20 + nv * 44 + i * 16) for i in range(nt)]
    verts, tris, mm = extract_map.read_mesh(pkg / 'render_mesh.bin')
    report['render'] = dict(snes=[nv, nt, nm], package=[len(verts), len(tris), mm])
    if (nv, nt, nm) != (len(verts), len(tris), mm):
        fails.append('render counts differ')
    else:
        bad = 0
        for s, v in zip(sv, verts):
            mine = (v[0], v[2], v[1], v[3], v[5], v[4], v[6], v[7], v[10], v[11], v[12])
            if not close(s, mine):
                bad += 1
        if bad:
            fails.append('%d render vertices differ' % bad)
        if [tuple(t) for t in st] != [tuple(t) for t in tris]:
            fails.append('render triangles differ')
        report['render_vertex_mismatches'] = bad

    # collision tables: exact rows (floats compared with tolerance)
    tp = src / 'collision' / 'tables.json'
    t = json.loads(tp.read_text()) if tp.is_file() else None
    col = json.loads((pkg / 'collision.json').read_text())
    if t is None:
        report['collision'] = 'no SNES collision tables for this map; package has %d surfaces' % len(col['surfaces'])
    for key in () if t is None else ('nodes', 'planes', 'leaves', 'references', 'nodes2d', 'surfaces', 'edges', 'vertices'):
        a, m = t.get(key, []), col[key]
        ok = len(a) == len(m) and all(close(x, y) for x, y in zip(a, m))
        report['collision_' + key] = [len(a), len(m), ok]
        if not ok:
            fails.append('collision %s differ' % key)

    # spawns: SNES position is (x, z, y)
    s = json.loads((src / 'spawns.json').read_text())
    mine = json.loads((pkg / 'spawns.json').read_text())
    ok = len(s) == len(mine) and all(
        close(a['position'], [m['position'][0], m['position'][2], m['position'][1]]) and
        abs(a['facing'] - m['facing']) < 1e-6 and a['team'] == m['team'] for a, m in zip(s, mine))
    report['spawns'] = [len(s), len(mine), ok]
    if not ok:
        fails.append('spawns differ')

    # pickups: SNES placements are 128 per unit (x, z(up), y) with period_ticks
    if name == 'beavercreek' and PICKUPS.is_file():
        pk = json.loads(PICKUPS.read_text())['placements']
        items = json.loads((pkg / 'items.json').read_text())['equipment']
        by_index = {i['index']: i for i in items}
        bad = []
        for p in pk:
            m = by_index.get(p['source_index'])
            names = [it['item'] for it in m['items']] if m else []
            pos = m and [round(m["position"][0] * 128), round(m["position"][2] * 128), round(m["position"][1] * 128)]
            if not m or p['item'] not in names or pos != [p['x'], p['y'], p['z']] or m['period_ticks'] != p['period_ticks']:
                bad.append(dict(snes=p, package=m and dict(position=pos, items=names, period=m['period_ticks'])))
        report['pickups'] = dict(snes=len(pk), package_equipment=len(items), mismatches=len(bad))
        if bad:
            fails.append('%d pickups differ' % len(bad))
            report['pickup_mismatch_sample'] = bad[:3]

    meta = json.loads((pkg / 'map.json').read_text())
    report['bounds'] = meta['render_bounds']
    print(json.dumps(report, indent=1))
    print('FAIL: ' + '; '.join(fails) if fails else 'OK: %s package matches the SNES intermediates' % name)
    return 1 if fails else 0


if __name__ == '__main__':
    sys.exit(main(*sys.argv[1:]))
