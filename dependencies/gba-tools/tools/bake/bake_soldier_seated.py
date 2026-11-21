"""Seated rider sheet: sprites/soldier_seated.png (256x384) + soldier_seated.json.

8 columns = facings (as the weapon sheets: column 0 faces the camera, +45 degrees
clockwise seen from above per column) x 8 rows of 32x48 cells, one per vehicle seat
pose. The figure is the ORIGINAL soldier (soldier.py) posed by the owned disc's
seat animations of the multiplayer biped graph (characters\\cyborg\\cyborg in the
Blood Gulch cache): '<seat label> <weapon class> idle', frame 0. Never the cyborg
model: only its animation channels drive the original soldier's rig, as in
bake_soldier_weapons.py. Passenger rows hold the class's representative world
weapon. Same camera, lighting, palette size and team keys as the weapon sheets.

The rider's origin is the seat marker (CE attaches the rider there). Each row's
pose is lifted so its lowest point sits on the cell's ground line; 'lift' (world
units) in the JSON is how far below the marker the sprite's ground line is.

    python -B tools/bake/bake_soldier_seated.py
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from PIL import Image  # noqa: E402

import halo, pixel, soldier, player_body  # noqa: E402
import bake_soldier_weapons as BSW  # noqa: E402
from common import weapon_cache, out_path, Timer  # noqa: E402

# row: (seat label, clip, held weapon stem or None). The order is game.c's SEATED_* rows.
ROWS = [
    ('W-driver', 'W-driver unarmed idle', None),
    ('W-gunner', 'W-gunner fixed idle', None),
    ('W-passenger rifle', 'W-passenger rifle idle', 'assault rifle'),
    ('W-passenger pistol', 'W-passenger pistol idle', 'pistol'),
    ('W-passenger missile', 'W-passenger missile idle', 'rocket launcher'),
    ('G-driver', 'G-driver unarmed idle', None),
    ('GT-gunner', 'GT-gunner fixed idle', None),
    ('scorpionLF', 'scorpionLF rifle idle', 'assault rifle'),
]
CELL = BSW.CELL
COLS = 8


def lowest(parts):
    return min(v[2] for p in parts for v in p['vertices'])


def main():
    seat_cache = halo.Cache('bloodgulch')          # the MP biped graph with the seat animations
    driver = soldier.Driver(seat_cache)
    body = player_body.Body(seat_cache)
    weapons = {}
    cells, keys, meta = [], [], []
    with Timer('seated soldier sheet (64 cells)'):
        for label, clip, stem in ROWS:
            world = driver.pose(clip, 0, ground=False)   # origin = the seat marker
            parts = body.posed(world)
            if stem:
                if stem not in weapons:
                    weapons[stem] = BSW.weapon_parts(weapon_cache(stem), stem)
                wparts, _trigger = weapons[stem]
                hm = body.hand_matrix(world)
                parts += [soldier.transform_part4(p, hm) for p in wparts]
            lift = -lowest(parts)
            parts = [soldier.transform_part4(p, soldier.translate4((0.0, 0.0, lift))) for p in parts]
            meta.append(dict(row=len(meta), seat=label, clip=clip, weapon=stem, lift=round(lift, 4)))
            for facing in range(COLS):
                im, km = BSW.render_cell(parts, facing, 'seated')
                cells.append(im)
                keys.append(km)

    def boost(c):
        gold = c[0] > 150 and c[1] > 100 and c[2] < 110 and c[0] - c[2] > 80
        return 30.0 if gold else 1.0
    pal = pixel.build_palette(cells, 48, BSW.KEYS, keys, weight_boost=boost)
    quant = [pixel.apply_palette(im, pal, km) for im, km in zip(cells, keys)]
    sheet = Image.new('RGBA', (CELL[0] * COLS, CELL[1] * len(ROWS)), (0, 0, 0, 0))
    for i, im in enumerate(quant):
        sheet.paste(im, ((i % COLS) * CELL[0], (i // COLS) * CELL[1]))
    pixel.save(sheet, out_path('sprites/soldier_seated.png'))
    raw = Image.new('RGBA', sheet.size, (0, 0, 0, 0))
    for i, (im, km) in enumerate(zip(cells, keys)):
        keyed = im.copy()
        keyed.putdata([pixel.TEAM_KEYS[k] + (p[3],) if k and p[3] else p for p,k in zip(im.getdata(),km)])
        raw.paste(keyed, ((i % COLS) * CELL[0], (i // COLS) * CELL[1]))
    pixel.save(raw, out_path('preview/source_soldier_seated.png'))
    out_path('sprites/soldier_seated.json').write_text(json.dumps(dict(
        source=body.receipt(),
        cell=list(CELL), rows=meta), indent=1))
    cols = pixel.opaque_colours(sheet)
    print('soldier_seated.png %dx%d, %d colours, keys %s' % (sheet.size[0], sheet.size[1], len(cols), all(k in cols for k in BSW.KEYS)))
    for m in meta:
        print('  row %d %-20s %-26s lift %.3f' % (m['row'], m['seat'], m['clip'], m['lift']))


if __name__ == '__main__':
    main()
