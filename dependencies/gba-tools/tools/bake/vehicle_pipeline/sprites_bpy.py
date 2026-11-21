r"""Far-distance sprite cells rendered in Blender from the CINEMATIC mesh with its own atlas
(Covenant types: the atlas with the derived reflection term) and its per-triangle light
levels, so no shape or colour is invented. Headless:

  "C:\Program Files\Blender Foundation\Blender 5.2\blender.exe" -b --factory-startup --python scripts/sprites_bpy.py -- <type>

Cells are orthographic, centred on the mesh origin (the anchor), one fixed scale per vehicle
and size (the bounding sphere about the origin fills the cell), rendered at SUPER x the cell
size with a transparent background; scripts/sprite_sheet.py downsamples and assembles them.
The cell list (orientation, size, turret yaw) comes from sprite_cells() and is written to
work/sprites/<type>/cells.json. A cell's orientation is the camera in the vehicle's frame:
yaw (azimuth, 0 = camera in front, +90 = on the vehicle's right), pitch (elevation, + =
above) and roll (the camera's rotation about its view axis, i.e. the vehicle's bank as seen).
"""
import json
import math
import os
import sys
from pathlib import Path

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import vehremesh as V  # noqa: E402

SUPER = 4
YAWS = [i * 22.5 for i in range(16)]
MAIN_PITCH = [-12, 0, 12]
EXTRA_PITCH = [-90, -60, -30, 30, 60, 90]
ROLLS_ALL = [90, -90, 180]
ROLLS_BANK = [30, -30]
BANKERS = ('ghost', 'banshee')
TURRET_TYPES = ('scorpion', 'turret', 'wraith')
TURRET_YAWS = [45 * i for i in range(1, 8)]


def sprite_cells(key):
    """Every rendered cell. part: 'full' (whole vehicle, turret at rest), 'hull' (turret
    hidden: the main set of the turret types, composited with a 'turret' cell at run time)
    or 'turret' (the turret group alone, centred on its pivot, yaw = camera yaw relative
    to the turret). All 16 yaws are rendered; sprite_sheet.py drops the mirror halves of
    symmetric types."""
    cells = []
    comp = key in TURRET_TYPES

    def add(size, yaw, pitch, roll, part, set_):
        cells.append(dict(size=size, yaw=yaw, pitch=pitch, roll=roll, turret_yaw=0, part=part, set=set_))
    for p in MAIN_PITCH:                                   # main set: both sizes
        for y in YAWS:
            add(48, y, p, 0, 'hull' if comp else 'full', 'main')
            add(24, y, p, 0, 'hull' if comp else 'full', 'main')
    for p in EXTRA_PITCH:                                  # extreme pitch: 24 px
        for y in YAWS:
            add(24, y, p, 0, 'full', 'pitch')
    rolls = ROLLS_ALL + (ROLLS_BANK if key in BANKERS else [])
    for r in rolls:                                        # on its side / upside down / bank: 24 px
        for p in MAIN_PITCH + EXTRA_PITCH:
            for y in YAWS:
                add(24, y, p, r, 'full', 'bank' if abs(r) == 30 else 'roll')
    if comp:                                               # turret cells for the composite (upright pitches)
        for p in MAIN_PITCH:
            for y in YAWS:
                add(48, y, p, 0, 'turret', 'turret')
                add(24, y, p, 0, 'turret', 'turret')
    for i, c in enumerate(cells):
        c['index'] = i
    return cells


def basis(yaw, pitch, roll):
    """Camera frame in engine axes (vehicle_fidelity.view_basis, then the roll about d)."""
    y, p, r = math.radians(yaw), math.radians(pitch), math.radians(roll)
    d = np.array([math.sin(y) * math.cos(p), math.sin(p), math.cos(y) * math.cos(p)])
    right = np.array([math.cos(y), 0.0, -math.sin(y)])
    if abs(pitch) >= 89.9:                                 # straight above / below: right as at that yaw
        right = np.array([math.cos(y), 0.0, -math.sin(y)])
    up = np.cross(d, right)
    cr, sr = math.cos(r), math.sin(r)
    return cr * right + sr * up, -sr * right + cr * up, d


def page_material(name, img):
    m = bpy.data.materials.new(name)
    try:
        m.use_nodes = True
    except AttributeError:
        pass
    nt = m.node_tree
    nt.nodes.clear()
    tex = nt.nodes.new('ShaderNodeTexImage')
    tex.image = img
    tex.interpolation = 'Closest'
    tex.extension = 'REPEAT'
    attr = nt.nodes.new('ShaderNodeAttribute')
    attr.attribute_name = 'light'
    mul = nt.nodes.new('ShaderNodeMix')
    mul.data_type = 'RGBA'
    mul.blend_type = 'MULTIPLY'
    mul.inputs['Factor'].default_value = 1.0
    em = nt.nodes.new('ShaderNodeEmission')
    out = nt.nodes.new('ShaderNodeOutputMaterial')
    nt.links.new(tex.outputs['Color'], mul.inputs['A'])
    nt.links.new(attr.outputs['Color'], mul.inputs['B'])
    nt.links.new(mul.outputs['Result'], em.inputs['Color'])
    nt.links.new(em.outputs['Emission'], out.inputs['Surface'])
    return m


def build(key):
    plus = V.OUT / ('%s_cinematic.json' % key)            # CINEMATIC+ when made (cinematic_plus.py)
    rec = json.loads((plus if plus.is_file() else V.CIN / ('%s.json' % key)).read_text())
    ap = V.CIN / ('%s_atlas_refl.png' % key)
    ap = ap if ap.is_file() else V.CIN / ('%s_atlas.png' % key)
    atlas = bpy.data.images.load(str(ap))
    w, h = atlas.size
    px = np.array(atlas.pixels[:], dtype=np.float32).reshape(h, w, 4)
    npg = max(1, h // 64)
    pages = []
    for k in range(npg):                                   # page k = rows k*64.. from the top
        img = bpy.data.images.new('page%d' % k, 64, 64, alpha=True)
        img.colorspace_settings.name = atlas.colorspace_settings.name
        blk = px[h - (k + 1) * 64:h - k * 64]
        img.pixels[:] = blk.ravel()
        pages.append(img)
    me = bpy.data.meshes.new('CIN_SPRITE_' + key)
    verts = [V.e2b(v) for v in rec['verts']]
    me.from_pydata(verts, [], [t['v'] for t in rec['tris']])
    uvl = me.uv_layers.new(name='uv')
    la = me.color_attributes.new('light', 'FLOAT_COLOR', 'CORNER')
    for k in range(npg):
        me.materials.append(page_material('SPR_%s_%d' % (key, k), pages[k]))
    for f, t in zip(me.polygons, rec['tris']):
        f.material_index = t.get('page', 0)
        lv = max(1, min(15, int(round(t['light'] * 15)))) / 15.0
        for li, (u, v) in zip(f.loop_indices, t['uv']):
            uvl.data[li].uv = (u / 64.0, 1.0 - v / 64.0)
            la.data[li].color = (lv, lv, lv, 1.0)
    ob = bpy.data.objects.new('CIN_SPRITE_' + key, me)
    bpy.context.scene.collection.objects.link(ob)
    tur = None
    if rec['turret_vertices']:                             # the turret group as its own object
        import bmesh
        bm = bmesh.new()
        bm.from_mesh(me)
        nh = len(rec['verts']) - rec['turret_vertices']
        bm.verts.ensure_lookup_table()
        tb = bm.copy()
        bmesh.ops.delete(bm, geom=[v for v in bm.verts if v.index >= nh], context='VERTS')
        tb.verts.ensure_lookup_table()
        bmesh.ops.delete(tb, geom=[v for v in tb.verts if v.index < nh], context='VERTS')
        hm = bpy.data.meshes.new('HULL_' + key)
        tm = bpy.data.meshes.new('TURRET_' + key)
        bm.to_mesh(hm)
        tb.to_mesh(tm)
        for mm in (hm, tm):
            for mat in me.materials:
                mm.materials.append(mat)
        bm.free()
        tb.free()
        hull = bpy.data.objects.new('HULL_' + key, hm)
        tur = bpy.data.objects.new('TURRET_' + key, tm)
        bpy.context.scene.collection.objects.link(hull)
        bpy.context.scene.collection.objects.link(tur)
        bpy.data.objects.remove(ob, do_unlink=True)
        ob = hull
    return rec, ob, tur


def turret_keys(rec, ob):
    """Shape keys turning the turret group (group 1 vertices) about the pivot's up axis."""
    g = rec.get('groups') or [0] * (len(rec['verts']) - rec['turret_vertices']) + [1] * rec['turret_vertices']
    ob.shape_key_add(name='Basis')
    piv = np.array(rec['pivot'])
    for ty in TURRET_YAWS:
        sk = ob.shape_key_add(name='t%d' % ty)
        a = math.radians(ty)
        ca, sa = math.cos(a), math.sin(a)
        for i, v in enumerate(rec['verts']):
            if g[i] != 1:
                continue
            x, y, z = np.array(v) - piv
            q = piv + np.array([x * ca + z * sa, y, -x * sa + z * ca])   # yaw about engine up (y)
            sk.data[i].co = V.e2b(q)
        sk.value = 0.0


def render(key, limit=0, detail=False, detail_pitches=None, detail_extension=False):
    V.reset_scene()
    sc = bpy.context.scene
    # Cycles on the CPU, 1 sample per pixel at SUPER x the cell size with a 0-width pixel
    # filter: pixel-centre point sampling (the GBA rasteriser's rule), box-filtered later.
    # (EEVEE took about 2.5 s per frame headless on this machine.)
    sc.render.engine = os.environ.get('SPRITE_ENGINE', 'CYCLES')
    if sc.render.engine == 'CYCLES':
        sc.cycles.device = 'CPU'
        sc.cycles.samples = 1
        sc.cycles.use_denoising = False
        sc.cycles.pixel_filter_type = 'BOX'
        sc.cycles.filter_width = 0.01
        sc.cycles.max_bounces = 0
        sc.cycles.use_adaptive_sampling = False
        try:
            sc.cycles.sampling_pattern = 'SOBOL_BURLEY'
        except TypeError:
            pass
        sc.render.use_persistent_data = True
    sc.render.film_transparent = True
    sc.render.image_settings.file_format = 'PNG'
    sc.render.image_settings.color_mode = 'RGBA'
    sc.view_settings.view_transform = 'Standard'
    sc.render.resolution_percentage = 100
    try:
        sc.eevee.taa_render_samples = 1
    except AttributeError:
        pass
    try:
        sc.render.filter_size = 0.0
    except AttributeError:
        pass
    if detail:
        import detail_bpy
        rec,ob,tur=detail_bpy.build(key)
    else:rec, ob, tur = build(key)
    composite=tur is not None
    # the cell is centred on the bounding-box centre of the vehicle (every turret yaw); the
    # anchor (the mesh origin) is recorded per cell by sprite_sheet.py
    allv = [np.array(v) for v in rec['verts']]
    if composite:                                         # the turret turned through a full circle
        piv = np.array(rec['pivot'])
        nh = len(rec['verts']) - rec['turret_vertices']
        for ty in range(0, 360, 15):
            a = math.radians(ty)
            for v in rec['verts'][nh:]:
                q = np.array(v) - piv
                allv.append(piv + np.array([q[0] * math.cos(a) + q[2] * math.sin(a), q[1], -q[0] * math.sin(a) + q[2] * math.cos(a)]))
    A = np.array(allv)
    centre = (A.min(0) + A.max(0)) / 2
    if composite:               # hull cells centred on the pivot: the turret composites at a whole-pixel offset
        centre = np.array(rec['pivot'], dtype=np.float64)
    radius = float(np.sqrt(((A - centre) ** 2).sum(1)).max()) * 1.04
    cb = np.array(V.e2b(centre))
    pb = np.array(V.e2b(rec['pivot']))
    cam_data = bpy.data.cameras.new('cam')
    cam_data.type = 'ORTHO'
    cam_data.ortho_scale = 2 * radius
    cam_data.clip_start = 0.01
    cam_data.clip_end = 100
    cam = bpy.data.objects.new('cam', cam_data)
    sc.collection.objects.link(cam)
    sc.camera = cam
    from mathutils import Matrix
    cells = detail_bpy.cells(key,composite,detail_pitches or (-15,0,15)) if detail else sprite_cells(key)
    # turret cells: same pixels per world unit as the hull cells, sized (multiple of 8) to
    # hold the turret about its pivot at any yaw
    if rec['turret_vertices']:
        piv = np.array(rec['pivot'])
        r_t = max(float(np.linalg.norm(np.array(v) - piv)) for v in rec['verts'][len(rec['verts']) - rec['turret_vertices']:]) * 1.04
        for c in cells:
            c['scale_size'] = c['size']
            if c['part'] == 'turret':
                c['size'] = int(math.ceil(c['scale_size'] * r_t / radius / 8.0) * 8)
    if limit:
        cells = cells[:limit]
    od = V.ROOT / 'work' / ('detail_extension_sprites' if detail_extension else 'detail_sprites' if detail else 'sprites') / key
    od.mkdir(parents=True, exist_ok=True)
    table = {}

    def pose(c):
        r, u, d = basis(c['yaw'], c['pitch'], c['roll'])
        rb, ub, db = (np.array(V.e2b(x)) for x in (r, u, d))
        loc = (pb if c['part'] == 'turret' else cb) + db * (radius * 4)
        cam_data.ortho_scale = 2 * radius * c['size'] / c.get('scale_size', c['size'])
        cam.matrix_world = Matrix(((rb[0], ub[0], db[0], loc[0]), (rb[1], ub[1], db[1], loc[1]),
                                   (rb[2], ub[2], db[2], loc[2]), (0, 0, 0, 1)))
        ob.hide_render = c['part'] == 'turret'
        if tur is not None:
            tur.hide_render = c['part'] == 'hull'

    def on_frame(scene, *_):
        c = table.get(scene.frame_current)
        if c is not None:
            pose(c)
    bpy.app.handlers.frame_change_pre.append(on_frame)
    # one animation render per cell size (one scene sync): frame n = the n-th cell of that size
    for size in sorted({c['size'] for c in cells}, reverse=True):
        group = [c for c in cells if c['size'] == size]
        table.clear()
        for n, c in enumerate(group, 1):
            table[n] = c
            c['frame_file'] = 's%d_%04d.png' % (size, n)
        sc.frame_start, sc.frame_end = 1, len(group)
        sc.render.resolution_x = sc.render.resolution_y = size * SUPER
        sc.render.filepath = str(od / ('s%d_' % size))
        sc.frame_set(1)
        bpy.ops.render.render(animation=True)
    bpy.app.handlers.frame_change_pre.remove(on_frame)
    meta = dict(key=key, radius=radius, centre=[round(float(x), 5) for x in centre], super=SUPER, engine=sc.render.engine, cells=cells,
                atlas=str(V.CIN / ('%s_atlas_refl.png' % key)) if (V.CIN / ('%s_atlas_refl.png' % key)).is_file() else str(V.CIN / ('%s_atlas.png' % key)))
    if detail:
        meta.update(source=rec['source'],source_geometry_sha256=rec['geometry_sha256'],pivot=rec['pivot'],vertices=rec['verts'],triangles=rec['tris'])
        # Reusable packed checkpoint; never touches an open GUI scene or the
        # user's preserved master files. The recipe identity gives a new folder.
    from scene_checkpoint import save
    checkpoint=save(V.VIEW,key+('_details_extension' if detail_extension else '_details' if detail else '_sprites'))
    meta['checkpoint']=str(checkpoint)
    (od / 'cells.json').write_text(json.dumps(meta, indent=1))
    print('[sprites] %s: %d cells rendered with %s' % (key, len(cells), sc.render.engine))


if __name__ == '__main__':
    args = sys.argv[sys.argv.index('--') + 1:]
    limit = int(os.environ.get('SPRITE_LIMIT', '0') or 0)   # test runs: first N cells only
    for k in args:
        render(k, limit)
