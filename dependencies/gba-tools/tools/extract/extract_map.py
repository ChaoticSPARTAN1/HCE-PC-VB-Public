"""Extract one Halo CE multiplayer map from the user's own cache into a neutral package.

    python -B tools/extract/extract_map.py beavercreek [--cache path/to/beavercreek.map] [--out dir]
    python -B tools/extract/extract_map.py --all

Input: an Xbox v5 cache (or an Invader-normalized v5 copy of a PC map), read in
place and never written. Output (ignored, retail-derived):
assets-local/maps/<map>/

  map.json          name, display name, source receipt (size, sha256, build),
                    BSP tag, bounds, sky, background sound / sound environment
                    palettes, counts
  render_mesh.bin   'HCEMESH1', nv, nt, nm (u32); nv x 13 f32 vertices
                    (Halo x,y,z | normal xyz | base uv | lightmap uv (-1,-1 if
                    none) | ambient+distant-light rgb); nt x 4 u32 (a,b,c,mat)
  materials.json    per render material: shader tag/group, base map, lightmap
                    page, vertex/triangle counts, ambient colour
  collision.json    collision BSP: planes, surfaces, edges, vertices, 3D nodes,
                    leaves, 2D references and nodes (raw tag rows), materials
  spawns.json       player starting locations (Halo xyz, facing, team, types)
  netgame.json      netgame flags (CTF flags, teleporters, hills, ...)
  items.json        netgame equipment: position, facing, types, team, the item
                    collection, its weighted items and the respawn time
  objects.json      scenery, machines, controls, vehicles, light fixtures and
                    sound scenery placements with their palette tag names

All coordinates are the cache's own Halo basis (x, y horizontal, z up). The
cooker converts to its x right / y up / z forward basis.
"""
import argparse
import hashlib
import json
import math
import struct
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.dont_write_bytecode = True
import mapcache  # noqa: E402

ROOT = mapcache.ROOT
OUT_ROOT = ROOT / 'assets-local' / 'maps'
SCHEMA = 'hce-gba-map-package-v1'
VERTEX_FMT = '<13f'
VERTEX_FLOATS = 13


def sha256(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def unpack_normal(n):
    def signed(v, b):
        return (v - (1 << b) if v & (1 << (b - 1)) else v) / ((1 << (b - 1)) - 1)
    return (signed(n & 2047, 11), signed((n >> 11) & 2047, 11), signed((n >> 22) & 1023, 10))


def finite(values):
    return all(math.isfinite(v) for v in values)


class Extractor:
    def __init__(self, cache):
        self.c = cache
        self.bsp, self.bsp_base, self.bsp_size = cache.map.load_bsp(0)
        self.bo = cache.fields('ScenarioStructureBSP')
        self.so = cache.fields('Scenario')
        self.scen = cache.map.scenario.address

    # ------------------------------------------------------------ helpers
    def rows(self, address, kind, field, limit=65536):
        return self.c.block(address + self.c.fields(kind)[field], self._struct(kind, field), limit)

    def _struct(self, kind, field):
        for f in self.c.defs.structs[kind]['fields']:
            if f.get('name') == field:
                return f['struct']
        raise KeyError('%s.%s' % (kind, field))

    def raw(self, a, kind):
        return self.c.read(a, self.c.size(kind))

    def dep_name(self, a):
        t = self.c.dependency(a)
        return (t.name, t.group_name) if t is not None else (None, None)

    # ------------------------------------------------------------ render mesh
    def render_mesh(self):
        c = self.c
        lo = c.fields('ScenarioStructureBSPLightmap')
        mo = c.fields('ScenarioStructureBSPMaterial')
        msize = c.size('ScenarioStructureBSPMaterial')
        surf_rows = self.rows(self.bsp.address, 'ScenarioStructureBSP', 'surfaces', 200000)
        ns = len(surf_rows)
        sdata = c.read(surf_rows[0], ns * 6) if ns else b''
        surfaces = [struct.unpack_from('<3h', sdata, i * 6) for i in range(ns)]
        verts, tris, mats = [], [], []
        for la in self.rows(self.bsp.address, 'ScenarioStructureBSP', 'lightmaps', 256):
            page = struct.unpack('<h', c.read(la + lo['bitmap'], 2))[0]
            for ma in c.block(la + lo['materials'], 'ScenarioStructureBSPMaterial', 4096):
                raw = c.read(ma, msize)
                first, count = struct.unpack_from('<ii', raw, mo['surfaces'])
                nv = struct.unpack_from('<I', raw, mo['rendered vertices count'])[0]
                nlv = struct.unpack_from('<I', raw, mo['lightmap vertices count'])[0]
                csize, _, _, cptr, _ = struct.unpack_from('<iIIII', raw, mo['compressed vertices'])
                if not (0 <= first <= first + count <= ns) or not 0 <= nv <= 65535:
                    raise ValueError('material geometry bounds invalid')
                if count == 0:
                    continue
                if not cptr or nv == 0 or csize < nv * 32 + nlv * 8 or len(verts) + nv > 400000:
                    raise ValueError('material vertex block invalid')
                shader_name, shader_group = self.dep_name(ma + mo['shader'])
                ambient = struct.unpack_from('<3f', raw, mo['ambient color'])
                nlights = struct.unpack_from('<h', raw, mo['distant light count'])[0]
                lights = []
                for k in range(min(2, max(0, nlights))):
                    lights.append((struct.unpack_from('<3f', raw, mo['distant light %d color' % k]),
                                   struct.unpack_from('<3f', raw, mo['distant light %d direction' % k])))
                data = c.read(cptr, nv * 32 + nlv * 8)
                start = len(verts)
                for i in range(nv):
                    x, y, z, n, _b, _t, u, v = struct.unpack_from('<3fIII2f', data, i * 32)
                    nx, ny, nz = unpack_normal(n)
                    if i < nlv and page >= 0:
                        _ln, lu, lv = struct.unpack_from('<Ihh', data, nv * 32 + i * 8)
                        lu, lv = lu / 32767.0, lv / 32767.0
                    else:
                        lu = lv = -1.0
                    lit = list(ambient)
                    for col, d in lights:
                        amount = max(0.0, -(nx * d[0] + ny * d[1] + nz * d[2]))
                        lit = [a + b * amount for a, b in zip(lit, col)]
                    rec = (x, y, z, nx, ny, nz, u, v, lu, lv) + tuple(min(1.0, max(0.0, q)) for q in lit)
                    if not finite(rec):
                        raise ValueError('non-finite vertex')
                    verts.append(rec)
                for a, b, cc in surfaces[first:first + count]:
                    if min(a, b, cc) < 0 or max(a, b, cc) >= nv:
                        raise ValueError('triangle references an invalid vertex')
                    tris.append((start + a, start + b, start + cc, len(mats)))
                base = None
                if shader_group == 'senv' or shader_group == 'swat':
                    st = c.dependency(ma + mo['shader'])
                    kind = 'ShaderEnvironment' if shader_group == 'senv' else 'ShaderWater'
                    try:
                        base = self.dep_name(st.address + c.fields(kind)['base map'])[0]
                    except KeyError:
                        base = None
                mats.append(dict(index=len(mats), shader=shader_name, group=shader_group, base_map=base,
                                 lightmap_page=page, vertices=nv, lightmap_vertices=nlv, triangles=count,
                                 first_vertex=start, ambient=list(ambient), distant_lights=len(lights)))
        if not verts or not tris:
            raise ValueError('no render geometry')
        lm = self.dep_name(self.bsp.address + self.bo['lightmaps bitmap'])[0]
        return verts, tris, mats, lm

    # ------------------------------------------------------------ collision
    def collision(self):
        c = self.c
        cb = self.rows(self.bsp.address, 'ScenarioStructureBSP', 'collision bsp', 4)
        if not cb:
            raise ValueError('no collision bsp')
        a = cb[0]
        K = 'ModelCollisionGeometryBSP'
        specs = [('nodes', 'bsp3d nodes', '<3i'), ('planes', 'planes', '<4f'), ('leaves', 'leaves', '<HHi'),
                 ('references', 'bsp2d references', '<ii'), ('nodes2d', 'bsp2d nodes', '<3fii'),
                 ('surfaces', 'surfaces', '<iiBBh'), ('edges', 'edges', '<6i'), ('vertices', 'vertices', '<3fi')]
        out = {}
        for key, field, fmt in specs:
            rows = self.rows(a, K, field, 400000)
            size = c.size(self._struct(K, field))
            data = c.read(rows[0], len(rows) * size) if rows else b''
            out[key] = [list(struct.unpack_from(fmt, data, i * size)) for i in range(len(rows))]
        mats = []
        for m in self.rows(self.bsp.address, 'ScenarioStructureBSP', 'collision materials', 4096):
            name, group = self.dep_name(m)
            mtype = struct.unpack('<H', c.read(m + c.fields('ScenarioStructureBSPCollisionMaterial')['material'], 2))[0]
            mats.append(dict(shader=name, group=group, material_type=mtype))
        out['materials'] = mats
        out['layouts'] = dict(nodes='plane, back child, front child', planes='i,j,k,d (Halo basis)',
                              leaves='flags, bsp2d reference count, first bsp2d reference',
                              references='plane, bsp2d node', nodes2d='plane i,j,d, left child, right child',
                              surfaces='plane (sign bit = flipped), first edge, flags, breakable surface, material',
                              edges='start vertex, end vertex, forward edge, reverse edge, left surface, right surface',
                              vertices='x,y,z, first edge')
        return out

    # ------------------------------------------------------------ scenario
    def spawns(self):
        c = self.c
        sf = c.fields('ScenarioPlayerStartingLocation')
        out = []
        for a in self.rows(self.scen, 'Scenario', 'player starting locations', 4096):
            raw = self.raw(a, 'ScenarioPlayerStartingLocation')
            pos = struct.unpack_from('<3f', raw, sf['position'])
            facing = struct.unpack_from('<f', raw, sf['facing'])[0]
            team, bsp = struct.unpack_from('<hh', raw, sf['team index'])
            types = [struct.unpack_from('<H', raw, sf['type %d' % k])[0] for k in range(4)]
            if not finite(pos + (facing,)):
                raise ValueError('non-finite spawn')
            out.append(dict(position=list(pos), facing=facing, team=team, bsp=bsp, types=types))
        return out

    def netgame_flags(self):
        c = self.c
        f = c.fields('ScenarioNetgameFlags')
        out = []
        for a in self.rows(self.scen, 'Scenario', 'netgame flags', 4096):
            raw = self.raw(a, 'ScenarioNetgameFlags')
            out.append(dict(position=list(struct.unpack_from('<3f', raw, f['position'])),
                            facing=struct.unpack_from('<f', raw, f['facing'])[0],
                            type=struct.unpack_from('<H', raw, f['type'])[0],
                            usage_id=struct.unpack_from('<h', raw, f['usage id'])[0],
                            weapon_group=self.dep_name(a + f['weapon group'])[0]))
        return out

    def items(self):
        c = self.c
        f = c.fields('ScenarioNetgameEquipment')
        cf = c.fields('ItemCollection')
        pf = c.fields('ItemCollectionPermutation')
        collections = {}
        out = []
        for i, a in enumerate(self.rows(self.scen, 'Scenario', 'netgame equipment', 4096)):
            raw = self.raw(a, 'ScenarioNetgameEquipment')
            flags = struct.unpack_from('<I', raw, f['flags'])[0]
            types = [struct.unpack_from('<H', raw, f['type %d' % k])[0] for k in range(4)]
            team, spawn = struct.unpack_from('<hh', raw, f['team index'])
            pos = struct.unpack_from('<3f', raw, f['position'])
            facing = struct.unpack_from('<f', raw, f['facing'])[0]
            coll = c.dependency(a + f['item collection'])
            entry = None
            if coll is not None:
                if coll.name not in collections:
                    default = struct.unpack('<h', c.read(coll.address + cf['default spawn time'], 2))[0] \
                        if coll.group_name == 'itmc' else 0
                    perms = []
                    if coll.group_name == 'itmc':
                        for p in c.block(coll.address + cf['permutations'], 'ItemCollectionPermutation', 64):
                            weight = struct.unpack('<f', c.read(p + pf['weight'], 4))[0]
                            name, group = self.dep_name(p + pf['item'])
                            perms.append(dict(item=name, group=group, weight=weight))
                    else:      # an equipment/weapon tag referenced directly
                        perms.append(dict(item=coll.name, group=coll.group_name, weight=1.0))
                    collections[coll.name] = dict(default_spawn_seconds=default, items=perms)
                entry = collections[coll.name]
            default = entry['default_spawn_seconds'] if entry else 0
            seconds = spawn if spawn > 0 else default if default > 0 else 30
            out.append(dict(index=i, position=list(pos), facing=facing, flags=flags, types=types, team=team,
                            slayer=for_game_type(types, 2), spawn_seconds_field=spawn, respawn_seconds=seconds, period_ticks=seconds * 30,
                            collection=coll.name if coll else None,
                            items=entry['items'] if entry else []))
        return out

    def objects(self):
        c = self.c
        kinds = [('scenery', 'scenery palette', 'ScenarioScenery'), ('machines', 'machine palette', 'ScenarioMachine'),
                 ('controls', 'control palette', 'ScenarioControl'), ('vehicles', 'vehicle palette', 'ScenarioVehicle'),
                 ('light fixtures', 'light fixture palette', 'ScenarioLightFixture'),
                 ('sound scenery', 'sound scenery palette', 'ScenarioSoundScenery')]
        out = {}
        for block, palette, kind in kinds:
            pal = []
            for p in self.rows(self.scen, 'Scenario', palette, 4096):
                pal.append(self.dep_name(p))
            f = c.fields(kind)
            rows = []
            for a in self.rows(self.scen, 'Scenario', block, 8192):
                raw = self.raw(a, kind)
                t = struct.unpack_from('<h', raw, f['type'])[0]
                name_index = struct.unpack_from('<h', raw, f['name'])[0]
                placed = struct.unpack_from('<H', raw, f['not placed'])[0]
                perm = struct.unpack_from('<h', raw, f['desired permutation'])[0]
                row = dict(type=t, tag=pal[t][0] if 0 <= t < len(pal) else None,
                           group=pal[t][1] if 0 <= t < len(pal) else None,
                           name_index=name_index, not_placed=placed, permutation=perm,
                           position=list(struct.unpack_from('<3f', raw, f['position'])),
                           rotation=list(struct.unpack_from('<3f', raw, f['rotation'])))
                if kind == 'ScenarioVehicle':
                    row['multiplayer_team'] = struct.unpack_from('<h', raw, f['multiplayer team index'])[0]
                    row['multiplayer_spawn_flags'] = struct.unpack_from('<H', raw, f['multiplayer spawn flags'])[0]
                rows.append(row)
            out[block] = dict(palette=[n for n, _ in pal], instances=rows)
        return out

    def environment(self):
        c = self.c
        skies = [self.dep_name(a)[0] for a in self.rows(self.scen, 'Scenario', 'skies', 32)]
        bg = []
        for a in self.rows(self.bsp.address, 'ScenarioStructureBSP', 'background sound palette', 64):
            f = c.fields('ScenarioStructureBSPBackgroundSoundPalette')
            bg.append(dict(name=c.string(a), sound=self.dep_name(a + f['background sound'])[0]))
        env = []
        for a in self.rows(self.bsp.address, 'ScenarioStructureBSP', 'sound environment palette', 64):
            f = c.fields('ScenarioStructureBSPSoundEnvironmentPalette')
            env.append(dict(name=c.string(a), environment=self.dep_name(a + f['sound environment'])[0]))
        cf = c.fields('ScenarioStructureBSPCluster')
        clusters = []
        for a in self.rows(self.bsp.address, 'ScenarioStructureBSP', 'clusters', 4096):
            sky, fog, bgs, senv = struct.unpack('<4h', c.read(a + cf['sky'], 8))
            clusters.append([sky, bgs, senv])
        bounds = {k: list(struct.unpack('<2f', c.read(self.bsp.address + self.bo['world bounds ' + k], 8))) for k in 'xyz'}
        return dict(skies=skies, background_sounds=bg, sound_environments=env,
                    cluster_sky_bgsound_soundenv=clusters, world_bounds=bounds)


# Netgame equipment game-type enum (types 0..3 of a placement).
GAME_TYPES = {0: 'none', 1: 'ctf', 2: 'slayer', 3: 'oddball', 4: 'king', 5: 'race', 6: 'terminator', 7: 'stub',
              12: 'all games', 13: 'all except ctf', 14: 'all except race and ctf'}


def for_game_type(types, game=2):
    """Does a netgame placement with these type slots appear in game type `game` (2 = slayer)?"""
    for t in types:
        if t == game or t == 12 or (t == 13 and game != 1) or (t == 14 and game not in (1, 5)):
            return True
    return False


def write_mesh(path, verts, tris, nm):
    blob = bytearray(struct.pack('<8s3I', b'HCEMESH1', len(verts), len(tris), nm))
    for v in verts:
        blob += struct.pack(VERTEX_FMT, *v)
    for t in tris:
        blob += struct.pack('<4I', *t)
    path.write_bytes(bytes(blob))
    return len(blob)


def read_mesh(path):
    b = Path(path).read_bytes()
    if b[:8] != b'HCEMESH1':
        raise ValueError('%s is not an HCEMESH1 file' % path)
    nv, nt, nm = struct.unpack_from('<3I', b, 8)
    o = 20
    size = VERTEX_FLOATS * 4
    verts = [struct.unpack_from(VERTEX_FMT, b, o + i * size) for i in range(nv)]
    o += nv * size
    tris = [struct.unpack_from('<4I', b, o + i * 16) for i in range(nt)]
    return verts, tris, nm


def dump(path, data):
    path.write_text(json.dumps(data, indent=1, separators=(',', ':')) + '\n')


def extract(name, cache_path, out_dir=None, log=print):
    t0 = time.time()
    cache_path = Path(cache_path)
    h = mapcache.validate(cache_path, name, versions=(5,))
    before = cache_path.stat()
    digest = sha256(cache_path)
    cache = mapcache.open_cache(cache_path, name)
    ex = Extractor(cache)
    out = Path(out_dir) if out_dir else OUT_ROOT / name
    out.mkdir(parents=True, exist_ok=True)
    verts, tris, mats, lm = ex.render_mesh()
    mesh_bytes = write_mesh(out / 'render_mesh.bin', verts, tris, len(mats))
    dump(out / 'materials.json', dict(lightmaps_bitmap=lm, materials=mats))
    col = ex.collision()
    dump(out / 'collision.json', col)
    spawns = ex.spawns()
    dump(out / 'spawns.json', spawns)
    flags = ex.netgame_flags()
    dump(out / 'netgame.json', dict(flags=flags))
    items = ex.items()
    dump(out / 'items.json', dict(equipment=items))
    objects = ex.objects()
    dump(out / 'objects.json', objects)
    envi = ex.environment()
    after = cache_path.stat()
    if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
        raise ValueError('source cache changed during extraction')
    lo = [min(v[k] for v in verts) for k in range(3)]
    hi = [max(v[k] for v in verts) for k in range(3)]
    counts = dict(render_vertices=len(verts), render_triangles=len(tris), render_materials=len(mats),
                  collision_surfaces=len(col['surfaces']), collision_edges=len(col['edges']),
                  collision_vertices=len(col['vertices']), collision_planes=len(col['planes']),
                  spawns=len(spawns), netgame_flags=len(flags), netgame_equipment=len(items),
                  **{'objects_' + k.replace(' ', '_'): len(v['instances']) for k, v in objects.items()})
    meta = dict(schema=SCHEMA, map=name, display=mapcache.DISPLAY.get(name, name), origin=mapcache.ORIGIN.get(name),
                source=dict(file=cache_path.name, bytes=h['size'], sha256=digest, version=h['version'],
                            build=h['build'], internal_name=h['name']),
                bsp_tag=ex.bsp.name, basis='Halo: x, y horizontal, z up; source units (1 unit = 10 ft)',
                render_bounds=dict(min=lo, max=hi), lightmaps_bitmap=lm, counts=counts,
                render_mesh=dict(file='render_mesh.bin', bytes=mesh_bytes,
                                 vertex='13 f32: x,y,z, nx,ny,nz, u,v, lightmap u,v (-1 none), ambient+distant rgb',
                                 triangle='4 u32: a,b,c, material'),
                extractor='tools/extract/extract_map.py', seconds=round(time.time() - t0, 1), **envi)
    dump(out / 'map.json', meta)
    log('%s: %d verts, %d tris, %d materials, %d collision surfaces, %d spawns, %d items, %d scenery (%.1fs)' % (
        name, len(verts), len(tris), len(mats), len(col['surfaces']), len(spawns), len(items),
        len(objects['scenery']['instances']), time.time() - t0))
    return meta


def find_cache(name, folders):
    for f in folders:
        if f and (Path(f) / (name + '.map')).is_file():
            return Path(f) / (name + '.map')
    raise FileNotFoundError('%s.map not found in %s' % (name, ', '.join(str(f) for f in folders if f)))


def default_folders():
    import sources
    return [sources.XBOX_MAPS, sources.PC_V5_MAPS]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('maps', nargs='*')
    ap.add_argument('--all', action='store_true', help='every multiplayer map that is found')
    ap.add_argument('--cache', type=Path, help='explicit cache file (one map only)')
    ap.add_argument('--out', type=Path, help='output folder (one map only)')
    a = ap.parse_args(argv)
    names = [n for n, _, _ in mapcache.MULTIPLAYER] if a.all else a.maps
    if not names:
        ap.error('name a map or pass --all')
    rc = 0
    for n in names:
        try:
            path = a.cache if a.cache else find_cache(n, default_folders())
            extract(n, path, a.out)
        except FileNotFoundError as e:
            print('skip: %s' % e)
            rc = rc or (0 if a.all else 1)
    return rc


if __name__ == '__main__':
    sys.exit(main())
