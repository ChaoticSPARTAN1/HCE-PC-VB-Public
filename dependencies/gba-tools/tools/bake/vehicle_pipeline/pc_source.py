"""The Wraith (campaign only) from the user's own retail Halo PC cache (v7), read-only:

    python -B scripts/pc_source.py              -> work/src/wraith.json (+ base maps, derived
                                                   reflection bases), wraith/wraith_tags.json

No v5 copy exists in pc_v5_maps (only a30), so the v7 cache a50.map is read through the
project's real-tree readers, imported read-only: tools/bake/audio/pcmap.py (tag data),
tools/bake/pc_bitmap.py (bitmaps.map resource table checks) and cc0 (bitmap decoding).
The v7 'mod2' (gbxmodel) geometry sits in the cache's model data block: vertices are
68-byte uncompressed records at model data offset + part vertex offset, triangle strips
at model data offset + vertex data size + part triangle offset. b40/c40/d20 are larger
than pcmap's 64 MB bound, so a50 is the one read.

Same output layout as extract_source.py: positions in engine-local axes (x right =
-Halo y, y up = Halo z, z forward = Halo x), parts (group x region, connected pieces),
triangles with raw wrapping UVs and base-map index, markers, turret node origins, pivot.
"""
import json
import math
import os
import struct
import sys
from pathlib import Path

import numpy as np
from PIL import Image

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
from pipeline_config import WORK as ROOT
from pipeline_config import PROJECT
REAL = PROJECT / "tools/bake"
sys.path.insert(0, str(REAL))
sys.path.insert(0, str(REAL / 'audio'))
import halo  # noqa: E402
import pcmap  # noqa: E402
import pc_bitmap  # noqa: E402
from cc0 import bitmaps  # noqa: E402
from types import SimpleNamespace  # noqa: E402

import sources
FOLDER = sources.PC_CAMPAIGN_MAPS
MAP = 'a50'
KEY = 'wraith'
VEHI = 'vehicles\\wraith\\wraith'
SKIP_GROUPS = ('schi', 'sgla', 'sotr', 'scex')
REFLECT_GAIN = 0.8
FACING_MEAN = 0.5


class Reader:
    def __init__(self):
        pcmap.PCCache.__init__  # noqa: B018  (the class is used as is)
        self.c = pcmap.PCCache(MAP, folder=FOLDER)
        self.res = None
        hdr = struct.unpack_from('<10I', self.c.map.tag_data, 0)
        self.model_data, self.vertex_size, self.model_size = hdr[5], hdr[7], hdr[8]
        self.data = self.c.map.data

    def f(self, kind):
        return self.c.fields(kind)

    def image(self, tag, index=0, target=2048):
        """A bitm image, external pixels read from bitmaps.map after the resource-table check."""
        rows = self.c.block(tag.address + self.f('Bitmap')['bitmap data'], 'BitmapData', 512)
        img = bitmaps.BitmapImage(self.c.read(rows[index], self.c.size('BitmapData')))
        if img.flags & pc_bitmap.FLAG_EXTERNAL:
            if self.res is None:
                self.res = pc_bitmap._resources(FOLDER / 'bitmaps.map')
            if not any(o <= img.offset and img.offset + img.size <= o + n for o, n, _ in self.res):
                raise ValueError('%s: pixel data not inside a bitmaps.map resource' % tag.name)
            with open(FOLDER / 'bitmaps.map', 'rb') as fh:            # read-only
                fh.seek(img.offset)
                blob = fh.read(img.size)
        else:
            blob = self.data[img.offset:img.offset + img.size]
        if len(blob) != img.size:
            raise ValueError('%s: pixel data truncated' % tag.name)
        img.data, img.offset = blob, 0
        return bitmaps.decode(SimpleNamespace(data=blob), img, target).convert('RGBA'), img

    def nodes(self, mod):
        nf = self.f('ModelNode')
        out = []
        for a in self.c.block(mod.address + self.f('GBXModel')['nodes'], 'ModelNode', 64):
            parent = struct.unpack('<h', self.c.read(a + nf['parent node index'], 2))[0]
            trans = struct.unpack('<3f', self.c.read(a + nf['default translation'], 12))
            rot = struct.unpack('<4f', self.c.read(a + nf['default rotation'], 16))
            inv = struct.unpack('<13f', self.c.read(a + nf['scale'], 52))
            out.append(dict(name=self.c.string(a), parent=parent, translation=trans, rotation=rot, inverse=inv))
        return out

    def model(self, mod, lod='super low'):
        f = self.f('GBXModel')
        pf = self.f('GBXModelGeometryPart')
        us, vs = struct.unpack('<2f', self.c.read(mod.address + f['base map u scale'], 8))
        us, vs = us or 1.0, vs or 1.0
        shaders = [self.c.dependency(a) for a in self.c.block(mod.address + f['shaders'], 'ModelShaderReference', 128)]
        geoms = self.c.block(mod.address + f['geometries'], 'GBXModelGeometry', 256)
        rf, pp = self.f('ModelRegion'), self.f('ModelRegionPermutation')
        lods = ['super high', 'high', 'medium', 'low', 'super low']
        order = lods[lods.index(lod):] + lods[:lods.index(lod)][::-1]
        sel = []
        for region in self.c.block(mod.address + f['regions'], 'ModelRegion', 64):
            perms = self.c.block(region + rf['permutations'], 'ModelRegionPermutation', 64)
            if not perms:
                continue
            for k in order:
                gi = struct.unpack('<h', self.c.read(perms[0] + pp[k], 2))[0]
                if 0 <= gi < len(geoms):
                    sel.append((self.c.string(region), gi))
                    break
        parts = []
        for region, gi in sel:
            for a in self.c.block(geoms[gi] + self.f('GBXModelGeometry')['parts'], 'GBXModelGeometryPart', 128):
                raw = self.c.read(a, self.c.size('GBXModelGeometryPart'))
                si = struct.unpack_from('<h', raw, pf['shader index'])[0]
                nv = struct.unpack_from('<I', raw, pf['vertex count'])[0]
                vo = struct.unpack_from('<I', raw, pf['vertex offset'])[0]
                nt = struct.unpack_from('<I', raw, pf['triangle count'])[0]
                to = struct.unpack_from('<I', raw, pf['triangle offset'])[0]
                nl = struct.unpack_from('<B', raw, pf['local node count'])[0] if 'local node count' in pf else 0
                local = list(struct.unpack_from('<22B', raw, pf['local node indices'])) if nl else None
                if not (0 <= si < len(shaders) and 0 < nv <= 32768 and nt <= 65536):
                    raise ValueError('model part bounds')
                vb = self.model_data + vo
                verts = []
                for i in range(nv):
                    x, y, z, nx, ny, nz = struct.unpack_from('<6f', self.data, vb + i * 68)
                    u, v = struct.unpack_from('<2f', self.data, vb + i * 68 + 48)
                    n0, n1 = struct.unpack_from('<2h', self.data, vb + i * 68 + 56)
                    w0, w1 = struct.unpack_from('<2f', self.data, vb + i * 68 + 60)
                    if local is not None:
                        n0 = local[n0] if 0 <= n0 < len(local) else n0
                        n1 = local[n1] if 0 <= n1 < len(local) else n1
                    verts.append((x, y, z, nx, ny, nz, u * us, v * vs, n0, n1, w0))
                ib = self.model_data + self.vertex_size + to
                idx = struct.unpack_from('<%dH' % (nt + 2), self.data, ib)
                tris = []
                for i in range(nt):
                    p, q, r = idx[i:i + 3]
                    if i & 1:
                        p, q = q, p
                    if 0xffff in (p, q, r) or len({p, q, r}) < 3 or max(p, q, r) >= nv:
                        continue
                    tris.append((p, q, r))
                parts.append(dict(vertices=verts, triangles=tris, shader=shaders[si], region=region))
        return parts

    def markers(self, mod):
        mf = self.f('GBXModel')
        inst = self.f('ModelMarkerInstance')
        out = []
        for m in self.c.block(mod.address + mf['markers'], 'ModelMarker', 128):
            name = self.c.string(m)
            for a in self.c.block(m + self.f('ModelMarker')['instances'], 'ModelMarkerInstance', 64):
                raw = self.c.read(a, self.c.size('ModelMarkerInstance'))
                out.append(dict(name=name, node=raw[inst['node index']],
                                translation=struct.unpack_from('<3f', raw, inst['translation'])))
        return out


def e(p):
    return (-p[1], p[2], p[0])


def reflect_term(R, shader, size, env_cache):
    """extract_source.reflect_term for a v7 shader: tints x brightness, the mean of the shader's
    own reflection cube map (decoded from bitmaps.map), multipurpose red as the mask."""
    f = R.f('ShaderModel')
    a = shader.address
    rgb = lambda k: struct.unpack('<3f', R.c.read(a + f[k], 12))
    pb = struct.unpack('<f', R.c.read(a + f['perpendicular brightness'], 4))[0]
    qb = struct.unpack('<f', R.c.read(a + f['parallel brightness'], 4))[0]
    perp = [c * pb for c in rgb('perpendicular tint color')]
    par = [c * qb for c in rgb('parallel tint color')]
    cube = R.c.dependency(a + f['reflection cube map'])
    if cube is None or (pb <= 0 and qb <= 0):
        return None, None
    if cube.name not in env_cache:
        try:
            im, _ = R.image(cube, 0, target=32)
            px = np.asarray(im.convert('RGB'), dtype=np.float64) / 255.0
            env_cache[cube.name] = [float(x) for x in px.reshape(-1, 3).mean(0)]
        except Exception as ex:  # noqa: BLE001
            env_cache[cube.name] = None
            print('cube map %s not decodable here: %s' % (cube.name, ex))
    env = env_cache[cube.name]
    if env is None:
        return None, dict(cube=cube.name, error='cube map not decodable')
    tint = [(par[i] + (perp[i] - par[i]) * FACING_MEAN) * env[i] for i in range(3)]
    multi = R.c.dependency(a + f['multipurpose map'])
    if multi is not None:
        mi, _ = R.image(multi, 0)
        # PC (v7) multipurpose order: red detail mask, green self-illumination, blue reflection
        # mask, alpha colour change (the Xbox order has reflection in red); on the Wraith red and
        # alpha are a constant 255 and blue varies, which agrees
        mk = np.asarray(mi.resize(size, Image.BILINEAR), dtype=np.float32)[..., 2] / 255.0
    else:
        mk = np.full((size[1], size[0]), 0.5, dtype=np.float32)
    term = mk[..., None] * np.array(tint, dtype=np.float32)[None, None, :] * 255.0 * REFLECT_GAIN
    return term, dict(shader=shader.name, perp=[round(x, 4) for x in perp], par=[round(x, 4) for x in par],
                      env=[round(x, 4) for x in env], cube=cube.name, tint=[round(x, 4) for x in tint],
                      multipurpose=multi.name if multi else None, gain=REFLECT_GAIN, facing_mean=FACING_MEAN,
                      mask_mean=round(float(mk.mean()), 4))


def main(lod='super low',source_folder='src'):
    R = Reader()
    c = R.c
    vehi = c.tag('vehi', VEHI)
    of = R.f('Vehicle')
    mod = c.dependency(vehi.address + of['model'])
    nodes = R.nodes(mod)
    names = [n['name'] for n in nodes]
    world = halo.hierarchy(nodes, [(n['rotation'], n['translation'], 1.0) for n in nodes])
    # the turret: the node chain the weapon/mortar hangs from (names containing 'turret' / 'mortar' / 'gun')
    tnames = [n for n in names if any(w in n for w in ('turret', 'mortar', 'gun'))]
    tnodes = [names.index(n) for n in tnames]
    pivot = halo.transform_point(world[tnodes[0]], (0.0, 0.0, 0.0)) if tnodes else (0.0, 0.0, 0.0)
    parts = R.model(mod, lod)
    sdir = ROOT / 'work' / source_folder
    sdir.mkdir(parents=True, exist_ok=True)
    pos, part, index, tris, parts_seen = [], [], {}, [], []
    bases, base_of, refl, refl_info = [], {}, {}, {}
    env_cache = {}
    sf = R.f('ShaderModel')
    for p in parts:
        s = p['shader']
        if s.group_name in SKIP_GROUPS:
            continue
        if s.name not in base_of:
            bm = c.dependency(s.address + sf['base map']) if s.group_name == 'soso' else None
            bname = bm.name if bm else s.name
            if bname not in [b['name'] for b in bases]:
                im, _ = R.image(bm, 0) if bm else (Image.new('RGBA', (8, 8), (128, 128, 128, 255)), None)
                n = len(bases)
                im.convert('RGB').save(sdir / ('%s_base%d.png' % (KEY, n)))
                bases.append(dict(name=bname, file='%s_base%d.png' % (KEY, n), size=list(im.size)))
                if s.group_name == 'soso':
                    term, info = reflect_term(R, s, im.size, env_cache)
                    a = np.asarray(im.convert('RGB'), dtype=np.float32)
                    if term is not None:
                        a = np.clip(a + term, 0, 255)
                    Image.fromarray(np.round(a).astype(np.uint8)).save(sdir / ('%s_base%d_refl.png' % (KEY, n)))
                    bases[-1]['file_refl'] = '%s_base%d_refl.png' % (KEY, n)
                    bases[-1]['reflection'] = info
            base_of[s.name] = [b['name'] for b in bases].index(bname)
        ids = []
        for v in p['vertices']:
            n0, n1, w0 = v[8], v[9], v[10]
            node = n0 if (w0 >= 0.5 or n1 < 0) else n1
            pk = (1 if node in tnodes else 0, p['region'])
            if pk not in parts_seen:
                parts_seen.append(pk)
            lp = e(v)
            k = (round(lp[0], 4), round(lp[1], 4), round(lp[2], 4), pk)
            if k not in index:
                index[k] = len(pos)
                pos.append(lp)
                part.append(parts_seen.index(pk))
            ids.append(index[k])
        for t in p['triangles']:
            i, j, k = (ids[q] for q in t)
            if len({i, j, k}) == 3:
                tris.append(dict(v=[i, j, k], uv=[[p['vertices'][q][6], p['vertices'][q][7]] for q in t], base=base_of[s.name]))
    # connected pieces within group x region (as bake_vehicles.source)
    par = list(range(len(pos)))

    def root(x):
        while par[x] != x:
            par[x] = par[par[x]]
            x = par[x]
        return x
    for t in tris:
        a, b, cc = t['v']
        for x, y in ((a, b), (b, cc)):
            rx, ry = root(x), root(y)
            if rx != ry:
                par[rx] = ry
    comp, pieces = {}, []
    for i in range(len(pos)):
        k2 = (part[i], root(i))
        if k2 not in comp:
            comp[k2] = len(pieces)
            pieces.append(list(parts_seen[part[i]]))
        part[i] = comp[k2]
    mk = []
    for m in R.markers(mod):
        p = halo.transform_point(world[m['node']], m['translation'])
        nm = m['name']
        seat = (nm in ('driver', 'gunner') or nm.startswith('passenger')) and 'enter' not in nm and 'camera' not in nm
        mk.append(dict(name=nm, pos=[round(x, 4) for x in e(p)], group=1 if m['node'] in tnodes else 0,
                       node=names[m['node']], seat=seat))
    npiv = {n: [round(x, 4) for x in e(halo.transform_point(world[names.index(n)], (0.0, 0.0, 0.0)))] for n in tnames}
    rec = dict(key=KEY, cache='%s (retail PC v7, %s)' % (MAP, c.map.build), model=mod.name, lod=lod,
               pivot=list(e(pivot)), turret_nodes=tnames, nodes=names,
               pos=[list(p) for p in pos], part=part, parts=pieces, bases=bases, tris=tris, markers=mk, node_pivots=npiv)
    (sdir / ('%s.json' % KEY)).write_text(json.dumps(rec))
    print('%s: %d verts %d tris %d parts, bases %s, turret nodes %s, pivot %s' % (
        KEY, len(pos), len(tris), len(pieces), [b['name'] for b in bases], tnames, [round(x, 3) for x in e(pivot)]))
    print('markers', sorted({m['name'] for m in mk}))
    for b in bases:
        print(b['name'], b.get('reflection'))
    lo = [min(p[i] for p in pos) for i in range(3)]
    hi = [max(p[i] for p in pos) for i in range(3)]
    print('bounds', [round(x, 2) for x in lo], [round(x, 2) for x in hi])


if __name__ == '__main__':
    main()
