"""Cook any multiplayer map for the GBA build from its neutral package.

    python -B tools/cook_map.py beavercreek                    # -> build/gen/maps/beavercreek/
    python -B tools/cook_map.py bloodgulch --out build/gen     # what the Makefile switch will run
    python -B tools/cook_map.py beavercreek --true-pickup-scale

Inputs (all ignored, retail-derived, produced by the installer):
  assets-local/maps/<map>/            tools/extract/extract_map.py package
  assets-local/baked/world/           Battle Creek materials + vertex light + scenery (tools/bake)
  assets-local/baked/maps/<map>/world other maps' materials + vertex light (tools/extract/bake_map_world.py)
  assets-local/baked/sky/<map>_sky.png optional sky panorama

The cooking itself is tools/cook_battle_creek.py's (palette, tessellation,
clusters, PVS, collision grid, spawns, pickups, navigation graph, C writer),
imported unmodified: this tool converts the neutral package into the input
shapes that module reads, points its paths at them and runs its main(). Engine
changes to cook_battle_creek.py therefore apply to every map. Nothing is read
from the SNES lane.

Positions are written Q8 in 16-bit words (+-128 units). An axis whose render
bounds exceed that is shifted by a whole-unit offset: the render range's centre,
clamped so every spawn and item stays inside (recorded in world_stats.json,
'map_offset'); render triangles still outside are dropped and counted
('clipped_render_tris').
"""
import argparse
import json
import math
import struct
import sys
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'tools' / 'extract'))
import extract_map  # noqa: E402
import bake_map_world  # noqa: E402

PACKAGES = ROOT / 'assets-local' / 'maps'
GEN = ROOT / 'build' / 'gen'
# Large outdoor maps: coarser PVS view cells, render clusters and nav sampling
# (the per-frame cluster loop, the PVS size and bot path searches scale with them).
PROFILES = {m: dict(pvs_cell=2, cluster=4.0, nav_step=5.0) for m in (
    'bloodgulch', 'sidewinder', 'dangercanyon', 'deathisland', 'gephyrophobia', 'icefields', 'infinity', 'timberland')}
# Long canyon walls tessellate past the 16K render-tri item_ref limit at 8 units.
PROFILES['icefields']['max_edge'] = 16.0
PROFILES['gephyrophobia']['max_edge'] = 64.0   # canyon faces: even 16 gives 32K tris / 17K verts (EWRAM holds ~7.7K)
# Boarding Action: two hulls 100+ units apart; the small-map 2-unit clusters and
# 8-unit tessellation give 19K tris / 10K clusters / 3K nav nodes.
# Death Island and Infinity: ~20K source tris and ~10K vertex positions, past the
# renderer's 16K tri refs and EWRAM's transformed-vertex buffer. No cook-time
# tessellation, and a quadric simplification of the render mesh down to
# max_tris (tools/simplify_mesh.py; collision stays exact).
# 4-unit PVS cells: at 2 units their deduplicated PVS rows alone were 2.3 MB each.
PROFILES['deathisland'].update(max_edge=64.0, max_tris=15800, pvs_cell=4)   # + ~180 tris from splitting the clipped sea edges
PROFILES['infinity'].update(max_edge=64.0, max_tris=16000, pvs_cell=4)
PROFILES['boardingaction'] = dict(pvs_cell=2, cluster=8.0, nav_step=5.0, max_edge=16.0)   # 4-unit clusters: 3061 clusters, 1.65 MB of PVS rows
# EWRAM textures per map (4 KB each). Battle Creek's 17 (its creek water among
# them) set the slot count; other maps' further textures are read from ROM.
TEX_EWRAM_CAP = 17
LIMIT = 127.0          # Q8 in a signed 16-bit word, with a little headroom
# Today's cook_battle_creek.py divides pickup positions by 100, but its source
# (SNES pickups data.json) stores 128 per Halo unit. Default reproduces the
# current build exactly; --true-pickup-scale writes positions the cooker
# decodes to the true placements.
LEGACY_PICKUP_SCALE = 128
TRUE_PICKUP_SCALE = 100


def clip_box(poly, lim):
    """Sutherland-Hodgman clip of a vertex polygon (position first, then attributes) to |x|,|y|,|z| <= lim."""
    for axis in range(3):
        for sign in (1, -1):
            out = []
            for i, a in enumerate(poly):
                b = poly[(i + 1) % len(poly)]
                da, db = lim - sign * a[axis], lim - sign * b[axis]
                if da >= 0:
                    out.append(a)
                if (da >= 0) != (db >= 0):
                    f = da / (da - db)
                    out.append(tuple(x + (y - x) * f for x, y in zip(a, b)))
            poly = out
            if len(poly) < 3:
                return []
    return poly


def clip_water_bounds(poly, bounds):
    """Trim only the render-water surface, interpolating every source attribute."""
    for axis, lower, upper in ((0,bounds[0],bounds[1]),(2,bounds[2],bounds[3])):
        for sign,edge in ((1,upper),(-1,-lower)):
            result=[]
            for i,a in enumerate(poly):
                b=poly[(i+1)%len(poly)]
                da,db=edge-sign*a[axis],edge-sign*b[axis]
                if da>=0:result.append(a)
                if (da>=0)!=(db>=0):
                    t=da/(da-db)
                    result.append(tuple(x+(y-x)*t for x,y in zip(a,b)))
            poly=result
            if len(poly)<3:return []
    return poly


def compat_inputs(name, src, true_pickups=False, log=print, max_tris=None, vlight_out=None):
    """Write the input shapes cook_battle_creek reads (render-mesh.bin, collision
    tables, spawns, pickups, material lists) from the neutral package into src/.
    When clipping or simplification changes the vertex list, the baked vertex
    light is carried through (interpolated) and returned in vlight_out (the
    cooker's per-vertex luminance), since vertex_light.bin no longer pairs."""
    pkg = PACKAGES / name
    meta = json.loads((pkg / 'map.json').read_text())
    verts, tris, nm = extract_map.read_mesh(pkg / 'render_mesh.bin')
    col = json.loads((pkg / 'collision.json').read_text())
    mats = json.loads((pkg / 'materials.json').read_text())['materials']

    # recentre when the map does not fit Q8 shorts (Halo x, y horizontal; z up)
    lo, hi = meta['render_bounds']['min'], meta['render_bounds']['max']
    play = [s['position'] for s in json.loads((pkg / 'spawns.json').read_text())]
    play += [e['position'] for e in json.loads((pkg / 'items.json').read_text())['equipment']]
    off = [0, 0, 0]
    for k in range(3):                 # shift only an axis that overflows; keep the playable range inside
        if lo[k] < -LIMIT or hi[k] > LIMIT:
            centre = (lo[k] + hi[k]) / 2
            pmin, pmax = min(p[k] for p in play), max(p[k] for p in play)
            off[k] = int(round(min(max(centre, pmax - LIMIT + 2), pmin + LIMIT - 2)))

    def h2r(x, y, z):          # Halo -> cooker basis (x, height, forward), offset applied
        return (x - off[0], z - off[2], y - off[1])

    # render mesh: HFXMESH1 11 f32 (x, z, y, nx, nz, ny, u, v, r, g, b); a 12th
    # attribute carries the baked vertex light's luminance (cook_battle_creek VLIGHT)
    vl = bake_map_world.world_dir(name) / 'vertex_light.bin'
    raw_l = vl.read_bytes() if vl.is_file() and vl.stat().st_size == 3 * len(verts) else None
    out_v = []
    for i, v in enumerate(verts):
        p = h2r(v[0], v[1], v[2])
        lum = min(1.0, (0.3 * raw_l[i * 3] + 0.59 * raw_l[i * 3 + 1] + 0.11 * raw_l[i * 3 + 2]) / 255.0) if raw_l else -1.0
        out_v.append(p + (v[3], v[5], v[4], v[6], v[7], v[10], v[11], v[12], lum))
    keep, clipped, split = [], 0, 0
    water_ids={i for i,m in enumerate(mats) if m['group']=='swat'} if name=='deathisland' else set()
    water_bounds=None;water_trimmed=0;water_kept=0
    if water_ids:
        pts=[h2r(*p) for p in play]
        # Keep a full renderer far distance beyond every source player/item
        # placement. Coastal water remains visible; distant ocean geometry is
        # discarded before tessellation/PVS, without touching collision or land.
        water_bounds=[max(-LIMIT,min(p[0] for p in pts)-56),min(LIMIT,max(p[0] for p in pts)+56),
                      max(-LIMIT,min(p[2] for p in pts)-56),min(LIMIT,max(p[2] for p in pts)+56)]
    for t in tris:
        if t[3] in water_ids:
            original=[out_v[i] for i in t[:3]]
            poly=clip_water_bounds(original,water_bounds)
            if poly != original:
                water_trimmed+=1
                if len(poly)<3:continue
                base=len(out_v);out_v.extend(poly)
                for k in range(1,len(poly)-1):keep.append((base,base+k,base+k+1,t[3]))
                water_kept+=len(poly)-2
                split+=1
                continue
            water_kept+=1
        if any(abs(c) > LIMIT for i in t[:3] for c in out_v[i][:3]):
            poly = clip_box([out_v[i] for i in t[:3]], LIMIT)    # trim at the range box, attributes interpolated
            if len(poly) < 3:
                clipped += 1
                continue
            base = len(out_v)
            out_v.extend(poly)
            for k in range(1, len(poly) - 1):
                keep.append((base, base + k, base + k + 1, t[3]))
            split += 1
            continue
        keep.append(t)
    simp = None
    if max_tris and len(keep) > max_tris:
        import simplify_mesh
        import cook_battle_creek as cbc0
        pts = [h2r(*p) for p in play]
        box = ((min(p[0] for p in pts) - 8, min(p[2] for p in pts) - 8), (max(p[0] for p in pts) + 8, max(p[2] for p in pts) + 8))
        clamp = {8: (0.0, 1.0), 9: (0.0, 1.0), 10: (0.0, 1.0), 11: (0.0, 1.0)}
        out_v, keep, simp = simplify_mesh.simplify(out_v, keep, cbc0.q8, max_tris, box, attr_clamp=clamp, log=log)
    if (split or clipped or simp) and raw_l and vlight_out is not None:
        vlight_out[:] = [min(1.0, max(0.0, v[11])) for v in out_v]
    blob = bytearray(struct.pack('<8s3I', b'HFXMESH1', len(out_v), len(keep), nm))
    for v in out_v:
        blob += struct.pack('<11f', *v[:11])
    for t in keep:
        blob += struct.pack('<4I', *t)
    src.mkdir(parents=True, exist_ok=True)
    (src / 'render-mesh.bin').write_bytes(bytes(blob))

    # collision: same rows; vertices and plane distances shifted by the offset
    planes = []
    for i, j, k, d in col['planes']:
        planes.append([i, j, k, d - (i * off[0] + j * off[1] + k * off[2])])
    cverts = [[x - off[0], y - off[1], z - off[2], e] for x, y, z, e in col['vertices']]
    col_out = sum(1 for v in cverts if any(abs(c) > LIMIT for c in v[:3]))
    if col_out:
        log('WARNING: %d collision vertices lie outside +-%d units after the offset (16-bit Q8 overflow)' % (col_out, LIMIT))
    (src / 'collision').mkdir(exist_ok=True)
    (src / 'collision' / 'tables.json').write_text(json.dumps(dict(
        nodes=col['nodes'], planes=planes, leaves=col['leaves'], references=col['references'], nodes2d=col['nodes2d'],
        surfaces=col['surfaces'], edges=col['edges'], vertices=cverts)))

    # spawns (cooker basis, facing in radians)
    spawns = json.loads((pkg / 'spawns.json').read_text())
    (src / 'spawns.json').write_text(json.dumps([dict(position=list(h2r(*s['position'])), facing=s['facing'], team=s['team'])
                                                 for s in spawns]))

    # pickups: Slayer placements, the heaviest item of each collection
    scale = TRUE_PICKUP_SCALE if true_pickups else LEGACY_PICKUP_SCALE
    placements = []
    for e in json.loads((pkg / 'items.json').read_text())['equipment']:
        if not e['slayer'] or not e['items']:
            continue
        item = max(e['items'], key=lambda it: it['weight'])
        x, y, z = h2r(*e['position'])
        placements.append(dict(source_index=e['index'], item=item['item'], group=item['group'],
                               x=int(round(x * scale)), y=int(round(y * scale)), z=int(round(z * scale)),
                               period_ticks=e['period_ticks'], permutations=len(e['items'])))
    (src / 'pickups.json').write_text(json.dumps(dict(map=name, scale_per_unit=scale, placements=placements)))

    # material lists (the baked materials.json supersedes both when present)
    (src / 'material-layers').mkdir(exist_ok=True)
    (src / 'material-layers' / 'receipt.json').write_text(json.dumps(dict(materials=[
        dict(index=m['index'], shader=m['shader'] or '', group=m['group'], parameters={}) for m in mats])))
    (src / 'material-layers' / 'checks.json').write_text(json.dumps(dict(additive_materials=[], alpha_test_coverage=[])))
    # Range check: everything dropped for the Q8 range must lie outside the playable box.
    pb = [h2r(*p) for p in play]
    range_safe = all(abs(c) <= LIMIT - 1 for p in pb for c in p)
    info = dict(map_offset=off, clipped_render_tris=clipped, split_render_tris=split, collision_vertices_out_of_range=col_out, pickups=len(placements),
                pickup_scale=scale, range_safe=range_safe)
    if water_ids:
        if not water_kept:raise ValueError('Water trim removed all coastal water')
        info['water_trim']=dict(bounds=water_bounds,margin_units=56,trimmed_source_triangles=water_trimmed,
                                kept_triangles=water_kept,trim_affects_only_water=True,collision_changed=False)
    if simp:
        info['simplify'] = simp
    if vlight_out:
        info['vertex_light'] = 'carried through clip/simplify (%d vertices)' % len(vlight_out)
    log('%s: compat inputs in %s (offset %s, %d render tris clipped, %d slayer pickups)' % (name, src, off, clipped, len(placements)))
    return info


# Vehicle key colours (merge-build2 step 2; RESULT3 2b): palette slots per vehicle map for the hues its
# vehicles need that the world palette lacks (Covenant purple + glow, Scorpion olive, Warthog camo green,
# Rocket Warthog yellow). Groups (slot counts as RESULT3 sized them, at most 10 per map): the placement
# types of tools/cook_vehicles.py -> baked atlases.
VEH_KEY_SPEC = [(4, ('ghost', 'ghost_pc', 'banshee'), ('ghost', 'banshee')),
                (2, ('scorpion',), ('scorpion',)),
                (2, ('warthog', 'warthog_mp'), ('warthog',)),
                (2, ('rwarthog',), ('rwarthog',))]


def veh_key_groups(name):
    import os
    from PIL import Image
    vdir = ROOT / 'assets-local' / 'baked' / os.environ.get('HCE_VEH_SUBDIR', 'vehicles')
    pf = vdir / 'placements' / (name + '.json')
    if not pf.is_file():
        return []
    placed = {p['vehicle'] for p in json.loads(pf.read_text())['placements']}
    groups = []
    for n, kinds, atlases in VEH_KEY_SPEC:
        if placed & set(kinds):
            px = []
            for a in atlases:
                px += [tuple(c) for c in Image.open(vdir / (a + '_atlas.png')).convert('RGB').getdata()]
            groups.append((n, px))
    return groups


def cook(name, out=None, true_pickups=False, log=print, pvs_cell=None, cluster=None, nav_step=None, textures_only=False):
    prof = PROFILES.get(name, {})
    pvs_cell = pvs_cell or prof.get('pvs_cell', 1)
    cluster = cluster or prof.get('cluster', 2.0)
    nav_step = nav_step or prof.get('nav_step', 2.5)
    out = Path(out) if out else GEN / 'maps' / name
    src = out / 'src'
    if not (PACKAGES / name / 'map.json').is_file():
        raise FileNotFoundError('no extracted package for %s; run tools/extract/extract_map.py %s' % (name, name))
    world = bake_map_world.world_dir(name)
    if not (world / 'materials.json').is_file():
        raise FileNotFoundError('no baked world materials for %s (%s); run tools/extract/bake_map_world.py %s' % (name, world, name))
    vlight = []
    if textures_only:
        if not (src/'render-mesh.bin').is_file() or not (out/'world_data.c').is_file():
            raise FileNotFoundError('Texture refresh requires an existing full world cook')
        info = json.loads((out/'world_stats.json').read_text())
    else:
        info = compat_inputs(name, src, true_pickups, log, max_tris=prof.get('max_tris'), vlight_out=vlight)
    import cook_battle_creek as cbc
    cbc.SRC = src
    cbc.PICKUPS = src / 'pickups.json'
    cbc.TEX_EWRAM_CAP = None if name == 'beavercreek' else TEX_EWRAM_CAP
    cbc.MAX_EDGE = prof.get('max_edge', 8.0)   # cook-time edge split (affine warp); the renderer splits near tris anyway
    cbc.OUT = out
    cbc.TEXTURES_ONLY = textures_only
    cbc.BAKED_WORLD = world
    cbc.SKY_PNG = ROOT / 'assets-local' / 'baked' / 'sky' / ('%s_sky.png' % name)
    cbc.SCENERY_MESH = world / 'scenery_mesh.bin'
    cbc.SCENERY_MATS = world / 'scenery_materials.json'
    cbc.SCENERY_INST = world / 'scenery_instances.json'
    if name != 'beavercreek':          # Battle Creek material ids for its scenery fixes
        cbc.SCENERY_SKIP_MATS, cbc.SCENERY_TINT, cbc.SCENERY_TRUNKS = set(), {}, set()
    original = cbc.load_scenery

    def load_scenery():                # a map without a scenery bake has no instances
        r = original()
        return r if len(r) == 3 else (r[0], r[1], [])
    cbc.load_scenery = load_scenery
    cbc.VLIGHT = None
    cbc.VEH_KEY_GROUPS = veh_key_groups(name)
    cbc.VLIGHT_OVERRIDE = vlight or None     # light for a clipped / simplified vertex list
    if name != 'beavercreek':          # nav floors over the whole height range (Battle Creek keeps its cook)
        cbc.NAV_PROBE = None
    cbc.CLUSTER, cbc.NAV_STEP = float(cluster), float(nav_step)
    if nav_step != 2.5:
        cbc.NAV_EDGE = nav_step * 1.68
    cbc.COL_RANGE = LIMIT if info['collision_vertices_out_of_range'] else None   # preserve clipped in-range source faces
    import pvs_battle_creek
    pvs_battle_creek.CELL = float(pvs_cell)      # view cell (units); the runtime shift comes from world_stats
    cbc.main()
    if textures_only:
        return json.loads((out/'texture_refresh.json').read_text())
    stats_path = out / 'world_stats.json'
    stats = json.loads(stats_path.read_text())
    info['collision_tris_dropped'] = cbc.COL_DROPPED
    if cbc.COL_RANGE_REPORT:
        info['collision_range_clip'] = cbc.COL_RANGE_REPORT
    stats.update(info, map=name, cooker='tools/cook_map.py', pvs_cell=pvs_cell, cluster=cluster, nav_step=nav_step)
    stats_path.write_text(json.dumps(stats, indent=2))
    return stats


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('map')
    ap.add_argument('--out', type=Path, help='output folder (default build/gen/maps/<map>; the Makefile uses build/gen)')
    ap.add_argument('--true-pickup-scale', action='store_true', help='place pickups at their true source positions')
    ap.add_argument('--textures-only', action='store_true', help='refresh rendering tables; preserve existing geometry, collision, navigation and visibility')
    ap.add_argument('--workers', type=int, help='PVS worker processes (default: all cores, at most 32)')
    ap.add_argument('--pvs-cell', type=int, choices=(1, 2, 4),
                    help='PVS view cell in units (large outdoor maps: 2 or 4; 16x fewer eye samples at 4)')
    ap.add_argument('--cluster', type=float, help='render cluster size (units; default 2, PROFILES maps 4)')
    ap.add_argument('--nav-step', type=float, help='nav floor-sample spacing (units; default 2.5, PROFILES maps 5)')
    ap.add_argument('--low-priority', action='store_true', help='run below normal priority (workers inherit it)')
    a = ap.parse_args(argv)
    if a.workers:
        import os
        os.cpu_count = lambda n=max(1, a.workers): n      # tools/pvs_battle_creek.py sizes its Pool from this
    if a.low_priority and sys.platform == 'win32':
        import ctypes
        ctypes.windll.kernel32.SetPriorityClass(ctypes.windll.kernel32.GetCurrentProcess(), 0x4000)  # BELOW_NORMAL
    cook(a.map, a.out, a.true_pickup_scale, pvs_cell=a.pvs_cell, cluster=a.cluster, nav_step=a.nav_step, textures_only=a.textures_only)
    return 0


if __name__ == '__main__':
    sys.exit(main())
