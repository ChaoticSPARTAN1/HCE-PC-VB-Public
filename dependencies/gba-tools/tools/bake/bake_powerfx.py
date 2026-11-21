"""Powerup EFFECT sprites: overshield body glow overlay, shield-hit flares and the
overshield charge-up sparkle -> sprites/powerfx.png + sprites/powerfx.json.

Source facts (beavercreek.map + the opence/matching decomp snapshots):
- Overshield has no body shader of its own: the unit keeps its normal 'light shield'
  look; the HUD draws extra meter layers (hud_unit.c: static colour table red /
  green / yellow / violet above the tag's blue meter) and the pickup fires a screen
  flash (players.c player_over_shield_screen_effect). The modifier overlay below
  samples the owned multiplayer body in its source idle pose. It is still a
  two-frame billboard approximation, pending the full animated-body shader pass.
- Shield hit: 'weapons\\<x>\\effects\\impact cyborg shield' -> particles 'shield jackal
  sparks' (+ 'flash c generic'), plates 'shield jackal spark' / 'flash h shield impact'
  / 'shield c generic' (additive, radius 0.10-0.16).
- Charge-up: plates 'shield charge rings' / 'shield charge flares' (additive 128x128).
- Active camo: globals rasterizer data: refraction amount 11, distance falloff 22,
  tint (0.843, 0.839, 0.914); hyper-stealth 9 / 9 / (1,1,1); distortion bitmap
  'rasterizer\\active camouflage distortion' (32x32 normal-style map); applied by
  rasterizer_xbox_active_camouflage.c as a refracted copy of the frame tinted by
  that colour (units and the first-person weapon alike).
"""
import json
import math
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from PIL import Image  # noqa: E402

import halo, raster, pixel  # noqa: E402
import soldier, player_body  # noqa: E402
import bake_soldier_weapons as bsw  # noqa: E402
from common import out_path, Timer, weapon_cache  # noqa: E402

BS = chr(92)
CELL = (32, 48)
FX = 16
COLS = 8
SHIELD_BLUE = ((40, 150, 255), (150, 220, 255), (240, 250, 255))
OVERSHIELD = ((255, 90, 10), (255, 140, 30), (255, 220, 150))
SPARKLE = ((255, 120, 20), (255, 190, 80), (255, 245, 220))
RESERVED = [c for trio in (SHIELD_BLUE, OVERSHIELD, SPARKLE) for c in trio]

CAMO = dict(tint=[215, 214, 233], tint_float=[0.8431, 0.8392, 0.9137], refraction_amount=11.0, distance_falloff=22.0,
            hyper_stealth=dict(tint=[255, 255, 255], refraction_amount=9.0, distance_falloff=9.0),
            distortion_bitmap='rasterizer\\active camouflage distortion',
            source="globals\\globals 'rasterizer data': refraction amount / distance falloff / tint color / hyper stealth *; "
                   "rasterizer_xbox_active_camouflage.c blends normal<->hyper-stealth by the effect parameter, "
                   "refraction scaled by effect intensity; applies to units and the first-person weapon",
            strength_note='effect intensity ramps 0..1 over the camo fade; at full camo the unit is the refracted '
                          'background times the tint (near-white, slightly violet) with edge density from the '
                          'distortion map alpha')
SOUNDS = dict(
    overshield_pickup='sound\\sfx\\ui\\pickup_dbl_shield',
    camo_pickup='sound\\sfx\\ui\\pickup_invis',
    shield_charge_loop='sound\\sfx\\ui\\shield_charge (lsnd; snd! of the same name)',
    shield_hit='sound\\sfx\\ui\\shield_hit',
    shield_low_loop='sound\\sfx\\ui\\shield_low (lsnd + snd!)',
    shield_depleted='sound\\sfx\\ui\\shield_depleted (lsnd + snd!)',
    shield_impact_world='sound\\sfx\\weapons\\shield fx\\hits',
    note='Battle Creek has no separate overshield charge-up or camo on/off sound tags; the pickup sounds are the '
         'only powerup-specific ones, shield_charge is the ordinary recharge loop (plays during the overshield '
         'charge too).')


def bayer(x, y):
    m = ((0, 8, 2, 10), (12, 4, 14, 6), (3, 11, 1, 9), (15, 7, 13, 5))
    return m[y & 3][x & 3] / 16.0


def read_shield_shader(cache):
    """The biped's object 'modifier shader': characters\cyborg\shaders\shield hit (spla)."""
    bip = cache.tag('bipd', 'characters' + BS + 'cyborg_mp' + BS + 'cyborg_mp')
    spla = cache.dependency(bip.address + cache.fields('Object')['modifier shader'], 'spla')
    f = cache.fields('ShaderTransparentPlasma')
    rd = lambda k, fmt: struct.unpack(fmt, cache.read(spla.address + f[k], struct.calcsize(fmt)))
    d = dict(tag=spla.name,
             intensity_source=rd('intensity source', '<H')[0], intensity_exponent=rd('intensity exponent', '<f')[0],
             offset_source=rd('offset source', '<H')[0], offset_amount=rd('offset amount', '<f')[0], offset_exponent=rd('offset exponent', '<f')[0],
             perpendicular_brightness=rd('perpendicular brightness', '<f')[0], perpendicular_tint=rd('perpendicular tint color', '<3f'),
             parallel_brightness=rd('parallel brightness', '<f')[0], parallel_tint=rd('parallel tint color', '<3f'),
             primary_period=rd('primary animation period', '<f')[0], primary_scale=rd('primary noise map scale', '<f')[0],
             primary_direction=rd('primary animation direction', '<3f'),
             secondary_period=rd('secondary animation period', '<f')[0], secondary_scale=rd('secondary noise map scale', '<f')[0],
             secondary_direction=rd('secondary animation direction', '<3f'))
    d['primary_noise'] = cache.dependency(spla.address + f['primary noise map'])
    d['secondary_noise'] = cache.dependency(spla.address + f['secondary noise map'])
    return d


def noise_volume(cache, tag):
    """Decode a 3D a8y8 noise bitmap (32x32x32, Morton-swizzled) into {(x,y,z): alpha 0..1}."""
    from cc0 import bitmaps as B
    rows = cache.block(tag.address + cache.fields('Bitmap')['bitmap data'], 'BitmapData', 512)
    img = B.BitmapImage(cache.read(rows[0], cache.size('BitmapData')))
    w, h, dep = img.width, img.height, img.depth
    raw = cache.map.data[img.offset:img.offset + w * h * dep * 2]

    def spread3(v):
        r = 0
        for i in range(6):
            r |= ((v >> i) & 1) << (3 * i)
        return r
    vol = {}
    swz = bool(img.flags & B.FLAG_SWIZZLED) and not img.flags & B.FLAG_LINEAR
    for z in range(dep):
        for y in range(h):
            for x in range(w):
                i = (spread3(x) | (spread3(y) << 1) | (spread3(z) << 2)) if swz else ((z * h + y) * w + x)
                vol[(x, y, z)] = raw[i * 2 + 1] / 255.0
    return vol, (w, h, dep), img.format


def sample_volume(vol, dims, p):
    w, h, d = dims
    return vol[(int(p[0]) % w, int(p[1]) % h, int(p[2]) % d)]


def shield_shell_cell(frame, cell, shader, vol, dims, view, time_s, intensity=1.0):
    """The 'shield hit' plasma shader over the soldier: colour = lerp(parallel tint, perpendicular
    tint, facing) x brightness; alpha = intensity x noise1 x noise2 (the shader's two noise lookups
    at model position x scale, scrolled by time/period along the animation direction). The additive
    blend (SRCALPHA, ONE) is stood in by an ordered dither of opaque shell pixels. Noise coordinate
    = cell-space position in body units (0.6 / 48 px) + z-buffer depth (no model UVs on the soldier)."""
    W, H = frame.w, frame.h
    ss = W // cell[0]
    out = Image.new('RGBA', cell, (0, 0, 0, 0))
    px = out.load()
    pb, pbr = shader['perpendicular_tint'], shader['perpendicular_brightness']
    pa, par = shader['parallel_tint'], shader['parallel_brightness']
    unit = 0.6 / cell[1]
    for y in range(cell[1]):
        for x in range(cell[0]):
            nx = ny = nz = 0.0; cov = 0; zsum = 0.0
            for yy in range(y * ss, y * ss + ss):
                for xx in range(x * ss, x * ss + ss):
                    i = yy * W + xx
                    if frame.a[i] > 0:
                        cov += 1; nx += frame.nx[i]; ny += frame.ny[i]; nz += frame.nz[i]; zsum += frame.z[i]
            if cov * 2 < ss * ss:
                continue
            l = math.sqrt(nx * nx + ny * ny + nz * nz) or 1.0
            facing = abs((nx * view[0] + ny * view[1] + nz * view[2]) / l)
            pos = (x * unit, y * unit, zsum / cov)
            n1 = sample_volume(vol, dims, tuple(pos[k] * shader['primary_scale'] * dims[k] / 1.0 + time_s / shader['primary_period'] * shader['primary_direction'][k] * dims[k] for k in range(3)))
            n2 = sample_volume(vol, dims, tuple(pos[k] * shader['secondary_scale'] * dims[k] / 1.0 + time_s / shader['secondary_period'] * shader['secondary_direction'][k] * dims[k] for k in range(3)))
            alpha = intensity * (par + (pbr - par) * facing) * n1 * n2
            if alpha <= 0.02:
                continue
            col = tuple(pa[k] + (pb[k] - pa[k]) * facing for k in range(3))
            if alpha > bayer(x, y):
                px[x, y] = tuple(min(255, int(round(c * 255))) for c in col) + (255,)
    return out


def soldier_frames(cache):
    """Supersampled raster Frames (normals, depth, coverage) of the soldier idle pose per facing."""
    driver = soldier.Driver(cache)
    rows = bsw.Rows(driver, bsw.CLASS['assault rifle'])
    body=player_body.Body(cache)
    world = body.grounded(driver.pose(rows.idle, 0))
    parts = body.posed(world)     # the unit modifier shader does not coat the held weapon
    frames = []
    for facing in range(COLS):
        rot = soldier.rot_z4(-facing * math.pi / 4)
        rparts = [soldier.transform_part4(p, rot) for p in parts]
        cam = bsw.camera(1.55, (0.0, 0.0, 0.335), bsw.PITCH, (CELL[0] * bsw.SS, CELL[1] * bsw.SS))
        frame, _ = raster.render(rparts, cam, bsw.RIG, key_lookup=lambda m: m.get('key') or 0)
        frames.append((frame, cam.forward))
    return frames


def plate_cell(cache, name, index, tint, size=FX, gain=1.0, threshold=0.22):
    """A particle plate frame as a tinted additive-looking 16x16 cell (luminance -> ramp)."""
    tag = cache.tag('bitm', name)
    frames = cache.sprites(tag, 0)
    im = frames[index % len(frames)][0].convert('RGBA')
    # square the crop around its centre, box resize, keep luminance x alpha as intensity
    s = max(im.size)
    sq = Image.new('RGBA', (s, s), (0, 0, 0, 0))
    sq.alpha_composite(im, ((s - im.width) // 2, (s - im.height) // 2))
    small = sq.resize((size, size), Image.Resampling.BOX)
    px = small.load()
    out = Image.new('RGBA', (size, size), (0, 0, 0, 0))
    dst = out.load()
    for y in range(size):
        for x in range(size):
            r, g, b, a = px[x, y]
            v = (0.3 * r + 0.5 * g + 0.2 * b) / 255.0 * (a / 255.0) * gain
            if v < threshold:
                continue
            if tint is None:
                # the plate's own colour, additive -> opaque at its luminance (dithered where faint)
                if v > 0.45 or bayer(x, y) < (v - threshold) / (0.45 - threshold) * 0.9 + 0.1:
                    k = min(1.0, v / 0.75)
                    dst[x, y] = (min(255, int(r * k + (255 - r) * max(0.0, v - 0.75) * 2)),
                                 min(255, int(g * k + (255 - g) * max(0.0, v - 0.75) * 2)),
                                 min(255, int(b * k + (255 - b) * max(0.0, v - 0.75) * 2)), 255)
                continue
            deep, mid, hot = tint
            if v > 0.75:
                dst[x, y] = hot + (255,)
            elif v > 0.45:
                dst[x, y] = mid + (255,)
            elif bayer(x, y) < (v - threshold) / (0.45 - threshold) * 0.9 + 0.1:
                dst[x, y] = deep + (255,)
    return out


def radial_cell(tint, radius, phase, size=FX):
    """Procedural flare used where the plate is too soft at 16 px: ring + spokes."""
    out = Image.new('RGBA', (size, size), (0, 0, 0, 0))
    dst = out.load()
    cx = cy = (size - 1) / 2
    deep, mid, hot = tint
    for y in range(size):
        for x in range(size):
            d = math.hypot(x - cx, y - cy)
            ang = math.atan2(y - cy, x - cx)
            spoke = 0.5 + 0.5 * math.cos(6 * ang + phase)
            v = max(0.0, 1.0 - abs(d - radius) / 2.2) * (0.55 + 0.45 * spoke)
            if d < radius * 0.35:
                v = max(v, 1.0 - d / (radius * 0.35) * 0.4)
            if v > 0.8:
                dst[x, y] = hot + (255,)
            elif v > 0.5:
                dst[x, y] = mid + (255,)
            elif v > 0.2 and bayer(x, y) < (v - 0.2) / 0.3:
                dst[x, y] = deep + (255,)
    return out


def main():
    cache = weapon_cache('pistol')
    cells = {}
    sheet_w = CELL[0] * COLS
    sheet_h = CELL[1] * 2 + FX * 3
    sheet = Image.new('RGBA', (sheet_w, sheet_h), (0, 0, 0, 0))
    images = []
    with Timer('shield shell (spla shield hit)'):
        shader = read_shield_shader(cache)
        vol, dims, fmt = noise_volume(cache, shader['primary_noise'])
        sframes = soldier_frames(cache)
        for frame in range(2):
            t = frame * shader['primary_period'] / 2.0   # two phases of the primary noise scroll
            for f, (fr, view) in enumerate(sframes):
                cell = shield_shell_cell(fr, CELL, shader, vol, dims, view, t)
                x, y = f * CELL[0], frame * CELL[1]
                sheet.alpha_composite(cell, (x, y))
                cells['overshield_overlay_f%d_%d' % (frame, f)] = dict(x=x, y=y, w=CELL[0], h=CELL[1])
    y0 = CELL[1] * 2
    with Timer('flares + sparkle'):
        # hit flare: frame 0 hot burst, frame 1 expanding spoked flare (the 32x32 'flash h shield
        # impact' plate collapses to a blob at 16 px, so the burst shape is drawn), frames 2-3 the
        # 'shield c generic' ripple plates fading out
        # shield-hit flare: the real 'impact cyborg shield' plates as authored (flash h shield
        # impact frames 0/1, then shield c generic ripple frames); no drawn burst, no tint. CE has
        # no orange overshield flare, so 'overshield_hit' repeats the same plates (declared).
        for k, prefix in enumerate(('shield_hit', 'overshield_hit')):
            for i in range(4):
                if i < 2:
                    cell = plate_cell(cache, 'effects\\particles\\flash\\bitmaps\\flash h shield impact', i, None,
                                      gain=1.6, threshold=0.22)
                else:
                    cell = plate_cell(cache, 'effects\\particles\\energy\\bitmaps\\shield c generic', (i - 2) * 3 + 1, None,
                                      gain=1.8 if i == 2 else 1.3, threshold=0.25)
                x = (k * 4 + i) * FX
                sheet.alpha_composite(cell, (x, y0))
                cells['%s_%d' % (prefix, i)] = dict(x=x, y=y0, w=FX, h=FX)
        # charge-up sparkle: rings / flares plates, growing
        y1 = y0 + FX
        for i in range(4):
            name = 'effects\\particles\\flash\\bitmaps\\shield charge rings' if i % 2 == 0 else 'effects\\particles\\flash\\bitmaps\\shield charge flares'
            cell = plate_cell(cache, name, 0, None, gain=1.3 + 0.3 * i, threshold=0.2)
            sheet.alpha_composite(cell, (i * FX, y1))
            cells['overshield_charge_%d' % i] = dict(x=i * FX, y=y1, w=FX, h=FX)
    with Timer('palette'):
        pal = pixel.build_palette([sheet], 32)
        final = pixel.apply_palette(sheet, pal)
    pixel.save(final, out_path('sprites/powerfx.png'))
    cols = pixel.opaque_colours(final)
    data = dict(image='sprites/powerfx.png', size=list(final.size), colours=len(cols),
                cells=cells,
                overlay=dict(cell=list(CELL), facings=8, frames=2, rows=[0, 1],
                             body_geometry='owned multiplayer model, full source geometry, body only',
                             limitation='idle pose only; full animation coverage and runtime LUT blend pending',
                             source=dict(tag=shader['tag'],
                                         via="bipd characters" + BS + "cyborg_mp" + BS + "cyborg_mp 'modifier shader' (Object); render_objects.c draws it as _render_model_effect_type_modifier over the whole unit model (rasterizer_xbox_plasma_energy.c)",
                                         intensity_source="B out = biped function 1 ('shield glow source'): one x A in, A in = recent shield damage, map to very early",
                                         offset='B out ^ 2 x %.3f (vertex push along the normal; not reproducible on a billboard)' % shader['offset_amount'],
                                         perpendicular_tint=[round(v, 3) for v in shader['perpendicular_tint']], perpendicular_brightness=shader['perpendicular_brightness'],
                                         parallel_tint=[round(v, 3) for v in shader['parallel_tint']], parallel_brightness=shader['parallel_brightness'],
                                         noise=dict(primary=shader['primary_noise'].name, primary_scale=shader['primary_scale'], primary_period_s=shader['primary_period'],
                                                    primary_direction=[round(v, 3) for v in shader['primary_direction']],
                                                    secondary=shader['secondary_noise'].name, secondary_scale=shader['secondary_scale'], secondary_period_s=shader['secondary_period'],
                                                    secondary_direction=[round(v, 3) for v in shader['secondary_direction']], format=fmt, dims=list(dims)),
                                         blend='SRCALPHA + ONE (additive), z-test, no z-write, cull none'),
                             rule='colour = lerp(parallel tint, perpendicular tint, |n . view|) x brightness; alpha = intensity x noise1 x noise2 (noise sampled at position x scale '
                                  '+ t/period x direction); the additive blend is stood in by an ordered 4x4 dither of opaque shell pixels drawn over the soldier. Intensity baked at 1.0 '
                                  '(the value B out reaches on a shield hit). Noise coordinate = cell-space position in body units (0.6 / 48 px) + z-buffer depth, since the original '
                                  'soldier has no model UVs. frame 0 = t 0, frame 1 = t primary_period/2.',
                             in_game_use='CE Xbox: this shell is drawn only while recent shield damage > 0 (hit flare, decaying ~1 s, damage.c); the overshield state '
                                         '(shield_vitality > 1) does NOT drive it in the original engine (object function shield vitality is clamped MIN(1); over-charging sets no '
                                         'damage value). Drawing it persistently while overshielded is an engine choice; the opence port offers the same as an optional '
                                         'display.overshield_effect (rise 2-3 s, 30% energy speed, powerup colour (253,78,116) - port values, not used here).'),
                colors=dict(shield=list(SHIELD_BLUE[0]), shield_hot=list(SHIELD_BLUE[2]),
                            overshield=list(OVERSHIELD[0]), overshield_mid=list(OVERSHIELD[1]), overshield_hot=list(OVERSHIELD[2]),
                            sparkle=list(SPARKLE[1])),
                hud_overcharge=dict(layers_rgb=[[255, 0, 0], [0, 255, 0], [255, 255, 0], [127, 0, 255]],
                                    source="opence hud_unit.c hud_render_unit_interface: static pixel32 color[5] = {0 (tag meter), "
                                           "0x00FF0000, 0x0000FF00, 0x00FFFF00, 0x007F00FF}; layer i drawn with shield_vitality - i "
                                           "clamped 0..1 (overcharge_count = 4); the cyborg_mp unhi 'shield panel meter overcharge *' colours are all zero"),
                camo=CAMO, sounds=SOUNDS,
                sources=dict(
                    shield_hit=['weapons\\<weapon>\\effects\\impact cyborg shield -> particles shield jackal sparks (radius 0.10-0.16) + flash c generic',
                                'plates: effects\\particles\\flash\\bitmaps\\flash h shield impact (32x32, 2 frames, additive)',
                                'effects\\particles\\energy\\bitmaps\\shield c generic (32x32, 8 frames, additive, particle radius 1-3)'],
                    shield_depletion='characters\\cyborg\\cyborg shield depletion -> shield jackal depletion (6-8, r 0.28-0.375) + shield jackal sparks (10-20, r 0.27-0.3)',
                    charge_sparkle=['effects\\particles\\flash\\bitmaps\\shield charge rings (128x128)', 'effects\\particles\\flash\\bitmaps\\shield charge flares (128x128)'],
                    overshield_body="unit modifier shader spla characters" + BS + "cyborg" + BS + "shaders" + BS + "shield hit (the shield flare shell); no overshield-specific shader exists: "
                                    "overshield is a HUD state plus this shell when hit. Also present: the 'light shield' chicago parts (additive cyborg map) and biped change colour 0 "
                                    "(scale by B in = shield vitality, darken by B out; lower (0.74,0.98,1.0) -> upper (0.33,0.51,1.0), HSV) that tints them",
                    screen_flash='players.c player_over_shield_screen_effect: screen flash priority 2 using screen_flash_parameters[0] with static alpha/green overrides (zero in this snapshot)'))
    out_path('sprites/powerfx.json').write_text(json.dumps(data, indent=2) + '\n')
    print('powerfx.png %s, %d colours' % (final.size, len(cols)))
    return data


if __name__ == '__main__':
    main()
