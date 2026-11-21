"""Contact sheet and a 240x160 in-game mock of the baked assets.

Writes assets-local/baked/preview/contact_sheet.png (every baked sheet at 2x
with labels) and preview/ingame_mock.png (menu_bg-free: a Battle Creek-ish sky
and ground gradient, the soldier at world scale doubled, pickups, HUD meters,
reticle, motion tracker, ammo digits and the pistol viewmodel bottom-right).

Run:  python -B tools/bake/preview.py
"""
import json
import sys
from pathlib import Path

from PIL import Image, ImageDraw

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from common import OUT, WEAPONS  # noqa: E402

ROOT = HERE.parents[1]
PREVIEW = OUT / 'preview'


def load(rel):
    """Baked file if present, else the art/ fallback the cooker would use."""
    for base in (OUT, ROOT / 'art'):
        p = base / rel
        if p.is_file():
            return Image.open(p).convert('RGBA'), base is OUT
    return None, False


def font():
    im, _ = load('menu/font8.png')
    return im


def text(dst, fnt, x, y, s, colour=(255, 255, 255)):
    if fnt is None:
        ImageDraw.Draw(dst).text((x, y), s, fill=colour + (255,))
        return
    for i, ch in enumerate(s):
        code = ord(ch)
        if not 32 <= code < 128:
            continue
        cell = fnt.crop(((code - 32) % 16 * 8, (code - 32) // 16 * 8, (code - 32) % 16 * 8 + 8, (code - 32) // 16 * 8 + 8))
        if colour != (255, 255, 255):
            px = cell.load()
            for yy in range(8):
                for xx in range(8):
                    if px[xx, yy][3]:
                        px[xx, yy] = colour + (255,)
        dst.alpha_composite(cell, (x + i * 8, y))


def scale(im, k):
    return im.resize((im.width * k, im.height * k), Image.Resampling.NEAREST)


def world_strip():
    """One 64x64 cell per distinct world material texture (textures tiled to fill the cell)."""
    wj = OUT / 'world/materials.json'
    if not wj.is_file():
        return None
    mats = json.loads(wj.read_text())['materials']
    seen = []
    for m in mats:
        if m['texture'] not in [s['texture'] for s in seen] and m['shader'] not in [s['shader'] for s in seen]:
            seen.append(m)
    cols = min(len(seen), 9)
    rows = (len(seen) + cols - 1) // cols
    strip = Image.new('RGBA', (cols * 66, rows * 66), (0, 0, 0, 0))
    for i, m in enumerate(seen):
        p = OUT / 'world' / m['texture']
        if not p.is_file():
            continue
        im = Image.open(p).convert('RGBA')
        cell = Image.new('RGBA', (64, 64), (0, 0, 0, 0))
        for y in range(0, 64, im.height):
            for x in range(0, 64, im.width):
                cell.alpha_composite(im, (x, y))
        strip.alpha_composite(cell, ((i % cols) * 66, (i // cols) * 66))
    return strip


def contact_sheet():
    fnt = font()
    items = [('sky/beavercreek_sky.png', 1), ('menu/title_bg.png', 1), ('menu/menu_bg.png', 1),
             ('menu/main_anim_00.png', 1), ('menu/main_anim_08.png', 1),
             ('menu/map_battle_creek.png', 2), ('menu/font8.png', 2), ('hud/hud.png', 3),
             ('sprites/pickups.png', 2), ('sprites/powerups.png', 3), ('sprites/powerups_glow.png', 2),
             ('sprites/effects.png', 3), ('sprites/effects2.png', 3)]
    for asset, _ in WEAPONS:
        items.append(('sprites/soldier_%s.png' % asset, 1))
    for asset, _ in WEAPONS:
        items.append(('weapons/%s.png' % asset, 1))
        items.append(('weapons/%s_fire.png' % asset, 1))
    items.append(('weapons/plasma_pistol_charge.png', 1))
    items += [('sprites/flame.png', 1), ('weapons/assault_rifle_flash_star_0.png', 1), ('weapons/assault_rifle_melee_1.png', 1), ('sprites/powerfx.png', 1), ('sprites/impacts.png', 1), ('sprites/supercombine.png', 2), ('sprites/decals.png', 2), ('sprites/streaks.png', 2), ('world/mat_63_f0.png', 2), ('world/mat_63_f2.png', 2), ('hud/font_small.png', 3), ('weapons/plasma_rifle_meter.png', 1), ('weapons/plasma_pistol_meter.png', 1),
              ('weapons/assault_rifle_digits.png', 4), ('weapons/assault_rifle_arrow.png', 4)]
    tiles = []
    for rel, k in items:
        im, baked = load(rel)
        if im is None:
            continue
        if rel.startswith('sprites/soldier_'):
            # Representative source cycles, without making a 3,072px-tall
            # contact sheet for every weapon.
            summary = Image.new('RGBA', (6 * 96, 96), (0,0,0,0))
            for column,row in enumerate((0,5,11,16,20,29)):
                summary.paste(im.crop((7*96,row*96,8*96,(row+1)*96)),(column*96,0))
            im = summary
        tiles.append((rel + ('' if baked else '  [art/ fallback]'), scale(im, k)))
    strip = world_strip()
    if strip:
        tiles.append(('world/mat_NN.png (distinct shaders, 64 px cells)', strip))
    W = 1240
    x = y = 8
    rowh = 0
    placed = []
    for label, im in tiles:
        if x + im.width + 8 > W and x > 8:
            x = 8
            y += rowh + 20
            rowh = 0
        placed.append((label, im, x, y))
        x += im.width + 12
        rowh = max(rowh, im.height)
    H = y + rowh + 24
    sheet = Image.new('RGBA', (W, H), (52, 56, 60, 255))
    d = ImageDraw.Draw(sheet)
    for label, im, px, py in placed:
        d.rectangle([px - 1, py - 1, px + im.width, py + im.height], outline=(90, 96, 100, 255))
        # checker under transparent art
        for yy in range(py, py + im.height, 8):
            for xx in range(px, px + im.width, 8):
                if ((xx - px) // 8 + (yy - py) // 8) & 1:
                    d.rectangle([xx, yy, min(xx + 7, px + im.width - 1), min(yy + 7, py + im.height - 1)], fill=(64, 68, 72, 255))
        sheet.alpha_composite(im, (px, py))
        text(sheet, fnt, px, py + im.height + 2, label[:48], (200, 210, 220))
    PREVIEW.mkdir(parents=True, exist_ok=True)
    sheet.save(PREVIEW / 'contact_sheet.png')
    return PREVIEW / 'contact_sheet.png'


def ingame_mock():
    fnt = font()
    screen = Image.new('RGBA', (240, 160), (0, 0, 0, 255))
    d = ImageDraw.Draw(screen)
    # Battle Creek-ish backdrop: sky gradient, cliff band, grass and creek
    for y in range(160):
        if y < 70:
            t = y / 70
            d.line([(0, y), (240, y)], fill=(int(110 + 50 * t), int(150 + 40 * t), int(205 + 20 * t), 255))
        elif y < 100:
            t = (y - 70) / 30
            d.line([(0, y), (240, y)], fill=(int(120 - 30 * t), int(100 - 20 * t), int(70 - 10 * t), 255))
        else:
            t = (y - 100) / 60
            d.line([(0, y), (240, y)], fill=(int(70 - 20 * t), int(110 - 30 * t), int(45 - 10 * t), 255))
    sky, _ = load('sky/beavercreek_sky.png')
    if sky:
        # baked panorama slice (yaw ~ 100 deg, where the ring stands) with the horizon on row 80
        x0 = 160
        strip = Image.new('RGBA', (240, 120))
        strip.paste(sky.crop((x0, 0, min(616, x0 + 240), 120)), (0, 0))
        if x0 + 240 > 616:
            strip.paste(sky.crop((0, 0, x0 + 240 - 616, 120)), (616 - x0, 0))
        screen.alpha_composite(strip.crop((0, 0, 240, 100)), (0, 0))
    d.polygon([(0, 70), (60, 40), (120, 62), (180, 36), (240, 66), (240, 100), (0, 100)], fill=(104, 86, 62, 255))
    d.rectangle([0, 130, 240, 140], fill=(70, 120, 160, 255))
    # World sprites drawn at screen resolution: the soldier at ~3 m (one 32x48 cell, ~42 px
    # tall as the user's reference asks) and at ~8 m (cell at 3/8 scale), pickups and effects.
    soldier, _ = load('sprites/soldier_assault_rifle.png')
    pickups, _ = load('sprites/pickups.png')
    effects, _ = load('sprites/effects.png')
    effects2, _ = load('sprites/effects2.png')
    glow, _ = load('sprites/powerups_glow.png')
    if soldier:
        def cell(col, row):
            return soldier.crop((col * 32, row * 48, col * 32 + 32, row * 48 + 48))
        near = cell(1, 5)                         # 3 m, facing-ish camera, firing
        screen.alpha_composite(near, (92, 70))
        mid = cell(3, 2).resize((20, 30), Image.Resampling.NEAREST)   # ~5 m, walking
        screen.alpha_composite(mid, (160, 78))
        far = cell(6, 0).resize((12, 18), Image.Resampling.NEAREST)   # ~8 m, idle
        screen.alpha_composite(far, (48, 84))
    if pickups:
        screen.alpha_composite(pickups.crop((32, 0, 64, 24)), (30, 118))   # assault rifle pickup
        screen.alpha_composite(pickups.crop((128, 0, 160, 24)).resize((16, 12), Image.Resampling.NEAREST), (200, 104))
    if glow:
        screen.alpha_composite(glow.crop((48, 0, 72, 24)).resize((16, 16), Image.Resampling.NEAREST), (180, 100))
    if effects:
        screen.alpha_composite(effects.crop((48, 0, 64, 16)).resize((24, 24), Image.Resampling.NEAREST), (120, 60))
    if effects2:
        screen.alpha_composite(effects2.crop((0, 0, 16, 16)), (140, 90))   # plasma pistol bolt
    # HUD
    hud, _ = load('hud/hud.png')
    hj = OUT / 'hud/hud.json'
    if not hj.is_file():
        hj = ROOT / 'art/hud/hud.json'
    if hud and hj.is_file():
        el = json.loads(hj.read_text())['elements']

        def part(name):
            r = el[name]
            return hud.crop((r['x'], r['y'], r['x'] + r['w'], r['y'] + r['h']))
        # shield + health top-right
        x = 150
        screen.alpha_composite(part('shield_left'), (x, 4)); x += 8
        for i in range(8):
            screen.alpha_composite(part('shield_full' if i < 6 else 'shield_empty'), (x, 4)); x += 8
        screen.alpha_composite(part('shield_right'), (x, 4))
        x = 166
        screen.alpha_composite(part('health_left'), (x, 12)); x += 8
        for i in range(6):
            screen.alpha_composite(part('health_full'), (x, 12)); x += 8
        screen.alpha_composite(part('health_right'), (x, 12))
        # motion tracker bottom-left
        screen.alpha_composite(part('motion_tracker'), (4, 124))
        screen.alpha_composite(part('tracker_player'), (18, 138))
        screen.alpha_composite(part('blip_enemy'), (24, 131))
        screen.alpha_composite(part('blip_friend'), (11, 144))
        # ammo counter + grenades top-left
        for i, ch in enumerate('32'):
            screen.alpha_composite(part('digit_' + ch), (6 + i * 8, 4))
        screen.alpha_composite(part('digit_slash'), (22, 4))
        for i, ch in enumerate('120'):
            screen.alpha_composite(part('digit_' + ch), (30 + i * 8, 4))
        screen.alpha_composite(part('icon_assault_rifle'), (6, 13))
        screen.alpha_composite(part('grenade_frag'), (6, 23))
        screen.alpha_composite(part('digit_2'), (14, 23))
        screen.alpha_composite(part('grenade_plasma'), (26, 23))
        screen.alpha_composite(part('digit_1'), (34, 23))
        screen.alpha_composite(part('reticle_assault_rifle'), (112, 72))
    # first-person assault rifle at the game's true framing (full-screen 240x160 sheet)
    # flash layer (star variant) under the gun, then the recoil frame: how the engine layers them
    flash, _ = load('weapons/assault_rifle_flash_star_1.png')
    if flash:
        screen.alpha_composite(flash, (0, 0))
    vm, _ = load('weapons/assault_rifle_fire.png')
    if vm is None:
        vm, _ = load('weapons/assault_rifle.png')
    if vm:
        screen.alpha_composite(vm if vm.size == (240, 160) else vm.resize((240, 160)), (0, 0))
    text(screen, fnt, 4, 150, 'SLAYER 7-5', (120, 220, 255))
    PREVIEW.mkdir(parents=True, exist_ok=True)
    screen.save(PREVIEW / 'ingame_mock.png')
    return PREVIEW / 'ingame_mock.png'


def meter_mock():
    """Plasma rifle viewmodel with its heat meter simulated at 0 / 50 / 100 %."""
    base, _ = load('weapons/plasma_rifle.png')
    bands_p = OUT / 'weapons/plasma_rifle_meter.png'
    meta_p = OUT / 'weapons/plasma_rifle_meter.json'
    if base is None or not bands_p.is_file() or not meta_p.is_file():
        return None
    bands = Image.open(bands_p).convert('RGBA')
    meta = json.loads(meta_p.read_text())
    sheet = Image.new('RGBA', (240 * 3 + 8, 160), (52, 56, 60, 255))
    for i, level in enumerate((0.0, 0.5, 1.0)):
        im = base.copy(); px = im.load(); bp = bands.load()
        fill = 1.0 - level if meta.get('inverted') else level
        for y in range(im.height):
            for x in range(im.width):
                b = bp[x, y][0]
                if not b:
                    continue
                if fill >= b / 4.0 - 1e-6:
                    t = (b - 0.5) / 4.0
                    c = tuple(min(255, int((meta['min'][k] + (meta['max'][k] - meta['min'][k]) * t) * meta['tint'][k] / 255 * 1.1)) for k in range(3))
                    px[x, y] = c + (255,)
                else:
                    px[x, y] = tuple(meta['empty']) + (255,)
        sheet.alpha_composite(im, (i * 244, 0))
    PREVIEW.mkdir(parents=True, exist_ok=True)
    sheet.save(PREVIEW / 'meter_mock.png')
    return PREVIEW / 'meter_mock.png'


def needler_mock():
    """Needler at 20 / 15 / 10 / 5 / 0 rounds (crystals retract with the magazine)."""
    tiles = []
    for n in (20, 15, 10, 5, 0):
        im, _ = load('weapons/needler_%d.png' % n)
        if im is None:
            return None
        tiles.append(im.crop((120, 50, 240, 160)))
    sheet = Image.new('RGBA', (120 * 5 + 16, 110), (52, 56, 60, 255))
    for i, t in enumerate(tiles):
        sheet.alpha_composite(t, (i * 124, 0))
    PREVIEW.mkdir(parents=True, exist_ok=True)
    sheet.save(PREVIEW / 'needler_ammo_mock.png')
    return PREVIEW / 'needler_ammo_mock.png'


def small_text(dst, x, y, s, colour=(255, 255, 255)):
    """Draw with hud/font_small (proportional 5 px font); returns the end x."""
    fnt, _ = load('hud/font_small.png')
    fj = OUT / 'hud/font_small.json'
    if fnt is None or not fj.is_file():
        return x
    meta = json.loads(fj.read_text())
    for ch in s.upper():
        g = meta['glyphs'].get(ch)
        if g is None:
            x += meta.get('space_advance', 2)
            continue
        if g['w']:
            cell = fnt.crop((g['x'], 0, g['x'] + g['w'], fnt.height))
            if colour != (255, 255, 255):
                px = cell.load()
                for yy in range(cell.height):
                    for xx in range(cell.width):
                        if px[xx, yy][3]:
                            px[xx, yy] = colour + (255,)
            dst.alpha_composite(cell, (x, y))
        x += g['advance']
    return x


def killfeed_mock():
    """MCC-style kill-feed lines ('PLAYER [AR] BOT 2') with the small font and kill icons, 1x and 3x."""
    hud, _ = load('hud/hud.png')
    hj = OUT / 'hud/hud.json'
    if hud is None or not hj.is_file() or not (OUT / 'hud/font_small.png').is_file():
        return None
    el = json.loads(hj.read_text())['elements']

    def part(name):
        r = el[name]
        return hud.crop((r['x'], r['y'], r['x'] + r['w'], r['y'] + r['h']))
    bg, _ = load('sky/beavercreek_sky.png')
    panel = Image.new('RGBA', (240, 48), (40, 60, 90, 255))
    if bg:
        panel.alpha_composite(bg.crop((100, 20, 340, 68)))
    lines = [('PLAYER', 'icon_assault_rifle', 'BOT 2'), ('BOT 1', 'kill_headshot', 'PLAYER'), ('BOT 3', 'kill_plasma_stick', 'BOT 1'), ('PLAYER', 'kill_melee', 'BOT 3')]
    blue, red = (120, 200, 255), (255, 120, 110)
    y = 4
    for left, icon, right in lines:
        x = 6
        x = small_text(panel, x, y, left, blue if left == 'PLAYER' else red) + 3
        if icon in el:
            panel.alpha_composite(part(icon), (x, y - 1))
            x += 16 + 3
        small_text(panel, x, y, right, blue if right == 'PLAYER' else red)
        y += 9
    small_text(panel, 150, 4, 'SLAYER 25/50', (255, 255, 255))
    small_text(panel, 150, 13, 'TIME 4:32 - 3RD', (190, 210, 230))
    sheet = Image.new('RGBA', (240 * 3, 48 + 48 * 3 + 8), (52, 56, 60, 255))
    sheet.alpha_composite(panel, (0, 0))
    sheet.alpha_composite(panel.resize((720, 144), Image.Resampling.NEAREST), (0, 56))
    PREVIEW.mkdir(parents=True, exist_ok=True)
    sheet.save(PREVIEW / 'killfeed_mock.png')
    return PREVIEW / 'killfeed_mock.png'


def menu_mock():
    """Main menu frame with layout.json text placement, to eyeball the layout."""
    fnt = font()
    bg, baked = load('menu/main_anim_00.png')
    lay = OUT / 'menu/layout.json'
    if bg is None or not lay.is_file():
        return None
    d = json.loads(lay.read_text())
    screen = bg.copy()
    items = d['items']
    hl = d.get('highlight')
    labels = ['CAMPAIGN', 'MULTIPLAYER', 'SETTINGS', 'CREDITS']
    for i in range(items.get('count', 4)):
        y = items['y'] + i * items['row_height']
        if i == 1 and hl:
            ImageDraw.Draw(screen).rectangle([hl['x'], y - 1, hl['x'] + hl['w'], y + hl['h'] - 2], fill=tuple(hl['color']) + (255,))
        colour = tuple(d['colors']['selected' if i == 1 else 'text'])
        text(screen, fnt, items['x'], y, labels[i % len(labels)], colour)
    PREVIEW.mkdir(parents=True, exist_ok=True)
    screen.save(PREVIEW / 'menu_mock.png')
    return PREVIEW / 'menu_mock.png'


def main():
    out = [contact_sheet(), ingame_mock(), menu_mock(), meter_mock(), needler_mock(), killfeed_mock()]
    for p in out:
        if p:
            print('wrote', p)


if __name__ == '__main__':
    main()
