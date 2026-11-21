"""Impact decals from the owned decal tags -> sprites/decals.png + decals.json.

Each weapon's projectile 'material responses' (per material) and detonation
effects reference 'deca' tags; this walks that chain (weapon -> trigger ->
projectile -> material response effects -> effect event parts of class deca,
plus the projectile 'effect' for explosions and the decal 'next decal in chain'
glow layers), reads the decal fields exactly (type, layer, radius, colour
bounds, lifetime, decay, framebuffer blend, map) and bakes each distinct decal
as opaque cells with three ordered-dither fade steps (full, 2/3, 1/3 coverage).

Multiply decals (bullet holes, chars) become dark marks; the plasma chain
(burn + additive inner/outer glow, lifetimes 1-2 s) is baked as a 'hot' state
(burn + glow) and a 'cool' state (burn only). Declared deviations: the needler
uses the plain 'dirt pistol' hole in the source - a pink-tinted variant is
provided as asked; the plasma pistol's charged bolt uses the same
'plasma green burn large' decal as its bolt - a 32x32 version is provided.
"""
import json
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from PIL import Image  # noqa: E402

import pixel  # noqa: E402
from common import WEAPONS, weapon_cache, out_path  # noqa: E402

MATERIALS = ['dirt', 'sand', 'stone', 'snow', 'wood', 'metal hollow', 'metal thin', 'metal thick', 'rubber', 'glass',
             'force field', 'grunt', 'hunter armor', 'hunter skin', 'elite', 'jackal', 'jackal energy shield',
             'engineer skin', 'engineer force field', 'flood combat form', 'flood carrier form', 'cyborg armor',
             'cyborg energy shield', 'human armor', 'human skin', 'sentinel', 'monitor', 'plastic', 'water', 'leaves',
             'elite energy shield', 'ice', 'hunter shield']
SURFACES = ['dirt', 'sand', 'stone', 'snow', 'wood', 'metal hollow', 'metal thin', 'metal thick', 'glass', 'water', 'leaves', 'ice']
BLENDS = {0: 'alpha', 1: 'multiply', 2: 'double multiply', 3: 'add', 4: 'add signed', 5: 'subtract', 6: 'component min', 7: 'component max', 8: 'alpha multiply add'}
TYPES = ['scratch', 'splatter', 'burn', 'painted sign']
LAYERS = ['primary', 'secondary', 'light', 'alpha tested', 'water']
DECAL_ROOT = 'effects\\decals\\bullet holes\\'

# Dark mark tints per surface family (multiply decals darken the surface; opaque here).
MARK_DARK = {'dirt': (34, 26, 20), 'stone': (38, 38, 42), 'metal': (24, 24, 30), 'char': (22, 18, 16), 'pink': (120, 20, 110)}
BAYER4 = [[0, 8, 2, 10], [12, 4, 14, 6], [3, 11, 1, 9], [15, 7, 13, 5]]


# ------------------------------------------------------------------ tag walk
def effect_decals(c, eff):
    out = []
    if eff is None:
        return out
    ef = c.fields('Effect'); evf = c.fields('EffectEvent'); pf = c.fields('EffectPart')
    for ev in c.block(eff.address + ef['events'], 'EffectEvent', 64):
        for part in c.block(ev + evf['parts'], 'EffectPart', 64):
            dep = c.dependency(part + pf['type'])
            if dep is not None and dep.group_name == 'deca':
                out.append(dep)
    return out


def read_decal(c, t):
    f = c.fields('Decal')
    rd = lambda k, fmt: struct.unpack(fmt, c.read(t.address + f[k], struct.calcsize(fmt)))
    nxt = c.dependency(t.address + f['next decal in chain'])
    m = c.dependency(t.address + f['map'])
    flags = rd('flags', '<H')[0]
    return dict(tag=t.name, cache=c.name, flags=flags,
                type=TYPES[min(rd('type', '<H')[0], 3)], layer=LAYERS[min(rd('layer', '<H')[0], 4)],
                next=nxt.name if nxt else None, radius=list(rd('radius', '<2f')), intensity=list(rd('intensity', '<2f')),
                color_lower=list(rd('color lower bounds', '<3f')), color_upper=list(rd('color upper bounds', '<3f')),
                lifetime=list(rd('lifetime', '<2f')), decay=list(rd('decay time', '<2f')),
                blend=BLENDS.get(rd('framebuffer blend function', '<H')[0], str(rd('framebuffer blend function', '<H')[0])),
                map=m.name if m else None, _map_tag=m, _tag=t)


def walk(cache_by_stem):
    """{weapon_key: {projectile, materials{material: [decal names]}, detonation: [names]}}, {decal name: info}."""
    mapping, decals = {}, {}

    def note(c, tag):
        if tag.name not in decals:
            decals[tag.name] = read_decal(c, tag)
            nxt = decals[tag.name]['next']
            while nxt and nxt not in decals:
                nt = c.by_name.get(('deca', nxt))
                if nt is None:
                    break
                decals[nxt] = read_decal(c, nt)
                nxt = decals[nxt]['next']

    def projectile_entry(c, proj, key):
        pf = c.fields('Projectile'); mrf = c.fields('ProjectileMaterialResponse')
        entry = dict(projectile=proj.name, cache=c.name, materials={}, detonation=[])
        rows = c.block(proj.address + pf['projectile material response'], 'ProjectileMaterialResponse', 64)
        for mi, r in enumerate(rows):
            mat = MATERIALS[mi] if mi < len(MATERIALS) else str(mi)
            if mat not in SURFACES:
                continue
            names = []
            for fld in ('default effect', 'potential effect', 'detonation effect'):
                for d in effect_decals(c, c.dependency(r + mrf[fld])):
                    note(c, d)
                    if d.name not in names:
                        names.append(d.name)
            if names:
                entry['materials'][mat] = names
        for fld in ('effect', 'detonation started', 'super detonation'):
            for d in effect_decals(c, c.dependency(proj.address + pf[fld])):
                note(c, d)
                entry['detonation'].append(d.name)
        mapping[key] = entry

    for asset, stem in WEAPONS:
        c = cache_by_stem(stem)
        wt = c.tag('weap', 'weapons\\%s\\%s' % (stem, stem))
        wf = c.fields('Weapon'); tf = c.fields('WeaponTrigger')
        for ti, trig in enumerate(c.block(wt.address + wf['triggers'], 'WeaponTrigger', 2)):
            proj = c.dependency(trig + tf['projectile'])
            if proj is not None:
                projectile_entry(c, proj, asset if ti == 0 else asset + '_charged')
    c = cache_by_stem('pistol')
    for g in ('frag grenade', 'plasma grenade'):
        for t in c.map.tags:
            if t.group_name == 'proj' and t.name == 'weapons\\%s\\%s' % (g, g):
                projectile_entry(c, t, g.replace(' ', '_'))
    return mapping, decals


# ------------------------------------------------------------------ rendering
def plate(c, tag):
    """First sprite of the decal map (the sheets hold several random holes)."""
    try:
        frames = c.sprites(tag, 0)
        if frames:
            return frames[0][0].convert('RGBA')
    except Exception:
        pass
    return c.image(tag, 0).convert('RGBA')


def coverage_map(im, size, mode):
    """Downsample a decal plate to size x size: returns list of (coverage 0..1, rgb) per pixel.
    mode 'mark': double-multiply decal, coverage = darkening below the neutral 50% grey; 'glow': additive, coverage = alpha * lum."""
    im = im.convert('RGBA')
    w, h = im.size
    side = max(w, h)
    pad = Image.new('RGBA', (side, side), (0, 0, 0, 0))
    pad.alpha_composite(im, ((side - w) // 2, (side - h) // 2))
    src = pad.load()
    pm = Image.new('RGBA', (side, side), (0, 0, 0, 0))
    dst = pm.load()
    for y in range(side):
        for x in range(side):
            r, g, b, a = src[x, y]
            lum = (0.3 * r + 0.59 * g + 0.11 * b) / 255.0
            if mode == 'mark':
                # double-multiply decals: 128 grey is neutral, darker texels darken the surface
                # (the hole centres are alpha 0 but black). Coverage = darkening below neutral.
                k = max(0.0, (0.5 - lum) / 0.5)
                k = max(0.0, (k - 0.12) / 0.88)   # ignore the plates' faint off-neutral background
            else:
                k = (a / 255.0) * lum
            k = max(0.0, min(1.0, k))
            dst[x, y] = (int(r * k), int(g * k), int(b * k), int(255 * k))
    small = pm.resize((size, size), Image.Resampling.BOX)
    sp = small.load()
    out = []
    for y in range(size):
        for x in range(size):
            r, g, b, a = sp[x, y]
            k = a / 255.0
            rgb = (int(r / k), int(g / k), int(b / k)) if k > 0.004 else (0, 0, 0)
            out.append((k, rgb))
    return out


def dither_pass(cov, x, y, step):
    """Ordered-dither test: keep the pixel when coverage*step beats the Bayer threshold."""
    return cov * step * 1.15 > (BAYER4[y & 3][x & 3] + 0.5) / 16.0


def compose_cell(size, mark=None, glows=(), step=1.0):
    """mark: (coverage list, dark rgb); glows: [(coverage list, rgb, gain)]. Returns an RGBA cell."""
    im = Image.new('RGBA', (size, size), (0, 0, 0, 0))
    px = im.load()
    for y in range(size):
        for x in range(size):
            i = y * size + x
            colour = None
            if mark is not None:
                cov, dark = mark[0][i][0], mark[1]
                # decals are round quads in the game; fade the plate's square corners out
                dx, dy = (x + 0.5) / size - 0.5, (y + 0.5) / size - 0.5
                rr = (dx * dx + dy * dy) ** 0.5 / 0.5
                # the plates round their own marks (neutral 128 grey outside the hole), so no
                # added mask: coverage = darkening below neutral, as the double-multiply draws it
                if dither_pass(min(1.0, cov * (1.6 if size <= 8 else 1.0)), x, y, step):
                    colour = dark
            for cov_list, rgb, gain in glows:
                cov = cov_list[i][0] * gain
                if cov > 0.08 and dither_pass(min(1.0, cov), x, y, step):
                    # additive glow over the (dark) mark: the glow colour scaled by its coverage
                    k = min(1.0, 0.45 + cov)
                    base = colour or (0, 0, 0)
                    colour = (min(255, int(base[0] + rgb[0] * k)), min(255, int(base[1] + rgb[1] * k)), min(255, int(base[2] + rgb[2] * k)))
            if colour is not None:
                px[x, y] = tuple(colour) + (255,)
    return im


def tint_rgb(colour_bounds, base=(255, 255, 255)):
    hi = colour_bounds
    return tuple(min(255, int(base[i] * hi[i])) for i in range(3))


# ------------------------------------------------------------------ bake
def main():
    cache_by_stem = weapon_cache
    mapping, decals = walk(cache_by_stem)
    c = cache_by_stem('pistol')
    dc = cache_by_stem('plasma_cannon')

    def dec(name):
        return decals[DECAL_ROOT + name]

    def plate_of(info):
        cc = c if info['cache'] == 'beavercreek' else dc
        return plate(cc, info['_map_tag'])

    def glow_colour(info, fallback):
        # inner glow maps carry the hue (cyan/green ring); colour bounds tint it
        im = plate_of(info)
        px = [p for p in im.getdata() if p[3] > 60 and (p[0] + p[1] + p[2]) > 120]
        if not px:
            return fallback
        n = len(px)
        rgb = tuple(int(sum(p[i] for p in px) / n) for i in range(3))
        mx = max(rgb) or 1
        rgb = tuple(min(255, int(v * 255 / mx)) for v in rgb)
        return tint_rgb(info['color_upper'], rgb)

    # ---- decal recipes: name -> (cell size, mark decal, dark tint, glow chain decals, states)
    recipes = []

    def add(name, size, mark_name, dark, glow_names=(), hot_cool=False, used_by=None, note=None, tint_override=None, glow_gain=1.0):
        recipes.append(dict(name=name, size=size, mark=mark_name, dark=dark, glows=list(glow_names), hot_cool=hot_cool,
                            used_by=used_by or [], note=note, tint_override=tint_override, glow_gain=glow_gain))

    add('bullet_dirt', 8, 'dirt pistol', MARK_DARK['dirt'], used_by=['pistol', 'assault_rifle', 'sniper_rifle', 'shotgun'])
    add('bullet_stone', 8, 'stone', MARK_DARK['stone'], used_by=['pistol', 'assault_rifle', 'sniper_rifle', 'shotgun'],
        note="pistol also uses 'stone med' (same map, radius 0.085-0.1)")
    add('bullet_metal', 8, 'metal', MARK_DARK['metal'], used_by=['pistol', 'assault_rifle', 'sniper_rifle', 'shotgun'])
    add('needle_mark', 8, 'dirt pistol', MARK_DARK['dirt'], used_by=['needler'],
        note="the source needle uses the plain 'dirt pistol' hole on every surface; baked as that hole (no tint)",
        tint_override=(230, 70, 220))
    add('plasma_burn', 16, 'plasma burn', MARK_DARK['char'], ['plasma burn inner glow', 'plasma burn outer glow'], hot_cool=True,
        used_by=['plasma_rifle', 'plasma_pistol (sand/wood/glass/rubber)'])
    add('plasma_green_burn', 16, 'plasma green burn large', MARK_DARK['char'], ['plasma green inner glow large'], hot_cool=True,
        used_by=['plasma_pistol (dirt/stone/metal)', 'plasma_pistol_charged', 'fuel_rod'])
    add('overcharge_burn', 32, 'plasma green burn large', MARK_DARK['char'], ['plasma green inner glow large'], hot_cool=True,
        used_by=['plasma_pistol_charged'],
        note="DEVIATION: the charged bolt references the same 0.25-radius decal as the bolt; a 32x32 version is provided for the bigger impact")
    add('fuelrod_scorch', 16, 'grenade char', MARK_DARK['char'], ['plasma green inner glow large'], hot_cool=True,
        used_by=['fuel_rod'], note="source: 'grenade char' (radius 1.0-1.25) plus 'plasma green burn large' on every surface")
    add('explosion_scorch', 32, 'grenade char', MARK_DARK['char'], used_by=['rocket_launcher', 'frag_grenade'])
    add('plasma_grenade_scorch', 32, 'plasma burn large', MARK_DARK['char'], ['plasma burn inner glow large', 'plasma burn outer glow large'], hot_cool=True,
        used_by=['plasma_grenade'])
    add('flame_char', 16, 'flame thrower char', MARK_DARK['char'], used_by=['flamethrower'])

    steps = [1.0, 0.66, 0.33]
    cells = {}
    images = []
    layout = []   # (name, image, x, y)
    x = 0
    row_y = 0
    row_h = 0
    reserved = {(255, 255, 255)}
    info_out = {}
    for r in recipes:
        mark_info = dec(r['mark'])
        mark_cov = coverage_map(plate_of(mark_info), r['size'], 'mark')
        dark = r['tint_override'] or r['dark']
        glows = []
        glow_infos = []
        for gname in r['glows']:
            key = DECAL_ROOT + gname
            if key not in decals:
                # chained glows are only reachable through 'next decal in chain'; find them in the cache
                for cc in (c, dc):
                    t = cc.by_name.get(('deca', key))
                    if t is not None:
                        decals[key] = read_decal(cc, t)
                        break
            if key not in decals:
                continue
            gi = decals[key]
            fallback = (90, 240, 255) if 'green' not in gname else (90, 255, 110)
            colour = glow_colour(gi, fallback)
            if 'outer' in gname:
                colour = tint_rgb(gi['color_upper'], (255, 255, 255))
            cov = coverage_map(plate_of(gi), r['size'], 'glow')
            glows.append((cov, colour, (0.9 if 'outer' in gname else 1.3) * r['glow_gain']))
            glow_infos.append(gi)
            reserved.add(colour)
        states = [('hot', glows), ('cool', [])] if r['hot_cool'] else [('', [])]
        names = {}
        for state, g in states:
            for si, step in enumerate(steps):
                cell = compose_cell(r['size'], (mark_cov, dark), g, step)
                cname = r['name'] + ('_' + state if state else '') + '_f%d' % si
                if x + r['size'] > 256:
                    x = 0
                    row_y += row_h
                    row_h = 0
                layout.append((cname, cell, x, row_y))
                cells[cname] = dict(x=x, y=row_y, w=r['size'], h=r['size'])
                x += r['size']
                row_h = max(row_h, r['size'])
                names.setdefault(state or 'mark', []).append(cname)
        reserved.add(dark)
        strip = lambda n: n.split('\\')[-1]
        info_out[r['name']] = dict(
            size=[r['size'], r['size']], radius_world=mark_info['radius'],
            lifetime_s=mark_info['lifetime'], decay_s=mark_info['decay'], blend=mark_info['blend'],
            additive=False, emissive=bool(glows),
            glow=[dict(tag=gi['tag'], lifetime_s=gi['lifetime'], decay_s=gi['decay'], blend=gi['blend'], layer=gi['layer'],
                       color_lower=gi['color_lower'], color_upper=gi['color_upper'], radius_world=gi['radius'], map=gi['map']) for gi in glow_infos],
            layer=mark_info['layer'], type=mark_info['type'], colors=dict(mark=list(dark), glow=[list(g[1]) for g in glows]),
            fade_cells=names, fade_steps=steps, states=[s for s, _ in states] if r['hot_cool'] else ['mark'],
            source=dict(decal_tag=mark_info['tag'], bitmap=mark_info['map'], sequence=0, cache=mark_info['cache'],
                        color_lower=mark_info['color_lower'], color_upper=mark_info['color_upper'], intensity=mark_info['intensity'],
                        flags=mark_info['flags'], chain=[gi['tag'] for gi in glow_infos]),
            used_by=r['used_by'], note=r['note'])
    # pack sheet
    W = 256
    H = row_y + row_h
    sheet = Image.new('RGBA', (W, H), (0, 0, 0, 0))
    for cname, cell, cx, cy in layout:
        sheet.alpha_composite(cell, (cx, cy))
    (q,), pal = pixel.quantise([sheet], 32, reserved=sorted(reserved)[:20], boost=2.0)
    pixel.save(q, out_path('sprites/decals.png'))

    # material / weapon mapping (surfaces only), decal tag names -> our cell groups
    to_group = {
        'dirt pistol': 'bullet_dirt', 'stone': 'bullet_stone', 'stone med': 'bullet_stone', 'metal': 'bullet_metal',
        'snow': 'bullet_dirt', 'impact ice': 'bullet_stone', 'unbreakable glass': 'bullet_metal', 'sniper': 'plasma_burn',
        'plasma burn': 'plasma_burn', 'plasma blue snow burn': 'plasma_burn', 'plasma green burn large': 'plasma_green_burn',
        'plasma green snow burn': 'plasma_green_burn', 'plasma burn large': 'plasma_grenade_scorch', 'grenade char': 'explosion_scorch',
        'flame thrower char': 'flame_char',
    }
    weapons = {}
    materials = {}
    for key, entry in mapping.items():
        wm = {}
        for mat, names in entry['materials'].items():
            groups = []
            for n in names:
                g = to_group.get(n.split('\\')[-1])
                if key == 'needler' and g == 'bullet_dirt':
                    g = 'needle_mark'
                if key == 'fuel_rod' and g == 'explosion_scorch':
                    g = 'fuelrod_scorch'
                if key == 'plasma_pistol_charged' and g == 'plasma_green_burn':
                    g = 'overcharge_burn'
                if g and g not in groups:
                    groups.append(g)
            if groups:
                wm[mat] = groups
                materials.setdefault(mat, {})[key] = groups
        det = []
        for n in entry['detonation']:
            g = to_group.get(n.split('\\')[-1])
            if g and g not in det:
                det.append(g)
        weapons[key] = dict(projectile=entry['projectile'], cache=entry['cache'], materials=wm, detonation=det,
                            source_decals={m: [n.split('\\')[-1] for n in names] for m, names in entry['materials'].items()},
                            source_detonation=[n.split('\\')[-1] for n in entry['detonation']])
    families = {'dirt': 'ground', 'sand': 'ground', 'grass': 'ground (BSP grass is material type dirt)', 'stone': 'rock',
                'snow': 'ground', 'wood': 'rock', 'metal hollow': 'metal', 'metal thin': 'metal', 'metal thick': 'metal',
                'glass': 'metal', 'water': 'no decal (splash only)', 'leaves': 'ground', 'ice': 'rock'}
    data = dict(image='sprites/decals.png', size=[W, H], colours=len(pixel.opaque_colours(q)),
                fade='three ordered-dither coverage steps per decal: _f0 full, _f1 2/3, _f2 1/3 (use them over the lifetime/decay)',
                hot_cool="plasma decals: '_hot' cells = burn + additive glow chain (glow lifetime 1-2 s per tag), '_cool' = burn only (180 s)",
                cells=cells, decals=info_out, weapons=weapons, materials=materials, material_families=families,
                source_fields=['type', 'layer', 'radius', 'intensity', 'color lower/upper bounds', 'lifetime', 'decay time',
                               'framebuffer blend function', 'map', 'next decal in chain'],
                notes=['multiply (double multiply) decals darken the surface in CE; baked as opaque dark marks',
                       "the needle's source decal is the dirt hole (no pink mark); 'needle_mark' is a tinted deviation",
                       'blood splats on bipeds were skipped (surfaces only)'])
    out_path('sprites/decals.json').write_text(json.dumps(data, indent=2) + '\n')
    print('decals.png %dx%d, %d colours, %d cells' % (W, H, data['colours'], len(cells)))
    return data


if __name__ == '__main__':
    main()
