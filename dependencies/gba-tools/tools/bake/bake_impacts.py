"""Impact / detonation effect cells from the owned projectile tags.

Each sequence follows the weapon -> trigger -> projectile -> detonation effect /
material-response effect -> particles (particle tags and particle-system
states): the same sprite plates, sequences, tints and blend modes, reduced to
GBA-sized cells. Where a plate collapses at cell size (soft smoke alpha), the
smoke puff is drawn (bake_effects2.smoke_puff) in the tag's colour.

Output: sprites/impacts.png (256x288, <=32 colours, no partial alpha) + impacts.json.
Rows from y=144 down hold the debris / particle sequences (dirt, dust, metal sparks,
water splash + ripple, explosion dirt column, flying clods, grenade dust) with the
material -> sequence and weapon -> material maps in the json.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from PIL import Image  # noqa: E402

import pixel  # noqa: E402
from common import out_path, write_json, Timer, weapon_cache  # noqa: E402
from bake_pickups import plate_to_cell, glow_cell, composite, fire_colour  # noqa: E402
from bake_effects2 import green_ramp, smoke_puff, brighten  # noqa: E402

W, H = 256, 288
import math  # noqa: E402
from PIL import ImageDraw  # noqa: E402
LIMIT = 32
B = 'effects\\particles\\'
PLATES = dict(
    flash_c=B + 'energy\\bitmaps\\flash c generic muzzle',
    shield_impact=B + 'flash\\bitmaps\\flash h shield impact',
    smoke_c=B + 'energy\\bitmaps\\smoke c generic',
    smoke_white_c=B + 'energy\\bitmaps\\smoke white c generic',
    sparks_c=B + 'energy\\bitmaps\\sparks c energy',
    cloud_c_fire=B + 'energy\\bitmaps\\cloud c fire',
    bolts=B + 'energy\\bitmaps\\plasma electric bolts',
    fire_cloud=B + 'flash\\bitmaps\\fire cloud',
    smoke_cloud=B + 'air\\bitmaps\\smoke cloud',
    dirt_burst=B + 'solid\\bitmaps\\dirt burst',
    dust=B + 'air\\bitmaps\\smoke warthog gun',
    sparks_impact=B + 'flash\\bitmaps\\sparks impact',
    sparks=B + 'flash\\bitmaps\\sparks',
    flare=B + 'lens flare\\bitmaps\\flares weapon lens',
    dirt_kick=B + 'air\\bitmaps\\dirt impact',            # 'dirt animated kick' (9 frames of thrown dirt spikes)
    sand_burst=B + 'air\\bitmaps\\sand impact burst',    # 'sand impact burst' (9 frames)
    water_burst=B + 'solid\\bitmaps\\water burst',        # 'water burst' column (additive)
    water_ripple=B + 'solid\\bitmaps\\water ripple',      # 'water ripple' rings (6 frames, additive)
    gravel=B + 'solid\\bitmaps\\gravel',                  # 'gravel small' clods (4 frames)
    metal_chips=B + 'solid\\bitmaps\\metal chips',
    smoke_tank=B + 'air\\bitmaps\\smoke tank cannon',     # 'drifting smoke' / 'smoke h generic still' (18 frames)
)
EARTH = (118, 90, 62)        # dirt burst / gravel plates (brown-grey, alpha blend)
EARTH_DARK = (84, 62, 44)
SPARK = None                 # sparks plates carry their own colour


def ramp_fn(stops):
    def f(l):
        t = max(0.0, min(0.999, l)) * (len(stops) - 1)
        i = int(t); k = t - i
        a, b = stops[i], stops[i + 1]
        return tuple(int(a[j] + (b[j] - a[j]) * k) for j in range(3))
    return f


# colour ramps from the tags' particle-state colours (c1 -> c2 -> death), brightened for 1x
def tint_fn(rgb):
    """Plate luminance x the particle tint from the tag (how the additive sprite is drawn)."""
    return lambda l: tuple(min(255, int(255 * l * c)) for c in rgb)


CYAN = tint_fn((1.0, 1.0, 1.0))          # plasma rifle impact particles: tint white (plates are cyan)
GREEN = tint_fn((0.49, 1.0, 0.4))        # charged bolt impact 'flash h shield impact' tint (0.49, 1, 0.4)
BLUE = tint_fn((0.0, 0.84, 0.99))        # plasma grenade 'c fire' state colour (0, 0.84, 0.99)
TAN = (204, 163, 133)                                                                                   # 'dirt animated dust' tint (1, 0.8, 0.64)
SMOKE = (118, 112, 108)                                                                                 # smoke plume colour multiplier 0.64 -> 0.4


class Plates:
    def __init__(self, cache):
        self.c = cache
        self._f = {}

    def frames(self, key, seq=0):
        k = (key, seq)
        if k not in self._f:
            self._f[k] = [im for im, _ in self.c.sprites(self.c.tag('bitm', PLATES[key]), seq)]
        return self._f[k]

    def frame(self, key, seq, index):
        fr = self.frames(key, seq)
        return fr[max(0, min(index, len(fr) - 1))]


def blank(size):
    return Image.new('RGBA', (size, size), (0, 0, 0, 0))


def shrink(im, k):
    """Scale a cell about its centre by k (<1) keeping the cell size."""
    s = max(1, int(round(im.width * k)))
    small = im.resize((s, s), Image.Resampling.NEAREST)
    out = blank(im.width)
    out.alpha_composite(small, ((im.width - s) // 2, (im.width - s) // 2))
    return out


def plasma_splash(p, ramp, size=16):
    """Plasma bolt impact: flash c generic star/streaks + shield-impact flash + c smoke (all additive)."""
    star = p.frame('flash_c', 0, 0); streak = p.frame('flash_c', 3, 0)
    flash = p.frames('shield_impact', 0)
    smoke = p.frames('smoke_c', 0)
    f0 = plate_to_cell(star, size, gain=3.0, floor=0.3, ramp=ramp)
    f1 = composite(plate_to_cell(flash[0], size, gain=2.6, floor=0.3, ramp=ramp),
                   plate_to_cell(streak, size, gain=2.4, floor=0.4, ramp=ramp))
    f2 = composite(plate_to_cell(flash[1], size, gain=2.2, floor=0.35, ramp=lambda l: ramp(l * 0.85)),
                   plate_to_cell(smoke[3], size, gain=3.5, floor=0.3, ramp=lambda l: ramp(l * 0.6)))
    f3 = plate_to_cell(smoke[5], size, gain=4.0, floor=0.3, ramp=lambda l: ramp(l * 0.5))
    return [f0, f1, f2, f3]


def overcharge_impact(p, size=32):
    """Charged bolt impact: shield-impact flash (0.49,1,0.4) + lens flare, c energy sparks, white c smoke (0.46,1,0.37)."""
    flash = p.frames('shield_impact', 0)
    sparks = p.frames('sparks_c', 0)
    smoke = p.frames('smoke_white_c', 0)
    # the effect's lens flare ('flares weapon lens') stands behind the flash: plate as authored
    f0 = composite(plate_to_cell(flash[0], size, gain=3.0, floor=0.25, ramp=GREEN),
                   plate_to_cell(p.frames('flare', 0)[0], size, gain=2.0, floor=0.35))
    f1 = composite(plate_to_cell(flash[1], size, gain=2.6, floor=0.28, ramp=GREEN),
                   plate_to_cell(sparks[1], size, gain=3.5, floor=0.3, ramp=lambda l: GREEN(0.5 + 0.5 * l)))
    # 'smoke white c generic' x100, tint (0.46, 1, 0.37) in the tag
    WSMOKE = tint_fn((0.46, 1.0, 0.37))
    f2 = composite(plate_to_cell(smoke[5], size, gain=2.6, floor=0.4, ramp=WSMOKE),
                   plate_to_cell(sparks[3], size, gain=3.0, floor=0.35, ramp=GREEN))
    f3 = plate_to_cell(smoke[9], size, gain=2.6, floor=0.45, ramp=WSMOKE)
    return [f0, f1, f2, f3]


def c_fire_explosion(p, ramp, frames, size=32, smoke_rgb=None):
    """Covenant 'c fire' particle system (cloud c fire seq 0, additive): burst -> energy smoke -> death."""
    cl = p.frames('cloud_c_fire', 0)
    out = []
    for k in range(frames):
        t = k / (frames - 1)
        fi = int(t * (len(cl) - 1) * 0.7)
        gain = 3.0 - 1.4 * t
        f = plate_to_cell(cl[fi], size, gain=gain, floor=0.26 + 0.14 * t, ramp=lambda l, t=t: ramp(l * (1.0 - 0.35 * t)))
        if k >= frames - 2 and smoke_rgb:
            # the system's 'energy smoke' state: 'smoke c generic' plate as authored (soft)
            sm = p.frames('smoke_c', 0)
            s = plate_to_cell(sm[min(len(sm) - 1, 4 + 2 * (k - frames + 2))], size, gain=3.0, floor=0.35)
            f = composite(s, f)
        out.append(f)
    return out


def fire_smoke_explosion(p, frames, size=32, dust=False):
    """'explosion med' particle system: fire cloud (blend 3, (1,0.92,0.64)->(1,0.5,0.28)) then smoke cloud plume (grey)."""
    fire = p.frames('fire_cloud', 0)
    smoke = p.frames('smoke_cloud', 0)
    dirt = p.frames('dirt_burst', 0)[0] if dust else None
    out = []
    nfire = max(3, frames // 2 + 1)
    for k in range(frames):
        t = k / (frames - 1)
        if k < nfire:
            u = k / (nfire - 1)
            fi = int(u * (len(fire) - 1) * 0.75)
            f = plate_to_cell(fire[fi], size, gain=3.2 - 1.2 * u, floor=0.26 + 0.1 * u,
                              ramp=lambda l, u=u: fire_colour(min(1.0, l * (1.15 - 0.3 * u))))
            if k == 0:
                # 'grenade explosion flare' (flares weapon lens plate, r 2) behind the fireball
                f = composite(plate_to_cell(p.frames('flare', 0)[0], size, gain=2.0, floor=0.35), f)
            if k >= nfire - 2:
                # smoke starts underneath while the fireball dims
                sm = plate_to_cell(smoke[3 + 4 * (k - nfire + 2)], size, gain=1.0, floor=0.45, tint=SMOKE, lum_alpha=False)
                f = composite(sm, f)
        else:
            u = (k - nfire + 1) / max(1, frames - nfire)
            si = min(len(smoke) - 1, 10 + int(u * 30))
            grey = tuple(int(c * (1.0 - 0.3 * u)) for c in SMOKE)
            f = plate_to_cell(smoke[si], size, gain=1.0, floor=0.5 + 0.1 * u, tint=grey, lum_alpha=False)
            if f.getbbox() is None or sum(1 for q in f.getdata() if q[3]) < size * size * 0.08:
                # the soft 'smoke cloud' plate thins at cell size: keep its denser frame instead
                f = plate_to_cell(smoke[min(len(smoke) - 1, 6 + int(u * 8))], size, gain=1.6, floor=0.4, tint=grey, lum_alpha=False)
        if dust and 1 <= k <= 3:
            d = plate_to_cell(dirt, size, gain=1.4, floor=0.4, tint=TAN, lum_alpha=False)
            d = shrink(d, 0.75 + 0.1 * k)
            f = composite(d, f)
        out.append(f)
    return out


def bullet_sparks(p, size=16):
    sp = p.frames('sparks_impact', 0)
    fl = p.frames('shield_impact', 0)
    out = []
    for k in range(4):
        f = plate_to_cell(sp[k], size, gain=4.5 - 0.5 * k, floor=0.24 + 0.04 * k)
        if k == 0:
            # the effect's 'flash h shield impact' flash, plate as authored
            f = composite(f, plate_to_cell(fl[0], size, gain=1.6, floor=0.35))
        out.append(f)
    return out


def bullet_dust(p, size=16):
    """'dirt animated dust' (smoke warthog gun, alpha blend, tint (1,0.8,0.64)) + sand impact burst."""
    du = p.frames('dust', 0)
    out = []
    for k in range(4):
        fi = min(len(du) - 1, k * 2 + 1)
        f = plate_to_cell(du[fi], size, gain=1.6 - 0.2 * k, floor=0.42 + 0.06 * k, tint=TAN, lum_alpha=False)
        out.append(shrink(f, 0.7 + 0.1 * k) if k < 3 else f)
    return out


def plasma_grenade_detonation(p, size=32):
    """detonation start (shield flashes (0.4,0.94,1), electric bolts, flares) then 'c fire' burst (0,0.84,0.99)."""
    bolts = p.frames('bolts', 0)[0]
    fl = p.frames('shield_impact', 0)
    core = c_fire_explosion(p, BLUE, 5, size)
    f0 = composite(plate_to_cell(bolts, size, gain=3.2, floor=0.3, ramp=BLUE),
                   plate_to_cell(fl[0], size, gain=2.4, floor=0.3, ramp=BLUE))
    return [f0] + core


# ---------------------------------------------------------------- debris / particles
def tinted(im, size, tint, gain=1.4, floor=0.42, lum_alpha=False):
    return plate_to_cell(im, size, gain=gain, floor=floor, tint=tint, lum_alpha=lum_alpha)


def offset_cell(im, dx, dy):
    out = blank(im.width)
    out.alpha_composite(im, (0, 0))
    if dx or dy:
        shifted = blank(im.width)
        shifted.alpha_composite(im.crop((max(0, -dx), max(0, -dy), im.width - max(0, dx), im.height - max(0, dy))), (max(0, dx), max(0, dy)))
        return shifted
    return out


def dirt_puff(p, size=16):
    """Bullet on dirt: 'dirt burst' plate (alpha blend, brown) growing and thinning; the tag's
    'dirt animated dust' tint (1,0.8,0.64) over it on the last frames."""
    burst = p.frames('dirt_burst', 0)[0]
    out = []
    for k in range(4):
        f = tinted(burst, size, EARTH if k < 2 else tuple(int(c * 0.9 + t * 0.1) for c, t in zip(EARTH, TAN)), gain=2.2 - 0.2 * k, floor=0.3 + 0.04 * k)
        f = shrink(f, 0.7 + 0.1 * k)
        if k >= 2:
            # 'dirt animated dust' plate (smoke warthog gun, tint (1, 0.8, 0.64)) over it
            du = p.frames('dust', 0)
            f = composite(shrink(plate_to_cell(du[min(len(du) - 1, 3)], size, gain=1.6, floor=0.42, tint=TAN, lum_alpha=False), 0.9), f)
        out.append(f)
    return out


def dust_kick(p, size=16):
    """'dirt animated kick' (dirt impact plate, 9 frames of thrown dirt spikes, 0.53 s): frames 0/2/4/6."""
    kick = p.frames('dirt_kick', 0)
    out = []
    for k, fi in enumerate((0, 2, 4, 6)):
        f = plate_to_cell(kick[fi], size, gain=2.4, floor=0.3, tint=(190, 160, 115), lum_alpha=True)
        if sum(1 for q in f.getdata() if q[3]) < 6:
            f = plate_to_cell(kick[fi], size, gain=3.2, floor=0.22, tint=(190, 160, 115), lum_alpha=True)
        out.append(f)
    return out


def metal_sparks(p, size=16):
    """Metal hits: 'sparks trail' (sparks plate, 5 streak frames, additive, x20-40) + 'sparks impact'
    + 'flash h shield impact' flash; 'metal chips' dark flecks."""
    trail = p.frames('sparks', 0)
    imp = p.frames('sparks_impact', 0)
    chips = p.frames('metal_chips', 0)[0]
    out = []
    for k in range(4):
        f = plate_to_cell(imp[min(3, k)], size, gain=4.0 - 0.4 * k, floor=0.26)
        tr = plate_to_cell(trail[k], size, gain=3.0, floor=0.3)
        # streaks fan out: rotate the streak plate per frame
        tr = tr.rotate(-35 + 25 * k, resample=Image.Resampling.NEAREST)
        f = composite(f, tr)
        if k == 0:
            f = composite(f, plate_to_cell(p.frames('shield_impact', 0)[0], size, gain=1.6, floor=0.35))
        if k >= 2:
            ch = shrink(plate_to_cell(chips, size, gain=2.0, floor=0.45, lum_alpha=False), 0.5)
            f = composite(f, offset_cell(ch, 0, 2 * (k - 1)))
        out.append(f)
    return out


def water_ripple(p, size=16):
    """'water ripple' particle (ring plate, 6 frames, additive, 0.2 s): expanding lavender rings."""
    rings = p.frames('water_ripple', 0)
    out = []
    for k, fi in enumerate((0, 2, 4, 5)):
        # 'water ripple' plate as authored (its own colour); a thin frame may bake to few pixels
        f = plate_to_cell(rings[fi], size, gain=3.2 - 0.4 * k, floor=0.3)
        out.append(f)
    return out


def water_splash(p, size=32):
    """Hits on the creek: 'water burst' column (additive plate, r .75-2.75) rising then falling,
    'water burst small' droplets, ripple ring at the base; Battle Creek water palette."""
    col = p.frames('water_burst', 0)[0]
    rings = p.frames('water_ripple', 0)
    drops = p.frames('sparks_impact', 0)
    out = []
    heights = (0.45, 0.7, 0.95, 1.0, 0.85, 0.6)
    for k, hgt in enumerate(heights):
        # 'water burst' plate as authored (additive column), scaled to the plume height; no drawn body
        plume = plate_to_cell(col, size, gain=6.0 - 0.6 * k, floor=0.2 + 0.03 * k)
        ph = max(4, int(size * hgt))
        plume = plume.resize((size, ph), Image.Resampling.NEAREST)
        f = blank(size)
        f.alpha_composite(plume, (0, size - ph))
        ring = plate_to_cell(rings[min(5, k)], size, gain=2.8, floor=0.3)
        ring = ring.resize((size, size // 3), Image.Resampling.NEAREST)
        base = blank(size)
        base.alpha_composite(ring, (0, size - size // 3 - 1))
        f = composite(base, f)
        if 1 <= k <= 4:
            dr = plate_to_cell(drops[min(3, k)], size, gain=3.0, floor=0.3)
            f = composite(f, offset_cell(shrink(dr, 0.8), 0, -4 - 2 * k))
        out.append(f)
    return out


def explosion_column(p, size=32):
    """Rocket / grenade on dirt: 'dirt burst' x10-16 (alpha, r .75-2.75, 3-4 s) thrown up as a dark earth
    column with 'drifting smoke' (smoke tank cannon) rising over it, 'gravel small' clods."""
    burst = p.frames('dirt_burst', 0)[0]
    smoke = p.frames('smoke_tank', 0)
    gravel = p.frames('gravel', 0)
    out = []
    for k in range(6):
        t = k / 5.0
        hgt = 0.5 + 0.5 * min(1.0, t * 1.6)
        colour = tuple(int(a * (1 - t) + b * t) for a, b in zip(EARTH_DARK, SMOKE))
        colm = tinted(burst, size, colour, gain=1.5 - 0.2 * t, floor=0.4 + 0.08 * t)
        ph = max(6, int(size * hgt))
        colm = colm.resize((size, ph), Image.Resampling.NEAREST)
        f = blank(size)
        f.alpha_composite(colm, (0, size - ph))
        if k >= 1:
            si = min(len(smoke) - 1, 2 + 3 * k)
            grey = tuple(int(c * (1.0 - 0.15 * t)) for c in SMOKE)
            sm = tinted(smoke[si], size, grey, gain=1.8, floor=0.3)
            # smoke rises behind the earth column, which stays in front
            f = composite(offset_cell(sm, 0, -int(8 * t)), f)
        if k <= 3:
            for j, (dx, dy) in enumerate(((-9, -10), (8, -12), (-3, -14), (11, -6))):
                g = shrink(tinted(gravel[j], size, EARTH, gain=2.0, floor=0.45), 0.22)
                f = composite(f, offset_cell(g, dx, dy + 4 * k))
        out.append(f)
    return out


def dirt_clods(p, size=16):
    """'gravel small' (gravel plate, 4 clod frames, alpha, 2-3 s) / 'stone bunch': several clods flying
    out and falling under gravity over 4 frames."""
    gravel = p.frames('gravel', 0)
    paths = [((-1, -2), (-4, -5), (-6, -4), (-7, 0)), ((2, -3), (5, -6), (7, -5), (8, -1)),
             ((0, -4), (1, -7), (2, -6), (3, -2)), ((-3, -1), (-5, -2), (-6, 0), (-7, 3)), ((4, -1), (6, -2), (8, 0), (9, 3))]
    out = []
    for k in range(4):
        f = blank(size)
        for j, path in enumerate(paths):
            g = shrink(tinted(gravel[j % 4], size, EARTH if j % 2 else EARTH_DARK, gain=2.2, floor=0.4), 0.3 if j < 3 else 0.22)
            dx, dy = path[k]
            f = composite(f, offset_cell(g, dx, dy))
        out.append(f)
    return out


def grenade_dust(p, size=32):
    """Grenade on dirt/sand: 'sand impact burst' + 'dirt animated kick' spikes (0.53 s) over a wide
    'dirt animated dust' puff (tint (1,0.8,0.64))."""
    kick = p.frames('dirt_kick', 0)
    sand = p.frames('sand_burst', 0)
    out = []
    for k in range(4):
        fi = min(8, 1 + 2 * k)
        spikes = plate_to_cell(kick[fi], size, gain=2.6, floor=0.28, tint=(200, 170, 125), lum_alpha=True)
        sb = plate_to_cell(sand[fi], size, gain=2.2, floor=0.3, tint=TAN, lum_alpha=True)
        du = p.frames('dust', 0)
        dust = plate_to_cell(du[min(len(du) - 1, 2 + k)], size, gain=1.6, floor=0.42, tint=TAN, lum_alpha=False)
        f = composite(offset_cell(dust, 0, 8), composite(sb, spikes))
        out.append(f)
    return out


SEQUENCES = [
    # name, builder, cell, count, x, y
    ('plasma_splash', lambda p: plasma_splash(p, CYAN), 16, 4, 0, 0),
    ('pp_impact', lambda p: plasma_splash(p, GREEN), 16, 4, 64, 0),
    ('bullet_sparks', bullet_sparks, 16, 4, 128, 0),
    ('bullet_dust', bullet_dust, 16, 4, 192, 0),
    ('overcharge_impact', overcharge_impact, 32, 4, 0, 16),
    ('fuelrod_explosion', lambda p: c_fire_explosion(p, green_ramp, 6, 32, smoke_rgb=(70, 130, 80)), 32, 6, 0, 48),
    ('rocket_explosion', lambda p: fire_smoke_explosion(p, 8), 32, 8, 0, 80),
    ('frag_explosion', lambda p: fire_smoke_explosion(p, 6, dust=True), 32, 6, 0, 112),
    # debris / particles (rows from y=144)
    ('dirt_puff', dirt_puff, 16, 4, 0, 144),
    ('dust_kick', dust_kick, 16, 4, 64, 144),
    ('metal_sparks', metal_sparks, 16, 4, 128, 144),
    ('water_ripple', water_ripple, 16, 4, 192, 144),
    ('water_splash', water_splash, 32, 6, 0, 160),
    ('dirt_clods', dirt_clods, 16, 4, 192, 160),
    ('explosion_column', explosion_column, 32, 6, 0, 192),
    ('grenade_dust', grenade_dust, 32, 4, 0, 224),
    # the plasma grenade detonation (6 x 32) did not fit beside overcharge_impact; own row
    ('plasma_grenade_det', plasma_grenade_detonation, 32, 6, 0, 256),
]

# material type -> which sequences each hit class plays (from the projectiles' material responses:
# weapons\assault rifle\bullet, plasma rifle\bolt, rocket launcher\rocket, frag grenade, needler\needle)
MATERIALS = {
    'dirt': dict(bullet=['dirt_puff', 'dust_kick', 'bullet_dust'], plasma=['plasma_splash', 'bullet_dust'],
                 needle=['dirt_puff'], explosion=['explosion_column', 'dirt_clods', 'grenade_dust'],
                 source="'impact dirt': dirt animated kick + dirt animated dust (+bubbles); plasma 'impact dirt': c smoke/flash + dirt animated dust; rocket/frag 'impact dirt': dirt burst x10-16, water burst, gravel small x30-40; needle 'impact dirt': spike debris + smoke impact"),
    'sand': dict(bullet=['grenade_dust', 'bullet_dust'], plasma=['plasma_splash', 'bullet_dust'], needle=['bullet_dust'],
                 explosion=['explosion_column', 'dirt_clods', 'grenade_dust'],
                 source="'impact sand': sand impact burst + dirt animated dust x5-9"),
    'grass': dict(bullet=['dust_kick'], plasma=['plasma_splash', 'dust_kick'], needle=['dust_kick'], explosion=['explosion_column', 'dirt_clods'],
                  source="'impact grass' (material 'leaves'): grass impact x4-5 (+ dirt animated kick for plasma)"),
    'stone': dict(bullet=['bullet_sparks', 'dirt_clods'], plasma=['plasma_splash', 'dirt_clods'], needle=['bullet_dust'], explosion=['dirt_clods'],
                  source="'impact stone': sparks impact + sparks trail x3-4 + gravel small + smoke impact x8-12; rocket 'impact stone': stone bunch x20-25 + gravel x10; needle on stone -> 'impact sand' smoke"),
    'metal': dict(bullet=['metal_sparks'], plasma=['plasma_splash', 'metal_sparks'], needle=['metal_sparks'], explosion=['metal_sparks'],
                  source="'impact metal * reflect': sparks impact + sparks trail x20-40 + flash h shield impact + smoke impact x2-3; plasma: metal chips x3-10 + sparks energy trail x10-25; rocket 'impact metal': metal chips x30-35 + smoke h generic still x30"),
    'water': dict(bullet=['water_ripple', 'water_splash'], plasma=['water_ripple', 'metal_sparks'], needle=['water_ripple'],
                  explosion=['water_splash', 'water_ripple'],
                  source="'impact water pen': water ripple x1-2 + water burst (small) x8-10; plasma: water ripple + sparks trail x10-16; rocket 'impact water': grenade explosion flare + water burst x16-20 + water burst small x16-20"),
}
WEAPONS_MAP = {
    'pistol': 'bullet', 'assault_rifle': 'bullet', 'sniper_rifle': 'bullet', 'shotgun': 'bullet',
    'plasma_rifle': 'plasma', 'plasma_pistol': 'plasma', 'plasma_pistol_overcharge': 'plasma',
    'needler': 'needle', 'rocket_launcher': 'explosion', 'frag_grenade': 'explosion', 'plasma_grenade': 'explosion',
    'fuel_rod': 'explosion', 'flamethrower': 'plasma',
}

SOURCES = {
    'plasma_splash': "weapons\\plasma rifle\\bolt material responses -> 'impact dirt/stone/metal' effects: particles 'flash c generic med' (flash c generic muzzle seq 3, r .2-.25, additive), 'flash h shield impact' (r .1-.15), 'smoke c generic' (x8-10, r .1-.25); plates are cyan, tint white",
    'pp_impact': "weapons\\plasma pistol\\bolt uses the same 'impact dirt/stone' particle set (plates cyan, tint white in the tag); drawn with a green ramp per the lead's brief",
    'bullet_sparks': "weapons\\assault rifle\\bullet 'impact stone/metal': 'sparks impact' (sparks impact seq 0, r .02-.03, additive), 'sparks trail' (sparks), 'flash h shield impact' (r .084-.107)",
    'bullet_dust': "'impact dirt': 'dirt animated dust' (smoke warthog gun seq 0, x5, r .15-.2, alpha blend, tint (1,0.8,0.64)) + 'sand impact burst'",
    'overcharge_impact': "weapons\\plasma rifle\\charged bolt 'charged bolt impact dirt/stone': 'flash h shield impact' r .75-.8 tint (0.49,1,0.4), 'flare h stealth cannon' r 2-3, 'smoke white c generic' x100 tint (0.46,1,0.37), 'sparks energy trail' x80 (sparks c energy)",
    'plasma_grenade_det': "weapons\\plasma grenade: 'detonation start' (flash h shield impact x60 tint (0.4,0.94,1), plasma electric bolts x60 r .35-.45, flares) then 'explosion' pctl 'c fire' (cloud c fire seq 0, blend 3, colours (0,0.84,0.99) -> death (0.05,0.88,1))",
    'fuelrod_explosion': "weapons\\plasma_cannon\\effects\\explosion (dangercanyon): pctl plasma_cannon_explosion 'c fire' (cloud c fire, blend 3, (0.14,1,0.02) -> (0,1,0.5)), flares r 1-3.25, 'flash h shield impact' r 1.5, 'smoke c generic' x30 r .2-.35, 'tracer c generic' x10",
    'rocket_explosion': "weapons\\rocket launcher\\effects\\rocket explosion: pctl frag grenade 'explosion med' type 'fire to smoke' r 1.5: 'fire' (fire cloud seq 0, blend 3, (1,0.92,0.64) -> (1,0.5,0.28), 0.1-0.2 s) -> 'smoke plume' (smoke cloud, alpha, grey 0.64 -> 0.4, 0.3-0.6 s); 'grenade explosion flare' (flares_generic r 2), 'drifting smoke' x40 (smoke tank cannon), light (1,0,0,0) r 10",
    'frag_explosion': "weapons\\frag grenade\\effects\\explosion: same 'explosion med' pctl + 'drifting smoke' x10 r 1.2-2; impact dirt adds 'dirt burst' x10 r .85-1.25 (alpha blend)",
}
SOURCES.update({
    'dirt_puff': "bullet 'impact dirt'/'impact sand' + rocket 'impact dirt': 'dirt burst' (dirt burst plate, alpha blend, r .75-2.75, 3-4 s) shrunk to a bullet-sized puff; 'dirt animated dust' tint (1,0.8,0.64) on the late frames",
    'dust_kick': "'dirt animated kick' (dirt impact plate, 9 frames, 0.53 s, alpha blend): frames 0/2/4/6 of the thrown-dirt spikes",
    'metal_sparks': "'impact metal hollow/thin/thick reflect': 'sparks trail' (sparks plate, 5 streak frames, additive, x20-40, 1-1.25 s) fanned per frame + 'sparks impact' (additive, 0.13 s) + 'flash h shield impact' flash; 'metal chips' (alpha) falling on frames 2-3",
    'water_ripple': "'water ripple' (water ripple plate, 6 ring frames, additive, 0.2 s): frames 0/2/4/5, lavender -> water blue",
    'water_splash': "'impact water'/'impact water pen': 'water burst' (water burst plate, additive, r .75-2.75, 2.5-3 s) as a rising/falling plume, 'water burst small' droplets (blood burst plate), 'water ripple' ring at the base; Battle Creek water palette (deep blue, lavender crests)",
    'explosion_column': "rocket/frag 'impact dirt': 'dirt burst' x10-16 (alpha, r .75-2.75, 3-4 s) as the earth column, 'drifting smoke'/'smoke h generic still' (smoke tank cannon plate, 18 frames, alpha) rising, 'gravel small' clods",
    'dirt_clods': "'gravel small' (gravel plate, 4 clod frames, alpha, 2-3 s, x30-40 on rocket dirt hits; 'stone bunch' on stone): five clods on ballistic paths",
    'grenade_dust': "'impact sand' / 'impact dirt': 'sand impact burst' + 'dirt animated kick' (9-frame plates, 0.53 s) over a wide 'dirt animated dust' puff (tint (1,0.8,0.64))",
})
DRAWN = ['nothing drawn: every cell is a source plate/model at the tag colour (tints = particle state colours, lens flares = flares weapon lens plate)',
         'hot-core glow discs on frame 0 of each burst', 'fuel rod green smoke puffs (frames 5-6)',
         'dirt_puff / grenade_dust dust puffs and explosion_column smoke where the alpha plates collapse at cell size',
         'water_ripple ring outline where the thin ring plate collapses', 'dirt_clods flight paths (positions; the clod sprites are the gravel plate)']


def bake():
    cache = weapon_cache('plasma_cannon')   # dangercanyon: holds every plate used, incl. the fuel rod's
    p = Plates(cache)
    sheet = Image.new('RGBA', (W, H), (0, 0, 0, 0))
    cells = {}
    seqs = {}
    for name, builder, cell, count, x0, y0 in SEQUENCES:
        frames = builder(p)
        assert len(frames) == count, (name, len(frames))
        names = []
        for i, im in enumerate(frames):
            cname = '%s_%d' % (name, i)
            x = x0 + i * cell
            sheet.alpha_composite(im, (x, y0))
            cells[cname] = dict(x=x, y=y0, w=cell, h=cell)
            names.append(cname)
        seqs[name] = names
    (q,), pal = pixel.quantise([sheet], LIMIT, reserved=[(255, 255, 255)])
    pixel.save(q, out_path('sprites/impacts.png'))
    write_json('sprites/impacts.json', dict(
        image='sprites/impacts.png', size=[W, H], palette=len(pal), cells=cells, sequences=seqs,
        frame_rate_hz=dict(plasma_splash=15, pp_impact=15, bullet_sparks=20, bullet_dust=12, overcharge_impact=12,
                           plasma_grenade_det=12, fuelrod_explosion=12, rocket_explosion=12, frag_explosion=12,
                           dirt_puff=10, dust_kick=12, metal_sparks=20, water_ripple=15, water_splash=10,
                           dirt_clods=10, explosion_column=8, grenade_dust=10),
        additive=dict(plasma_splash=True, pp_impact=True, bullet_sparks=True, bullet_dust=False, overcharge_impact=True,
                      plasma_grenade_det=True, fuelrod_explosion=True, rocket_explosion='fire frames additive, smoke alpha',
                      frag_explosion='fire frames additive, smoke/dust alpha',
                      dirt_puff=False, dust_kick=False, metal_sparks=True, water_ripple=True, water_splash='plume additive, droplets additive',
                      dirt_clods=False, explosion_column=False, grenade_dust=False),
        sources=SOURCES, drawn=DRAWN,
        materials=MATERIALS,
        weapons={w: {m: MATERIALS[m].get(cls, []) for m in MATERIALS} for w, cls in WEAPONS_MAP.items()},
        hit_class=WEAPONS_MAP,
        method='particle plates reduced with luminance x alpha coverage (additive plates) or alpha coverage (alpha-blend plates), '
               'coloured through ramps built from the particle/particle-system state colours'))
    return len(pal)


def main():
    with Timer('impacts'):
        n = bake()
    print('  impacts.png %dx%d, %d colours' % (W, H, n))


if __name__ == '__main__':
    main()
