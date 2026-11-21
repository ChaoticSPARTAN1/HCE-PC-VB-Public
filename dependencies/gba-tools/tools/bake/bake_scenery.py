"""Battle Creek placed objects that are not part of the BSP: scenery, device
machines and device controls, exported as one HFXMESH1 mesh in the same basis
as the SNES render-mesh.bin (X = Halo X, Y = Halo Z (height), Z = Halo Y),
with material ids starting at 65 (after the 65 BSP materials), textures
mat_sNN.png (power of two <= 64) and a per-vertex ambient + sun light.

    python -B tools/bake/bake_scenery.py

Outputs (assets-local/baked/world/): scenery_mesh.bin, scenery_materials.json,
scenery_instances.json, mat_sNN.png. Vehicles, light fixtures, sound scenery,
netgame flags/equipment and not-placed instances are listed and skipped.
"""
import json
import math
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from PIL import Image  # noqa: E402

import halo, raster, pixel, materials  # noqa: E402
from common import out_path, write_json, Timer  # noqa: E402
import bake_world  # noqa: E402  (shared compositing helpers: bake_senv, bake_transparent, pot_size, box_rgba)

FIRST_MATERIAL = 65
TRIANGLE_LIMIT = 65535
AMBIENT = 0.45
SUN = 0.55
SUN_TINT = (1.0, 0.97, 0.90)
SKY_FILL = (0.92, 0.95, 1.0)

KINDS = [  # (instances block, palette block, instance struct, palette struct)
    ('scenery', 'scenery palette', 'ScenarioScenery', 'ScenarioSceneryPalette'),
    ('machines', 'machine palette', 'ScenarioMachine', 'ScenarioMachinePalette'),
    ('controls', 'control palette', 'ScenarioControl', 'ScenarioControlPalette'),
]
SKIPPED_KINDS = [('vehicles', 'vehicle palette', 'ScenarioVehicle', 'ScenarioVehiclePalette', 'vehicles are dynamic objects'),
                 ('light fixtures', 'light fixture palette', 'ScenarioLightFixture', 'ScenarioLightFixturePalette', 'light fixtures are not geometry here'),
                 ('sound scenery', 'sound scenery palette', 'ScenarioSoundScenery', 'ScenarioSoundSceneryPalette', 'sound emitters')]


def sun_direction(cache):
    """Direction TOWARD the sun from the scenario sky's first light (Euler yaw/pitch), or a default."""
    sf = cache.fields('Scenario')
    skies = cache.block(cache.map.scenario.address + sf['skies'], 'ScenarioSky', 8)
    if skies:
        sky = cache.dependency(skies[0])
        kf = cache.fields('Sky')
        lights = cache.block(sky.address + kf['lights'], 'SkyLight', 8)
        if lights:
            lf = cache.fields('SkyLight')
            yaw, pitch = struct.unpack('<2f', cache.read(lights[0] + lf['direction'], 8))
            colour = struct.unpack('<3f', cache.read(lights[0] + lf['color'], 12))
            # Halo light direction is the direction the light travels; invert for "toward the sun"
            d = (math.cos(yaw) * math.cos(pitch), math.sin(yaw) * math.cos(pitch), math.sin(pitch))
            toward = (-d[0], -d[1], -d[2])
            if toward[2] < 0:   # keep the sun above the horizon for the bake
                toward = d
            return raster.normalize(toward), colour, sky.name
    return raster.normalize((0.3, 0.2, 0.93)), (1.0, 1.0, 1.0), None


def object_model(cache, tag):
    """Model tag of a scenery/machine/control object tag (Object-derived struct)."""
    kind = cache.defs.fourcc_struct(tag.group)
    if kind is None:
        return None
    try:
        f = cache.fields(kind)
    except KeyError:
        return None
    if 'model' not in f:
        return None
    return cache.dependency(tag.address + f['model'])


def material_reader(cache, tag):
    """Keep the shader tag; textures are baked once per distinct shader later."""
    m = materials.solid_material((128, 128, 128))
    m['name'] = tag.name
    m['group'] = tag.group_name
    m['tag'] = tag
    return m


def bake_shader_texture(cache, tag):
    """Texture + info for a scenery shader. senv/sotr/schi reuse bake_world; soso: base map; sgla: tint."""
    g = tag.group_name
    if g == 'senv':
        im, info = bake_world.bake_senv(cache, tag)
    elif g in ('sotr', 'schi'):
        im, info = bake_world.bake_transparent(cache, tag)
        # Chicago/generic decals on props (leaf cards, teleporter energy) are usually alpha-blended, not lights:
        # only call them emissive when the shader declares emitted light.
        sf = cache.fields('Shader')
        emitted = struct.unpack('<3f', cache.read(tag.address + sf['color of emitted light'], 12))
        if not any(emitted):
            info['emissive'] = False
            info['emissive_rgb'] = [0, 0, 0]
        # restore the first map's alpha for cutout cards
        kind = 'ShaderTransparentGeneric' if g == 'sotr' else 'ShaderTransparentChicago'
        f = cache.fields(kind); mf = cache.fields(kind + 'Map')
        rows = cache.block(tag.address + f['maps'], kind + 'Map', 16)
        bitmap = cache.dependency(rows[0] + mf['map']) if rows else None
        if bitmap is not None and info.get('blend') == 'alpha':
            src = cache.image(bitmap, 0).convert('RGBA')
            a = bake_world.box_rgba(src, im.size).split()[3]
            im.putalpha(a.point(lambda v: 255 if v >= 128 else 0))
            info['alpha_test'] = True
    elif g == 'soso':
        m = materials.read_material(cache, tag, target=256)
        f = cache.fields('ShaderModel')
        base = cache.dependency(tag.address + f['base map'])
        src = cache.image(base, 0).convert('RGBA') if base else Image.new('RGBA', (8, 8), (128, 128, 128, 255))
        size = bake_world.pot_size(src.width, src.height)
        im = bake_world.box_rgba(src, size)
        alpha_test = m.get('alpha_test', 0) > 0
        px = im.load()
        for y in range(im.height):
            for x in range(im.width):
                r, gg, b, a = px[x, y]
                px[x, y] = (r, gg, b, (255 if a >= 128 else 0) if alpha_test else 255)
        illum = m.get('illum') or (0, 0, 0)
        info = dict(shader_group='soso', alpha_test=alpha_test, two_sided=bool(m.get('two_sided')), blend=None,
                    emissive=False, emissive_rgb=[int(255 * min(1, c)) for c in illum] if any(illum) else [0, 0, 0],
                    base_map=base.name if base else None, uv_scale=list(m['scale']))
    elif g == 'sgla':
        m = materials.read_material(cache, tag, target=64)
        t = m['texture'].px[0]
        im = Image.new('RGBA', (4, 4), (t[0], t[1], t[2], 255))
        info = dict(shader_group='sgla', alpha_test=False, two_sided=True, blend='alpha', emissive=True,
                    emissive_rgb=[int(255 * min(1, c)) for c in m['emissive']], base_map=None)
    elif g == 'swat':
        im, info = bake_world.bake_water(cache, tag)
    else:
        im = Image.new('RGBA', (8, 8), (128, 128, 128, 255))
        info = dict(shader_group=g, alpha_test=False, two_sided=False, blend=None, emissive=False, emissive_rgb=[0, 0, 0], base_map=None)
    info.setdefault('uv_scale', [1.0, 1.0])
    info.setdefault('blend', None)
    info.setdefault('two_sided', False)
    return im, info


def placements(cache):
    """Every placed instance of the three geometry kinds plus the skipped kinds (for the listing)."""
    sf = cache.fields('Scenario')
    sa = cache.map.scenario.address
    rows = []
    for block, palette, kind, pkind in KINDS:
        pal = [cache.dependency(a) for a in cache.block(sa + sf[palette], pkind, 256)]
        f = cache.fields(kind)
        for i, a in enumerate(cache.block(sa + sf[block], kind, 4096)):
            t = struct.unpack('<h', cache.read(a + f['type'], 2))[0]
            not_placed = struct.unpack('<H', cache.read(a + f['not placed'], 2))[0]
            pos = struct.unpack('<3f', cache.read(a + f['position'], 12))
            rot = struct.unpack('<3f', cache.read(a + f['rotation'], 12))
            row = dict(kind=block, index=i, palette_index=t, tag=None, model=None, position=list(pos),
                       rotation_deg=[math.degrees(r) for r in rot], rotation=rot, skipped=None, triangles=0)
            if not 0 <= t < len(pal) or pal[t] is None:
                row['skipped'] = 'palette entry missing'
            else:
                row['tag'] = pal[t].group_name + ' ' + pal[t].name
                row['_tag'] = pal[t]
                if not_placed & 0xF:
                    row['skipped'] = 'not placed (flags 0x%x)' % not_placed
            rows.append(row)
    for block, palette, kind, pkind, reason in SKIPPED_KINDS:
        try:
            pal = [cache.dependency(a) for a in cache.block(sa + sf[palette], pkind, 256)]
            f = cache.fields(kind)
            for i, a in enumerate(cache.block(sa + sf[block], kind, 4096)):
                t = struct.unpack('<h', cache.read(a + f['type'], 2))[0]
                pos = struct.unpack('<3f', cache.read(a + f['position'], 12))
                rows.append(dict(kind=block, index=i, palette_index=t, tag=(pal[t].group_name + ' ' + pal[t].name) if 0 <= t < len(pal) and pal[t] else None,
                                 model=None, position=list(pos), rotation_deg=None, skipped=reason, triangles=0))
        except KeyError:
            pass
    return rows


def place(parts, rotation, position):
    basis = raster.basis_from_angles(*rotation)
    f, l, u = basis
    out = []
    for p in parts:
        verts = []
        for v in p['vertices']:
            x, y, z = v[0], v[1], v[2]
            nx, ny, nz = v[3], v[4], v[5]
            wx = x * f[0] + y * l[0] + z * u[0] + position[0]
            wy = x * f[1] + y * l[1] + z * u[1] + position[1]
            wz = x * f[2] + y * l[2] + z * u[2] + position[2]
            wnx = nx * f[0] + ny * l[0] + nz * u[0]
            wny = nx * f[1] + ny * l[1] + nz * u[1]
            wnz = nx * f[2] + ny * l[2] + nz * u[2]
            verts.append((wx, wy, wz, wnx, wny, wnz) + tuple(v[6:]))
        out.append(dict(p, vertices=verts))
    return out


def main():
    cache = halo.Cache('beavercreek')
    sun, sun_colour, sky_name = sun_direction(cache)
    rows = placements(cache)
    model_cache = {}
    shader_ids = {}
    shader_tags = []
    vertices = []
    triangles = []
    kept = 0
    with Timer('scenery instances'):
        for row in rows:
            if row['skipped']:
                continue
            tag = row.pop('_tag')
            model = object_model(cache, tag)
            if model is None:
                row['skipped'] = 'object has no model'
                continue
            row['model'] = model.name
            if model.name not in model_cache:
                parts = cache.model(model.name, material_reader=material_reader)
                posed = halo.skin_parts(parts, halo.bind_pose(cache, model))
                model_cache[model.name] = posed
            posed = model_cache[model.name]
            placed = place(posed, row['rotation'], row['position'])
            tri_count = 0
            for p in placed:
                stag = p['material']['tag']
                if stag.name not in shader_ids:
                    shader_ids[stag.name] = FIRST_MATERIAL + len(shader_tags)
                    shader_tags.append(stag)
                mid = shader_ids[stag.name]
                start = len(vertices)
                su, sv = p['material'].get('scale', (1.0, 1.0)) if p['material']['group'] != 'orig' else (1.0, 1.0)
                for v in p['vertices']:
                    n = raster.normalize(v[3:6])
                    lambert = max(0.0, n[0] * sun[0] + n[1] * sun[1] + n[2] * sun[2])
                    skyf = 0.5 + 0.5 * n[2]
                    light = [min(1.0, AMBIENT * (0.8 + 0.4 * skyf) * SKY_FILL[i] + SUN * lambert * SUN_TINT[i] * min(1.0, sun_colour[i] if any(sun_colour) else 1.0))
                             for i in range(3)]
                    # basis: X = Halo X, Y = Halo Z (height), Z = Halo Y, same as render-mesh.bin
                    vertices.append((v[0], v[2], v[1], n[0], n[2], n[1], v[6], v[7], light[0], light[1], light[2]))
                for a, b, c in p['triangles']:
                    triangles.append((start + a, start + b, start + c, mid))
                tri_count += len(p['triangles'])
            row['triangles'] = tri_count
            kept += 1
    for row in rows:
        row.pop('_tag', None)
        row.pop('rotation', None)
    if len(triangles) > TRIANGLE_LIMIT:
        raise ValueError('scenery triangles %d exceed %d; drop instances' % (len(triangles), TRIANGLE_LIMIT))
    # textures
    mats = []
    with Timer('scenery materials'):
        for i, stag in enumerate(shader_tags):
            im, info = bake_shader_texture(cache, stag)
            name = 'mat_s%02d.png' % i
            pixel.save(im, out_path('world/' + name))
            row = dict(id=FIRST_MATERIAL + i, shader=stag.name, shader_group=stag.group_name, texture=name, size=list(im.size),
                       triangles=sum(1 for t in triangles if t[3] == FIRST_MATERIAL + i))
            row.update({k: info[k] for k in ('uv_scale', 'emissive', 'emissive_rgb', 'alpha_test', 'two_sided', 'blend') if k in info})
            row['base_map'] = info.get('base_map')
            mats.append(row)
    blob = bytearray(struct.pack('<8s3I', b'HFXMESH1', len(vertices), len(triangles), len(mats)))
    for v in vertices:
        if not all(math.isfinite(c) for c in v):
            raise ValueError('non-finite vertex')
        blob.extend(struct.pack('<11f', *v))
    for t in triangles:
        blob.extend(struct.pack('<4I', *t))
    out_path('world/scenery_mesh.bin').write_bytes(blob)
    # verify by parsing back
    magic, nv, nt, nm = struct.unpack_from('<8s3I', blob, 0)
    assert magic == b'HFXMESH1' and nv == len(vertices) and nt == len(triangles) and nm == len(mats)
    vs = [struct.unpack_from('<11f', blob, 20 + i * 44) for i in range(nv)]
    ts = [struct.unpack_from('<4I', blob, 20 + nv * 44 + i * 16) for i in range(nt)]
    assert all(max(t[:3]) < nv and FIRST_MATERIAL <= t[3] < FIRST_MATERIAL + nm for t in ts)
    lo = [min(v[i] for v in vs) for i in range(3)] if vs else [0, 0, 0]
    hi = [max(v[i] for v in vs) for i in range(3)] if vs else [0, 0, 0]
    write_json('world/scenery_materials.json', dict(
        first_material_id=FIRST_MATERIAL, count=len(mats), materials=mats,
        note='ids continue after the 65 BSP materials of world/materials.json; textures cover base UV [0,1] times uv_scale'))
    write_json('world/scenery_instances.json', dict(
        source=cache.map.scenario.name, sky=sky_name, sun_toward=list(sun), lighting='vertex rgb = ambient %.2f (sky-weighted) + %.2f * max(0, n.sun), warm sun tint' % (AMBIENT, SUN),
        basis='HFXMESH1 as render-mesh.bin: X = Halo X, Y = Halo Z (height), Z = Halo Y; source units; triangle winding retained',
        placement='model bind pose, rotation = basis_from_angles(yaw, pitch, roll) rows (world = x*forward + y*left + z*up) + position',
        vertices=nv, triangles=nt, bounds_min=lo, bounds_max=hi, kept=kept,
        skipped=sum(1 for r in rows if r['skipped']), instances=rows))
    print('kept %d instances, %d vertices, %d triangles, %d materials (ids %d..%d); bounds %s..%s' % (
        kept, nv, nt, nm, FIRST_MATERIAL, FIRST_MATERIAL + nm - 1, [round(c, 1) for c in lo], [round(c, 1) for c in hi]))
    for r in rows:
        if r['skipped']:
            print('  skip', r['kind'], r['index'], r['tag'], '-', r['skipped'])
    return rows, mats


if __name__ == '__main__':
    main()
