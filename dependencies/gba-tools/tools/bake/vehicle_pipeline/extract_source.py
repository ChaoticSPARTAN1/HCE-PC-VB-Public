"""Step 0 (plain Python, not bpy): read each vehicle's source model from the user's own
cache files with the project's reader (bake_vehicles.source, imported read-only) and
write it as a neutral interchange file for the Blender scripts:

  work/src/<key>.json        positions (engine-local: x right, y up, z forward), parts,
                             triangles with raw (wrapping) UVs and base-map index, pivot
  work/src/<key>_base<N>.png the shader base maps at full resolution
  work/cinematic/<key>*.json/png  snapshot of the round-3 CINEMATIC meshes (read-only copy)

    python -B scripts/extract_source.py [key ...]

Env: HCE_VEH_PROJ = the vehicles3d project root (default ../api-worker/vehicles3d/proj).
Run with -B so nothing (no __pycache__) is written into the reader's folder.
"""
import json, os, shutil, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
from pipeline_config import WORK as ROOT
from pipeline_config import PROJECT as PROJ
sys.dont_write_bytecode = True
sys.path.insert(0, str(PROJ / 'tools' / 'bake'))
import bake_vehicles as BV  # noqa: E402
from PIL import Image  # noqa: E402

KEYS = ['warthog', 'rwarthog', 'ghost', 'scorpion', 'banshee', 'turret']
# Covenant vehicles: albedo + a derived reflection term (the coordinator's rule, see reflect_term)
REFLECT_KEYS = ('ghost', 'banshee', 'turret')
REFLECT_GAIN = 0.8          # raster.REFLECT_GAIN (the viewmodel/pickup rasteriser's reflection gain)
FACING_MEAN = 0.5           # mean |n . view| over the camera-facing hemisphere


def reflect_term(cache, shader, size):
    """The project's reflection rule (tools/bake/raster.py, materials.read_material) with the
    view term averaged: per texel, (par + (perp - par) * 0.5) * env * mask * 255 * 0.8, where
    perp / par are the shader's reflection tints times their brightness, env the mean colour
    of the shader's own reflection cube map, mask the multipurpose map's red channel
    (Xbox order: reflection mask; 0.5 when there is no multipurpose map). Returns an
    HxWx3 float array (0..255 units) at the base map's size, and the parameters."""
    import numpy as np
    import materials
    m = materials.read_material(cache, shader, target=256)
    if not m.get('reflect'):
        return None, None
    perp, par, env = m['reflect']
    tint = [(par[i] + (perp[i] - par[i]) * FACING_MEAN) * env[i] for i in range(3)]
    f = cache.fields('ShaderModel')
    multi = cache.dependency(shader.address + f['multipurpose map'])
    if multi is not None:
        mk = np.asarray(cache.image(multi, 0).convert('RGBA').resize(size, Image.BILINEAR), dtype=np.float32)[..., 0] / 255.0
    else:
        mk = np.full((size[1], size[0]), 0.5, dtype=np.float32)
    term = mk[..., None] * np.array(tint, dtype=np.float32)[None, None, :] * 255.0 * REFLECT_GAIN
    return term, dict(shader=shader.name, perp=[round(x, 4) for x in perp], par=[round(x, 4) for x in par],
                      env=[round(x, 4) for x in env], tint=[round(x, 4) for x in tint],
                      multipurpose=multi.name if multi else None, gain=REFLECT_GAIN, facing_mean=FACING_MEAN,
                      mask_mean=round(float(mk.mean()), 4))


def node_pivots(key):
    """Bind-pose origins of the turret nodes (engine-local), e.g. the gun's yaw and pitch
    frames; the round-3 format carries only the first (pivot), these are for the engine."""
    import halo
    cname, model, _, turret_nodes = BV.VEHICLES[key]
    cache = halo.Cache(cname)
    tag = cache.tag('mode', model)
    nodes = cache.model_nodes(tag)
    names = [n['name'] for n in nodes]
    world = halo.hierarchy(nodes, [(n['rotation'], n['translation'], 1.0) for n in nodes])
    out = {}
    for n in turret_nodes:
        if n in names:
            p = halo.transform_point(world[names.index(n)], (0.0, 0.0, 0.0))
            out[n] = [round(-p[1], 4), round(p[2], 4), round(p[0], 4)]
    return out


def markers(key):
    """The model's markers in engine-local axes at the bind pose (as bake_vehicles.source
    places the nodes), with their group (1 = a turret node: turns with the turret).
    Seat markers ('driver', 'gunner', 'passenger*' without 'enter' / 'camera') are flagged."""
    import halo
    cname, model, _, turret_nodes = BV.VEHICLES[key]
    cache = halo.Cache(cname)
    tag = cache.tag('mode', model)
    nodes = cache.model_nodes(tag)
    names = [n['name'] for n in nodes]
    world = halo.hierarchy(nodes, [(n['rotation'], n['translation'], 1.0) for n in nodes])
    tn = {names.index(n) for n in turret_nodes if n in names}
    out = []
    for m in cache.markers(tag):
        p = halo.transform_point(world[m['node']], m['translation'])
        nm = m['name']
        seat = (nm in ('driver', 'gunner') or nm.startswith('passenger')) and 'enter' not in nm and 'camera' not in nm
        out.append(dict(name=nm, pos=[round(-p[1], 4), round(p[2], 4), round(p[0], 4)], group=1 if m['node'] in tn else 0,
                        node=names[m['node']], seat=seat))
    return out


def reflected_bases(key, src, lod='super low'):
    """Per base map: base + reflect_term of the first drawn soso shader using it, clamped."""
    import numpy as np
    import halo
    cname, model = BV.VEHICLES[key][:2]
    cache = halo.Cache(cname)
    f = cache.fields('ShaderModel')
    out, info = {}, {}
    for raw in cache.model(model, lod=lod):
        s = raw['shader']
        if s.group_name != 'soso' or s.group_name in BV.SKIP_GROUPS:
            continue
        base = cache.dependency(s.address + f['base map'])
        bname = base.name if base else s.name
        if bname not in src['bases'] or bname in out:
            continue
        im = src['bases'][bname]
        term, p = reflect_term(cache, s, im.size)
        a = np.asarray(im, dtype=np.float32)
        if term is not None:
            a = np.clip(a + term, 0, 255)
        out[bname] = Image.fromarray(np.round(a).astype(np.uint8))
        info[bname] = p
    for b in src['bases']:
        out.setdefault(b, src['bases'][b])
    return out, info


def main(keys):
    sdir = ROOT / 'work' / 'src'
    cdir = ROOT / 'work' / 'cinematic'
    sdir.mkdir(parents=True, exist_ok=True)
    cdir.mkdir(parents=True, exist_ok=True)
    for key in keys:
        src = BV.source(key)
        bnames = list(src['bases'])
        for n, b in enumerate(bnames):
            src['bases'][b].save(sdir / ('%s_base%d.png' % (key, n)))
        rec = dict(key=key, cache=src['cache'], model=src['model'], lod='super low', pivot=list(src['pivot']),
                   turret_nodes=list(BV.VEHICLES[key][3]),
                   pos=[list(p) for p in src['pos']], part=src['part'], parts=[list(p) for p in src['parts']],
                   bases=[dict(name=b, file='%s_base%d.png' % (key, n), size=list(src['bases'][b].size)) for n, b in enumerate(bnames)],
                   tris=[dict(v=list(t[:3]), uv=[list(c) for c in t[3:6]], base=bnames.index(t[6])) for t in src['tris']])
        rec['markers'] = markers(key)
        rec['node_pivots'] = node_pivots(key)
        if key in REFLECT_KEYS:
            refl, info = reflected_bases(key, src)
            for n, b in enumerate(bnames):
                refl[b].save(sdir / ('%s_base%d_refl.png' % (key, n)))
                rec['bases'][n]['file_refl'] = '%s_base%d_refl.png' % (key, n)
                rec['bases'][n]['reflection'] = info.get(b)
            # the CINEMATIC atlas with the same term: bake_vehicles.pages_for on the derived bases
            pages, _ = BV.pages_for(dict(src, bases=refl))
            pages = BV.lift(pages)
            atlas = Image.new('RGB', (BV.PAGE, BV.PAGE * len(pages)))
            for k, p in enumerate(pages):
                atlas.paste(p, (0, k * BV.PAGE))
            atlas.save(cdir / ('%s_atlas_refl.png' % key))
        (sdir / ('%s.json' % key)).write_text(json.dumps(rec))
        from pipeline_config import BAKED
        bdir = BAKED / 'vehicles'
        for f in ('%s.json' % key, '%s_far.json' % key, '%s_atlas.png' % key):
            if (bdir / f).is_file():
                shutil.copy2(bdir / f, cdir / f)
        print('%-9s %d verts %d tris %d parts %d bases %s' % (key, len(rec['pos']), len(rec['tris']), len(rec['parts']),
                                                          len(bnames), [b['size'] for b in rec['bases']]))


if __name__ == '__main__':
    main(sys.argv[1:] or KEYS)
