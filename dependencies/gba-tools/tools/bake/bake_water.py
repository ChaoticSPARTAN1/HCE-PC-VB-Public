"""Developer-only water preview: re-bake world/mat_63.png as deep blue-violet
water with rippling lavender-white crests, plus animated frames.

Runs after bake_world.py and rewrites the water texture + its materials.json entry in
place. Pattern comes from the owned source maps: the shader's base map
(`beavercreek_flow`: channel in blue over sandy banks, alpha = channel mask) gives the
channel/bank layout and depth shading; the ripple map (`waves bump`, a p8 bump normal
map) gives the crest pattern, scrolled per frame along the tag's four ripple layers
(animation angle / velocity / contribution). Palette (hand-chosen, see PALETTE) replaces
the source's flat blue tint; the view tint in materials.json becomes deep blue-violet.

This is an authored preview, not the owned material used by the installer.

    python -B tools/bake/bake_water.py --preview-stylized-water
"""
import argparse
import json
import math
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from PIL import Image  # noqa: E402

import halo, pixel  # noqa: E402
from common import OUT, Timer  # noqa: E402
import bake_world  # noqa: E402  (box_rgba / pot_size helpers)

FRAMES = 4
FRAME_RATE_HZ = 6
RIPPLE_REPEATS = 1.6           # ripple map tilings across the (whole-creek) flow texture
LIGHT = (0.55, 0.75)           # ripple light direction in the map's xy plane
WATER_RGB = [60, 50, 200]
# depth ramp (deep -> shallow) and crest colours
DEEP = (24, 30, 150)
ROYAL = (30, 40, 180)
VIOLET = (90, 50, 200)
LIGHT_VIOLET = (140, 100, 230)
CREST = (200, 190, 255)
CREST_HOT = (235, 230, 255)
RESERVED = [DEEP, ROYAL, VIOLET, LIGHT_VIOLET, CREST, CREST_HOT]


def lerp(a, b, t):
    return tuple(int(round(a[i] + (b[i] - a[i]) * t)) for i in range(3))


def water_entry(mats):
    for m in mats:
        if m.get('water') and m.get('shader_group') == 'swat':
            return m
    raise SystemExit('no water material in materials.json')


def read_shader(cache, shader_name):
    import struct
    t = cache.tag('swat', shader_name)
    f = cache.fields('ShaderTransparentWater')
    base = cache.dependency(t.address + f['base map'])
    ripple = cache.dependency(t.address + f['ripple maps'])
    rf = cache.fields('ShaderTransparentWaterRipple')
    layers = []
    for r in cache.block(t.address + f['ripples'], 'ShaderTransparentWaterRipple', 8):
        layers.append(dict(contribution=struct.unpack('<f', cache.read(r + rf['contribution factor'], 4))[0],
                           angle=struct.unpack('<f', cache.read(r + rf['animation angle'], 4))[0],
                           velocity=struct.unpack('<f', cache.read(r + rf['animation velocity'], 4))[0],
                           offset=struct.unpack('<2f', cache.read(r + rf['map offset'], 8))))
    return base, ripple, layers


def normal_map(cache, tag, size=128):
    """(nx, ny) per texel of the p8 bump map, decoded from its RGB (n * 0.5 + 0.5)."""
    im = cache.image(tag, 0, target=size).convert('RGBA')
    w, h = im.size
    px = im.load()
    out = [[(0.0, 0.0)] * w for _ in range(h)]
    for y in range(h):
        for x in range(w):
            r, g, b, _ = px[x, y]
            out[y][x] = (r / 127.5 - 1.0, g / 127.5 - 1.0)
    return out, w, h


def ripple_strength(normals, nw, nh, u, v):
    nx, ny = normals[int(v * nh) % nh][int(u * nw) % nw]
    return nx * LIGHT[0] + ny * LIGHT[1]


def bake_frame(flow, normals, nw, nh, layers, t):
    """flow: RGBA image (channel mask in alpha); t: 0..1 phase of the loop."""
    w, h = flow.size
    px = flow.load()
    out = Image.new('RGBA', (w, h), (0, 0, 0, 255))
    op = out.load()
    total = sum(l['contribution'] for l in layers) or 1.0
    for y in range(h):
        for x in range(w):
            r, g, b, a = px[x, y]
            wet = a / 255.0
            if wet < 0.45:
                # banks: the authored sandy texels, deepened toward wet sand so the channel pops
                op[x, y] = (int(r * 0.62 + 30), int(g * 0.56 + 26), int(b * 0.45 + 18), 255)
                continue
            u, v = (x + 0.5) / w, (y + 0.5) / h
            # depth from the source channel shading: darker source blue = deeper
            lum = (0.3 * r + 0.59 * g + 0.11 * b) / 255.0
            depth = max(0.0, min(1.0, (lum - 0.25) / 0.55))
            if depth < 0.5:
                body = lerp(DEEP, ROYAL, depth * 2)
            else:
                body = lerp(ROYAL, VIOLET, (depth - 0.5) * 2)
            # ripples: the tag's layers scrolled by angle/velocity, phase t over one loop
            s = 0.0
            for l in layers:
                du = math.cos(l['angle']) * t + l['offset'][0]
                dv = math.sin(l['angle']) * t + l['offset'][1]
                s += ripple_strength(normals, nw, nh, u * RIPPLE_REPEATS * (w / h) + du, v * RIPPLE_REPEATS + dv) * (l['contribution'] / total)
            # edge of the channel: shallower, lighter
            shore = 1.0 - min(1.0, (wet - 0.45) / 0.4)
            if s > 0.58:
                col = CREST_HOT
            elif s > 0.40:
                col = CREST
            elif s > 0.20:
                col = lerp(body, LIGHT_VIOLET, 0.55 + shore * 0.3)
            elif s < -0.3:
                col = lerp(body, DEEP, 0.5)
            else:
                col = lerp(body, LIGHT_VIOLET, shore * 0.35)
            op[x, y] = col + (255,)
    return out


def main(allow_preview=False):
    if not allow_preview or os.environ.get('HCE_GBA_REQUIRE_BAKED') == '1':
        raise ValueError('Authored water styling requires an explicit developer preview outside installer mode')
    mats_path = OUT / 'world' / 'materials.json'
    data = json.loads(mats_path.read_text())
    mats = data['materials'] if isinstance(data, dict) else data
    entry = water_entry(mats)
    index = entry['index']
    size = tuple(entry.get('size') or (32, 64))
    cache = halo.Cache('beavercreek')
    with Timer('water material %d' % index):
        base, ripple, layers = read_shader(cache, entry['shader'])
        flow = bake_world.box_rgba(cache.image(base, 0).convert('RGBA'), size)
        normals, nw, nh = normal_map(cache, ripple)
        frames = [bake_frame(flow, normals, nw, nh, layers, i / FRAMES) for i in range(FRAMES)]
        # one palette (<= 16 colours) across all frames, key colours exact
        quantised, pal = pixel.quantise(frames, 16, reserved=RESERVED, boost=2.0)
        names = []
        for i, im in enumerate(quantised):
            name = 'mat_%02d_f%d.png' % (index, i)
            im.save(OUT / 'world' / name)
            names.append(name)
        quantised[0].save(OUT / 'world' / entry['texture'])
    entry['water_rgb'] = WATER_RGB
    entry['frames'] = names
    entry['frame_rate_hz'] = FRAME_RATE_HZ
    entry['palette_colours'] = len(pal)
    entry['developer_preview'] = 'authored-water-style-v1'
    entry['note'] = ('water re-baked by bake_water.py: deep blue-violet depth ramp from the source flow map, '
                     'lavender-white crests from the ripple normal map scrolled along the tag\'s ripple layers; '
                     'banks as authored. frames loop at frame_rate_hz; mat_%02d.png = frame 0.' % index)
    mats_path.write_text(json.dumps(data, indent=2) + '\n')
    # previews
    scratch = OUT.parent / 'scratch'
    scratch.mkdir(exist_ok=True)
    w, h = size
    sheet = Image.new('RGBA', ((w * 4 + 8) * (FRAMES + 1), h * 4), (52, 56, 60, 255))
    prev = scratch / ('mat_%02d_prev.png' % index)
    tiles = quantised + ([Image.open(prev).convert('RGBA')] if prev.is_file() else [])
    for i, im in enumerate(tiles):
        sheet.alpha_composite(im.resize((w * 4, h * 4), Image.Resampling.NEAREST), (i * (w * 4 + 8), 0))
    sheet.save(scratch / 'water_x4.png')
    print('  %d frames, %d colours -> %s' % (FRAMES, len(pal), OUT / 'world' / entry['texture']))
    return dict(index=index, frames=names, colours=len(pal))


if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--preview-stylized-water', action='store_true', required=True)
    args=parser.parse_args()
    main(allow_preview=args.preview_stylized_water)
