"""First-person viewmodels (240x160 idle + fire [+ charge], <= 15 shared colours) from the
owned disc's fp weapon models, first-person hands and fp animation graphs.
The globals hand-model dependency supplies full source geometry and skin weights.

The camera is at the source origin, looking +x. Output is the full 240x160
screen at 70 degree horizontal FOV with no zoom, so
the weapon sits exactly where the game puts it; the engine cuts it into 32x32 cells. Muzzle flashes come from the source flash bitmaps
placed at the model's 'primary trigger' marker.
"""
import math
import hashlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from PIL import Image  # noqa: E402

import halo, raster, pixel, materials  # noqa: E402
import fp_hands  # noqa: E402
import ar_screen  # noqa: E402
import muzzle  # noqa: E402
from common import WEAPONS, FIRE_CLIPS, MUZZLE_FLASH, CHARGE_CLIPS, out_path, Timer, weapon_fp, weapon_cache  # noqa: E402

SCREEN = (240, 160)
SS = 4
IDENTITY = ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))

# Covenant viewmodels read mostly through emissive/reflective shaders; brighten them a touch.
RIG = raster.Rig(key=raster.Light((0.45, 0.55, 0.75), (1.0, 0.97, 0.9)),
                 fill=raster.Light((-0.3, -0.7, 0.2), (0.38, 0.42, 0.52)),
                 rim=raster.Light((-0.8, 0.2, 0.4), (0.45, 0.52, 0.65)),
                 ambient=(0.38, 0.39, 0.44), spec_power=16.0, spec=0.5, wrap=0.28)


def material_reader(cache, tag):
    m = materials.read_material(cache, tag, target=256)
    # sgla (needler crystals): materials.read_material already applies the glass shader's
    # perpendicular tint as colour + self-illumination from the tag; no hand-picked colour.
    if ('needler' in tag.name or 'plasma_cannon' in tag.name) and m.get('reflect'):
        # Covenant bodies read mostly through their reflection term in the source
        # shader; the mean-cubemap approximation under-reads it, so boost.
        perp, par, env = m['reflect']
        m['reflect'] = (tuple(c * 2.2 for c in perp), tuple(c * 1.6 for c in par), env)
    if 'plasma pistol' in tag.name and m.get('reflect'):
        perp, par, env = m['reflect']
        m['reflect'] = (tuple(c * .35 for c in perp), tuple(c * .3 for c in par), env)
    return m


def fp_material_reader(cache, tag):
    # The actor/held-weapon baker also imports material_reader. Keep the new
    # perspective material path explicit to first-person and melee geometry.
    if tag.name.startswith(('weapons\\plasma pistol\\', 'weapons\\needler\\')):
        import fp_reflections
        material=fp_reflections.apply(cache, tag, materials.read_material(cache, tag, target=256))
        if tag.name.startswith('weapons\\needler\\'):
            import needler_source
            material=needler_source.apply_fp(cache,tag,material)
        return material
    return material_reader(cache, tag)


def flash_sprite(cache, name, index):
    """Flash plate from the weapon's own cache, else from the Xbox Battle Creek cache."""
    for c in (cache, weapon_cache('pistol')):
        try:
            return c.sprites(c.tag('bitm', name), index)[0][0].convert('RGBA')
        except KeyError:
            continue
    raise KeyError('flash bitmap %s not in any owned cache' % name)


def posed_frame(cache, model_tag, graph, parts, clip, index):
    """Source weapon and source hands posed by the same animation graph."""
    posed = halo.skin_parts(parts, halo.posed_matrices(cache, model_tag, graph, clip, index))
    posed += fp_hands.build_hands(cache, graph, clip, index)
    return posed


def marker_matrix(cache, model_tag, graph, clip, index, name, overlays=()):
    """(position, barrel direction = marker local +x) of a model marker for one frame, or None."""
    gnodes = cache.graph_nodes(graph)
    names = [n['name'] for n in gnodes]
    mnodes = cache.model_nodes(model_tag)
    channels = clip.frame(index)
    for ov, oi in overlays:
        channels = halo.apply_overlay(channels, ov.frame(oi))
    world = halo.hierarchy(gnodes, channels)
    for mk in cache.markers(model_tag):
        if mk['name'] == name:
            node = mnodes[mk['node']]
            gi = names.index(node['name'])
            m = halo.multiply(world[gi], halo.orientation(mk['rotation'], mk['translation']))
            return m
    return None


def marker_frame(cache, model_tag, graph, clip, index, name, overlays=()):
    matrix = marker_matrix(cache,model_tag,graph,clip,index,name,overlays)
    if matrix is None:return None
    return halo.transform_point(matrix,(0.0,0.0,0.0)),halo.transform_vector(matrix,(1.0,0.0,0.0))


def fire_flash(image, cache, stem, model_tag, graph, clip, index, cam, overlays=()):
    """Composite the weapon's real firing-effect flash (muzzle.py) at the 'primary trigger' marker."""
    mf = marker_frame(cache, model_tag, graph, clip, index, 'primary trigger', overlays)
    if mf is None:
        return image
    pos, direction = mf
    return muzzle.composite(image, cache, stem, pos, direction, cam, SS)


def marker_world(cache, model_tag, graph, clip, index, name):
    """World position of a model marker for one animation frame (None if absent)."""
    gnodes = cache.graph_nodes(graph)
    names = [n['name'] for n in gnodes]
    mnodes = cache.model_nodes(model_tag)
    world = halo.hierarchy(gnodes, clip.frame(index))
    for mk in cache.markers(model_tag):
        if mk['name'] == name:
            node = mnodes[mk['node']]
            gi = names.index(node['name'])
            m = halo.multiply(world[gi], halo.orientation(mk['rotation'], mk['translation']))
            return halo.transform_point(m, (0.0, 0.0, 0.0))
    return None


# Game framing: 70 degree HORIZONTAL FOV across the full 240 px width, square pixels
# (vertical FOV ~50.2 degrees), camera at the origin looking +x, no zoom or pan.
FOV_H = math.radians(70)
FOV_V = 2 * math.atan(math.tan(FOV_H / 2) * SCREEN[1] / SCREEN[0])


TEAM_KEYS = [(255, 0, 255), (192, 0, 192), (128, 0, 128)]
NO_SPILL = 99.0   # raster.glow spill threshold that never paints outside the silhouette


# Per-weapon framing deviation (1x screen px shift, focal scale about the frame centre).
# Only the fuel rod gun: at the game's exact framing its glowing ammo cells on the top back of
# the weapon sit above/right of the 240x160 frame; the user wants them visible, so the fuel
# rod view is scaled down and panned. Recorded in flash_layers.json / melee.json.
# Fuel rod: at the exact framing its ammo cells sit ~50 deg above the eye (x -0.02..0.06,
# z 0.02..0.08 from the camera), outside any 4:3 view. Composition fitted to the PC look
# instead: the eye dollied back 0.12 and raised 0.045 units, focal x0.82, so the barrel,
# receiver and a modest cell block on the top back all sit in frame.
VIEW_OFFSET = {}   # every weapon uses the game's exact first-person camera and FOV
_CURRENT_STEM = [None]


def set_view_stem(stem):
    """Select which weapon's VIEW_OFFSET (if any) render_screen applies."""
    _CURRENT_STEM[0] = stem


def render_screen(posed, spill=0.3, track_reflection_colors=False):
    """Render at the game framing; source hand armor masks write team-key ids.
    spill: raster.glow halo threshold (NO_SPILL keeps emissive glow inside the silhouette)."""
    off = VIEW_OFFSET.get(_CURRENT_STEM[0])
    eye = tuple(off.get('eye', (0.0, 0.0, 0.0))) if off else (0.0, 0.0, 0.0)
    basis = IDENTITY
    if off and (off.get('yaw') or off.get('pitch')):
        basis = raster.basis_from_angles(math.radians(off.get('yaw', 0.0)), math.radians(off.get('pitch', 0.0)))
    cam = raster.Camera(eye, basis, FOV_V, (SCREEN[0] * SS, SCREEN[1] * SS))
    if off:
        cam.focal *= off.get('scale', 1.0)
        cam.cx += off.get('shift', (0, 0))[0] * SS
        cam.cy += off.get('shift', (0, 0))[1] * SS
    frame, _ = raster.render(posed, cam, RIG, key_lookup=lambda m: m.get('key') or 0,
                             source_surface=track_reflection_colors)
    if track_reflection_colors:
        import viewmodel_palette
        frame.palette_color_capture = viewmodel_palette.capture(frame, SS)
    raster.glow(frame, radius=16, gain=1.3, spill=spill)
    return cam, frame


def shade_keys(image, keys):
    """Armour-plate pixels carry a team-key id; re-grade it by the rendered shading so the
    plates keep light / mid / dark modelling after the engine's colour swap (as on the sheets)."""
    px = image.load()
    w, h = image.size
    out = list(keys)
    for i, k in enumerate(keys):
        if k:
            r, g, b, a = px[i % w, i // w]
            lum = max(r, g, b)
            out[i] = 1 if lum > 150 else (2 if lum > 85 else 3)
    return out


def downsample_keys(frame):
    im, keys = pixel.downsample(frame, SS, threshold=0.45, edge_darken=0.2)
    return im, shade_keys(im, keys)


def blank_layer():
    return Image.new('RGBA', SCREEN, (0, 0, 0, 0))


def save_layer(image, rel, colours=8):
    """Quantise and save a flash/glow layer on its own palette."""
    (q,), _ = pixel.quantise([image], colours)
    pixel.save(q, out_path(rel))
    return q


def halo_layer(frame_with, frame_without):
    """The glow spill only: pixels the halo painted outside the silhouette."""
    im_with, _ = pixel.downsample(frame_with, SS, threshold=0.45)
    im_without, _ = pixel.downsample(frame_without, SS, threshold=0.45)
    out = blank_layer()
    a, b, o = im_with.load(), im_without.load(), out.load()
    for y in range(SCREEN[1]):
        for x in range(SCREEN[0]):
            if a[x, y][3] and not b[x, y][3]:
                o[x, y] = a[x, y]
    return out


def nonempty_cells(image, cell=32):
    w, h = image.size
    px = image.load()
    count = 0
    for cy in range(0, h, cell):
        for cx in range(0, w, cell):
            if any(px[x, y][3] for y in range(cy, min(cy + cell, h)) for x in range(cx, min(cx + cell, w))):
                count += 1
    return count


def add_flash(image, cache, spec, pos, cam, s):
    """Composite a source muzzle-flash sprite (additive) around the projected marker."""
    if spec is None or pos is None:
        return image
    name, index, scale = spec
    c = cam.to_camera(pos)
    if c[2] <= raster.NEAR:
        return image
    px, py = cam.project(c)
    px, py = px / SS, py / SS
    flash = flash_sprite(cache, name, index)
    size = max(12, int(34 * scale * s))
    flash = flash.resize((size, size), Image.Resampling.BOX)
    out = image.copy()
    dst = out.load()
    src = flash.load()
    w, h = out.size
    for y in range(size):
        for x in range(size):
            fr, fg, fb, fa = src[x, y]
            lum = (fr + fg + fb) / 3.0
            k = (fa / 255.0) * min(1.0, lum / 90.0)
            if k < 0.08:
                continue
            tx, ty = int(px - size / 2 + x), int(py - size / 2 + y)
            if 0 <= tx < w and 0 <= ty < h:
                r, g, b, a = dst[tx, ty]
                glow = (fr + fg + fb) * k / 3
                if a == 0:
                    if glow > 70:
                        dst[tx, ty] = (min(255, int(fr * k + 40)), min(255, int(fg * k + 30)), min(255, int(fb * k)), 255)
                else:
                    dst[tx, ty] = (min(255, int(r + fr * k)), min(255, int(g + fg * k)), min(255, int(b + fb * k)), 255)
    return out


def add_stream(image, cache, spec, pos, cam, forward, count=5, step=0.075, grow=1.3):
    """Flame stream: the source 'burning flame' plate (dark plate, alpha = flame shape) stamped
    along `forward` from the nozzle, growing and cooling from white-yellow to orange-red."""
    if spec is None or pos is None:
        return image
    name, index, scale = spec
    plate = flash_sprite(cache, name, index)
    out = image.copy()
    dst = out.load()
    w, h = out.size
    ramps = [((255, 245, 200), (255, 190, 60)), ((255, 220, 120), (255, 150, 40)), ((255, 190, 80), (240, 110, 30)),
             ((250, 150, 50), (210, 80, 20)), ((230, 110, 30), (160, 50, 10))]
    for k in range(count):
        p = (pos[0] + forward[0] * step * k, pos[1] + forward[1] * step * k, pos[2] + forward[2] * step * k)
        c = cam.to_camera(p)
        if c[2] <= raster.NEAR:
            continue
        px, py = cam.project(c)
        px, py = px / SS, py / SS
        size = max(10, int(26 * scale * (grow ** k) / (1 + 0.9 * k * step)))
        pl = plate.resize((size, int(size * plate.height / plate.width)), Image.Resampling.BOX)
        src = pl.load()
        hot, cool = ramps[min(k, len(ramps) - 1)]
        for y in range(pl.height):
            for x in range(pl.width):
                fr, fg, fb, fa = src[x, y]
                lum = (fr + fg + fb) / 3.0 * fa / 255.0     # additive plate: brightness is the flame shape
                if lum < 34 - 4 * k:
                    continue
                t = min(1.0, lum / 110.0)   # plate brightness -> core heat
                col = tuple(int(cool[i] + (hot[i] - cool[i]) * t) for i in range(3))
                tx, ty = int(px - pl.width / 2 + x), int(py - pl.height / 2 + y)
                if 0 <= tx < w and 0 <= ty < h:
                    r, g, b, a = dst[tx, ty]
                    if a and k == 0:
                        dst[tx, ty] = (min(255, r // 2 + col[0]), min(255, g // 2 + col[1]), min(255, b // 2 + col[2]), 255)
                    else:
                        dst[tx, ty] = col + (255,)
    return out


def add_glow(image, pos, cam, radius=13, core=(225, 255, 200), halo=(60, 230, 90)):
    """Procedural overcharge ball: bright core, soft halo, at a projected point (binary alpha)."""
    if pos is None:
        return image
    c = cam.to_camera(pos)
    if c[2] <= raster.NEAR:
        return image
    px, py = cam.project(c)
    px, py = px / SS, py / SS
    out = image.copy()
    dst = out.load()
    w, h = out.size
    for y in range(int(py - radius) - 1, int(py + radius) + 2):
        for x in range(int(px - radius) - 1, int(px + radius) + 2):
            if not (0 <= x < w and 0 <= y < h):
                continue
            d = math.hypot(x + 0.5 - px, y + 0.5 - py) / radius
            if d > 1.0:
                continue
            k = (1.0 - d) ** 1.6
            r0, g0, b0, a0 = dst[x, y]
            if d < 0.45:
                t = d / 0.45
                col = tuple(int(core[i] * (1 - t) + halo[i] * t) for i in range(3))
                dst[x, y] = col + (255,)
            elif a0:
                dst[x, y] = (min(255, int(r0 + halo[0] * k)), min(255, int(g0 + halo[1] * k)), min(255, int(b0 + halo[2] * k)), 255)
            elif k > 0.28:
                dst[x, y] = (int(halo[0] * k * 0.9), int(halo[1] * k * 0.9), int(halo[2] * k * 0.9), 255)
    return out


# What drives each weapon's meter shader, resolved from the weapon tag's object functions
# ('value source' = A..D out of the Weapon 'functions' block, whose inputs are 'weapon a..d in'):
#   plasma rifle  gauge: value source B out; B in = illumination, function B scaled by A (A in = heat)
#                 -> fills with heat.
#   plasma pistol gauge: value source D out; D in = age (battery used), scaled by function C
#                 -> battery level; fill = 1 - age (inverted).
METER_SOURCE = {
    'plasma rifle': dict(source='heat', inverted=False,
                         note="value source 'B out'; weapon B in = illumination, function B 'scale function by' A (heat)"),
    'plasma pistol': dict(source='battery', inverted=True,
                          note="value source 'D out'; weapon D in = age (battery used) -> fill = 1 - age"),
}


def meter_outputs(frames, images, names, asset, stem, meters):
    """Write <name>_meter.png band maps (red = band 1..4) + one <asset>_meter.json."""
    if not meters:
        return False
    any_band = False
    for frame, im, name in zip(frames, images, names):
        bands = pixel.band_map(frame, SS, im)
        if any(bands):
            any_band = True
        pixel.save(pixel.band_image(bands, im.size), out_path(name.replace('.png', '_meter.png')))
    m = meters[0]
    info = METER_SOURCE.get(stem, dict(source='heat', inverted=False, note='value source unresolved; assumed heat'))
    to8 = lambda c: [int(round(v * 255)) for v in c]
    data = dict(source=info['source'], inverted=info['inverted'], bands=4,
                empty=[int(m['background'][i] * 255 * 0.45) for i in range(3)],
                background=to8(m['background']), min=to8(m['gradient_min']), max=to8(m['gradient_max']),
                tint=to8(m['tint']), flash=to8(m['flash']),
                threshold_mode='meter map alpha = shape mask (alpha-killed at 0); texel intensity = position along the meter, lit when intensity <= value; bands are intensity quartiles of the gauge texels (band_intensity_thresholds), band b (1..4) lit when value >= b/4; colour lerp(min,max, fill position) x tint',
                band_intensity_thresholds=m.get('band_alpha_thresholds'),
                fill_order='band 1 first', flags=m['flags'], sources=m['sources'],
                meter_transparency=m['meter_transparency'], background_transparency=m['background_transparency'],
                tag=m['tag'], map=m['map'], note=info['note'],
                files=[n.replace('.png', '_meter.png').split('/')[-1] for n in names])
    (out_path('weapons/%s_meter.json' % asset)).write_text(__import__('json').dumps(data, indent=2) + '\n')
    return any_band


def bake_needler_ammo(cache, asset, mt, graph, parts, idle, fire, fire_index, cam, palette_anchors=()):
    """Needler magazine states: the source 'first-person ammunition' OVERLAY animation has one
    frame per rounds-loaded (0..20); the game applies frame = rounds_loaded on top of the
    current pose (first_person_weapons.c), retracting the crystal needles into the body one
    or two at a time. Bake every state for idle and fire sharing the needler palette."""
    import json
    ov = cache.clip(graph, 'first-person ammunition')
    gnodes = cache.graph_nodes(graph)
    frames, images, names, order, key_maps = [], [], [], [], []
    prev = None
    for n in range(ov.count):
        for clip, index, suffix in ((idle, 0, ''), (fire, fire_index, '_fire')):
            posed = halo.skin_parts(parts, halo.posed_matrices(cache, mt, graph, clip, index, overlays=[(ov, n)]))
            posed += fp_hands.build_hands(cache, graph, clip, index, overlays=[(ov, n)])
            _, f = render_screen(posed, spill=NO_SPILL)
            im, keys = downsample_keys(f)
            if suffix == '_fire' and n == ov.count - 1:
                # the flash is a separate layer (weapons/needler_flash.png), not baked into the gun
                save_layer(fire_flash(blank_layer(), cache, 'needler', mt, graph, fire, fire_index, cam, overlays=[(ov, n)]),
                           'weapons/%s_flash.png' % asset)
            images.append(im)
            key_maps.append(keys)
            names.append('weapons/%s%s_%d.png' % (asset, suffix, n))
        # depletion order: which needle nodes move between n and n+1 (world positions, idle pose)
        ch = halo.apply_overlay(idle.frame(0), ov.frame(n))
        world = halo.hierarchy(gnodes, ch)
        pos = {gn['name']: halo.transform_point(world[i], (0, 0, 0)) for i, gn in enumerate(gnodes) if 'needle' in gn['name']}
        if prev is not None:
            moved = sorted(k for k in pos if math.dist(pos[k], prev[k]) > 0.002)
            order.append(dict(rounds=n, moved_from_next=moved))
        prev = pos
    import viewmodel_palette
    quantised, pal = viewmodel_palette.quantise(images, 15, TEAM_KEYS, key_maps, palette_anchors)
    for im, name in zip(quantised, names):
        pixel.save(im, out_path(name))
    # the plain idle/fire files are the full magazine (overlay frame 20 is the identity)
    pixel.save(quantised[-2], out_path('weapons/%s.png' % asset))
    pixel.save(quantised[-1], out_path('weapons/%s_fire.png' % asset))
    # states that render identically (the source holds some needles for several rounds)
    distinct = []
    seen = {}
    for n in range(ov.count):
        key = quantised[2 * n].tobytes()
        seen.setdefault(key, n)
        distinct.append(seen[key])
    data = dict(source="first-person animation graph clip 'first-person ammunition' (overlay, %d frames = rounds loaded 0..%d), applied over the idle/fire pose as first_person_weapons.c does (overlay_animation_apply(frame = magazines[0].rounds_loaded))" % (ov.count, ov.count - 1),
                graph=graph.name, model=mt.name, magazine=ov.count - 1, frames=ov.count,
                mechanism='needles are not hidden: each needle node is translated down into the body and tilted; the visible crystal count falls with the magazine',
                files=dict(idle='needler_<n>.png', fire='needler_fire_<n>.png', n='rounds loaded 0..%d' % (ov.count - 1)),
                state_for_rounds=distinct, depletion=order[::-1],
                palette=len(pal), flash_layer='needler_flash.png',
                notes='all %d images share one <=15 colour palette (incl. the 3 hand team keys); needler.png / needler_fire.png = full magazine; fire frames carry no flash (separate additive layer)' % len(names))
    out_path('weapons/%s_ammo.json' % asset).write_text(json.dumps(data, indent=2) + '\n')
    print('    %s: %d magazine states, %d distinct' % (asset, ov.count, len(set(distinct))))
    return data


def record_flash_layer(asset, anchor, variants):
    import json
    entry = dict(fire='%s_fire.png' % asset, flash='%s_flash.png' % asset,
                 variants=['%s_flash_star_%d.png' % (asset, i) for i in range(variants)],
                 anchor=anchor, additive=True,
                 note='fire frame = recoil pose without flash; draw the flash layer first, then the gun' + (
                     '; the engine picks a star variant ~80% of the time' if variants else ''))
    off = VIEW_OFFSET.get(_CURRENT_STEM[0])
    if off:
        entry['view_offset'] = dict(eye=list(off.get('eye', (0, 0, 0))), yaw_deg=off.get('yaw', 0.0), pitch_deg=off.get('pitch', 0.0), shift_px=list(off.get('shift', (0, 0))), scale=off.get('scale', 1.0),
                                    note='framing deviation: fp camera scaled about the frame centre and panned so the ammo cells on the top back are inside the frame; applied to idle, fire, flash, charge and melee frames')
    if asset == 'plasma_pistol':
        entry['charge_glow'] = 'plasma_pistol_charge_glow.png'
    p = out_path('weapons/flash_layers.json')
    data = {}
    if p.is_file():
        try:
            data = json.loads(p.read_text())
        except ValueError:
            data = {}
    data[asset] = entry
    p.write_text(json.dumps(data, indent=2) + '\n')


def bake_weapon(cache, asset, stem):
    set_view_stem(stem)
    wt, mt, graph = weapon_fp(cache, stem)
    parts = cache.model(mt.name, material_reader=fp_material_reader)
    meters = [p['material']['meter'] for p in parts if p['material'].get('meter')]
    full_parts = parts
    if stem == 'assault rifle':
        # live LCD digits / compass quads are left off (blank lit screen); see ar_screen.py
        parts = ar_screen.static_parts(parts)
    idle = cache.clip(graph, 'first-person idle')
    fire = cache.clip(graph, FIRE_CLIPS[stem])
    fire_index = 0 if FIRE_CLIPS[stem] == 'first-person idle' else max(1, fire.count // (10 if stem == 'shotgun' else 6))
    posed_idle = posed_frame(cache, mt, graph, parts, idle, 0)
    posed_fire = posed_frame(cache, mt, graph, parts, fire, fire_index)
    spill = NO_SPILL if stem == 'needler' else 0.3
    cam, f_idle = render_screen(posed_idle, spill, track_reflection_colors=stem in ('plasma pistol','needler'))
    _, f_fire = render_screen(posed_fire, spill)
    if stem == 'assault rifle':
        lcd = next((p['material'] for p in parts if p['shader'].group_name == 'soso' and p['shader'].name.endswith('display')), None)
        lcd_rgb = (18, 72, 118)
        if lcd is not None:
            mean = lcd['texture'].mean()
            lcd_rgb = tuple(min(255, int(mean[i] + lcd['emissive'][i] * 255)) for i in range(3))
        ar_screen.bake(cache, mt, graph, full_parts, idle, 0, fire, fire_index, cam, SS, lcd_rgb)
    im_idle, k_idle = downsample_keys(f_idle)
    im_fire, k_fire = downsample_keys(f_fire)
    # Muzzle flash: a SEPARATE additive layer aligned to the fire frame (the engine draws the
    # weapon over its flash); the fire frame itself is the recoil pose only.
    flash = blank_layer()
    anchor = None
    if stem == 'flamethrower':
        # The source weapon attaches fp_defoliant2/3 at spawn fire. Gameplay
        # draws their PC flipbook; no authored static jet is stamped into OBJ.
        mf = marker_frame(cache, mt, graph, fire, fire_index, 'spawn fire')
        if mf:
            flash = muzzle.composite(flash, cache, stem, mf[0], mf[1], cam, SS, first_person=True,
                                     marker_matrix=marker_matrix(cache,mt,graph,fire,fire_index,'spawn fire'))
    else:
        mf = marker_frame(cache, mt, graph, fire, fire_index, 'primary trigger')
        if mf:
            flash = muzzle.composite(flash, cache, stem, mf[0], mf[1], cam, SS, first_person=True,
                                     marker_matrix=marker_matrix(cache,mt,graph,fire,fire_index,'primary trigger'))
    if mf:
        c = cam.to_camera(mf[0])
        if c[2] > raster.NEAR:
            px_, py_ = cam.project(c)
            anchor = [int(round(px_ / SS)), int(round(py_ / SS))]
    save_layer(flash, 'weapons/%s_flash.png' % asset)
    if stem == 'pistol':
        import pistol_flash
        from common import write_json
        source=pistol_flash.receipt(cache,marker_matrix(cache,mt,graph,fire,fire_index,'primary trigger'),cam,SS)
        source['flash_png_sha256']=hashlib.sha256(out_path('weapons/pistol_flash.png').read_bytes()).hexdigest()
        write_json('weapons/pistol_flash_source.json',source)
    if stem == 'plasma rifle':
        import plasma_rifle_flash
        from common import write_json
        source = plasma_rifle_flash.receipt(cache, marker_matrix(cache,mt,graph,fire,fire_index,'primary trigger'),cam,SS)
        source['flash_png_sha256'] = hashlib.sha256(out_path('weapons/plasma_rifle_flash.png').read_bytes()).hexdigest()
        write_json('weapons/plasma_rifle_flash_source.json', source)
    variants = []
    if stem == 'assault rifle' and mf:
        matrix=marker_matrix(cache,mt,graph,fire,fire_index,'primary trigger')
        variants=[muzzle.composite(blank_layer(),cache,stem,mf[0],mf[1],cam,SS,first_person=True,
                                  variant=i,marker_matrix=matrix) for i in range(4)]
        import ar_flash
        from common import write_json
        write_json('weapons/assault_rifle_flash_source.json',dict(
            effect=r'weapons\assault rifle\effects\fire bullet',camera='first person',
            layers=ar_flash.source_layers(cache,True),
            placement='source relative offsets/directions transformed by the primary-trigger marker',
            shaping='source bitmap sequences only; weapon drawn over flash'))
        for i, var in enumerate(variants):
            save_layer(var, 'weapons/%s_flash_star_%d.png' % (asset, i))
    record_flash_layer(asset, anchor, len(variants))
    images = [im_idle, im_fire]
    key_maps = [k_idle, k_fire]
    frames = [f_idle, f_fire]
    names = ['weapons/%s.png' % asset, 'weapons/%s_fire.png' % asset]
    if stem in CHARGE_CLIPS:
        charge = cache.clip(graph, CHARGE_CLIPS[stem])
        ci = charge.count // 2
        _, f_charge = render_screen(posed_frame(cache, mt, graph, parts, charge, ci), spill)
        im_charge, k_charge = downsample_keys(f_charge)
        # the overcharge ball is a separate additive layer too
        save_layer(add_glow(blank_layer(), marker_world(cache, mt, graph, charge, ci, 'primary trigger'), cam),
                   'weapons/%s_charge_glow.png' % asset)
        images.append(im_charge)
        key_maps.append(k_charge)
        frames.append(f_charge)
        names.append('weapons/%s_charge.png' % asset)
    # a weapon with a meter shader keeps 4 palette entries for the fill bands: gun in 11 colours
    has_meter = meter_outputs(frames, images, names, asset, stem, meters)
    import viewmodel_palette
    reflection_sources = [part['material']['reflection_source'] for part in parts if part['material'].get('reflection_source')]
    emission_sources=[part['material']['emissive_source'] for part in parts if part['material'].get('emissive_source')]
    palette_anchors = viewmodel_palette.anchors(images[0], getattr(f_idle, 'palette_color_capture', None), reflection_sources+emission_sources)
    if stem in ('plasma pistol','needler') and not palette_anchors:
        raise ValueError('No visible original material hue survived source sampling: ' + asset)
    quantised, pal = viewmodel_palette.quantise(images, 11 if has_meter else 15, TEAM_KEYS, key_maps, palette_anchors)
    cells = []
    for im, name in zip(quantised, names):
        pixel.save(im, out_path(name))
        cells.append(nonempty_cells(im))
    print('    %s: non-empty 32x32 cells %s of %d' % (asset, '/'.join(map(str, cells)), (SCREEN[0] // 32 + 1) * (SCREEN[1] // 32)))
    if stem == 'needler':
        bake_needler_ammo(cache, asset, mt, graph, parts, idle, fire, fire_index, cam, palette_anchors)
    mask_receipts={}
    for name,source_image,keys in zip(names,images,key_maps):
        source_mask=bytes(bool(k and p[3]) for k,p in zip(keys,source_image.getdata()))
        with Image.open(out_path(name)) as saved:
            pixels=saved.convert('RGBA')
            output_mask=bytes(bool(p[3] and p[:3] in TEAM_KEYS) for p in pixels.getdata())
        if source_mask!=output_mask:raise ValueError('First-person armor mask changed: '+name)
        mask_receipts[Path(name).name]=hashlib.sha256(source_mask).hexdigest()
    report=dict(fire_frame=fire_index, fire_clip=FIRE_CLIPS[stem], palette=len(pal), cells=cells, source=cache.name,
                meter=has_meter, hands=fp_hands.receipt(cache), model=mt.name, graph=graph.name, armor_mask_exact=True,
                source_armor_masks_sha256=mask_receipts,
                source_reflections=reflection_sources,
                source_emissive=emission_sources,
                source_color_anchors=palette_anchors,
                color_palette_revision=viewmodel_palette.REVISION,
                source_color_role_revision='owned-body-blue-and-emission-v2' if stem in ('plasma pistol','needler') else None,
                visible_armor_pixels=[sum(bool(k) for k in keys) for keys in key_maps],
                outputs_sha256={Path(name).name:hashlib.sha256(out_path(name).read_bytes()).hexdigest() for name in names},
                camera=dict(horizontal_fov_degrees=70, screen=list(SCREEN), source_origin=[0,0,0]))
    if palette_anchors:
        report['source_palette_proof'] = viewmodel_palette.proof(images[0], f_idle.palette_color_capture,
            palette_anchors, out_path('weapons/' + asset + '.png'), out_path)
    from common import write_json
    write_json('weapons/%s_source.json' % asset, report)
    return report


def refresh_color_proof(asset):
    """Replay the source idle sampler, without replacing any already baked frame."""
    import json
    import viewmodel_palette
    if asset not in ('plasma_pistol','needler'):
        raise ValueError('Source color proof refresh supports only the two reflective viewmodels')
    path = out_path('weapons/' + asset + '_source.json')
    meta = json.loads(path.read_text())
    if meta.get('color_palette_revision') != viewmodel_palette.REVISION:
        raise ValueError('The existing viewmodel needs a source rebake, not a proof refresh')
    for file, digest in meta.get('outputs_sha256', {}).items():
        if Path(file).name != file or hashlib.sha256(out_path('weapons/' + file).read_bytes()).hexdigest() != digest:
            raise ValueError('Cannot refresh a proof for changed viewmodel pixels: ' + file)
    stem = dict(WEAPONS)[asset]
    cache = weapon_cache(stem)
    _, model, graph = weapon_fp(cache, stem)
    set_view_stem(stem)
    parts = cache.model(model.name, material_reader=fp_material_reader)
    idle = cache.clip(graph, 'first-person idle')
    _, frame = render_screen(posed_frame(cache,model,graph,parts,idle,0),
                             NO_SPILL if stem == 'needler' else .3, track_reflection_colors=True)
    image, _ = downsample_keys(frame)
    reflections = [p['material']['reflection_source'] for p in parts if p['material'].get('reflection_source')]
    emissions=[p['material']['emissive_source'] for p in parts if p['material'].get('emissive_source')]
    selected = viewmodel_palette.anchors(image, frame.palette_color_capture, reflections+emissions)
    if not selected:
        raise ValueError('Source material proof has no actual visible body color')
    meta['source_reflections'] = reflections
    meta['source_emissive'] = emissions
    meta['source_color_anchors'] = selected
    meta['source_color_role_revision']='owned-body-blue-and-emission-v2'
    meta['source_palette_proof'] = viewmodel_palette.proof(image,frame.palette_color_capture,selected,
        out_path('weapons/' + asset + '.png'),out_path)
    path.write_text(json.dumps(meta,indent=2)+'\n')
    print('Verified source color proof without changing frames:',asset)


def main(only=None):
    report = {}
    for asset, stem in WEAPONS:
        if only and asset not in only:
            continue
        with Timer('viewmodel ' + asset):
            report[asset] = bake_weapon(weapon_cache(stem), asset, stem)
    return report


if __name__ == '__main__':
    if sys.argv[1:2] == ['--refresh-color-proof']:
        for asset in sys.argv[2:]:
            refresh_color_proof(asset)
    else:
        print(main(sys.argv[1:] or None))
