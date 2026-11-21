"""Cook the baked vehicle meshes (tools/bake/bake_vehicles.py) and the vehicle
placements into build/gen/vehicle_data.c/.h for src/vehicle.c.

    python -B tools/cook_vehicles.py <map> [<map> ...]     (the MAPS list, same order as pack_maps.py)

Per vehicle type: Q8 vehicle-local vertices (hull first, then the turret
group), triangles with atlas UVs (Q4 texels of a 64x64 page), a Q7 face normal
and plane distance for backface culling, and a light level. Per map: each
type's atlas quantised to that map's palette (ROM; only types the map places)
and the map's placements, moved by the map's cook offset. Inputs are
retail-derived (assets-local/), outputs stay in build/.
"""
import hashlib
import json
import os
import sys
from pathlib import Path

from PIL import Image
from vehicle_spawn_layout import derive as custom_layout,CUSTOM_ONLY,ENABLED as CUSTOM_MAPS

ROOT = Path(__file__).resolve().parents[1]
BAKED = ROOT / 'assets-local' / 'baked' / os.environ.get('HCE_VEH_SUBDIR', 'vehicles')   # round 3: alternative near-LOD bakes
GEN = ROOT / 'build' / 'gen'
TYPES = ['warthog', 'ghost', 'scorpion', 'banshee', 'rwarthog', 'turret', 'warthog_mp', 'wraith']   # VT_* order (src/vehicle.h)
# wraith: the campaign Wraith (retail PC a50.map; blender-vehicles CINEMATIC+ mesh, reflection-term atlas).
# No MP map places it: preview type only (the harness retypes a placement).
# warthog_mp (vehicles\warthog\mp_warthog, the PC maps') has its own speeds and the Warthog's model;
# ghost_pc is the same vehicles\ghost\ghost_mp tag in the PC cache (only its gun's magazine differs,
# and no vehicle gun here uses a magazine: RESULT3.md).
MESH_OF = {'warthog_mp': 'warthog'}
PLACE_TYPE = {'warthog': 0, 'warthog_mp': 6, 'ghost': 1, 'ghost_pc': 1, 'scorpion': 2, 'banshee': 3, 'rwarthog': 4, 'turret': 5}
VCLASS = [0, 1, 2, 3, 4, 5, 0, 7]   # the variant's vehicle type (vehicle.c vclass): mp_warthog is a Warthog
MAX_SPAWNED = 32           # VEH_MAX in src/vehicle.h: vehicles spawned at once (every placement is in ROM)
# Collision/pathfinding spheres (the vehicles lane's tag extract, retail-derived: assets-local only).
# HCE_VEH_JSON overrides; else assets-local/baked/vehicles/vehicles.json; else the lane's old relative path.
VEHICLES_JSON = Path(os.environ['HCE_VEH_JSON']) if os.environ.get('HCE_VEH_JSON') else (
    ROOT / 'assets-local' / 'baked' / 'vehicles' / 'vehicles.json'
    if (ROOT / 'assets-local' / 'baked' / 'vehicles' / 'vehicles.json').is_file()
    else ROOT.parents[1] / 'vehicles' / 'out' / 'vehicles.json')
SPHERE_KEYS = ['warthog', 'ghost', 'scorpion', 'banshee', 'rwarthog', 'turret', 'warthog_mp', 'wraith']   # vehicles.json keys, VT_* order
# Types missing from vehicles.json: <key>_spheres.json beside the meshes (vehicle-local x right, y up, z forward;
# merge-build2 work/wraith/wraith_spheres.py).
LIGHT_LEVELS = 16


def q8(v):
    return max(-32768, min(32767, int(round(v * 256))))


def _lab(rgb):
    import numpy as np
    c = np.asarray(rgb, dtype=np.float64) / 255.0
    c = np.where(c > 0.04045, ((c + 0.055) / 1.055) ** 2.4, c / 12.92)
    M = np.array([[0.4124, 0.3576, 0.1805], [0.2126, 0.7152, 0.0722], [0.0193, 0.1192, 0.9505]])
    xyz = c @ M.T / np.array([0.95047, 1.0, 1.08883])
    f = np.where(xyz > 0.008856, np.cbrt(xyz), 7.787 * xyz + 16 / 116)
    return np.stack([116 * f[..., 1] - 16, 500 * (f[..., 0] - f[..., 1]), 200 * (f[..., 1] - f[..., 2])], -1)


def quantise_dither(im, pal, first):
    key = hashlib.sha256(im.convert('RGB').tobytes() + json.dumps([pal, first]).encode()).hexdigest()
    cache = GEN / 'vehicle_quant' / (key + '.bin')
    if cache.is_file():
        pixels = cache.read_bytes()
        if len(pixels) == im.width * im.height:
            return pixels
    pixels = quantise_dither_uncached(im, pal, first)
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_bytes(bytes(pixels))
    return pixels


def quantise_dither_uncached(im, pal, first):
    """An atlas (64 x 64n RGB) as indices of the map palette's texture entries: Floyd-Steinberg
    error diffusion, nearest by CIELAB distance. The world palette has no slots for the vehicles'
    key colours (Covenant purple, Scorpion olive): diffusion keeps their hue on average
    (round 3 fidelity check, RESULT3.md)."""
    import numpy as np
    cand = np.array([pal[i][:3] for i in range(first, 256)], dtype=np.float64)
    C = _lab(cand)
    a = np.asarray(im.convert('RGB'), dtype=np.float64).copy()
    H, W, _ = a.shape
    out = []
    cache = {}
    for y in range(H):
        for x in range(W):
            old = np.clip(a[y, x], 0, 255)
            key = tuple((old / 2).astype(int))
            k = cache.get(key)
            if k is None:
                k = cache[key] = int(((_lab(old[None])[0] - C) ** 2).sum(-1).argmin())
            out.append(first + k)
            err = old - cand[k]
            if x + 1 < W: a[y, x + 1] += err * 7 / 16
            if y + 1 < H:
                if x > 0: a[y + 1, x - 1] += err * 3 / 16
                a[y + 1, x] += err * 5 / 16
                if x + 1 < W: a[y + 1, x + 1] += err / 16
    return out


def nearest_table(pal, first):
    cand = [(i, pal[i]) for i in range(first, 256)]
    cache = {}

    def look(rgb):
        r, g, b = rgb
        k = (r >> 2, g >> 2, b >> 2)
        if k not in cache:
            cache[k] = min(cand, key=lambda c: 3 * (c[1][0] - r) ** 2 + 4 * (c[1][1] - g) ** 2 + 2 * (c[1][2] - b) ** 2)[0]
        return cache[k]
    return look


def main():
    maps = sys.argv[1:]
    if not maps:
        sys.exit('usage: cook_vehicles.py <map> ...')
    meshes = [json.loads((BAKED / (MESH_OF.get(t, t) + '.json')).read_text()) for t in TYPES]
    c = ['// Generated by tools/cook_vehicles.py from assets-local/baked/vehicles (retail-derived: local only).',
         '#include "vehicle.h"', '#include "map_table.h"', '']
    def emit(meshes, pre, table, aliases=None):
        aliases = aliases or {}
        for ti, m in enumerate(meshes):
            if TYPES[ti] in MESH_OF or ti in aliases:
                continue
            verts = []
            for v in m['verts']:
                verts += [q8(v[0]), q8(v[1]), q8(v[2])]
            c.append('static const s16 %s%d_verts[%d] = { %s };' % (pre, ti, len(verts), ', '.join(map(str, verts))))
            rows = []
            for t in m['tris']:
                a, b, cc = t['v']
                uv = []
                for u, v in t['uv']:
                    uv += [int(round(u * 16)), int(round(v * 16))]
                n = [max(-127, min(127, int(round(x * 127)))) for x in t['n']]
                p = m['verts'][a]
                d = int(round((n[0] * p[0] + n[1] * p[1] + n[2] * p[2]) * 256 / 127))
                lv = max(1, min(LIGHT_LEVELS - 1, int(round(t['light'] * (LIGHT_LEVELS - 1)))))
                rows.append('{ %d, %d, %d, %d, %d, { %s }, %d, %d, %d, %d, %d }' % (a, b, cc, lv, t.get('page', 0), ', '.join(map(str, uv)), n[0], n[1], n[2], t['group'], d))
            c.append('static const VehTri %s%d_tris[%d] = {\n  %s\n};' % (pre, ti, len(rows), ',\n  '.join(rows)))
        c.append('const VehMesh %s[VEH_TYPES] = {' % table)
        for ti, m in enumerate(meshes):
            nhull = len(m['verts']) - m['turret_vertices']
            si = TYPES.index(MESH_OF.get(TYPES[ti], TYPES[ti]))
            prefix = aliases.get(ti, pre)
            lo, hi = m['bounds']
            rad = max(max(abs(lo[i]), abs(hi[i])) for i in (0, 2))
            c.append('  { %s%d_verts, %s%d_tris, %d, %d, %d, %d, { %d, %d, %d }, %d, %d },   // %s: %s, %d of %d source tris' % (
                prefix, si, prefix, si, len(m['verts']), len(m['tris']), nhull, m.get('pages', 1), q8(m['pivot'][0]), q8(m['pivot'][1]), q8(m['pivot'][2]),
                q8(rad), q8(hi[1]), TYPES[ti], m['model'].replace('\\', '/'), len(m['tris']), m['source_triangles']))
        c.append('};')
    emit(meshes, 'vm', 'veh_mesh')
    emit([json.loads((BAKED / (MESH_OF.get(t, t) + '_far.json')).read_text()) for t in TYPES], 'vf', 'veh_mesh_far')
    certificate = json.loads((BAKED / 'tiers/fidelity.json').read_text())
    tier_actual, tier_models = {}, {}
    for tier in ('high', 'medium'):
        folder = BAKED / 'tiers' / tier
        near = [json.loads((folder / (MESH_OF.get(t, t) + '.json')).read_text()) for t in TYPES]
        far = [json.loads((folder / (MESH_OF.get(t, t) + '_far.json')).read_text()) for t in TYPES]
        for a, b in zip(near, far):
            if any(a[k] != b[k] for k in ('verts', 'tris', 'pivot')):
                raise ValueError('Tier far_of:self contract differs from its near mesh')
        actual, aliases, selected = [], {}, []
        for ti, model in enumerate(near):
            key = MESH_OF.get(TYPES[ti], TYPES[ti])
            receipt = certificate['models'][key][tier]
            if receipt['geometry_sha256'] != hashlib.sha256((folder / (key + '.json')).read_bytes()).hexdigest():
                raise ValueError('%s %s fidelity receipt is stale' % (key, tier))
            # The supplied jeep tiers omit the tyres for a separate sprite
            # pass. Until that pass is supported, keep their complete mesh.
            passed = receipt['near_min'] >= 0.95 and not model.get('sprite_parts')
            level = (1 if tier == 'high' else 2) if passed else (tier_actual['high'][ti] if tier == 'medium' else 0)
            actual.append(level)
            if not passed:
                aliases[ti] = 'vhigh' if level == 1 else 'vm'
                model = tier_models['high'][ti] if level == 1 else meshes[ti]
            selected.append(model)
        tier_actual[tier] = actual; tier_models[tier] = selected
        emit(selected, 'v' + tier, 'veh_mesh_' + tier, aliases)
    c.append('const u8 veh_tier_actual[2][VEH_TYPES] = {%s};' % ','.join('{%s}' % ','.join(map(str, tier_actual[t])) for t in ('high', 'medium')))
    atlas_rows, place_rows, counts, flagged = [], [], [], []
    summary, worst_by = {}, {}
    # Collision tag pathfinding spheres: node-relative centres plus the default-pose
    # node translations (Halo x forward, y left, z up -> x right, y up, z forward), Q8.
    vj = json.loads(VEHICLES_JSON.read_text())['vehicles']
    sph_rows = []
    for ti, key in enumerate(SPHERE_KEYS):
        if key not in vj:
            sj = json.loads((BAKED / (key + '_spheres.json')).read_text())
            rows = ['{ %d, %d, %d, %d }' % (q8(s_['pos'][0]), q8(s_['pos'][1]), q8(s_['pos'][2]), q8(s_['r'])) for s_ in sj['spheres']]
            c.append('static const VehSphere vs%d[%d] = { %s };   // %s' % (ti, len(rows), ', '.join(rows), sj['source'].replace(chr(92), '/')))
            sph_rows.append(len(rows))
            continue
        v = vj[key]
        nodes = v['model_nodes']

        def node_pos(n):
            p = [0.0, 0.0, 0.0]
            while 0 <= n < len(nodes):
                p = [p[k] + nodes[n]['translation'][k] for k in range(3)]
                n = nodes[n]['parent']
            return p
        rows = []
        for s_ in v['collision']['pathfinding_spheres']:
            np_ = node_pos(s_['node'])
            hx, hy, hz = [np_[k] + s_['center'][k] for k in range(3)]
            rows.append('{ %d, %d, %d, %d }' % (q8(-hy), q8(hz), q8(hx), q8(s_['radius'])))
        c.append('static const VehSphere vs%d[%d] = { %s };   // %s' % (ti, len(rows), ', '.join(rows), v['collision']['tag'].replace(chr(92), '/')))
        sph_rows.append(len(rows))
    c.append('const VehSphere *const veh_sph[VEH_TYPES] = { %s };' % ', '.join('vs%d' % i for i in range(len(SPHERE_KEYS))))
    c.append('const u8 veh_nsph[VEH_TYPES] = { %s };' % ', '.join(map(str, sph_rows)))
    for mi, name in enumerate(maps):
        mdir = GEN / 'maps' / name
        pal = json.loads((mdir / 'world_palette.json').read_text())
        meta = json.loads((mdir / 'world_palette_meta.json').read_text())
        stats = json.loads((mdir / 'world_stats.json').read_text())
        off = stats.get('map_offset', [0, 0, 0])
        pf = BAKED / 'placements' / (name + '.json')
        places = json.loads(pf.read_text())['placements'] if pf.is_file() else []
        out = []
        for p in places:
            t = PLACE_TYPE.get(p['vehicle'])
            # Scenario placement flags: only 'not automatic' (bit 0) keeps a placement out (OpenCE
            # objects/object_types.c object_types_place_all -> objects.c object_new_from_scenario;
            # the same in the matching decomp). 'Not on easy / normal / hard' (bits 1-3: Death
            # Island's 42 'on normal') are tested nowhere in either engine tree, so MP places them.
            if t is None or any(n.startswith('automatic') for n in p.get('not_placed', [])):
                continue
            x, y, z = p['gba_q8']
            # team, spawn flags (the variant's vehicle options and the spawn flags decide)
            team = p.get('multiplayer_team_index', 0)
            out.append((x - off[0] * 256, y - off[2] * 256, z - off[1] * 256, p['gba_yaw16'] & 0xFFFF, t,
                        team if team in (0, 1) else 0, p.get('spawn_flags_raw', 0) & 0xFFFF))
        flagged.append(1 if any(o[6] for o in out) else 0)
        for gt in range(4):                    # the most one game type can spawn: custom, 4 per type and team
            allowed = [o for o in out if (o[6] >> (8 + gt)) & 1] if flagged[-1] else out
            per = {}
            for o in allowed:
                per[(o[5], VCLASS[o[4]])] = min(4, per.get((o[5], VCLASS[o[4]]), 0) + 1)
            worst = max(len([o for o in out if (o[6] >> gt) & 1]) if flagged[-1] else len(out),
                        max([len([o for o in allowed if VCLASS[o[4]] == t]) for t in range(6)] or [0]), sum(per.values()))
            worst_by[name] = max(worst_by.get(name, 0), worst)
            assert worst <= MAX_SPAWNED, '%s: %d vehicles could spawn at once (VEH_MAX %d)' % (name, worst, MAX_SPAWNED)
        dropped = 0
        if any(o[6]&CUSTOM_ONLY for o in out):raise ValueError('Source spawn flag collides with custom-only marker: '+name)
        derived,layout=custom_layout(name,out,BAKED,meshes)
        out+=derived
        if len(out)>255:raise ValueError('Vehicle placement index exceeds runtime u8: '+name)
        used = list(range(len(TYPES))) if out else []   # every type: the harness can retype a vehicle (Banshee test on Blood Gulch)
        look = nearest_table(pal, meta.get('tex0', 1))
        ptrs = []
        for t in range(len(TYPES)):
            if t not in used:
                ptrs.append('0')
                continue
            if TYPES[t] in MESH_OF:                    # the same model: the same atlas
                ptrs.append('va_%s_%d' % (name, TYPES.index(MESH_OF[TYPES[t]])))
                continue
            im = Image.open(BAKED / (TYPES[t] + '_atlas.png')).convert('RGB')   # pages stacked vertically
            px = quantise_dither(im, pal, meta.get('tex0', 1))
            c.append('static const u8 va_%s_%d[%d] ALIGN4 = { %s };' % (name, t, len(px), ','.join(map(str, px))))
            ptrs.append('va_%s_%d' % (name, t))
        atlas_rows.append('  { %s },   // %s' % (', '.join(ptrs), name))
        if out:
            c.append('static const VehPlace vp_%s[%d] = { %s };' % (name, len(out), ', '.join(
                '{ %d, %d, %d, %d, %d, %d, 0x%04x }' % o for o in out)))
            place_rows.append('vp_%s' % name)
        else:
            place_rows.append('0')
        counts.append(len(out))
        capacity=[[sum(1 for o in derived if o[5]==side and VCLASS[o[4]]==kind) for kind in range(len(TYPES))] for side in range(2)]
        summary[name] = dict(flagged=flagged[-1], worst_spawned=max(worst_by.get(name, 0),min(MAX_SPAWNED,len(derived))), source=len(places),
                             custom_enabled=name in CUSTOM_MAPS,custom_capacity=capacity,custom_layout=layout,
                             places=[dict(type=TYPES[o[4]], team=o[5], flags=o[6], x=o[0], y=o[1], z=o[2]) for o in out])
        print('%s: %d vehicle placements%s, types %s' % (name, len(out), ' (%d over VEH_MAX dropped)' % dropped if dropped else '',
                                                        [TYPES[t] for t in used]))
    c.append('const u8 *const veh_atlas[MAP_COUNT][VEH_TYPES] = {\n%s\n};' % '\n'.join(atlas_rows))
    for tier in ('high', 'medium'):
        atlas_rows = []
        for name in maps:
            palette = json.loads((GEN / 'maps' / name / 'world_palette.json').read_text())
            first = json.loads((GEN / 'maps' / name / 'world_palette_meta.json').read_text()).get('tex0', 1)
            has_vehicles = bool(summary[name]['places'])
            ptrs = []
            for ti, key in enumerate(TYPES):
                if not has_vehicles: ptrs.append('0'); continue
                if key in MESH_OF:
                    ptrs.append(ptrs[TYPES.index(MESH_OF[key])]); continue
                level = tier_actual[tier][ti]
                if level == 0:
                    ptrs.append('va_%s_%d' % (name, ti)); continue
                if tier == 'medium' and level == 1:
                    ptrs.append('va_high_%s_%d' % (name, ti)); continue
                image = Image.open(BAKED / 'tiers' / tier / (key + '_atlas.png')).convert('RGB')
                pixels = quantise_dither(image, palette, first)
                symbol = 'va_%s_%s_%d' % (tier, name, ti)
                c.append('static const u8 %s[%d] ALIGN4 = {%s};' % (symbol, len(pixels), ','.join(map(str, pixels))))
                ptrs.append(symbol)
            atlas_rows.append('{%s}' % ','.join(ptrs))
        c.append('const u8 *const veh_atlas_%s[MAP_COUNT][VEH_TYPES] = {%s};' % (tier, ','.join(atlas_rows)))
    c.append('const VehPlace *const veh_places[MAP_COUNT] = { %s };' % ', '.join(place_rows))
    c.append('const u8 veh_nplaces[MAP_COUNT] = { %s };' % ', '.join(map(str, counts)))
    c.append('const u8 veh_flagged[MAP_COUNT] = { %s };' % ', '.join(map(str, flagged)))
    # Hash of the tables for net.c's build hash (both consoles must have the same vehicles).
    c.append('const unsigned int veh_data_hash = 0x%08xu;' % int.from_bytes(hashlib.sha1('\n'.join(c).encode()).digest()[:4], 'little'))
    GEN.mkdir(parents=True, exist_ok=True)
    (GEN / 'vehicle_data.c').write_text('\n'.join(c) + '\n')
    (GEN / 'vehicle_places.json').write_text(json.dumps(dict(types=TYPES, maps=summary), indent=1))   # harness
    print('vehicle_data.c: %d types, %s tris' % (len(TYPES), [len(m['tris']) for m in meshes]))


if __name__ == '__main__':
    main()
