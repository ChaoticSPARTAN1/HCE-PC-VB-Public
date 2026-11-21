"""HUD tile sheet (hud/hud.png, 128x96, 15 colours) and hud/hud.json from the
owned disc's HUD bitmaps: counter digits, shield/health meters, grenade icons,
motion tracker plates and each weapon's aim reticle (read from its weapon HUD
interface tag). Weapon pictograms are tiny renders of the world weapon models;
blips, cursor, hit marker, medal and shield bolt are drawn in the HUD style.
The element rectangles are the ones the engine already uses (art/hud/hud.json).
"""
import json
import hashlib
import math
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from PIL import Image, ImageDraw  # noqa: E402

import halo, raster, pixel  # noqa: E402
from common import out_path, Timer, WEAPONS, weapon_cache  # noqa: E402
import bake_pickups as bp  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
SPEC_JSON = ROOT / 'art' / 'hud' / 'hud.json'

WHITE = (255, 255, 255)
CYAN = (88, 212, 240)
BLUE = (40, 150, 255)
LIGHT = (192, 240, 250)
NAVY = (8, 20, 40)
MID = (18, 56, 104)
RED = (224, 52, 40)
DARK_RED = (112, 18, 22)
YELLOW = (244, 204, 64)
PINK = (244, 112, 212)
GREY = (136, 144, 156)
DARK_GREY = (62, 68, 80)
RESERVED = [WHITE, CYAN, BLUE, NAVY, RED, YELLOW, PINK, GREY, DARK_GREY, LIGHT, (24, 64, 112), (118, 142, 76), (222, 226, 230), (48, 216, 72)]

WPHI = {'pistol': 'weapons\\pistol\\pistol', 'assault_rifle': 'weapons\\assault rifle\\assault rifle',
        'sniper_rifle': 'weapons\\sniper rifle\\sniper rifle', 'rocket_launcher': 'weapons\\rocket launcher\\rocket_launcher',
        'needler': 'weapons\\needler\\needler', 'plasma_rifle': 'weapons\\plasma rifle\\plasma rifle',
        'shotgun': 'weapons\\shotgun\\shotgun', 'plasma_pistol': 'weapons\\plasma pistol\\plasma pistol',
        'fuel_rod': 'weapons\\plasma_cannon\\plasma_cannon', 'flamethrower': 'weapons\\flamethrower\\flame thrower'}
SHEET = (128, 112)
# Rows 64..95 hold the four extra weapons (icons 16x8, reticles 16x16 + hit variants);
# row 96..103 the kill-feed icons; row 104..111 is spare. The rectangles above them are
# the engine's existing art/hud/hud.json layout, unchanged.
EXTRA_ELEMENTS = {}
for _i, (_asset, _) in enumerate(WEAPONS[6:]):
    EXTRA_ELEMENTS['icon_' + _asset] = dict(x=_i * 16, y=64, w=16, h=8)
    EXTRA_ELEMENTS['reticle_' + _asset] = dict(x=64 + _i * 16, y=64, w=16, h=16)
    EXTRA_ELEMENTS['reticle_' + _asset + '_hit'] = dict(x=64 + _i * 16, y=80, w=16, h=16)
KILL_ICONS = ['kill_melee', 'kill_frag', 'kill_plasma_stick', 'kill_explosion', 'kill_fall', 'kill_suicide', 'kill_headshot']
for _i, _name in enumerate(KILL_ICONS):
    EXTRA_ELEMENTS[_name] = dict(x=_i * 16, y=96, w=16, h=8)
# Overshield layers: hud_unit.c draws the shield meter once per whole point of shield
# vitality above 1.0 with hard-coded min==max colours (the tag's overcharge colour fields
# are zero on cyborg_mp): layer 1 red, 2 green, 3 yellow, 4 purple. CE's overshield
# charges to 3.0 so layers 1-2 are the ones seen in play; layer 3 is baked too.
OVERCHARGE_LAYERS = [(255, 0, 0), (0, 255, 0), (255, 255, 0), (127, 0, 255)]
OC_GREEN = (48, 216, 72)
OC_TINTS = [(224, 52, 40), OC_GREEN, (244, 204, 64)]
for _i in range(3):
    EXTRA_ELEMENTS['shield_oc%d_full' % (_i + 1)] = dict(x=_i * 8, y=104, w=8, h=8)

# Original kill-feed pictograms, hand-placed, 16x8, in the weapon-icon style:
# '#' near-white fill, 'g' grey shade, 'o' dark outline (also added automatically around
# every opaque pixel), 'p' pink (plasma), 'r' red. Row strings are 16 wide, 8 rows.
KILL_ART = {
    'kill_melee': [    # forearm + fist driving right into three impact lines
        '..............#.',
        '.........####...',
        'gggg#####.###.#.',
        'g#########.##...',
        'g#########.##.#.',
        'gggg#####.###...',
        '.........####.#.',
        '..............#.'],
    'kill_frag': [     # ribbed grenade, lever on top, burst lines left and right
        '.......###......',
        '#.....#.........',
        '.#...#####....#.',
        '....#g#g#g#..#..',
        '....#######.....',
        '.#..#g#g#g#..#..',
        '#....#####....#.',
        '......###.......'],
    'kill_plasma_stick': [   # plasma grenade stuck to the ground, pink glow burst
        '.....p...p......',
        '......ppp...p...',
        '..p..pp#pp......',
        '.....pp#pp..p...',
        '...p.ppppp......',
        '......ppp....p..',
        '..p.........p...',
        'ggggggggggggggg.'],
    'kill_explosion': [      # starburst
        '.......#........',
        '..#....#....#...',
        '...#..###..#....',
        '....#######.....',
        '.####g###g####..',
        '....#######.....',
        '...#..###..#....',
        '..#....#....#...'],
    'kill_fall': [     # body plunging head-down (arms up) toward a ground line, speed lines
        '..#....##....#..',
        '......####......',
        '..#..######..#..',
        '......####......',
        '..#....##....#..',
        '.......##.......',
        '......#..#......',
        'ggggggggggggggg.'],
    'kill_suicide': [  # standing figure with a red X struck through it
        '......##..r...r.',
        '.....####..r.r..',
        '......##....r...',
        '....######.r.r..',
        '..#...##..r...r.',
        '......##........',
        '.....#..#.......',
        '....#....#......'],
    'kill_headshot': [ # original skull marker, crosshair pips at the brow
        '....o######.....',
        '...########o....',
        '..###g###g###...',
        '..##gg###gg##...',
        '...###g#g###....',
        '....##o#o##.....',
        '.....o#o#o......',
        '......###.......'],
}
KILL_COLOURS = {'#': (222, 226, 230), 'g': GREY, 'o': DARK_GREY, 'p': PINK, 'r': RED}


def draw_kill_icons(sheet, elements):
    for name in KILL_ICONS:
        rows = KILL_ART[name]
        im = Image.new('RGBA', (16, 8), (0, 0, 0, 0))
        px = im.load()
        for y, row in enumerate(rows):
            for x, ch in enumerate(row[:16]):
                if ch != '.':
                    px[x, y] = KILL_COLOURS[ch] + (255,)
        im = pixel.treat_edges(im, outline=DARK_GREY)
        e = elements[name]
        paste(sheet, im, e['x'], e['y'])


def argb(value):
    return ((value >> 16) & 255, (value >> 8) & 255, value & 255)


def alpha_bbox(im):
    return im.split()[3].getbbox()


def maxpool_fit(im, w, h, threshold=0.35, colour=WHITE, use_lum=False, shade=False):
    """Fit an RGBA plate into w x h with max-pooled alpha so 1px lines survive. Returns RGBA with opaque pixels."""
    im = im.convert('RGBA')
    bb = alpha_bbox(im)
    if bb:
        im = im.crop(bb)
    sw, sh = im.size
    scale = min(w / sw, h / sh)
    tw, th = max(1, round(sw * scale)), max(1, round(sh * scale))
    px = im.load()
    out = Image.new('RGBA', (w, h), (0, 0, 0, 0))
    op = out.load()
    ox, oy = (w - tw) // 2, (h - th) // 2
    for y in range(th):
        for x in range(tw):
            x0, x1 = int(x / tw * sw), max(int(x / tw * sw) + 1, int((x + 1) / tw * sw))
            y0, y1 = int(y / th * sh), max(int(y / th * sh) + 1, int((y + 1) / th * sh))
            best = 0.0
            bl = 0.0
            for yy in range(y0, min(sh, y1)):
                for xx in range(x0, min(sw, x1)):
                    r, g, b, a = px[xx, yy]
                    l = (r * 0.3 + g * 0.59 + b * 0.11) / 255.0
                    v = (a / 255.0) * (l if use_lum else 1.0)
                    if v > best:
                        best = v
                        bl = l
            if best >= threshold:
                if shade:
                    k = 0.55 + 0.45 * bl
                    op[ox + x, oy + y] = tuple(int(c * k) for c in colour) + (255,)
                else:
                    op[ox + x, oy + y] = tuple(colour) + (255,)
    return out


def tinted_box(im, w, h, colour, threshold=0.5, lum_shade=True):
    """Box-filter resize keeping coverage, then tint; alpha threshold -> opaque."""
    im = im.convert('RGBA')
    small = pixel.box_resize(im, (w, h)) if im.size != (w, h) else im
    out = Image.new('RGBA', (w, h), (0, 0, 0, 0))
    sp, op = small.load(), out.load()
    for y in range(h):
        for x in range(w):
            r, g, b, a = sp[x, y]
            if a == 255:
                l = (r * 0.3 + g * 0.59 + b * 0.11) / 255.0 if lum_shade else 1.0
                k = 0.45 + 0.55 * l
                op[x, y] = tuple(min(255, int(c * k)) for c in colour) + (255,)
    return out


def paste(sheet, im, x, y):
    sheet.alpha_composite(im, (x, y))


def draw_digits(cache, sheet, elements):
    tag = cache.tag('bitm', 'ui\\hud\\bitmaps\\combined\\hud_counter_numbers')
    frames = [im for im, _ in cache.sprites(tag, 0)]
    for d in range(10):
        im = maxpool_fit(frames[d], 7, 7, threshold=0.6, colour=WHITE)
        e = elements['digit_%d' % d]
        paste(sheet, im, e['x'], e['y'])
    # '/' and 'x' are not on the source digit plate: drawn in the same slanted style.
    slash = Image.new('RGBA', (8, 8), (0, 0, 0, 0))
    d = ImageDraw.Draw(slash)
    d.line([(1, 6), (5, 0)], fill=WHITE + (255,))
    e = elements['digit_slash']
    paste(sheet, slash, e['x'], e['y'])
    # 'x' from the ammo icon plate (left glyph of the bullet icon)
    icons = cache.tag('bitm', 'ui\\hud\\bitmaps\\combined\\hud_ammo_type_icons')
    plate = cache.image(icons, 0)
    xg = plate.crop((0, 0, 12, 16))
    im = maxpool_fit(xg, 6, 6, threshold=0.4, colour=WHITE)
    e = elements['digit_x']
    paste(sheet, im, e['x'] + 1, e['y'] + 1)


def meter_pieces(cache, sequence, colour, empty_colour, names, sheet, elements, height=6):
    tag = cache.tag('bitm', 'ui\\hud\\bitmaps\\combined\\hud_unit_meters')
    bar = cache.sprites(tag, sequence)[0][0].convert('RGBA')
    bb = alpha_bbox(bar)
    bar = bar.crop(bb)
    w = max(24, round(bar.width * height / bar.height))
    full = tinted_box(bar, w, height, colour, lum_shade=False)
    empty = tinted_box(bar, w, height, empty_colour, lum_shade=False)
    y0 = (8 - height) // 2
    pieces = {}
    for key, src in (('left', full), ('right', full), ('full', full), ('empty', empty)):
        tile = Image.new('RGBA', (8, 8), (0, 0, 0, 0))
        if key == 'left':
            tile.alpha_composite(src.crop((0, 0, 8, height)), (0, y0))
        elif key == 'right':
            tile.alpha_composite(src.crop((w - 8, 0, w, height)), (0, y0))
        else:
            tile.alpha_composite(src.crop((w // 2 - 4, 0, w // 2 + 4, height)), (0, y0))
        # a darker 1px bottom edge gives the meters the bevelled look of the source plate
        px = tile.load()
        for x in range(8):
            for y in range(7, -1, -1):
                if px[x, y][3]:
                    r, g, b, _ = px[x, y]
                    px[x, y] = (int(r * 0.55), int(g * 0.55), int(b * 0.55), 255)
                    break
        pieces[key] = tile
    for key, name in zip(('left', 'full', 'empty', 'right'), names):
        e = elements[name]
        paste(sheet, pieces[key], e['x'], e['y'])


def overcharge_pieces(cache, sheet, elements, height=6):
    """'full' bar pieces of the same meter plate (hud_unit_meters seq 1) tinted per overshield layer."""
    tag = cache.tag('bitm', 'ui\\hud\\bitmaps\\combined\\hud_unit_meters')
    bar = cache.sprites(tag, 1)[0][0].convert('RGBA')
    bar = bar.crop(alpha_bbox(bar))
    w = max(24, round(bar.width * height / bar.height))
    y0 = (8 - height) // 2
    for i, tint in enumerate(OC_TINTS):
        full = tinted_box(bar, w, height, tint, lum_shade=False)
        tile = Image.new('RGBA', (8, 8), (0, 0, 0, 0))
        tile.alpha_composite(full.crop((w // 2 - 4, 0, w // 2 + 4, height)), (0, y0))
        px = tile.load()
        for x in range(8):
            for y in range(7, -1, -1):
                if px[x, y][3]:
                    r, g, b, _ = px[x, y]
                    px[x, y] = (int(r * 0.55), int(g * 0.55), int(b * 0.55), 255)
                    break
        e = elements['shield_oc%d_full' % (i + 1)]
        paste(sheet, tile, e['x'], e['y'])


def shield_colors_json(cache):
    """Exact shield meter colours/timings from the unit HUD tags + the decomp's overcharge layering."""
    import struct
    uf = cache.fields('UnitHUDInterface')

    def argb(tag, key):
        v = struct.unpack('<I', cache.read(tag.address + uf[key], 4))[0]
        return dict(a=(v >> 24) & 255, rgb=[(v >> 16) & 255, (v >> 8) & 255, v & 255])

    def f32(tag, key):
        return struct.unpack('<f', cache.read(tag.address + uf[key], 4))[0]

    def i16(tag, key):
        return struct.unpack('<h', cache.read(tag.address + uf[key], 2))[0]

    out = {}
    for name in ('ui\\hud\\cyborg_mp', 'ui\\hud\\cyborg'):
        tag = cache.tag('unhi', name)
        m = 'shield panel meter '
        b = 'shield panel background '
        out[name.split('\\')[-1]] = dict(
            normal=dict(min=argb(tag, m + 'color at meter minimum'), max=argb(tag, m + 'color at meter maximum'),
                        empty=argb(tag, m + 'empty color'), disabled=argb(tag, m + 'disabled color')),
            flash=dict(meter_flash_color=argb(tag, m + 'flash color'),
                       background_default=argb(tag, b + 'default color'), background_flashing=argb(tag, b + 'flashing color'),
                       period=f32(tag, b + 'flash period'), delay=f32(tag, b + 'flash delay'),
                       length=f32(tag, b + 'flash length'), count=i16(tag, b + 'number of flashes'),
                       flags=struct.unpack('<H', cache.read(tag.address + uf[b + 'flash flags'], 2))[0]),
            overcharge_tag_fields=dict(min=argb(tag, m + 'overcharge minimum color'), max=argb(tag, m + 'overcharge maximum color'),
                                       flash=argb(tag, m + 'overcharge flash color'), empty=argb(tag, m + 'overcharge empty color')),
            meter_flags=struct.unpack('<H', cache.read(tag.address + uf[m + 'flags'], 2))[0],
            minimum_meter_value=struct.unpack('<b', cache.read(tag.address + uf[m + 'minimum meter value'], 1))[0],
            alpha_multiplier=struct.unpack('<b', cache.read(tag.address + uf[m + 'alpha multiplier'], 1))[0],
            alpha_bias=struct.unpack('<b', cache.read(tag.address + uf[m + 'alpha bias'], 1))[0],
            value_scale=i16(tag, m + 'value scale'),
            opacity=f32(tag, m + 'opacity'), translucency=f32(tag, m + 'translucency'),
            sequence_index=i16(tag, m + 'sequence index'),
            meter_bitmap=cache.dependency(tag.address + uf[m + 'meter bitmap']).name)
    data = dict(
        source=dict(tags=['unhi ui\\hud\\cyborg_mp (multiplayer HUD, used here)', 'unhi ui\\hud\\cyborg'],
                    fields=['shield panel meter color at meter minimum/maximum', 'flash color', 'empty color', 'disabled color',
                            'overcharge minimum/maximum/flash/empty color', 'flags', 'minimum meter value', 'alpha multiplier',
                            'alpha bias', 'value scale', 'opacity', 'translucency', 'sequence index',
                            'shield panel background default/flashing color, flash period/delay/length/number of flashes/flash flags'],
                    colour_format='ARGB int as stored; alpha 0 on meter colours means the meter uses alpha multiplier/bias instead'),
        hud=out,
        normal=dict(min=out['cyborg_mp']['normal']['min']['rgb'], max=out['cyborg_mp']['normal']['max']['rgb'],
                    empty=out['cyborg_mp']['normal']['empty']['rgb'], disabled=out['cyborg_mp']['normal']['disabled']['rgb']),
        flash=dict(color=out['cyborg_mp']['flash']['background_flashing']['rgb'], meter_flash=out['cyborg_mp']['flash']['meter_flash_color']['rgb'],
                   period=out['cyborg_mp']['flash']['period'], delay=out['cyborg_mp']['flash']['delay'],
                   length=out['cyborg_mp']['flash']['length'], count=out['cyborg_mp']['flash']['count'],
                   trigger='shield depleted (object _shield_depleted_bit) or scripted blink; background flashes, meter draws flash colour'),
        overcharge=dict(
            tag_min=out['cyborg_mp']['overcharge_tag_fields']['min']['rgb'], tag_max=out['cyborg_mp']['overcharge_tag_fields']['max']['rgb'],
            tag_flash=out['cyborg_mp']['overcharge_tag_fields']['flash']['rgb'], tag_empty=out['cyborg_mp']['overcharge_tag_fields']['empty']['rgb'],
            layers=[list(c) for c in OVERCHARGE_LAYERS],
            layer_names=['1x..2x shield: red', '2x..3x: green', '3x..4x: yellow', '4x..5x: purple'],
            thresholds=[1.0, 2.0, 3.0, 4.0],
            rule='hud_unit.c hud_render_unit_interface: for layer i = 0..4, value = clamp(shield_vitality - i, 0, 1); layer 0 is the tag meter (min->max colours), layers i>=1 reuse the same meter definition/bitmap with min==max== layers[i-1]; a layer stops drawing once its value and its fading reference are both 0. CE overshield charges shield_vitality to 3.0, so red then green layers appear and step down as it drains; the meter value scale (198) maps vitality 0..1 to 0..198 of 255.',
            hud_pieces=['shield_oc1_full', 'shield_oc2_full', 'shield_oc3_full'],
            hud_tints=[list(c) for c in OC_TINTS],
            note='the tag overcharge colour fields are all zero on both cyborg HUDs; the game uses the hard-coded layer colours'),
        value_scale=out['cyborg_mp']['value_scale'], alpha_multiplier=out['cyborg_mp']['alpha_multiplier'],
        alpha_bias=out['cyborg_mp']['alpha_bias'], translucency=out['cyborg_mp']['translucency'],
        minimum_meter_value=out['cyborg_mp']['minimum_meter_value'],
        decomp_refs=['opence/source/interface/hud_unit.c: static overcharge_count = 4; pixel32 color[5] = {0, 0x00FF0000, 0x0000FF00, 0x00FFFF00, 0x007F00FF}; loop overcharge_index 0..4 with PIN(shield_vitality - index, 0, 1), hud_draw_meter(... value_scale * vitality ...)',
                     'opence/source/interface/hud_unit.c: shield flashing = _object_shield_depleted_bit or _hud_panel_shield_blink_bit; last_shield_flash_time drives the background flash'])
    out_path('hud/shield_colors.json').write_text(json.dumps(data, indent=2) + '\n')
    return data


def health_pieces(sheet, elements, colour, empty_colour):
    """The source health meter is a slanted bar of 3px segments; at 8px tiles the source
    plate aliases into noise, so the segments are drawn directly in its colours."""
    def seg_tile(col, left=False, right=False):
        tile = Image.new('RGBA', (8, 8), (0, 0, 0, 0))
        d = ImageDraw.Draw(tile)
        dark = tuple(int(c * 0.5) for c in col)
        for x in range(8):
            if (x % 4) == 3:
                continue
            if left and x < 2:
                continue
            if right and x > 5:
                continue
            d.line([(x, 2), (x, 5)], fill=col + (255,))
            d.point((x, 5), fill=dark + (255,))
        if left:
            d.line([(2, 2), (1, 5)], fill=dark + (255,))
        if right:
            d.line([(6, 2), (5, 5)], fill=dark + (255,))
        return tile
    for name, tile in (('health_left', seg_tile(colour, left=True)), ('health_full', seg_tile(colour)),
                       ('health_empty', seg_tile(empty_colour)), ('health_right', seg_tile(colour, right=True))):
        e = elements[name]
        paste(sheet, tile, e['x'], e['y'])


def draw_grenades(cache, sheet, elements):
    icons = cache.tag('bitm', 'ui\\hud\\bitmaps\\combined\\hud_ammo_type_icons')
    # sequence indices from the grenade HUD interface tags (frag: ui\hud\default, plasma: ui\hud\plasma_flare)
    seqs = {}
    for key, tag_name in (('grenade_frag', 'ui\\hud\\default'), ('grenade_plasma', 'ui\\hud\\plasma_flare')):
        g = cache.tag('grhi', tag_name)
        gf = cache.fields('GrenadeHUDInterface')
        of = cache.fields('GrenadeHUDInterfaceOverlay')
        rows = cache.block(g.address + gf['total grenades overlays'], 'GrenadeHUDInterfaceOverlay', 16)
        seqs[key] = struct.unpack('<h', cache.read(rows[0] + of['sequence index'], 2))[0] if rows else (2 if 'frag' in key else 3)
    plate = cache.sprites(icons, seqs['grenade_plasma'])[0][0]
    im = maxpool_fit(plate, 7, 7, threshold=0.45, colour=PINK, shade=True)
    e = elements['grenade_plasma']
    paste(sheet, im, e['x'], e['y'])
    # The source frag icon collapses to a blob at 8 px, so draw one in its colours:
    # olive body with a darker segment grid, light grey fuse cap, dark outline.
    O, D, L, C, K = (118, 142, 76), (70, 86, 44), (150, 170, 104), (176, 184, 196), (30, 36, 30)
    rows = ['..KCC...',
            '.KCKKK..',
            'KOLODOK.',
            'KDODODK.',
            'KOLODOK.',
            'KDODODK.',
            '.KOLOK..',
            '..KKK...']
    frag = Image.new('RGBA', (8, 8), (0, 0, 0, 0))
    fp = frag.load()
    for y, row in enumerate(rows):
        for x, ch in enumerate(row):
            col = dict(O=O, D=D, L=L, C=C, K=K).get(ch)
            if col:
                fp[x, y] = col + (255,)
    e = elements['grenade_frag']
    paste(sheet, frag, e['x'], e['y'])


def draw_weapon_icons(cache, sheet, elements):
    report = {'rule': 'Weapon HUD messaging sequence -> globals icon bitmap; alpha coverage pooled to 16x8 with preserved aspect ratio', 'weapons': {}}
    review = Image.new('RGB', (360, len(WEAPONS) * 64), NAVY)
    labels = ImageDraw.Draw(review)
    for row, (asset, stem) in enumerate(WEAPONS):
        cache = weapon_cache(stem)
        weapon = cache.tag('weap', 'weapons\\%s\\%s' % (stem, stem))
        hud = cache.dependency(weapon.address + cache.fields('Weapon')['hud interface'], 'wphi')
        sequence = cache.value(hud.address, 'WeaponHUDInterface', 'messaging information sequence index', '<h')[0]
        globals_tag = cache.tag('matg', r'globals\globals')
        interface = cache.block(globals_tag.address + cache.fields('Globals')['interface bitmaps'], 'GlobalsInterfaceBitmaps', 1)
        candidates = []
        for address in interface:
            for offset, field in cache.defs.fields('GlobalsInterfaceBitmaps'):
                if field.type == 'TagDependency':
                    dep = cache.dependency(address + offset)
                    if dep and dep.group_name == 'hudg': candidates.append(dep)
        if len(candidates) != 1: raise ValueError('Expected one sourced HUD globals tag')
        hudg = candidates[0]
        bitmap = cache.dependency(hudg.address + cache.fields('HUDGlobals')['icon bitmap'], 'bitm')
        frames = cache.sprites(bitmap, sequence)
        if not frames: raise ValueError('Required source messaging icon has no bitmap frames')
        source = frames[0][0]
        colour = cache.value(hudg.address, 'HUDGlobals', 'icon color', '<4f')[1:]
        colour = tuple(max(0, min(255, round(v * 255))) for v in colour)
        flags = cache.value(hud.address, 'WeaponHUDInterface', 'messaging information flags', '<B')[0]
        if flags & 1: raise ValueError('%s uses a text icon; no bitmap substitute invented' % asset)
        if flags & 2:
            argb = cache.value(hud.address, 'WeaponHUDInterface', 'messaging information override icon color', '<I')[0]
            colour = ((argb >> 16) & 255, (argb >> 8) & 255, argb & 255)
        im = maxpool_fit(source, 16, 8, threshold=0.35, colour=colour)
        wide = maxpool_fit(source, 32, 8, threshold=0.35, colour=colour)
        wide.save(out_path('hud/weapon_icon_%s.png' % asset))
        e = elements['icon_' + asset]
        paste(sheet, im, e['x'], e['y'])
        record = dict(cache=cache.name, weapon=weapon.name, hud=hud.name, hud_globals=hudg.name,
            bitmap=bitmap.name, sequence=sequence, source_size=list(source.size), target_size=[16, 8], colour=colour,
            source_rgba_sha256=hashlib.sha256(source.tobytes()).hexdigest())
        report['weapons'][asset] = record
        labels.text((4, row * 64 + 2), asset, fill=WHITE)
        # Review at the original source size and 1x/2x GBA size.
        review.paste(source, (4, row * 64 + 18), source)
        review.paste(wide, (170, row * 64 + 30), wide)
        twice = wide.resize((64, 16), Image.Resampling.NEAREST)
        review.paste(twice, (205, row * 64 + 26), twice)
    out_path('hud/weapon_icons.json').write_text(json.dumps(report, indent=2) + '\n')
    review.save(out_path('hud/weapon_icons_review.png'))


def draw_small(sheet, elements):
    def tile(name, fn):
        e = elements[name]
        im = Image.new('RGBA', (e['w'], e['h']), (0, 0, 0, 0))
        fn(ImageDraw.Draw(im), im)
        paste(sheet, im, e['x'], e['y'])

    def dot(colour):
        def f(d, im):
            d.rectangle([1, 1, 2, 2], fill=colour + (255,))
            d.point([(0, 1), (0, 2), (3, 1), (3, 2), (1, 0), (2, 0), (1, 3), (2, 3)], fill=tuple(int(c * 0.6) for c in colour) + (255,))
        return f
    tile('blip_friend', dot(YELLOW))
    tile('blip_enemy', dot(RED))
    tile('blip_pickup', dot(LIGHT))

    def arrow(d, im):
        d.polygon([(1, 3), (2, 0), (3, 3)], fill=WHITE + (255,))
        d.point([(1, 3), (3, 3)], fill=WHITE + (255,))
    tile('tracker_player', arrow)

    def cursor(d, im):
        d.polygon([(1, 1), (6, 4), (1, 7)], fill=CYAN + (255,))
        d.line([(1, 1), (1, 7)], fill=WHITE + (255,))
    tile('menu_cursor', cursor)

    def hit(d, im):
        for (x0, y0, x1, y1) in ((0, 0, 2, 2), (7, 0, 5, 2), (0, 7, 2, 5), (7, 7, 5, 5)):
            d.line([(x0, y0), (x1, y1)], fill=WHITE + (255,))
    tile('hit_marker', hit)

    def medal(d, im):
        d.polygon([(4, 0), (5, 3), (8, 3), (6, 5), (7, 8), (4, 6), (1, 8), (2, 5), (0, 3), (3, 3)], fill=YELLOW + (255,))
        d.point([(4, 3), (3, 4), (4, 4)], fill=WHITE + (255,))
    tile('score_medal', medal)

    def bolt(d, im):
        d.polygon([(5, 0), (2, 4), (4, 4), (2, 8), (6, 3), (4, 3)], fill=CYAN + (255,))
        d.point([(4, 1), (3, 5)], fill=WHITE + (255,))
    tile('shield_bolt', bolt)


def draw_chevron(cache, sheet, elements):
    # The source damage arrow (hud_damage_arrows, 165x29) collapses to a line at 8x8,
    # so the chevron is drawn in its red instead.
    tile = Image.new('RGBA', (8, 8), (0, 0, 0, 0))
    d = ImageDraw.Draw(tile)
    d.line([(0, 6), (3, 1), (4, 1), (7, 6)], fill=RED + (255,))
    d.line([(1, 6), (3, 3), (4, 3), (6, 6)], fill=RED + (255,))
    d.point([(3, 1), (4, 1)], fill=WHITE + (255,))
    e = elements['damage_chevron']
    paste(sheet, tile, e['x'], e['y'])


def draw_tracker(cache, sheet, elements):
    wb = cache.tag('bitm', 'ui\\hud\\bitmaps\\combined\\hud_weapon_backgrounds')
    ub = cache.tag('bitm', 'ui\\hud\\bitmaps\\combined\\hud_unit_backgrounds')
    back = cache.image(wb, 4).convert('RGBA')   # 64x64 disc
    fore = cache.image(ub, 7).convert('RGBA')   # 64x64 view cone / ring
    size = 32
    disc = pixel.box_resize(back, (size, size))
    out = Image.new('RGBA', (size, size), (0, 0, 0, 0))
    dp, op = disc.load(), out.load()
    cx = cy = size / 2 - 0.5
    R = size / 2
    RING = (24, 64, 112)
    SWEEP = (14, 34, 64)
    for y in range(size):
        for x in range(size):
            if dp[x, y][3] == 255:
                dx, dy = x - cx, y - cy
                d = math.sqrt(dx * dx + dy * dy)
                col = NAVY
                # faint sweep wedge (upper-right, 40 degrees)
                ang = math.degrees(math.atan2(-dy, dx))
                if 20 <= ang <= 60 and d < R - 1.5:
                    col = SWEEP
                # concentric ring at half radius, thin crosshair-like centre mark
                if abs(d - R * 0.5) < 0.6:
                    col = RING
                if (abs(dx) < 0.6 and abs(dy) <= 2) or (abs(dy) < 0.6 and abs(dx) <= 2):
                    col = RING
                op[x, y] = col + (255,)
    # rim: opaque pixels bordering transparency
    rim = out.copy()
    rp = rim.load()
    for y in range(size):
        for x in range(size):
            if op[x, y][3]:
                for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                    xx, yy = x + dx, y + dy
                    if not (0 <= xx < size and 0 <= yy < size) or op[xx, yy][3] == 0:
                        rp[x, y] = CYAN + (255,)
                        break
    e = elements['motion_tracker']
    paste(sheet, rim, e['x'], e['y'])


def reticle_source(cache, asset):
    """(sprite image, default colour) for the weapon's aim crosshair from its wphi tag."""
    t = cache.tag('wphi', WPHI[asset])
    hf = cache.fields('WeaponHUDInterface')
    ef = cache.fields('WeaponHUDInterfaceCrosshair')
    of = cache.fields('WeaponHUDInterfaceCrosshairOverlay')
    for el in cache.block(t.address + hf['crosshairs'], 'WeaponHUDInterfaceCrosshair', 64):
        ctype = struct.unpack('<h', cache.read(el + ef['crosshair type'], 2))[0]
        if ctype != 0:
            continue
        bm = cache.dependency(el + ef['crosshair bitmap'])
        if bm is None or 'reticle' not in bm.name:
            continue
        for ov in cache.block(el + ef['crosshair overlays'], 'WeaponHUDInterfaceCrosshairOverlay', 64):
            seq = struct.unpack('<h', cache.read(ov + of['sequence index'], 2))[0]
            colour = argb(struct.unpack('<I', cache.read(ov + of['default color'], 4))[0])
            flags = struct.unpack('<I', cache.read(ov + of['flags'], 4))[0]
            label = '%s#%d' % (bm.name.split('\\')[-1], seq)
            if flags & 2:   # 'not a sprite': whole bitmap
                return cache.image(bm, seq), colour, label
            return cache.sprites(bm, seq)[0][0], colour, label
    raise KeyError('no aim reticle for ' + asset)


def draw_reticles(cache, sheet, elements):
    used = {}
    for asset, stem in WEAPONS:
        src, colour, used[asset] = reticle_source(weapon_cache(stem), asset)
        # the source colour is the HUD blue (0x2896ff); lift towards the cyan the engine palette uses
        col = tuple(int(colour[i] * 0.55 + CYAN[i] * 0.45) for i in range(3))
        im = maxpool_fit(src, 16, 16, threshold=0.45, colour=col, use_lum=True)
        hit = maxpool_fit(src, 16, 16, threshold=0.45, colour=RED, use_lum=True)
        # centre dot so the aim point stays visible after the reduction
        for tile, c in ((im, WHITE), (hit, WHITE)):
            p = tile.load()
            if p[7, 7][3] == 0 and p[8, 8][3] == 0:
                p[7, 7] = c + (255,)
        e = elements['reticle_' + asset]
        paste(sheet, im, e['x'], e['y'])
        e = elements['reticle_' + asset + '_hit']
        paste(sheet, hit, e['x'], e['y'])
    return used


def main():
    spec = json.loads(SPEC_JSON.read_text())
    elements = dict(spec['elements'])
    elements.update(EXTRA_ELEMENTS)
    cache = weapon_cache('pistol')   # beavercreek
    sheet = Image.new('RGBA', SHEET, (0, 0, 0, 0))
    with Timer('hud digits'):
        draw_digits(cache, sheet, elements)
    with Timer('hud meters'):
        meter_pieces(cache, 1, BLUE, (16, 40, 72), ('shield_left', 'shield_full', 'shield_empty', 'shield_right'), sheet, elements)
        health_pieces(sheet, elements, LIGHT, (40, 50, 64))
        overcharge_pieces(cache, sheet, elements)
        shield_colors_json(cache)
    with Timer('hud grenades/icons'):
        draw_grenades(cache, sheet, elements)
        draw_weapon_icons(cache, sheet, elements)
        draw_kill_icons(sheet, elements)
        draw_small(sheet, elements)
        draw_chevron(cache, sheet, elements)
    with Timer('hud tracker/reticles'):
        draw_tracker(cache, sheet, elements)
        reticles = draw_reticles(cache, sheet, elements)
    (q,), pal = pixel.quantise([sheet], 15, reserved=RESERVED)
    pixel.save(q, out_path('hud/hud.png'))
    used = sorted(pixel.opaque_colours(q))
    out = dict(image=spec['image'], tile=spec['tile'], palette=['#%02X%02X%02X' % c for c in used], elements=elements)
    out_path('hud/hud.json').write_text(json.dumps(out, indent=2) + '\n')
    return dict(colours=len(used), reticles=reticles)


if __name__ == '__main__':
    print(main())
