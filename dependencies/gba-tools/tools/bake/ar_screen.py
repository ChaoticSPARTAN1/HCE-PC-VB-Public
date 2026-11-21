"""Assault rifle LCD ammo counter: blank screen bake + engine-side digit/arrow data.

How the source does it (beavercreek.map + opence rasterizer_xbox_transparent_geometry.c):
  * the fp model's two 'numbers' chicago parts carry the 'numeric' flag with
    numeric counter limit 60; their map `numbers_plate` is a 10-frame bitmap (one
    digit per frame).  Frame = (round(60 * ammo_fraction) // 10**digit) % 10 where
    ammo_fraction is weapon object function A ('ammo display') and `digit` is the
    part's shader permutation index (ones, tens).
  * the 'compass' chicago part is also 'numeric' (limit 8) over the 8-frame
    `compass_plate`; with frame_count == 8 the rasterizer reads object function D,
    the biped/weapon 'compass' function: (yaw to the scenario's local north) / 2pi
    + 0.5, so frame = round(8 * value) % 8 - eight pre-rotated arrow bitmaps.
  * the 'display' shader_model is the self-illuminated blue LCD background;
    'ar data' / 'icons' are static additive decals on it.
Here the two digit quads and the compass quad are left OFF the baked viewmodel
(blank lit screen) and their projected screen rectangles are written to
assault_rifle_screen.json; the ten digit frames and eight arrow frames become
1-colour strips for an OBJ bank.
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from PIL import Image  # noqa: E402

import halo  # noqa: E402
from common import out_path  # noqa: E402

DYNAMIC = ('numbers', 'compass')
DIGIT_COLOUR = (72, 196, 232)
ARROW_COLOUR = (112, 224, 255)
OUTLINE = (6, 22, 40)


def _short(tag):
    return tag.name.split('\\')[-1]


def static_parts(parts):
    """Parts to render: everything except the live digit and compass quads."""
    out = []
    for p in parts:
        if p['shader'].group_name == 'schi' and _short(p['shader']) in DYNAMIC:
            continue
        if p['shader'].group_name == 'soso' and _short(p['shader']) == 'display':
            # the LCD background must read as a lit blue screen even where the
            # multipurpose self-illumination mask is thin
            m = dict(p['material'])
            m['emissive'] = (0.01, 0.09, 0.18)
            p = dict(p, material=m)
        out.append(p)
    return out


def dynamic_parts(parts):
    return [p for p in parts if p['shader'].group_name == 'schi' and _short(p['shader']) in DYNAMIC]


def _project(cache, model_tag, graph, parts, clip, index, cam, ss):
    posed = halo.skin_parts(parts, halo.posed_matrices(cache, model_tag, graph, clip, index))
    quads = []
    for p in posed:
        pts = []
        for v in p['vertices']:
            c = cam.to_camera(v[:3])
            if c[2] <= 1e-4:
                continue
            x, y = cam.project(c)
            pts.append((round(x / ss, 2), round(y / ss, 2)))
        if not pts:
            continue
        xs = [q[0] for q in pts]; ys = [q[1] for q in pts]
        box = dict(x=int(round(min(xs))), y=int(round(min(ys))),
                   w=max(1, int(round(max(xs) - min(xs)))), h=max(1, int(round(max(ys) - min(ys)))))
        quads.append(dict(part=_short(p['shader']), corners=pts, box=box))
    return quads


def _fill_outline(mask):
    """Fill the interior of an outlined glyph: everything not reachable from the border."""
    w, h = mask.size
    mp = mask.load()
    outside = bytearray(w * h)
    stack = [(x, y) for x in range(w) for y in (0, h - 1)] + [(x, y) for y in range(h) for x in (0, w - 1)]
    while stack:
        x, y = stack.pop()
        if not (0 <= x < w and 0 <= y < h):
            continue
        i = y * w + x
        if outside[i] or mp[x, y]:
            continue
        outside[i] = 1
        stack.extend(((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)))
    for y in range(h):
        for x in range(w):
            if not outside[y * w + x]:
                mp[x, y] = 255
    return mask


def _strip(cache, bitmap_tag, count, cell, colour, fill=False):
    """count bitmap frames -> one-colour glyph strip of `cell` sized cells (content fitted, centred)."""
    w, h = cell
    strip = Image.new('RGBA', (w * count, h), (0, 0, 0, 0))
    for i in range(count):
        # the plates are additive (blend 3): the glyph is the bright rgb on black, alpha is solid
        src = cache.image(bitmap_tag, i, target=256).convert('RGBA')
        px = src.load()
        mask = Image.new('L', src.size, 0)
        mp = mask.load()
        for y in range(src.height):
            for x in range(src.width):
                r, g, b, a = px[x, y]
                mp[x, y] = 255 if max(r, g, b) * a / 255 > 60 else 0
        if fill:
            mask = _fill_outline(mask)
        src.putalpha(mask)
        bbox = mask.getbbox() or (0, 0, src.width, src.height)
        crop = src.crop(bbox)
        # fit inside the cell keeping aspect
        scale = min(w / crop.width, h / crop.height)
        tw, th = max(1, int(round(crop.width * scale))), max(1, int(round(crop.height * scale)))
        small = crop.resize((tw, th), Image.Resampling.BOX)
        glyph = Image.new('RGBA', (w, h), (0, 0, 0, 0))
        gx, gy = (w - tw) // 2, (h - th) // 2
        sp = small.load(); gp = glyph.load()
        for y in range(th):
            for x in range(tw):
                if sp[x, y][3] >= 110:
                    gp[gx + x, gy + y] = colour + (255,)
        strip.alpha_composite(glyph, (i * w, 0))
    return strip


def bake(cache, model_tag, graph, parts, idle, idle_index, fire, fire_index, cam, ss, lcd_rgb):
    dyn = dynamic_parts(parts)
    frames = {}
    for label, clip, index in (('idle', idle, idle_index), ('fire', fire, fire_index)):
        quads = _project(cache, model_tag, graph, dyn, clip, index, cam, ss)
        digits = sorted([q for q in quads if q['part'] == 'numbers'], key=lambda q: q['box']['x'])
        compass = [q for q in quads if q['part'] == 'compass']
        frames[label] = dict(digits=[dict(role=r, **q) for r, q in zip(('tens', 'ones'), digits)],
                             compass=compass[0] if compass else None)
    # cell sizes from the idle frame (rounded to what fits the quads)
    d0 = frames['idle']['digits']
    digit_cell = (max(2, min(q['box']['w'] for q in d0)), max(3, min(q['box']['h'] for q in d0))) if d0 else (6, 9)
    cq = frames['idle']['compass']
    arrow_cell = (max(3, cq['box']['w']), max(3, cq['box']['h'])) if cq else (8, 8)
    # make them square-ish OBJ friendly: width even
    digit_cell = (digit_cell[0] + (digit_cell[0] & 1), digit_cell[1])
    arrow_cell = (max(8, max(arrow_cell)), max(8, max(arrow_cell)))   # 8x8 minimum: one OBJ tile, centred on the compass box
    for fr in frames.values():
        cq2 = fr['compass']
        if cq2:
            b = cq2['box']
            cx, cy = b['x'] + b['w'] / 2.0, b['y'] + b['h'] / 2.0
            cq2['draw'] = dict(x=int(round(cx - arrow_cell[0] / 2.0)), y=int(round(cy - arrow_cell[1] / 2.0)), w=arrow_cell[0], h=arrow_cell[1])
        for q in fr['digits']:
            b = q['box']
            q['draw'] = dict(x=b['x'], y=b['y'] + b['h'] - digit_cell[1], w=digit_cell[0], h=digit_cell[1])
    numbers = cache.tag('bitm', 'weapons\\assault rifle\\fp\\bitmaps\\numbers_plate')
    compass_plate = cache.tag('bitm', 'weapons\\assault rifle\\fp\\bitmaps\\compass_plate')
    digits_img = _strip(cache, numbers, 10, digit_cell, DIGIT_COLOUR)
    arrow_img = _strip(cache, compass_plate, 8, arrow_cell, ARROW_COLOUR, fill=True)
    digits_img.save(out_path('weapons/assault_rifle_digits.png'))
    arrow_img.save(out_path('weapons/assault_rifle_arrow.png'))
    data = dict(
        screen=[240, 160], frames=frames, digit_cell=list(digit_cell), arrow_cell=list(arrow_cell),
        digits_file='assault_rifle_digits.png', arrow_file='assault_rifle_arrow.png', arrow_frames=8,
        colors=dict(lcd_background=list(lcd_rgb), digit=list(DIGIT_COLOUR), arrow=list(ARROW_COLOUR), outline=list(OUTLINE)),
        counter=dict(limit=60, source="weapon object function A 'ammo display' (rounds / magazine)",
                     digit_rule='value = round(60*fraction); ones = value % 10; tens = (value // 10) % 10; frame i of numbers_plate = digit i'),
        compass=dict(frames=8, source="object function 'compass': (yaw to scenario local north)/(2*pi) + 0.5",
                     frame_rule='frame = round(8*value) % 8; compass_plate frame 0 points up (north ahead)'),
        source=dict(model=model_tag.name, digit_parts="chicago 'numbers' x2 (numeric flag, limit 60, numbers_plate 10 frames)",
                    compass_part="chicago 'compass' (numeric flag, limit 8, compass_plate 8 frames)",
                    decomp='opence rasterizer_xbox_transparent_geometry.c (numeric counter) / halo-matching-decomp objects.c _object_function_compass'),
        note="digit/compass quads are not baked into the viewmodel; the engine draws the strips at each quad's draw box (box = projected quad, draw = cell-sized placement)",
    )
    out_path('weapons/assault_rifle_screen.json').write_text(json.dumps(data, indent=2) + '\n')
    return data
