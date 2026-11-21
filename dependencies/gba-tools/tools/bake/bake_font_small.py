"""Original tiny proportional HUD font: 5 px caps, 6 px cells, widths 1-4.

Hand-placed glyph bitmaps (no source pixels used; proportions loosely follow a
squared, condensed Halo-HUD feel). Output: hud/font_small.png (one row, pure
white on transparent, 1 px gap between cells) and hud/font_small.json with
each glyph's x / width / advance (= width + 1).

    python -B tools/bake/bake_font_small.py
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from PIL import Image  # noqa: E402

from common import out_path  # noqa: E402

CELL_H = 6
CAP_H = 5
SPACE_ADVANCE = 2

# Rows top->bottom; '#' = ink. Row 5 (the 6th) is the descender row (comma, underscore).
GLYPHS = {
    'A': ['.#.', '#.#', '###', '#.#', '#.#'],
    'B': ['##.', '#.#', '##.', '#.#', '##.'],
    'C': ['.##', '#..', '#..', '#..', '.##'],
    'D': ['##.', '#.#', '#.#', '#.#', '##.'],
    'E': ['###', '#..', '##.', '#..', '###'],
    'F': ['###', '#..', '##.', '#..', '#..'],
    'G': ['.##', '#..', '#.#', '#.#', '.##'],
    'H': ['#.#', '#.#', '###', '#.#', '#.#'],
    'I': ['#', '#', '#', '#', '#'],
    'J': ['..#', '..#', '..#', '#.#', '.#.'],
    'K': ['#.#', '#.#', '##.', '#.#', '#.#'],
    'L': ['#..', '#..', '#..', '#..', '###'],
    'M': ['#...#', '##.##', '#.#.#', '#...#', '#...#'],
    'N': ['#..#', '##.#', '#.##', '#..#', '#..#'],
    'O': ['###', '#.#', '#.#', '#.#', '###'],
    'P': ['##.', '#.#', '##.', '#..', '#..'],
    'Q': ['###', '#.#', '#.#', '###', '..#'],
    'R': ['##.', '#.#', '##.', '#.#', '#.#'],
    'S': ['.##', '#..', '.#.', '..#', '##.'],
    'T': ['###', '.#.', '.#.', '.#.', '.#.'],
    'U': ['#.#', '#.#', '#.#', '#.#', '.#.'],
    'V': ['#.#', '#.#', '#.#', '.#.', '.#.'],
    'W': ['#...#', '#...#', '#.#.#', '#.#.#', '.#.#.'],
    'X': ['#.#', '#.#', '.#.', '#.#', '#.#'],
    'Y': ['#.#', '#.#', '.#.', '.#.', '.#.'],
    'Z': ['###', '..#', '.#.', '#..', '###'],
    '0': ['.#.', '#.#', '#.#', '#.#', '.#.'],
    '1': ['.#', '##', '.#', '.#', '.#'],
    '2': ['##.', '..#', '.#.', '#..', '###'],
    '3': ['##.', '..#', '.#.', '..#', '##.'],
    '4': ['#.#', '#.#', '###', '..#', '..#'],
    '5': ['###', '#..', '##.', '..#', '##.'],
    '6': ['.##', '#..', '##.', '#.#', '.#.'],
    '7': ['###', '..#', '.#.', '.#.', '.#.'],
    '8': ['.#.', '#.#', '.#.', '#.#', '.#.'],
    '9': ['.#.', '#.#', '.##', '..#', '##.'],
    '.': ['.', '.', '.', '.', '#'],
    ',': ['.', '.', '.', '.', '#', '#'],
    ':': ['.', '#', '.', '#', '.'],
    '!': ['#', '#', '#', '.', '#'],
    '?': ['##.', '..#', '.#.', '...', '.#.'],
    '-': ['...', '...', '###', '...', '...'],
    "'": ['#', '#', '.', '.', '.'],
    '/': ['..#', '..#', '.#.', '#..', '#..'],
    '(': ['.#', '#.', '#.', '#.', '.#'],
    ')': ['#.', '.#', '.#', '.#', '#.'],
    '+': ['...', '.#.', '###', '.#.', '...'],
    '%': ['#.#', '..#', '.#.', '#..', '#.#'],
    '[': ['##', '#.', '#.', '#.', '##'],
    ']': ['##', '.#', '.#', '.#', '##'],
    '_': ['...', '...', '...', '...', '...', '###'],
}
ORDER = [chr(c) for c in range(65, 91)] + [str(d) for d in range(10)] + list(".,:!?-'/()+%[]_")


def build():
    for ch, rows in GLYPHS.items():
        w = len(rows[0])
        assert all(len(r) == w for r in rows), ch
        assert len(rows) in (5, 6), ch
        assert 1 <= w <= 5 and (w <= 4 or ch in 'MW'), ch
    total = sum(len(GLYPHS[c][0]) + 1 for c in ORDER) - 1
    im = Image.new('RGBA', (total, CELL_H), (0, 0, 0, 0))
    px = im.load()
    glyphs = {}
    x = 0
    for ch in ORDER:
        rows = GLYPHS[ch]
        w = len(rows[0])
        for y, row in enumerate(rows):
            for dx, c in enumerate(row):
                if c == '#':
                    px[x + dx, y] = (255, 255, 255, 255)
        glyphs[ch] = dict(x=x, w=w, advance=w + 1)
        x += w + 1
    glyphs[' '] = dict(x=-1, w=0, advance=SPACE_ADVANCE)
    meta = dict(image='hud/font_small.png', cell_height=CELL_H, cap_height=CAP_H, space_advance=SPACE_ADVANCE,
                baseline_row=4, descender_row=5, glyphs=glyphs)
    return im, meta


def render(text, im, meta, colour=(255, 255, 255)):
    g = meta['glyphs']
    w = sum(g[c]['advance'] for c in text if c in g)
    out = Image.new('RGBA', (max(1, w), CELL_H), (0, 0, 0, 0))
    x = 0
    for c in text:
        if c not in g:
            continue
        if g[c]['w']:
            cell = im.crop((g[c]['x'], 0, g[c]['x'] + g[c]['w'], CELL_H))
            if colour != (255, 255, 255):
                p = cell.load()
                for yy in range(CELL_H):
                    for xx in range(cell.width):
                        if p[xx, yy][3]:
                            p[xx, yy] = colour + (255,)
            out.alpha_composite(cell, (x, 0))
        x += g[c]['advance']
    return out


def main():
    im, meta = build()
    im.save(out_path('hud/font_small.png'))
    out_path('hud/font_small.json').write_text(json.dumps(meta, indent=2) + '\n')
    cols = {p[:3] for p in im.getdata() if p[3]}
    partial = sum(1 for p in im.getdata() if p[3] not in (0, 255))
    missing = [c for c in ORDER if c not in meta['glyphs']]
    print('font_small.png %dx%d, colours %s, partial %d, glyphs %d, missing %s' % (im.width, im.height, cols, partial, len(ORDER), missing))
    # legibility test sheet (scratch only)
    lines = ['PLAYER KILLED BOT 2', '0123456789', "SLAYER 25/50 ?!.,:-'/()+%[]_", 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'B8 O0DQ S5 Z2 1I G6C']
    strips = [render(t, im, meta, (120, 220, 255)) for t in lines]
    w = max(s.width for s in strips)
    sheet = Image.new('RGBA', (w + 4, len(strips) * 8 + 2), (12, 20, 40, 255))
    for i, s in enumerate(strips):
        sheet.alpha_composite(s, (2, 2 + i * 8))
    big = sheet.resize((sheet.width * 4, sheet.height * 4), Image.Resampling.NEAREST)
    test = Image.new('RGBA', (big.width, sheet.height + 4 + big.height), (12, 20, 40, 255))
    test.alpha_composite(sheet, (0, 0))
    test.alpha_composite(big, (0, sheet.height + 4))
    scratch = Path(__file__).resolve().parents[2] / 'assets-local' / 'scratch'
    scratch.mkdir(parents=True, exist_ok=True)
    test.save(scratch / 'font_small_test.png')
    return meta


if __name__ == '__main__':
    main()
