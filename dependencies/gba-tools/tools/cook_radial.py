"""Cook the hold-SELECT radial quick menu plates: build/gen/radial_data.c/.h.

Eight 16x16 octagonal plates with simple original glyphs, drawn at 4x and
reduced. Colour indices are shared so state changes are palette-only:
1 plate fill, 2 rim, 3 glyph. Also writes build/gen/radial-mock.png.
"""
import math
import sys
from pathlib import Path

from PIL import Image, ImageDraw

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'build' / 'gen'
S = 64  # draw size; reduced 4:1

# Clockwise from up; must match src/radial.c.
WEDGES = ['zoom', 'grenade', 'flashlight', 'crouch', 'score', 'reload', 'melee', 'pause']
PALETTES = {   # fill, rim, glyph
    'normal':   [(14, 28, 52), (70, 160, 255), (200, 238, 255)],
    'pointed':  [(110, 215, 255), (255, 255, 255), (8, 24, 48)],
    'disabled': [(38, 46, 56), (80, 96, 116), (116, 132, 150)],
}


def plate(d):
    c = [(18, 2), (46, 2), (62, 18), (62, 46), (46, 62), (18, 62), (2, 46), (2, 18)]
    d.polygon(c, fill=1)
    d.line(c + [c[0]], fill=2, width=4)


def glyph(name, d):
    g = 3
    if name == 'zoom':
        d.ellipse([14, 12, 40, 38], outline=g, width=5)
        d.line([(36, 34), (50, 50)], fill=g, width=7)
    elif name == 'grenade':
        d.ellipse([18, 22, 44, 50], fill=g)
        d.rectangle([26, 14, 36, 22], fill=g)
        d.line([(36, 16), (46, 26)], fill=g, width=4)
    elif name == 'flashlight':
        d.polygon([(12, 26), (28, 22), (28, 42), (12, 38)], fill=g)
        d.rectangle([28, 24, 34, 40], fill=g)
        for dy in (-12, 0, 12):
            d.line([(38, 32 + dy // 2), (52, 32 + dy)], fill=g, width=3)
    elif name == 'crouch':
        d.polygon([(20, 18), (44, 18), (32, 32)], fill=g)
        d.rectangle([16, 40, 48, 46], fill=g)
    elif name == 'score':
        d.rectangle([14, 34, 24, 50], fill=g)
        d.rectangle([27, 20, 37, 50], fill=g)
        d.rectangle([40, 28, 50, 50], fill=g)
    elif name == 'reload':
        d.arc([14, 14, 50, 50], 30, 320, fill=g, width=6)
        d.polygon([(44, 10), (54, 24), (38, 24)], fill=g)
    elif name == 'melee':
        for a in range(0, 360, 45):
            r = 20 if a % 90 == 0 else 13
            d.line([(32, 32), (32 + r * math.cos(math.radians(a)), 32 + r * math.sin(math.radians(a)))], fill=g, width=5)
    elif name == 'pause':
        d.rectangle([20, 18, 28, 46], fill=g)
        d.rectangle([36, 18, 44, 46], fill=g)
    elif name == 'weapon':
        # Original menu glyph: barrel, receiver, grip and next-arrow.
        d.rectangle([12, 22, 46, 30], fill=g)
        d.rectangle([38, 18, 50, 26], fill=g)
        d.polygon([(18, 30), (28, 30), (24, 46), (16, 46)], fill=g)
        d.line([(34, 44), (50, 44)], fill=g, width=4)
        d.polygon([(46, 37), (55, 44), (46, 51)], fill=g)


def reduce(img):
    # Mode reduce keeps thin glyph strokes: glyph wins, then rim, then fill.
    out = Image.new('P', (16, 16), 0)
    src = img.load(); dst = out.load()
    for y in range(16):
        for x in range(16):
            vals = [src[x * 4 + i, y * 4 + j] for j in range(4) for i in range(4)]
            if vals.count(3) >= 4: v = 3
            elif vals.count(2) >= 5: v = 2
            elif vals.count(0) >= 10: v = 0
            else: v = 1
            dst[x, y] = v
    return out


def tiles(img):
    px = img.load(); words = []
    for ty in range(2):
        for tx in range(2):
            for y in range(8):
                w = 0
                for x in range(8):
                    w |= px[tx * 8 + x, ty * 8 + y] << (x * 4)
                words.append(w)
    return words


def bgr555(c):
    return ((c[2] >> 3) << 10) | ((c[1] >> 3) << 5) | (c[0] >> 3)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    words = []; small = []
    for name in WEDGES:
        im = Image.new('P', (S, S), 0); d = ImageDraw.Draw(im)
        plate(d); glyph(name, d)
        r = reduce(im); small.append(r)
        words += tiles(r)
    # pointer dot (8x8, colour 3)
    dot = [0, 0, 0x00033000, 0x00333300, 0x00333300, 0x00033000, 0, 0]
    words += dot
    alternative = Image.new('P', (S, S), 0)
    alternative_draw = ImageDraw.Draw(alternative)
    plate(alternative_draw); glyph('weapon', alternative_draw)
    weapon_words = tiles(reduce(alternative))
    pals = []
    for key in ('normal', 'pointed', 'disabled'):
        pals += [0] + [bgr555(c) for c in PALETTES[key]] + [0] * 12
    c = ['#include "radial_data.h"',
         'const unsigned int radial_tiles[%d] __attribute__((aligned(4))) = {%s};' % (len(words), ','.join(str(w) for w in words)),
         'const unsigned int radial_weapon_tiles[32] __attribute__((aligned(4))) = {%s};' % ','.join(map(str, weapon_words)),
         'const unsigned short radial_pals[48] = {%s};' % ','.join(map(str, pals))]
    (OUT / 'radial_data.c').write_text('\n'.join(c) + '\n')
    (OUT / 'radial_data.h').write_text('#pragma once\nextern const unsigned int radial_tiles[%d];\nextern const unsigned int radial_weapon_tiles[32];\nextern const unsigned short radial_pals[48];\n#define RADIAL_TILE_COUNT %d\n' % (len(words), len(words) // 8))
    # mock: ring of plates, pointed = first
    mock = Image.new('RGB', (240, 160), (40, 46, 40))
    for i, r in enumerate(small):
        pal = PALETTES['pointed' if i == 0 else 'normal']
        a = math.radians(i * 45)
        cx = 120 + int(44 * math.sin(a)) - 8; cy = 72 - int(40 * math.cos(a)) - 8
        for y in range(16):
            for x in range(16):
                v = r.getpixel((x, y))
                if v: mock.putpixel((cx + x, cy + y), pal[v - 1])
    mock.resize((480, 320), Image.NEAREST).save(OUT / 'radial-mock.png')
    print('radial: %d tiles' % (len(words) // 8))


if __name__ == '__main__':
    main()
