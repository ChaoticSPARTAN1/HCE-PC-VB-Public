"""Effects for the four extra weapons: sprites/effects2.png (8x3 cells of 16x16).

Row 0: plasma pistol bolt x2, overcharge bolt x2, fuel rod projectile x2, fuel rod
       explosion frames 1-2.
Row 1: fuel rod explosion frames 3-4, flame stream puffs x4.
Row 2: shotgun pellet impact x2, rest transparent.

Source plates come from the user's normalized v5 copy of a PC map (dangercanyon,
which holds the fuel rod gun) via common.weapon_cache: 'charge c energy'
(overcharge), 'cloud c fire' + 'smoke c generic' (Covenant fireball / smoke),
'burning flame' (flamethrower), 'sparks impact' (pellets), 'pistol charged
contrail' / 'shadow beam contrail' (bolt colours). The plain bolt cores are
drawn procedurally (the game draws them as tinted glow sprites).
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from PIL import Image  # noqa: E402

import pixel  # noqa: E402
from common import out_path, write_json, Timer, weapon_cache  # noqa: E402
from bake_pickups import plate_to_cell, glow_cell, composite, sheet, CELL  # noqa: E402

COLS, ROWS = 8, 3
LIMIT = 32
NAMES = ['pp_bolt_0', 'pp_bolt_1', 'overcharge_0', 'overcharge_1', 'fuelrod_proj_0', 'fuelrod_proj_1',
         'fuelrod_expl_0', 'fuelrod_expl_1',
         'fuelrod_expl_2', 'fuelrod_expl_3', 'flame_0', 'flame_1', 'flame_2', 'flame_3', None, None,
         'pellet_impact_0', 'pellet_impact_1'] + [None] * 6


def green_ramp(l):
    """Luminance -> fuel-rod green fire: dark green -> green -> yellow-green -> white."""
    ramp = [(10, 60, 20), (40, 150, 40), (120, 235, 70), (210, 255, 150), (245, 255, 235)]
    t = max(0.0, min(0.999, l)) * (len(ramp) - 1)
    i = int(t); f = t - i
    a, b = ramp[i], ramp[i + 1]
    return tuple(int(a[k] + (b[k] - a[k]) * f) for k in range(3))


def flame_ramp(l):
    ramp = [(120, 20, 10), (220, 70, 15), (255, 160, 30), (255, 230, 110), (255, 250, 220)]
    t = max(0.0, min(0.999, l)) * (len(ramp) - 1)
    i = int(t); f = t - i
    a, b = ramp[i], ramp[i + 1]
    return tuple(int(a[k] + (b[k] - a[k]) * f) for k in range(3))


def mean_rgb(cache, name):
    im = cache.image(cache.tag('bitm', name), 0, target=32).convert('RGBA')
    px = [p for p in im.getdata() if p[3] > 0] or [(0, 128, 0, 255)]
    return tuple(int(sum(p[i] for p in px) / len(px)) for i in range(3))


def brighten(rgb, k, lift=0):
    return tuple(min(255, int(c * k + lift)) for c in rgb)


def smoke_puff(rgb, radius, size=CELL):
    """Drawn smoke puff: three overlapping discs, lighter top-left, darker rim."""
    out = Image.new('RGBA', (size, size), (0, 0, 0, 0))
    px = out.load()
    blobs = [(size / 2 - 0.5, size / 2 + 0.5, radius), (size / 2 - 3.0, size / 2 - 1.5, radius * 0.7),
             (size / 2 + 2.5, size / 2 - 1.0, radius * 0.65)]
    dark = tuple(int(c * 0.62) for c in rgb)
    light = tuple(min(255, int(c * 1.25 + 10)) for c in rgb)
    for y in range(size):
        for x in range(size):
            inside = min(((x - bx) ** 2 + (y - by) ** 2) ** 0.5 / r for bx, by, r in blobs)
            if inside <= 1.0:
                col = light if (x - y) < -4 and inside < 0.75 else (dark if inside > 0.8 else rgb)
                px[x, y] = col + (255,)
    return out


def shift(im, dx):
    out = Image.new('RGBA', im.size, (0, 0, 0, 0))
    out.alpha_composite(im, (dx, 0))
    return out


def bake():
    cache = weapon_cache('plasma_cannon')     # dangercanyon: has every tag used here
    cells = [Image.new('RGBA', (CELL, CELL), (0, 0, 0, 0)) for _ in range(COLS * ROWS)]
    # --- plasma pistol bolt: no model and no contrail in the tags; the game draws only its light
    # (ligh 'weapons\\plasma pistol\\plasma', colour (0.2, 1.0, 0.24)). A glow disc in that colour
    # stands in for the light sprite (declared).
    bolt = (51, 255, 61)
    cells[0] = glow_cell(bolt, tuple(int(c * 0.6) for c in bolt), radius=3.6, stretch=1.7)
    cells[1] = glow_cell(bolt, tuple(int(c * 0.6) for c in bolt), radius=3.1, stretch=1.5)
    # --- overcharge: the charged bolt's contrail bitmap ('pistol charged contrail') + the 'charge c
    # energy' plate frames as authored (no drawn core)
    charge = cache.tag('bitm', 'effects\\particles\\energy\\bitmaps\\charge c energy')
    cf = [im for im, _ in cache.sprites(charge, 0)]
    for i, fi in enumerate((2, 5)):
        cells[2 + i] = plate_to_cell(cf[fi], gain=3.2, floor=0.28)
    # --- fuel rod projectile: the real projectile model (soso self-illuminated (0.51, 1, 0.15))
    from bake_pickups import load_world, render_cell
    proj = load_world(cache, 'weapons\\plasma_cannon\\projectile\\plasma_cannon_projectile')
    cells[4] = render_cell(proj, (0.2, 1.0, 0.5), fill=0.75, edge=0.0)
    cells[5] = render_cell(proj, (0.2, 1.0, 0.5), fill=0.75, roll=0.6, edge=0.0)
    # --- fuel rod explosion: Covenant fire cloud frames through the green ramp, then green smoke
    cloud = cache.tag('bitm', 'effects\\particles\\energy\\bitmaps\\cloud c fire')
    cl = [im for im, _ in cache.sprites(cloud, 0)]
    expl_slots = [6, 7, 8, 9]
    for k, slot in enumerate(expl_slots):
        t = k / 3.0
        fi = int(t * (len(cl) - 1) * 0.6)
        # pctl 'plasma_cannon_explosion' type 'c fire': state colour (0.14, 1, 0.02) -> (0, 1, 0.5)
        c = tuple(a + (b - a) * t for a, b in zip((0.14, 1.0, 0.02), (0.0, 1.0, 0.5)))
        f = plate_to_cell(cl[fi], gain=2.8 - 1.0 * t, floor=0.28 + 0.1 * t, ramp=lambda l, c=c: tuple(min(255, int(255 * l * v)) for v in c))
        if k >= 2:
            # 'smoke c generic' plate as authored under the fading fire (soft; kept as the plate gives it)
            smoke = cache.tag('bitm', 'effects\\particles\\energy\\bitmaps\\smoke c generic')
            sm = [im for im, _ in cache.sprites(smoke, 0)]
            s = plate_to_cell(sm[min(len(sm) - 1, 3 + 2 * (k - 2))], gain=3.0, floor=0.35)   # coverage = alpha x luminance: the soft dark fringe is not baked as a black square
            f = composite(s, f) if k == 2 else composite(f, s)
        cells[slot] = f
    # --- flame stream puffs: 'burning flame' frames, orange -> red -> smoke
    flame = cache.tag('bitm', 'effects\\particles\\flash\\bitmaps\\burning flame')
    fl = [im for im, _ in cache.sprites(flame, 0)]
    for k in range(4):
        fi = min(len(fl) - 1, k * 2)
        t = k / 3.0
        # 'burning flame' plate frames as authored; the last frame = the plate's own late frame
        cells[10 + k] = plate_to_cell(fl[min(len(fl) - 1, fi if k < 3 else 8)], gain=4.0 - 0.8 * t, floor=0.22 + 0.08 * t)
    # --- shotgun pellet impact: source sparks plate
    sparks = cache.tag('bitm', 'effects\\particles\\flash\\bitmaps\\sparks impact')
    sp = [im for im, _ in cache.sprites(sparks, 0)]
    cells[16] = plate_to_cell(sp[1], gain=4.5, floor=0.24)
    cells[17] = plate_to_cell(sp[2], gain=5.0, floor=0.2)
    img = sheet(cells, COLS)
    (q,), pal = pixel.quantise([img], LIMIT)
    pixel.save(q, out_path('sprites/effects2.png'))
    write_json('sprites/effects2.json', dict(cell=CELL, columns=COLS, rows=ROWS,
               cells=[dict(name=n, col=i % COLS, row=i // COLS) for i, n in enumerate(NAMES) if n],
               sources=dict(overcharge='charge c energy', fuelrod_explosion='cloud c fire + smoke cloud',
                            flame='burning flame + smoke cloud', pellet_impact='sparks impact',
                            bolt_colours='pistol charged contrail / shadow beam contrail',
                            drawn=['pp_bolt (stand-in for the light sprite of ligh weapons/plasma pistol/plasma, colour (0.2,1,0.24))'],
                            colours='plates as authored; fuel rod explosion tinted by its pctl state colours (0.14,1,0.02)->(0,1,0.5)')))
    return len(pal)


def main():
    with Timer('effects2'):
        n = bake()
    print('   effects2.png colours', n)


if __name__ == '__main__':
    main()
