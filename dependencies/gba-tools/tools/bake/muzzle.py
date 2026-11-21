"""Per-weapon muzzle flashes from the owned disc's firing effects.

Each weapon tag's trigger 0 'firing effect' (effe) lists the particles the game
spawns at the 'primary trigger' marker when it fires. MUZZLE below records, per
weapon, the layers that make the visible flash (casing/bubble/water/smoke-trail
parts dropped): the particle tag, the sprite sequence it uses (Particle 'first
sequence index' .. + 'initial sequence count'; the game picks one at random,
the first is baked unless noted), its orientation (ParticleOrientation: screen
facing / parallel to direction / perpendicular to direction), the EffectParticle
'radius' bounds midpoint in world units, and the EffectParticle tint (ColorARGB
lower bound -> rgb; its alpha goes into `gain`). All flash particles are
additive (framebuffer blend 3) so they composite with luminance alpha.

Sizes follow the game: diameter = 2 r focal / depth at the marker depth (the
particles' 'radius animation' is 1.0 -> no growth, so the tag radius is the
frame-0 radius). Nothing is scaled down for readability.
"""
import math

from PIL import Image

import raster

VISUAL_SCALE = 1.0
SPRITES = {}

# layer: part (particle tag short name), seq, orient, r (world units), tint (rgb 0..1 from the
#        effect's tint lower bound), gain (tint alpha), along (offset along the barrel in world
#        units = particle velocity x ~1/60 s, a declared placement rule), frame (plate frame)
MUZZLE = {
    'pistol': dict(effect='weapons\\pistol\\effects\\fire bullet', layers=[
        dict(part='flash h pistol', seq=0, orient='parallel', r=0.085, tint=(1, 1, 1), along=0.0),
        dict(part='flash h pistol center', seq=7, orient='screen', r=0.05, tint=(1, 1, 1), along=0.0),
        dict(part='flash h pistol muzzle', seq=7, orient='perpendicular', r=0.05, tint=(1, 1, 1), along=0.0),
        dict(part='flash h pistol side', seq=11, orient='parallel', r=0.042, tint=(1, 1, 1), along=0.0),
    ]),
    'assault rifle': dict(effect='weapons\\assault rifle\\effects\\fire bullet', layers=[
        # three streak instances (r 0.16-0.185 / 0.1-0.125 / 0.07-0.1) and two centre stars
        dict(part='flash h ar', seq=0, orient='parallel', r=0.17, tint=(1, 1, 1), along=0.0),
        dict(part='flash h ar', seq=2, orient='parallel', r=0.11, tint=(1, 1, 1), along=0.0),
        dict(part='flash h ar', seq=4, orient='parallel', r=0.085, tint=(1, 1, 1), along=0.0),
        dict(part='flash h ar center', seq=6, orient='screen', r=0.065, tint=(1, 1, 1), along=0.0),
        dict(part='flash h ar center', seq=7, orient='screen', r=0.04, tint=(1, 1, 1), along=0.0),
    ]),
    'sniper rifle': dict(effect='weapons\\sniper rifle\\effects\\fire bullet', layers=[
        # no flash plate: 15-20 'fire cloud' puffs (r 0.043-0.125, tint alpha 0.75-0.88) leave the
        # muzzle brake at 8-10 u/s; three are baked along the barrel (along = v x 0, 1/120, 1/60 s)
        dict(part='flash h sniper muzzle break', seq=0, frame=0, orient='screen', r=0.084, tint=(1, 1, 1), gain=0.8, along=0.0),
        dict(part='flash h sniper muzzle break', seq=0, frame=2, orient='screen', r=0.07, tint=(1, 1, 1), gain=0.8, along=0.08),
        dict(part='flash h sniper muzzle break', seq=0, frame=4, orient='screen', r=0.05, tint=(1, 1, 1), gain=0.8, along=0.16),
    ]),
    'rocket launcher': dict(effect='weapons\\rocket launcher\\effects\\fire rocket', layers=[
        dict(part='flash h ar', seq=0, orient='parallel', r=0.085, tint=(1, 1, 1), along=0.0),
        # 9-12 + 24-28 grey 'smoke h fp' puffs (r 0.12-0.15, tint 0.6-0.7 at alpha 0.75) pour out
        dict(part='smoke h fp', seq=0, frame=0, orient='screen', r=0.135, tint=(0.6, 0.6, 0.6), along=0.05, alpha=True),
        dict(part='smoke h fp', seq=0, frame=0, orient='screen', r=0.135, tint=(0.65, 0.65, 0.65), along=0.16, alpha=True),
    ]),
    'needler': dict(effect='weapons\\needler\\effects\\fire needle', layers=[
        dict(part='flash c generic', seq=0, orient='screen', r=0.062, tint=(0.98, 0.18, 1.0), along=0.0),
        dict(part='flash c generic med', seq=3, orient='parallel', r=0.077, tint=(0.89, 0.14, 1.0), along=0.0),
        dict(part='flash c generic med', seq=4, orient='parallel', r=0.081, tint=(0.99, 0.42, 1.0), along=0.0),
        dict(part='flash c generic small', seq=6, orient='parallel', r=0.055, tint=(1, 1, 1), along=0.0),
    ]),
    'plasma rifle': dict(effect='weapons\\plasma rifle\\effects\\plasma rifle upper fire', layers=[
        dict(part='flash c generic', seq=0, orient='screen', r=0.135, tint=(1, 1, 1), along=0.0),
        dict(part='flash c generic', seq=0, orient='screen', r=0.067, tint=(1, 1, 1), along=0.0),
        dict(part='flash c generic med', seq=3, orient='parallel', r=0.2, tint=(1, 1, 1), along=0.0),
        dict(part='flash c generic med', seq=4, orient='parallel', r=0.1, tint=(1, 1, 1), along=0.0),
        dict(part='flash c generic small', seq=6, orient='parallel', r=0.1, tint=(1, 1, 1), along=0.0),
    ]),
    'shotgun': dict(effect='weapons\\shotgun\\effects\\shotgun firing', layers=[
        dict(part='flash h generic', seq=0, orient='screen', r=0.11, tint=(1, 1, 1), along=0.0),
        # the r 0.2-0.26 star and the 'flash h generic med' streak have count 0 in the tag (never spawn)
        # 6-9 'sparks trail' streaks (parallel, r 0.008-0.016) at 15-20 u/s and 3-6 u/s: two baked
        dict(part='sparks trail', seq=0, frame=0, orient='parallel', r=0.012, tint=(1, 1, 1), along=0.12),
        dict(part='sparks trail', seq=0, frame=0, orient='parallel', r=0.012, tint=(1, 1, 1), along=0.26),
    ]),
    'plasma pistol': dict(effect='weapons\\plasma pistol\\effects\\fire bolt', layers=[
        dict(part='flash c generic', seq=0, orient='screen', r=0.045, tint=(0.96, 1.0, 0.13), along=0.0),
        dict(part='flash c generic med', seq=3, orient='parallel', r=0.072, tint=(0.96, 1.0, 0.18), along=0.0),
        dict(part='flash c generic small', seq=6, orient='parallel', r=0.2, tint=(0.95, 1.0, 0.11), along=0.0),
    ]),
    'plasma_cannon': dict(effect='weapons\\plasma_cannon\\effects\\plasma_cannon_fire', layers=[
        dict(part='charge c energy', seq=0, frame=0, orient='screen', r=0.085, tint=(0.43, 1.0, 0.4), along=0.0),
        # 'flash c generic' star: r 0.046-0.506 (random), tint white; the midpoint is baked
        dict(part='flash c generic', seq=0, orient='screen', r=0.276, tint=(1, 1, 1), along=0.0),
        dict(part='flash c generic small', seq=6, orient='parallel', r=0.038, tint=(1, 1, 1), along=0.0),
        dict(part='flash c generic small', seq=7, orient='parallel', r=0.038, tint=(1, 1, 1), along=0.02),
    ]),
    'flamethrower': dict(effect='weapons\\flamethrower\\effects\\flame thrower jet', layers=[
        # the jet itself is the projectile's own flame particles; the firing effect adds:
        # 'fp flash flame' (AR star plate seq 4-6, r 0.07-0.12, tint (0.5,0.5,0)..(0.63,0.2,0) at alpha 0.5)
        dict(part='fp flash flame', seq=4, orient='screen', r=0.095, tint=(0.56, 0.35, 0.0), gain=0.5, along=0.0),
        # 'flash h flame' pistol streak plates: r 0.1-0.2 white at alpha 0.2-0.3, and r 0.3-0.7
        # dark blue (0,0,0.63) at alpha 0.2-0.4 (nearly invisible additively)
        dict(part='flash h flame', seq=11, orient='parallel', r=0.15, tint=(1, 1, 1), gain=0.25, along=0.0),
        dict(part='flash h flame', seq=12, orient='parallel', r=0.5, tint=(0.0, 0.0, 0.63), gain=0.3, along=0.0),
    ]),
}


def _short(name):
    return name.split('\\')[-1]


def sprite(cache, part_short, seq, frame=0):
    """Sprite image for a particle tag (by short name) and sequence; cached per cache."""
    key = (cache.name, part_short, seq, frame)
    if key in SPRITES:
        return SPRITES[key]
    tag = next((t for t in cache.map.tags if t.group_name == 'part' and _short(t.name) == part_short), None)
    if tag is None:
        import common
        bc = common.weapon_cache('pistol')
        if bc is not cache:
            return sprite(bc, part_short, seq, frame)
        raise KeyError('particle %s' % part_short)
    bm = cache.dependency(tag.address + cache.fields('Particle')['bitmap'])
    frames = cache.sprites(bm, seq)
    im = frames[min(frame, len(frames) - 1)][0].convert('RGBA')
    SPRITES[key] = im
    return im


def _stamp(dst_px, w, h, im, cx, cy, tint, alpha_blend=False, gain=1.0):
    """Additive stamp of an RGBA sprite centred at (cx, cy); luminance x alpha is coverage."""
    src = im.load()
    sw, sh = im.size
    x0, y0 = int(round(cx - sw / 2)), int(round(cy - sh / 2))
    tr, tg, tb = tint
    for y in range(sh):
        ty = y0 + y
        if not 0 <= ty < h:
            continue
        for x in range(sw):
            tx = x0 + x
            if not 0 <= tx < w:
                continue
            fr, fg, fb, fa = src[x, y]
            if fa < 6:
                continue
            fr, fg, fb = fr * tr, fg * tg, fb * tb
            if alpha_blend:
                k = fa / 255.0 * 0.7
                if k < 0.1:
                    continue
                r, g, b, a = dst_px[tx, ty]
                if a == 0:
                    if k < 0.35:
                        continue
                    r, g, b = 60, 60, 60
                dst_px[tx, ty] = (int(r * (1 - k) + fr * k), int(g * (1 - k) + fg * k), int(b * (1 - k) + fb * k), 255)
                continue
            lum = (fr + fg + fb) / 3.0
            k = (fa / 255.0) * min(1.0, lum / 90.0) * gain
            if k < 0.08:
                continue
            r, g, b, a = dst_px[tx, ty]
            if a == 0:
                if lum * k > 55:
                    dst_px[tx, ty] = (min(255, int(fr * k + 30)), min(255, int(fg * k + 30)), min(255, int(fb * k + 30)), 255)
            else:
                dst_px[tx, ty] = (min(255, int(r + fr * k)), min(255, int(g + fg * k)), min(255, int(b + fb * k)), 255)


def composite(image, cache, stem, pos, direction, cam, ss, max_px=240, visual=VISUAL_SCALE, min_px=3,
              first_person=False, variant=0, marker_matrix=None):
    """Draw the weapon's muzzle flash layers onto `image` (1x) at the projected marker.

    pos/direction: 'primary trigger' marker position and its local +x (barrel) in world space.
    cam: the raster.Camera used for the render (at ss x supersampling)."""
    spec = MUZZLE.get(stem)
    if spec is None or pos is None:
        return image
    if stem == 'flamethrower' and first_person:
        # The PC first-person jet is the spawn-fire particle attachment. The
        # generic preset below was an authored static three-layer blob; the
        # runtime now draws the owned animated FP attachment instead.
        return image
    if stem=='pistol' and first_person:
        if marker_matrix is None:raise ValueError('First-person pistol flash requires its full source marker transform')
        import pistol_flash
        return pistol_flash.composite(image,cache,marker_matrix,cam,ss,variant)
    if stem == 'plasma rifle' and first_person:
        if marker_matrix is None:
            raise ValueError('First-person PR flash requires its full original marker transform')
        import plasma_rifle_flash
        return plasma_rifle_flash.composite(image, cache, marker_matrix, cam, ss, variant)
    d = raster.normalize(direction)
    if stem in ('assault rifle', 'pistol', 'plasma rifle'):
        import ar_flash
        layers = ar_flash.source_layers(cache, first_person, variant, stem=stem)
    else:
        layers = spec['layers']
    if marker_matrix is not None:
        basis = tuple(tuple(marker_matrix[i][j] for i in range(3)) for j in range(3))
    else:
        side = raster.normalize(raster.cross((0.0,0.0,1.0),d))
        basis = (d,side,raster.normalize(raster.cross(d,side)))
    out = image.copy()
    px = out.load()
    w, h = out.size
    focal = cam.focal / ss

    def proj(p):
        c = cam.to_camera(p)
        if c[2] <= raster.NEAR:
            return None
        x, y = cam.project(c)
        return x / ss, y / ss, c[2]

    for layer in layers:
        offset = layer.get('offset',(layer.get('along',0.0),0.0,0.0))
        p = tuple(pos[i] + sum(basis[j][i]*offset[j] for j in range(3)) for i in range(3))
        relative = layer.get('direction',(1.0,0.0,0.0))
        d = raster.normalize(tuple(sum(basis[j][i]*relative[j] for j in range(3)) for i in range(3)))
        pr = proj(p)
        if pr is None:
            continue
        cx, cy, depth = pr
        im = sprite(cache, layer['part'], layer['seq'], layer.get('frame', 0))
        diameter = 2 * layer['r'] * focal / depth * visual
        diameter = max(min_px, min(max_px, diameter))
        tint = layer['tint']
        if layer['orient'] == 'parallel':
            # streak lying along the barrel: ends at pos - 0.15 L and pos + 0.85 L, foreshortened by the projection
            L = 2 * layer['r']
            a = proj(tuple(p[i] - d[i] * 0.15 * L for i in range(3)))
            b = proj(tuple(p[i] + d[i] * 0.85 * L for i in range(3)))
            if a is None or b is None:
                continue
            dx, dy = b[0] - a[0], b[1] - a[1]
            length = math.hypot(dx, dy) * visual
            thick = diameter * im.height / im.width
            length = max(thick * 0.6, min(max_px * 1.6, length))
            st = im.resize((max(2, int(length)), max(2, int(thick))), Image.Resampling.BOX)
            st = st.rotate(-math.degrees(math.atan2(dy, dx)), expand=True, resample=Image.Resampling.BILINEAR)
            mx, my = (a[0] + b[0]) / 2, (a[1] + b[1]) / 2
            _stamp(px, w, h, st, cx + (mx - cx) * visual, cy + (my - cy) * visual, tint, gain=layer.get('gain', 1.0))
        else:
            squash = 1.0
            if layer['orient'] == 'perpendicular':
                # disc facing out of the barrel: foreshortened by the barrel/view angle, min 0.35
                squash = max(0.35, abs(raster.dot(d, cam.forward)))
            sz = (max(2, int(diameter)), max(2, int(diameter * squash)))
            st = im.resize(sz, Image.Resampling.BOX)
            _stamp(px, w, h, st, cx, cy, tint, alpha_blend=layer.get('alpha', False), gain=layer.get('gain', 1.0))
    return out


def describe():
    """Per-weapon summary of the flash recipe (for reports)."""
    out = {}
    for stem, spec in MUZZLE.items():
        out[stem] = dict(effect=spec['effect'], layers=['%s#%d %s r=%.3f tint=%s' % (l['part'], l['seq'], l['orient'], l['r'], l['tint']) for l in spec['layers']])
    return out


