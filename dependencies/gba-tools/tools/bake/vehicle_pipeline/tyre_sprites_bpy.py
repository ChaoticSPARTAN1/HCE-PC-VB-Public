r"""Tyre sprite parts (Warthog, Rocket Warthog): the tyres are drawn as billboards attached at
each tyre's centre instead of mesh triangles, so the mesh budget goes to the hull and pod.
Rendered in Blender (Cycles, as sprites_bpy.py) from ONE source tyre piece with its own
base map and UVs; per-face light from the spun face normal with the mesh sun formula.

  "C:\Program Files\Blender Foundation\Blender 5.2\blender.exe" -b --factory-startup --python scripts/tyre_sprites_bpy.py -- <type>

Cells: camera yaw 0..337.5 (22.5 steps; 0 = from the vehicle front, 90 = from the tyre
outer side for the right-hand tyre), pitch 0 / 30 (above), 8 spin frames (rolling forward,
45 degrees apart), 16 and 24 px. The other half of the yaws, and the left-hand tyres, are
the horizontal flip (tyre_sheet.py checks this). Output: work/sprites/<type>_tyre/cells.json
+ frames; scripts/tyre_sheet.py assembles sprites/<type>_tyre*.png/json.
"""
import json
import math
import sys
from pathlib import Path

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import vehremesh as V  # noqa: E402
import sprites_bpy as SB  # noqa: E402

SIZES = [24, 16]
YAWS = [i * 22.5 for i in range(16)]
PITCHES = [0, 30]
SPINS = 8
SUN = (0.3, 0.2, 0.93)


def tyre_piece(src):
    """The front right tyre: the tyre piece with the largest x, then the largest z."""
    best = None
    for pi, (g, region) in enumerate(src['parts']):
        if region != 'tire':
            continue
        vs = sorted({i for t in src['tris'] if src['part'][t['v'][0]] == pi for i in t['v']})
        A = np.array([src['pos'][i] for i in vs])
        c = (A.min(0) + A.max(0)) / 2
        k = (round(c[0], 3), round(c[2], 3))
        if best is None or k > best[0]:
            best = (k, pi, c)
    return best[1], best[2]


def render(key):
    V.reset_scene()
    sc = bpy.context.scene
    sc.render.engine = 'CYCLES'
    sc.cycles.device = 'CPU'
    sc.cycles.samples = 1
    sc.cycles.use_denoising = False
    sc.cycles.pixel_filter_type = 'BOX'
    sc.cycles.filter_width = 0.01
    sc.cycles.max_bounces = 0
    sc.cycles.use_adaptive_sampling = False
    sc.render.film_transparent = True
    sc.render.image_settings.file_format = 'PNG'
    sc.render.image_settings.color_mode = 'RGBA'
    sc.view_settings.view_transform = 'Standard'
    src = V.load_src(key)
    pi, centre = tyre_piece(src)
    ftris = [t for t in src['tris'] if src['part'][t['v'][0]] == pi]
    vs = sorted({i for t in ftris for i in t['v']})
    remap = {o: n for n, o in enumerate(vs)}
    P0 = np.array([src['pos'][o] for o in vs]) - centre                   # engine axes, tyre-centred
    me = bpy.data.meshes.new('TYRE')
    me.from_pydata([V.e2b(p) for p in P0], [], [[remap[i] for i in t['v']] for t in ftris])
    uvl = me.uv_layers.new(name='src')
    la = me.color_attributes.new('light', 'FLOAT_COLOR', 'CORNER')
    used_bases = sorted({t['base'] for t in ftris})
    for b in range(len(src['bases'])):
        m = V.src_material(key, src, b)
        nt = m.node_tree                                                   # base map x light
        tex = [n for n in nt.nodes if n.type == 'TEX_IMAGE'][0]
        em = [n for n in nt.nodes if n.type == 'EMISSION'][0]
        attr = nt.nodes.new('ShaderNodeAttribute')
        attr.attribute_name = 'light'
        mul = nt.nodes.new('ShaderNodeMix')
        mul.data_type = 'RGBA'
        mul.blend_type = 'MULTIPLY'
        mul.inputs['Factor'].default_value = 1.0
        nt.links.new(tex.outputs['Color'], mul.inputs['A'])
        nt.links.new(attr.outputs['Color'], mul.inputs['B'])
        nt.links.new(mul.outputs['Result'], em.inputs['Color'])
        tex.interpolation = 'Closest'
        me.materials.append(m)
    for f, t in zip(me.polygons, ftris):
        f.material_index = t['base']
        for li, (u, v) in zip(f.loop_indices, t['uv']):
            uvl.data[li].uv = (u, 1.0 - v)
    ob = bpy.data.objects.new('TYRE', me)
    sc.collection.objects.link(ob)
    T = [[remap[i] for i in t['v']] for t in ftris]
    sun = np.array(V.norm((-SUN[1], SUN[2], SUN[0])))

    def spun(i):
        a = -i * 2 * math.pi / SPINS                                         # rolling forward: about +x
        ca, sa = math.cos(a), math.sin(a)
        R = np.array([[1, 0, 0], [0, ca, -sa], [0, sa, ca]])
        return P0 @ R.T

    def set_spin(i):
        Pn = spun(i)
        me.vertices.foreach_set('co', np.array([V.e2b(p) for p in Pn]).ravel())
        for f, t in zip(me.polygons, T):
            a, b, c = Pn[t[0]], Pn[t[1]], Pn[t[2]]
            n = np.cross(b - a, c - a)
            l = np.linalg.norm(n)
            n = n / l if l > 1e-12 else n
            # the source tyres face outward with this winding; the light rule of the mesh tiers
            lt = min(1.0, 0.42 + 0.58 * max(0.0, float(n @ sun)) + 0.1 * max(0.0, float(n[1])))
            lv = max(1, min(15, int(round(lt * 15)))) / 15.0
            for li in f.loop_indices:
                la.data[li].color = (lv, lv, lv, 1.0)
        me.update()
    radius = float(np.linalg.norm(P0, axis=1).max()) * 1.04
    cam_data = bpy.data.cameras.new('cam')
    cam_data.type = 'ORTHO'
    cam_data.ortho_scale = 2 * radius
    cam = bpy.data.objects.new('cam', cam_data)
    sc.collection.objects.link(cam)
    sc.camera = cam
    from mathutils import Matrix
    cells = []
    for size in SIZES:
        for p in PITCHES:
            for y in YAWS:
                for s in range(SPINS):
                    cells.append(dict(size=size, yaw=y, pitch=p, roll=0, spin=s, index=len(cells)))
    od = V.ROOT / 'work' / 'sprites' / ('%s_tyre' % key)
    od.mkdir(parents=True, exist_ok=True)
    table = {}

    def on_frame(scene, *_):
        c = table.get(scene.frame_current)
        if c is None:
            return
        r, u, d = SB.basis(c['yaw'], c['pitch'], 0)
        rb, ub, db = (np.array(V.e2b(x)) for x in (r, u, d))
        loc = db * (radius * 4)
        cam.matrix_world = Matrix(((rb[0], ub[0], db[0], loc[0]), (rb[1], ub[1], db[1], loc[1]),
                                   (rb[2], ub[2], db[2], loc[2]), (0, 0, 0, 1)))
        set_spin(c['spin'])
    bpy.app.handlers.frame_change_pre.append(on_frame)
    for size in SIZES:
        group = [c for c in cells if c['size'] == size]
        table.clear()
        for n, c in enumerate(group, 1):
            table[n] = c
            c['frame_file'] = 's%d_%04d.png' % (size, n)
        sc.frame_start, sc.frame_end = 1, len(group)
        sc.render.resolution_x = sc.render.resolution_y = size * SB.SUPER
        sc.render.filepath = str(od / ('s%d_' % size))
        sc.frame_set(1)
        bpy.ops.render.render(animation=True)
    bpy.app.handlers.frame_change_pre.remove(on_frame)
    meta = dict(key=key, piece=pi, part='%d:%s' % tuple(src['parts'][pi]), centre=[round(float(x), 4) for x in centre],
                radius=radius, super=SB.SUPER, spins=SPINS, cells=cells, bases=[src['bases'][b]['name'] for b in used_bases])
    from scene_checkpoint import save
    meta['checkpoint']=str(save(V.VIEW,key+'_tyres'))
    (od / 'cells.json').write_text(json.dumps(meta, indent=1))
    print('[tyre] %s: piece %d, %d cells' % (key, pi, len(cells)))


if __name__ == '__main__':
    for k in sys.argv[sys.argv.index('--') + 1:]:
        render(k)
