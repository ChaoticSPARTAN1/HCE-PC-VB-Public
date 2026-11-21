"""World pickups, powerups and effects sheets from the owned disc data.

pickups.png (12 x 32x24) / powerups.png (4 x 16x16): the world ('third person')
weapon and powerup models rendered with the shared rasterizer and light rig.
effects.png: source particle sprite plates (fire cloud, smoke cloud, sparks,
shield flash, blood) binarised to opaque pixel art, plus tiny renders of the
rocket and frag grenade models and procedural plasma bolt / needle shards.
"""
import math
import json
import hashlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from PIL import Image, ImageDraw  # noqa: E402

import halo, raster, pixel, materials  # noqa: E402
import bake_viewmodels  # noqa: E402  (shared viewmodel light rig / Covenant material tweaks)
from common import out_path, Timer, WEAPONS, weapon_cache  # noqa: E402

SS = 4
CELL = 16
PICKUP_CELL = (32, 24)   # pickups.png cell (12 columns -> 384x24)
GLOW_CELL = (24, 24)     # powerups_glow.png cell (8 columns -> 192x24)
RIG = raster.Rig(key=raster.Light((0.55, 0.6, 0.9), (1.15, 1.1, 1.0)),
                 fill=raster.Light((-0.4, -0.5, 0.35), (0.45, 0.5, 0.6)),
                 rim=raster.Light((-0.6, 0.3, 0.25), (0.5, 0.58, 0.7)),
                 ambient=(0.34, 0.36, 0.42), spec_power=14.0, spec=0.6, wrap=0.25)

# pickups.png order: the first six weapons, both grenades, then the four PC/extra weapons.
PICKUPS = [stem for _, stem in WEAPONS[:6]] + ['frag grenade', 'plasma grenade'] + [stem for _, stem in WEAPONS[6:]]
POWERUPS = ['powerups\\healthpack\\healthpack', 'powerups\\over shield\\over shield',
            'powerups\\active camoflage\\active camoflage', 'powerups\\assault rifle ammo\\assault rifle ammo']


def material_reader(cache, tag):
    m = materials.read_material(cache, tag, target=256)
    name = tag.name.lower()
    if 'needler' in name and m.get('reflect'):
        # same boost as the viewmodel bake: the needler body is mostly its reflection term
        perp, par, env = m['reflect']
        m['reflect'] = (tuple(c * 2.2 for c in perp), tuple(c * 1.6 for c in par), env)
    if tag.group_name == 'sgla' and 'powerup' in name:
        m['glass_powerup'] = True   # marked so the powerup baker can draw the shell as a dither
    if tag.group_name == 'sotr' and ('over shield' in name or 'camoflage' in name or 'jackal' in name):
        m['blend'] = 'add'
    return m


def tint_powerup(parts, rgb, emissive):
    for p in parts:
        m = p['material']
        if m.get('glass_powerup'):
            m['texture'] = materials.Texture.solid(tuple(rgb) + (255,))
            m['emissive'] = emissive


def orient_world(stem, parts):
    """Lay down models that are authored standing up (the flamethrower's long axis is z)."""
    if stem != 'flamethrower':
        return parts
    out = []
    for part in parts:
        verts = []
        for v in part['vertices']:
            x, y, z, nx, ny, nz = v[:6]
            # rotate -90 deg about y: z -> x, x -> -z
            verts.append((z, y, -x, nz, ny, -nx) + v[6:])
        out.append(dict(part, vertices=verts))
    return out


def load_world(cache, name):
    tag = cache.tag('mode', name)
    parts = cache.model(name, material_reader=material_reader)
    return halo.skin_parts(parts, halo.bind_pose(cache, tag))


def fit_camera(parts, direction, size, fill=0.85, fov=math.radians(20), up=(0.0, 0.0, 1.0), roll=0.0):
    """Camera along `direction` (from target to eye) framing the parts' bounds to fill the frame."""
    lo, hi = halo.bounds(parts)
    centre = tuple((lo[i] + hi[i]) / 2 for i in range(3))
    radius = math.sqrt(sum((hi[i] - lo[i]) ** 2 for i in range(3))) / 2
    d = raster.normalize(direction)
    dist = radius / math.tan(fov / 2) * 1.5
    eye = tuple(centre[i] + d[i] * dist for i in range(3))
    basis = raster.look_at(eye, centre, up)
    if roll:
        f, l, u = basis
        c, s = math.cos(roll), math.sin(roll)
        l2 = tuple(l[i] * c + u[i] * s for i in range(3))
        u2 = tuple(u[i] * c - l[i] * s for i in range(3))
        basis = (f, l2, u2)
    cam = raster.Camera(eye, basis, fov, size)
    # measure projected extent and rescale focal so the longest side fills `fill` of the frame
    xs, ys = [], []
    for p in parts:
        for v in p['vertices']:
            c = cam.to_camera(v[:3])
            if c[2] > raster.NEAR:
                x, y = cam.project(c)
                xs.append(x); ys.append(y)
    bw, bh = max(xs) - min(xs), max(ys) - min(ys)
    scale = min(size[0] * fill / max(bw, 1e-6), size[1] * fill / max(bh, 1e-6))
    cam.focal *= scale
    cam.cx = size[0] / 2 - ((min(xs) + max(xs)) / 2 - size[0] / 2) * scale
    cam.cy = size[1] / 2 - ((min(ys) + max(ys)) / 2 - size[1] / 2) * scale
    return cam


def render_cell(parts, direction, cell=(CELL, CELL), fill=0.85, roll=0.0, edge=0.3, rig=RIG, lit=True):
    size = (cell[0] * SS, cell[1] * SS)
    cam = fit_camera(parts, direction, size, fill, roll=roll)
    frame, _ = raster.render(parts, cam, rig, cull=None, lit=lit)
    raster.glow(frame, radius=6, gain=0.8, spill=0.6, cell=2)
    im, _ = pixel.downsample(frame, SS, threshold=0.5, edge_darken=edge)
    return im


# ------------------------------------------------------- translucent shells
BAYER4 = [[0, 8, 2, 10], [12, 4, 14, 6], [3, 11, 1, 9], [15, 7, 13, 5]]


def split_parts(parts, pred):
    """(matching, rest) by a material predicate."""
    a = [p for p in parts if pred(p['material'])]
    b = [p for p in parts if not pred(p['material'])]
    return a, b


def render_frame(parts, cam, rig=RIG, lit=True, glow=True):
    frame, _ = raster.render(parts, cam, rig, cull=None, lit=lit)
    if glow:
        raster.glow(frame, radius=6, gain=0.8, spill=0.6, cell=2)
    return frame


def shell_layer(frame, factor, view):
    """Per output pixel of a supersampled shell render: (coverage 0..1, rim 0..1, rgb).

    rim is how edge-on the shell is (1 - |n.view|) averaged over covered samples: the
    fresnel-ish term that lights the silhouette of a glass shell.
    """
    W, H = frame.w, frame.h
    w, h = W // factor, H // factor
    out = {}
    A, R, G, B, NX, NY, NZ = frame.a, frame.r, frame.g, frame.b, frame.nx, frame.ny, frame.nz
    n2 = factor * factor
    for y in range(h):
        for x in range(w):
            cov = 0.0; rim = 0.0; sr = sg = sb = 0.0
            for yy in range(y * factor, y * factor + factor):
                base = yy * W + x * factor
                for i in range(base, base + factor):
                    a = A[i]
                    if a > 0:
                        cov += a
                        f = abs(NX[i] * view[0] + NY[i] * view[1] + NZ[i] * view[2])
                        rim += (1.0 - f) * a
                        sr += R[i] * a; sg += G[i] * a; sb += B[i] * a
            if cov > 0:
                out[(x, y)] = (cov / n2, rim / cov, (sr / cov, sg / cov, sb / cov))
    return out


def composite_shell(base, layer, tint, rim_rgb, density=0.5, rim_cut=0.62, phase=0, interior_density=None,
                    pure=False, spec_rgb=None, spec_cut=0.93):
    """Lay a translucent shell over `base` (RGBA 1x) with an ordered dither.

    Shell pixels are opaque where the shell is edge-on (rim highlight: rim_rgb toward
    white) or where the Bayer pattern selects them (glass tint over what is behind);
    elsewhere the base shows through. density = fraction of pattern pixels taking the
    shell colour on the mid-slope (0.5 = checker); interior_density where the shell
    faces the camera. Pixels with no base behind them still take the pattern so the
    silhouette reads as a complete shell.
    """
    out = base.copy()
    px = out.load()
    if interior_density is None:
        interior_density = density * 0.6
    for (x, y), (cov, rim, rgb) in layer.items():
        if cov < 0.5:
            continue
        under = px[x, y]
        if pure:
            # neon mode: pattern pixels are EXACTLY the body tint (never mixed with what is
            # behind or darkened), the rest stay transparent; rim = lighter tint of the hue,
            # a 1-2 px specular only where the shell is almost perfectly edge-on
            if rim >= rim_cut:
                px[x, y] = (tuple(spec_rgb) + (255,)) if (spec_rgb and rim >= spec_cut) else (tuple(rim_rgb) + (255,))
                continue
            d = density if rim > 0.3 else interior_density
            thr = (BAYER4[(y + phase) % 4][(x + phase) % 4] + 0.5) / 16.0
            if thr < d:
                px[x, y] = tuple(tint) + (255,)
            continue
        if rim >= rim_cut:
            # rim highlight: the rim colour, pushed toward white only at the very edge
            k = min(0.55, (rim - rim_cut) / max(1e-6, 1.0 - rim_cut) * 0.9)
            px[x, y] = (min(255, int(rim_rgb[0] * (1 - k) + 255 * k)), min(255, int(rim_rgb[1] * (1 - k) + 255 * k)),
                        min(255, int(rim_rgb[2] * (1 - k) + 255 * k)), 255)
            continue
        d = density if rim > 0.3 else interior_density
        thr = (BAYER4[(y + phase) % 4][(x + phase) % 4] + 0.5) / 16.0
        if thr < d:
            if under[3]:
                px[x, y] = (min(255, int(tint[0] * 0.75 + under[0] * 0.35)), min(255, int(tint[1] * 0.75 + under[1] * 0.35)),
                            min(255, int(tint[2] * 0.75 + under[2] * 0.35)), 255)
            else:
                px[x, y] = (int(tint[0] * 0.8), int(tint[1] * 0.8), int(tint[2] * 0.8), 255)
        elif not under[3] and rim > 0.45:
            px[x, y] = (int(tint[0] * 0.45), int(tint[1] * 0.45), int(tint[2] * 0.45), 255)
    return out


def dither_halo(image, rgb, radius, strength=1.0, core=0.0, phase=0, centre=None, pure=False, core_rgb=None):
    """Additive-looking halo: solid bright inner halo falling off into an ordered-dithered
    fringe of opaque pixels (no partial alpha); covered pixels near the centre are lifted."""
    w, h = image.size
    src = image.load()
    out = image.copy()
    op = out.load()
    if centre is None:
        pts = [(x, y) for y in range(h) for x in range(w) if src[x, y][3]]
        if not pts:
            return image
        centre = (sum(q[0] for q in pts) / len(pts), sum(q[1] for q in pts) / len(pts))
    cx, cy = centre
    for y in range(h):
        for x in range(w):
            d = math.sqrt((x - cx) ** 2 + (y - cy) ** 2)
            k = max(0.0, 1.0 - d / radius) ** 1.4 * strength
            r, g, b, a = src[x, y]
            if pure:
                # neon mode: fringe pixels are exactly the halo colour; covered pixels inside the
                # core radius become exactly the core colour, otherwise untouched
                if a:
                    if core and core_rgb and d <= radius * core:
                        op[x, y] = tuple(core_rgb) + (255,)
                elif k > 0.12:
                    thr = (BAYER4[(y + phase) % 4][(x + phase) % 4] + 0.5) / 16.0
                    if k > 0.55 or thr < (k - 0.12) / 0.43:
                        op[x, y] = tuple(rgb) + (255,)
                continue
            if a:
                # core lift toward a LIGHTER version of the halo hue (not white)
                c = max(0.0, 1.0 - d / max(1.0, radius * core)) if core else 0.0
                lift = ((rgb[0] * 0.5 + 55) * c, (rgb[1] * 0.5 + 55) * c, (rgb[2] * 0.5 + 55) * c)
                op[x, y] = (min(255, int(r + rgb[0] * k * 0.5 + lift[0])), min(255, int(g + rgb[1] * k * 0.5 + lift[1])),
                            min(255, int(b + rgb[2] * k * 0.5 + lift[2])), 255)
            elif k > 0.12:
                thr = (BAYER4[(y + phase) % 4][(x + phase) % 4] + 0.5) / 16.0
                if k > 0.55 or thr < (k - 0.12) / 0.43:
                    kk = min(1.0, 0.35 + k)
                    op[x, y] = (int(rgb[0] * kk), int(rgb[1] * kk), int(rgb[2] * kk), 255)
    return out


def sheet(images, cols, cell=(CELL, CELL)):
    rows = (len(images) + cols - 1) // cols
    out = Image.new('RGBA', (cols * cell[0], rows * cell[1]), (0, 0, 0, 0))
    for i, im in enumerate(images):
        out.alpha_composite(im, ((i % cols) * cell[0], (i // cols) * cell[1]))
    return out


# view from the weapon's left side, a little in front and above: length runs along the screen
SIDE_VIEW = (0.45, 1.0, 0.55)

# Neon hues for the translucent pickups (reserved palette entries; painted exactly)
PLASMA_BLUE = (30, 80, 255)
PLASMA_RIM = (120, 180, 255)
PLASMA_CORE = (90, 170, 255)
NEEDLE_PINK = (255, 60, 230)
NEEDLE_RIM = (255, 170, 250)


def bake_pickups(cache):
    """384x24 sheet: 12 world weapons/grenades in 32x24 cells, 3/4 view, lit with the viewmodel rig."""
    cells = []
    receipts = []
    rig = bake_viewmodels.RIG
    for stem in PICKUPS:
        # grenades live in the Battle Creek cache; weapons may come from another owned cache
        src = cache if 'grenade' in stem else weapon_cache(stem)
        parts = orient_world(stem, load_world(src, 'weapons\\%s\\%s' % (stem, stem)))
        if 'grenade' in stem:
            # the lit source model (pg body texture + cubemap sheen + 'pg light'/'pg button'
            # self-illumination from the shader tag); nothing painted on
            im = render_cell(parts, (0.8, 1.0, 0.7), cell=PICKUP_CELL, fill=0.58, edge=0.25, rig=rig)
        elif stem in ('pistol', 'plasma pistol'):
            im = render_cell(parts, (0.25, 1.0, 0.4), cell=PICKUP_CELL, fill=0.88, edge=0.15, rig=rig)
        else:
            # long guns run along the cell diagonal (more length budget than the 32 px width),
            # seen 3/4 from the left side and above so the receiver/scope profile shows
            im = render_cell(parts, (0.2, 1.0, 0.45), cell=PICKUP_CELL, fill=0.92,
                             roll=-0.22, edge=0.15, rig=rig)
        # Quantize each weapon independently so one bright effect or grenade
        # cannot consume the rifle's receiver/scope/stock colors.
        (im,), _ = pixel.quantise([im], 24)
        cells.append(im)
        receipts.append(dict(cell=len(cells)-1, source_cache=src.name,
                             model='weapons\\%s\\%s' % (stem, stem),
                             pixels_sha256=hashlib.sha256(im.tobytes()).hexdigest(),
                             bounds_fit=0.58 if 'grenade' in stem else 0.88 if stem in ('pistol', 'plasma pistol') else 0.92))
    q = sheet(cells, len(cells), PICKUP_CELL)
    out_path('sprites/pickups.json').write_text(json.dumps(dict(cell=list(PICKUP_CELL), items=receipts), indent=2) + '\n')
    pixel.save(q, out_path('sprites/pickups.png'))
    return len(pixel.opaque_colours(q))


def bake_powerups(cache):
    cells = []
    for name in POWERUPS:
        parts = load_world(cache, name)
        if 'over shield' in name:
            tint_powerup(parts, (255, 110, 40), (0.75, 0.22, 0.0))
        elif 'camoflage' in name:
            tint_powerup(parts, (150, 220, 255), (0.25, 0.45, 0.6))
        direction = (0.9, 0.8, 0.5) if 'ammo' in name or 'health' in name else (1.0, 0.4, 0.35)
        if 'ammo' in name:
            im = render_cell(parts, (0.7, 1.0, 0.55), fill=0.95, edge=0.15)
            im = pixel.grade(im, gamma=1.4, gain=1.3, lift=18)
        else:
            im = render_cell(parts, direction, fill=0.8)
        cells.append(im)
    (q,), pal = pixel.quantise([sheet(cells, 4)], 24)
    pixel.save(q, out_path('sprites/powerups.png'))
    return len(pal)


# ------------------------------------------------------------------ effects
# 'explosion med' particle system (frag grenade / rocket explosion), state colours from the tag:
# 'fire' colour (1, 0.92, 0.64) -> (1, 0.5, 0.28) over its life, then 'smoke plume' grey 0.64 -> 0.4.
FIRE_C0, FIRE_C1 = (1.0, 0.92, 0.64), (1.0, 0.5, 0.28)
SMOKE_K0, SMOKE_K1 = 0.64, 0.4


def tag_tint(c0, c1, t):
    """Tint multiplier for an additive plate at life fraction t (the game multiplies the plate)."""
    return tuple(c0[i] + (c1[i] - c0[i]) * t for i in range(3))


def fire_colour(l, t=0.0):
    c = tag_tint(FIRE_C0, FIRE_C1, t)
    return tuple(min(255, int(255 * l * c[i])) for i in range(3))


def plate_to_cell(im, size=CELL, gain=1.0, floor=0.3, tint=None, lum_alpha=True, ramp=None):
    """Additive-style sprite plate -> opaque 16x16 cell: coverage = luminance*alpha."""
    im = im.convert('RGBA')
    w, h = im.size
    # square-pad
    side = max(w, h)
    pad = Image.new('RGBA', (side, side), (0, 0, 0, 0))
    pad.alpha_composite(im, ((side - w) // 2, (side - h) // 2))
    src = pad.load()
    # weight = luminance * alpha; premultiply colour by weight so BOX resize keeps the hot core colour
    pm = Image.new('RGBA', (side, side), (0, 0, 0, 0))
    dst = pm.load()
    for y in range(side):
        for x in range(side):
            r, g, b, a = src[x, y]
            lum = (r * 0.35 + g * 0.5 + b * 0.15) / 255.0
            k = (a / 255.0) * (lum if lum_alpha else 1.0) * gain
            k = min(1.0, k)
            dst[x, y] = (int(r * k), int(g * k), int(b * k), int(255 * k))
    small = pm.resize((size, size), Image.Resampling.BOX)
    out = Image.new('RGBA', (size, size), (0, 0, 0, 0))
    sp = small.load()
    op = out.load()
    for y in range(size):
        for x in range(size):
            r, g, b, a = sp[x, y]
            if a / 255.0 >= floor:
                k = a / 255.0
                rgb = (min(255, int(r / k)), min(255, int(g / k)), min(255, int(b / k)))
                l = (rgb[0] * 0.3 + rgb[1] * 0.59 + rgb[2] * 0.11) / 255.0
                if ramp:
                    rgb = ramp(l)
                elif tint:
                    rgb = tuple(min(255, int(t * (0.35 + 0.65 * l) + 90 * l)) for t in tint)
                op[x, y] = rgb + (255,)
    return out


def composite(a, b):
    out = a.copy()
    out.alpha_composite(b)
    return out


def glow_cell(core_rgb, glow_rgb, radius=3.5, size=CELL, stretch=1.0):
    out = Image.new('RGBA', (size, size), (0, 0, 0, 0))
    px = out.load()
    cx = cy = size / 2 - 0.5
    for y in range(size):
        for x in range(size):
            d = math.sqrt(((x - cx) / stretch) ** 2 + (y - cy) ** 2)
            if d <= radius * 0.45:
                px[x, y] = tuple(core_rgb) + (255,)
            elif d <= radius:
                t = (d - radius * 0.45) / (radius * 0.55)
                px[x, y] = tuple(int(glow_rgb[i] * (1 - t * 0.5) + core_rgb[i] * 0) for i in range(3)) + (255,)
    return out


def needle_cell(angle_deg, size=CELL):
    out = Image.new('RGBA', (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(out)
    a = math.radians(angle_deg)
    cx = cy = size / 2
    dx, dy = math.cos(a), math.sin(a)
    for i in range(-6, 7):
        t = i / 6.0
        w = 1 if abs(t) > 0.5 else 2
        x, y = cx + dx * i, cy + dy * i
        col = (255, 150, 245) if abs(t) < 0.6 else (210, 70, 200)
        d.rectangle([x - w / 2, y - w / 2, x + w / 2, y + w / 2], fill=col + (255,))
    px = out.load()
    for y in range(size):
        for x in range(size):
            if px[x, y][3] and px[x, y][3] < 255:
                px[x, y] = px[x, y][:3] + (255,)
    return out


def bake_effects(cache):
    fire = cache.tag('bitm', 'effects\\particles\\flash\\bitmaps\\fire cloud')
    smoke = cache.tag('bitm', 'effects\\particles\\air\\bitmaps\\smoke cloud')
    fire_frames = [im for im, _ in cache.sprites(fire, 0)]
    smoke_frames = [im for im, _ in cache.sprites(smoke, 0)]
    cells = [Image.new('RGBA', (CELL, CELL), (0, 0, 0, 0)) for _ in range(32)]
    # Row 0: explosion. Early frames: hot core; late frames: fireball fading into smoke.
    n = len(fire_frames)
    for i in range(8):
        t = i / 7.0
        fi = min(n - 1, int(t * (n - 1) * 0.6))
        # the fire plate x the state colour at this life fraction (tag), no invented ramp
        f = plate_to_cell(fire_frames[fi], gain=2.2, floor=0.3 + 0.08 * t,
                          ramp=lambda l, t=t: fire_colour(l, t))
        if i >= 4:
            k = SMOKE_K0 + (SMOKE_K1 - SMOKE_K0) * (t - 0.5) * 2
            s = plate_to_cell(smoke_frames[min(n - 1, int((t - 0.5) * 2 * (n - 1) * 0.8))], gain=3.0, floor=0.35, lum_alpha=False,
                              ramp=lambda l, k=k: tuple(int(255 * l * k) for _ in range(3)))
            f = composite(s, f) if i < 7 else s
        cells[i] = f
    # Row 1: rocket x2, plasma bolt x2, needle x2, spark x2
    rocket = load_world(cache, 'weapons\\rocket launcher\\projectile\\projectile')
    for k in range(2):
        im = render_cell(rocket, (0.2, 1.0, 0.6), fill=0.62, roll=0.0 if k == 0 else 0.3, edge=0.15)
        # flame tail from fire plate behind the rocket (tail is on screen-left since the nose points +x -> right?)
        flame = plate_to_cell(fire_frames[10 + 7 * k], gain=2.2, floor=0.4, ramp=lambda l: fire_colour(l, 0.2))
        tail = Image.new('RGBA', (CELL, CELL), (0, 0, 0, 0))
        tail.alpha_composite(flame.resize((8, 8), Image.Resampling.BOX).crop((0, 0, 8, 8)), (0, 5 + k))
        tp = tail.load()
        for y in range(CELL):
            for x in range(CELL):
                if 0 < tp[x, y][3] < 255:
                    tp[x, y] = tp[x, y][:3] + (255,)
        cells[8 + k] = composite(tail, im)
    contrail = cache.tag('bitm', 'weapons\\plasma rifle\\bitmaps\\plasma rifle contrail')
    ctr = cache.image(contrail, 0).convert('RGBA')
    cells[10] = plate_to_cell(ctr, gain=2.5, floor=0.3)
    cells[11] = plate_to_cell(ctr.transpose(Image.Transpose.FLIP_LEFT_RIGHT), gain=2.2, floor=0.35)
    needle = load_world(cache, 'weapons\\needler\\projectile\\projectile')
    cells[12] = render_cell(needle, (0.3, 1.0, 0.5), fill=0.8, roll=-0.5, edge=0.0)
    cells[13] = render_cell(needle, (0.6, 1.0, 0.4), fill=0.8, roll=0.35, edge=0.0)
    sparks = cache.tag('bitm', 'effects\\particles\\flash\\bitmaps\\sparks impact')
    sp = [im for im, _ in cache.sprites(sparks, 0)]
    cells[14] = plate_to_cell(sp[0], gain=3.0, floor=0.3)
    cells[15] = plate_to_cell(sp[1], gain=3.0, floor=0.3)
    # Row 2: frag grenade x2, blood/shield spark x4, smoke puff x2
    frag = load_world(cache, 'weapons\\frag grenade\\frag grenade')
    cells[16] = render_cell(frag, (0.8, 1.0, 0.7), fill=0.55)
    cells[17] = render_cell(frag, (-0.6, 1.0, 0.9), fill=0.55, roll=0.8)
    shield = cache.tag('bitm', 'effects\\particles\\flash\\bitmaps\\flash h shield impact')
    sh = [im for im, _ in cache.sprites(shield, 0)]
    # shield flash / blood / smoke plates as authored (their own colours; no tint)
    cells[18] = plate_to_cell(sh[0], gain=1.5, floor=0.5)
    cells[19] = plate_to_cell(sh[1], gain=1.3, floor=0.55)
    blood = cache.tag('bitm', 'effects\\particles\\solid\\bitmaps\\blood h impact')
    cells[20] = plate_to_cell(cache.sprites(blood, 0)[0][0], gain=4.0, floor=0.3, lum_alpha=False)
    cells[21] = plate_to_cell(cache.sprites(blood, 1)[0][0], gain=4.0, floor=0.3, lum_alpha=False)
    cells[22] = plate_to_cell(smoke_frames[5], gain=3.0, floor=0.35, lum_alpha=False)
    cells[23] = plate_to_cell(smoke_frames[30], gain=3.0, floor=0.4, lum_alpha=False)
    (q,), pal = pixel.quantise([sheet(cells, 8)], 32)
    pixel.save(q, out_path('sprites/effects.png'))
    return len(pal)


def main():
    cache = halo.Cache('beavercreek')
    report = {}
    with Timer('pickups'):
        report['pickups_colours'] = bake_pickups(cache)
    with Timer('powerups'):
        report['powerups_colours'] = bake_powerups(cache)
    with Timer('effects'):
        report['effects_colours'] = bake_effects(cache)
    return report


if __name__ == '__main__':
    print(main())
