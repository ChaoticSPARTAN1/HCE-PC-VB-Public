"""Needler supercombine / detonation effects: sprites/supercombine.png (+ json).

Source (beavercreek.map): projectile weapons\\needler\\needle
  'super detonation' -> effe weapons\\needler\\effects\\explosion:
      pctl weapons\\needler\\effects\\explosion: type 'c fire' (15 particles, radius 1.5),
        states 'needler burst' / 'needle smoke' / 'death' on plate 'cloud c fire' seq 0
        (60 greyscale cloud frames, additive blend 3, source pink ColorARGB RGB channels),
      particles 'plasma electric bolts' x4-8 (radius 0.5-0.6, additive, original red electrical tint),
      light weapons\\needler\\explosion (radius 1.0, red -> (1,0.97,0.34), 30 ticks),
      damage: explosion radius 0.5-1.0 (40-60), shock wave radius 2.0-4.0.
  'effect' (regular detonation) -> effe weapons\\needler\\effects\\needle detonate:
      'flash h pistol detonate' x1 (radius 0.25-0.275, additive, 6-frame plate),
      'needler spike debris' x5-8 (radius 0.015-0.075), lens flare, 'smoke impact'.
  Embedded needle: projectile model weapons\\needler\\projectile\\projectile, schi
      'needler luminous' on 'needler needles'; spike debris plate for the shard.

Original source ColorARGB is decoded as alpha,R,G,B. The burst/smoke are pink;
alpha must never replace the red channel or discard blue. Source plates,
separate electrical-bolt tint and timing are retained.

Layout (256x48): row 0 = super_0..7 (32x32); row 1 = pop_0..3 (16x16 at x 0..63),
shard_0..1 (8x8 at x 64, 72). <= 32 colours, no partial alpha.
"""
import math
import hashlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from PIL import Image  # noqa: E402

import pixel  # noqa: E402
from common import out_path, write_json, Timer, weapon_cache  # noqa: E402
from bake_pickups import plate_to_cell, composite  # noqa: E402

W, H = 256, 48
LIMIT = 32
PINK_RESERVED = []


def tint_fn(rgb):
    return lambda l: tuple(min(255, int(255 * l * c)) for c in rgb)


def pink(l):
    t = max(0.0, min(0.999, l)) * (len(PINK_RAMP) - 1)
    i = int(t); f = t - i
    a, b = PINK_RAMP[i], PINK_RAMP[i + 1]
    return tuple(int(a[k] + (b[k] - a[k]) * f) for k in range(3))


def hot_pink(l):
    """Earlier frames: hotter (white core reaches further out)."""
    return pink(min(1.0, l * 1.35 + 0.1))


def scaled_in_cell(plate, size, scale):
    """Plate drawn at `scale` of the cell (centred) so the burst expands over the sequence."""
    inner = max(4, int(round(size * scale)))
    cell = plate_to_cell(plate, size=inner, gain=1.3, floor=0.22, lum_alpha=True)
    out = Image.new('RGBA', (size, size), (0, 0, 0, 0))
    out.alpha_composite(cell, ((size - inner) // 2, (size - inner) // 2))
    return out


def recolour(im, ramp):
    out = im.copy(); px = out.load()
    for y in range(out.height):
        for x in range(out.width):
            r, g, b, a = px[x, y]
            if a:
                l = (r * 0.3 + g * 0.59 + b * 0.11) / 255.0
                px[x, y] = ramp(l) + (255,)
    return out


def bolts_overlay(cache, size, frame, strength):
    """'plasma electric bolts' plates laid across the burst as light pink arcs."""
    t = cache.tag('bitm', r'effects\particles\energy\bitmaps\plasma electric bolts')
    plate = cache.sprites(t, frame % 4)[0][0].convert('RGBA')
    w = int(size * 0.9); h = max(4, int(w * plate.height / plate.width))
    small = plate.resize((w, h), Image.Resampling.BOX)
    out = Image.new('RGBA', (size, size), (0, 0, 0, 0))
    from needler_source import effect_colors
    bolt_color=effect_colors(cache)['bolts']['rgb']
    sp = small.load(); op = out.load()
    ox, oy = (size - w) // 2, (size - h) // 2
    for y in range(h):
        for x in range(w):
            r, g, b, a = sp[x, y]
            k = (a / 255.0) * ((r + g + b) / 765.0) * strength
            if k > 0.42:
                op[ox + x, oy + y] = tuple(min(255, int(255 * min(1.0, k) * c)) for c in bolt_color) + (255,)
    return out


def super_frames(cache):
    from needler_source import effect_colors
    state_colors=[row['rgb'][0] for row in effect_colors(cache)['states']]
    t = cache.tag('bitm', r'effects\particles\energy\bitmaps\cloud c fire')
    frames = cache.sprites(t, 0)
    # expand fast then hang and fade: (plate frame, scale, ramp, gain) per output frame
    # state colour over the sequence (burst -> smoke -> death), applied as the game tints the plate
    def state(i):
        c = state_colors[0] if i < 3 else state_colors[1] if i < 6 else state_colors[2]
        return tint_fn(c)
    plan = [(2, 0.45, state(0), 1.6), (6, 0.7, state(1), 1.5), (10, 0.9, state(2), 1.3), (16, 1.0, state(3), 1.15),
            (22, 1.0, state(4), 1.0), (28, 1.0, state(5), 0.9), (33, 0.95, state(6), 0.8), (38, 0.9, state(7), 0.7)]
    out = []
    for i, (pf, scale, ramp, gain) in enumerate(plan):
        plate = frames[min(pf, len(frames) - 1)][0]
        inner = max(6, int(round(32 * scale)))
        cell = plate_to_cell(plate, size=inner, gain=gain, floor=0.2 + 0.05 * (i >= 5), lum_alpha=True)
        cell = recolour(cell, ramp)
        im = Image.new('RGBA', (32, 32), (0, 0, 0, 0))
        im.alpha_composite(cell, ((32 - inner) // 2, (32 - inner) // 2))
        if i < 4:
            im = composite(im, bolts_overlay(cache, 32, i, 1.0 - 0.15 * i))
        out.append(im)
    return out


def pop_frames(cache):
    t = cache.tag('bitm', r'effects\particles\flash\bitmaps\flash h pistol detonate')
    frames = cache.sprites(t, 0)
    out = []
    for i, (pf, gain) in enumerate([(1, 1.6), (2, 1.4), (3, 1.2), (4, 1.0)]):
        # 'flash h pistol detonate' plate as authored (its own warm colour)
        out.append(plate_to_cell(frames[pf][0], size=16, gain=gain, floor=0.25, lum_alpha=True))
    return out


def shard_frames(cache):
    """Embedded needle: the real projectile model (schi 'needler luminous' on 'needler needles'),
    rendered 8x8 at two angles (the game has no pulse animation on an attached needle)."""
    from bake_pickups import load_world, render_cell
    proj = load_world(cache, 'weapons\\needler\\projectile\\projectile')
    return [render_cell(proj, (0.3, 1.0, 0.5), cell=(8, 8), fill=0.9, roll=-0.6, edge=0.0),
            render_cell(proj, (0.5, 1.0, 0.4), cell=(8, 8), fill=0.9, roll=-0.3, edge=0.0)]


def main():
    cache = weapon_cache('needler')
    with Timer('supercombine'):
        sup = super_frames(cache)
        pop = pop_frames(cache)
        shard = shard_frames(cache)
        images = sup + pop + shard
        quantised, pal = pixel.quantise(images, LIMIT, reserved=PINK_RESERVED)
        sheet = Image.new('RGBA', (W, H), (0, 0, 0, 0))
        cells = {}
        for i, im in enumerate(quantised[:8]):
            sheet.alpha_composite(im, (i * 32, 0)); cells['super_%d' % i] = dict(x=i * 32, y=0, w=32, h=32)
        for i, im in enumerate(quantised[8:12]):
            sheet.alpha_composite(im, (i * 16, 32)); cells['pop_%d' % i] = dict(x=i * 16, y=32, w=16, h=16)
        for i, im in enumerate(quantised[12:14]):
            sheet.alpha_composite(im, (64 + i * 8, 32)); cells['shard_%d' % i] = dict(x=64 + i * 8, y=32, w=8, h=8)
        pixel.save(sheet, out_path('sprites/supercombine.png'))
        from needler_source import effect_colors
        source_colors=effect_colors(cache)
        write_json('sprites/supercombine.json', dict(
            image='sprites/supercombine.png', size=[W, H], colours=len(pixel.opaque_colours(sheet)),
            source_colors=source_colors,
            png_sha256=hashlib.sha256(out_path('sprites/supercombine.png').read_bytes()).hexdigest(),
            cells=cells,
            sequences=dict(super=['super_%d' % i for i in range(8)], pop=['pop_%d' % i for i in range(4)], shard=['shard_0', 'shard_1']),
            timing=dict(super_frame_ticks=2, pop_frame_ticks=2, shard_pulse_ticks=4, note='30 Hz ticks; super sequence ~16 ticks, pop ~8'),
            sources=dict(
                projectile=r'weapons\needler\needle',
                super_detonation=dict(effect=r'weapons\needler\effects\explosion',
                                      particle_system=dict(tag=r'weapons\needler\effects\explosion', type='c fire', count=15, radius=1.5,
                                                           plate=r'effects\particles\energy\bitmaps\cloud c fire', sequence=0, frames=60, blend='add',
                                                           state_colors=[row['rgb'][0] for row in source_colors['states']]),
                                      particles=dict(tag=r'effects\particles\energy\plasma electric bolts', count=[4, 8], radius=[0.5, 0.6], tint=source_colors['bolts']['rgb'], blend='add'),
                                      light=dict(tag=r'weapons\needler\explosion', radius=1.0, color=[[1.0, 0.0, 0.0], [1.0, 0.97, 0.34]], duration_ticks=30),
                                      damage=dict(explosion=dict(tag=r'weapons\needler\explosion', radius=[0.5, 1.0], damage=[40, 60]),
                                                  shock_wave=dict(tag=r'weapons\needler\shock wave', radius=[2.0, 4.0]))),
                detonation=dict(effect=r'weapons\needler\effects\needle detonate',
                                flash=dict(tag=r'effects\particles\flash\flash h pistol detonate', plate=r'effects\particles\flash\bitmaps\flash h pistol detonate', frames=6, radius=[0.25, 0.275], blend='add'),
                                debris=dict(tag=r'effects\particles\solid\needler spike debris', count=[5, 8], radius=[0.015, 0.075])),
                shard=dict(model=r'weapons\needler\projectile\projectile', shader=r'weapons\needler\shaders\needler luminous', plate=r'weapons\needler\bitmaps\needler needles')),
            colour_note='Original particle-system ColorARGB RGB channels1..3: pink burst/smoke, separate source red electrical bolts; alpha is not red. No replacement tint or drawn core.',
            world_scale=dict(super_radius_units=1.5, pop_radius_units=0.27, note='32 px cell ~= the 1.5 unit burst at the engine\'s 3 m sprite scale; pop cell ~= 0.5 unit'),
        ))
        print('    supercombine: %d colours' % len(pixel.opaque_colours(sheet)))
    return sheet


if __name__ == '__main__':
    main()
