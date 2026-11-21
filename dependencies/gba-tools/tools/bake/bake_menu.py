"""Menu art from the owned ui.map: animated main-menu background (ring over
space), title/menu backgrounds, 8x8 menu font from the source small_ui font,
Battle Creek map card and the original menu layout as JSON.

Scene: the ui scenario's camera 0 (origin, zero orientation, 70 degree vertical
FOV) looking at the halo ring scenery placed at (12.3,-1.8,15.5), yaw -24 /
roll -10 degrees, inside the ui sky model (space backdrop +
additive stars/galaxy + planet billboards). Sixteen frames drift the camera
and turn the ring slowly; the engine ping-pongs them.
"""
import json
import math
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from PIL import Image, ImageFilter  # noqa: E402

import halo, raster, pixel, materials  # noqa: E402
from common import out_path, write_json, Timer  # noqa: E402

SCREEN = (240, 160)
SS = 2
FRAMES = 16
FOV = math.radians(70)
RING_POS = (12.3, -1.8, 15.5)
RING_YAW, RING_PITCH, RING_ROLL = math.radians(-24.0), 0.0, math.radians(-10.0)
CAM_YAW_TOTAL = math.radians(2.0)
CAM_PITCH_TOTAL = math.radians(0.6)
RING_SPIN_TOTAL = math.radians(3.0)

# The source draws the ring essentially unlit (its texture already carries the shading),
# so the rig is mostly ambient with a gentle key from the camera's upper left.
RIG = raster.Rig(key=raster.Light((-0.6, 0.45, 0.65), (0.62, 0.60, 0.52)),
                 fill=raster.Light((0.4, -0.6, -0.3), (0.10, 0.12, 0.18)),
                 rim=raster.Light((0.7, -0.2, 0.5), (0.18, 0.22, 0.32)),
                 ambient=(0.80, 0.80, 0.76), spec_power=10.0, spec=0.08, wrap=0.3)


# ------------------------------------------------------------------ scene
def _map_texture(cache, tag, index, target):
    kind = 'ShaderTransparentChicago' if tag.group_name == 'schi' else 'ShaderTransparentGeneric'
    mf = cache.fields(kind + 'Map')
    rows = cache.block(tag.address + cache.fields(kind)['maps'], kind + 'Map', 16)
    if index >= len(rows):
        return None
    bitmap = cache.dependency(rows[index] + mf['map'])
    us, vs = struct.unpack('<2f', cache.read(rows[index] + mf['map u scale'], 8))
    return materials.Texture(cache.image(bitmap, target=target)), (us or 1.0, vs or 1.0)


def sky_material(cache, tag):
    """Sky shaders: the backdrop ('space' third map) draws opaque; stars/galaxy add."""
    m = materials.read_material(cache, tag, target=512)
    m['lit'] = False
    m['alpha_test'] = 0.0
    short = tag.name.split('\\')[-1]
    if short == 'space':
        tex = _map_texture(cache, tag, 2, 512)
        if tex:
            m['texture'], m['scale'] = tex
        m['blend'] = None
        m['sky_layers'] = [_map_texture(cache, tag, 1, 512)]   # stars, additive
    elif short == 'galaxy':
        m['blend'] = 'add'
    else:  # planet billboards (threshold / basis): plain alpha-tested quads
        m['blend'] = None
        m['alpha_test'] = 0.4
        m['two_sided'] = True
    return m


def ring_material(cache, tag):
    m = materials.read_material(cache, tag, target=512)
    if tag.group_name != 'soso':
        # inner ring shadow (chicago multiply): skip it, our lighting shades the ring
        m['skip'] = True
    else:
        m['spec'] = 0.3
        m.pop('reflect', None)
    return m


def rotate_parts(parts, basis, offset=(0, 0, 0), spin=0.0):
    """Place model parts: optional spin about the local y (ring) axis, then basis rows (forward,left,up) + offset."""
    f, l, u = basis
    cs, sn = math.cos(spin), math.sin(spin)
    out = []
    for p in parts:
        verts = []
        for v in p['vertices']:
            x, y, z = v[0], v[1], v[2]
            nx, ny, nz = v[3], v[4], v[5]
            if spin:
                x, z = x * cs + z * sn, -x * sn + z * cs
                nx, nz = nx * cs + nz * sn, -nx * sn + nz * cs
            wx = x * f[0] + y * l[0] + z * u[0] + offset[0]
            wy = x * f[1] + y * l[1] + z * u[1] + offset[1]
            wz = x * f[2] + y * l[2] + z * u[2] + offset[2]
            wnx = nx * f[0] + ny * l[0] + nz * u[0]
            wny = nx * f[1] + ny * l[1] + nz * u[1]
            wnz = nx * f[2] + ny * l[2] + nz * u[2]
            verts.append((wx, wy, wz, wnx, wny, wnz) + tuple(v[6:]))
        out.append(dict(p, vertices=verts))
    return out


class Scene:
    def __init__(self, cache):
        self.cache = cache
        self.sky = cache.model('sky\\sky_ui\\sky_ui', material_reader=sky_material)
        ring = cache.model('scenery\\halo\\halo', material_reader=ring_material)
        self.ring = [p for p in ring if not p['material'].get('skip')]

    def render(self, t, size=(SCREEN[0] * SS, SCREEN[1] * SS)):
        """t in 0..1 across the animation."""
        cam_basis = raster.basis_from_angles(yaw=(t - 0.5) * CAM_YAW_TOTAL, pitch=(t - 0.5) * CAM_PITCH_TOTAL)
        cam = raster.Camera((0.0, 0.0, 0.0), cam_basis, FOV, size)
        frame = raster.Frame(*size)
        n = size[0] * size[1]

        def clear_depth():
            frame.z = [math.inf] * n
        # 1. opaque backdrop and planets, 2. additive stars + galaxy (depth cleared so the
        # far galaxy quad is not rejected by the backdrop sphere), 3. the ring in front.
        opaque = [p for p in self.sky if p['material'].get('blend') is None]
        additive = [p for p in self.sky if p['material'].get('blend') == 'add']
        raster.render(opaque, cam, RIG, frame=frame, cull=None, lit=False)
        clear_depth()
        for i in range(n):
            frame.a[i] = 1.0
        star_parts = []
        for p in self.sky:
            for layer in p['material'].get('sky_layers', []):
                if layer:
                    m = dict(p['material'], texture=layer[0], scale=layer[1], blend='add', sky_layers=[])
                    star_parts.append(dict(p, material=m))
        raster.render(star_parts + additive, cam, RIG, frame=frame, cull=None, lit=False)
        clear_depth()
        basis = raster.basis_from_angles(RING_YAW, RING_PITCH, RING_ROLL)
        ring = rotate_parts(self.ring, basis, RING_POS, spin=(t - 0.5) * RING_SPIN_TOTAL)
        raster.render(ring, cam, RIG, frame=frame, cull=None)
        return frame


def frame_to_image(frame, factor=SS):
    im, _ = pixel.downsample(frame, factor, threshold=0.0)
    # transparent (uncovered) pixels become deep space
    px = im.load()
    for y in range(im.height):
        for x in range(im.width):
            if px[x, y][3] == 0:
                px[x, y] = (4, 4, 10, 255)
    return im


def grade_space(im):
    """Colour grade: deep blue-black space, cool ring, saturated galaxy."""
    px = im.load()
    for y in range(im.height):
        for x in range(im.width):
            r, g, b, a = px[x, y]
            l = 0.3 * r + 0.59 * g + 0.11 * b
            sat = 1.25 if l < 110 else 1.05
            r = l + (r - l) * sat
            g = l + (g - l) * sat
            b = l + (b - l) * sat
            # lift shadows toward blue, gentle contrast
            r = r * 1.02 - 2
            g = g * 1.0
            b = b * 1.04 + 4
            px[x, y] = (int(min(255, max(0, r))), int(min(255, max(0, g))), int(min(255, max(0, b))), 255)
    return im


# ------------------------------------------------------------------ text
class SourceFont:
    def __init__(self, cache, name='ui\\small_ui'):
        data = cache.font_glyphs(cache.tag('font', name))
        self.glyphs = data['glyphs']
        self.ascent = data['ascent']
        self.descent = data['descent']

    def render(self, text, scale=1.0, color=(255, 255, 255), spacing=0):
        """RGBA image of text drawn from the source alpha glyphs (scaled by `scale`)."""
        pen = 0
        pieces = []
        for ch in text:
            g = self.glyphs.get(ord(ch))
            if g is None:
                pen += int(6 * scale)
                continue
            im, adv, ox, oy = g
            pieces.append((pen, im, ox, oy))
            pen += adv + spacing
        h = self.ascent + self.descent + 2
        canvas = Image.new('L', (max(1, pen + 2), h), 0)
        for pen_x, im, ox, oy in pieces:
            canvas.paste(im, (pen_x + ox, self.ascent - oy), im)
        if scale != 1.0:
            canvas = canvas.resize((max(1, int(canvas.width * scale)), max(1, int(canvas.height * scale))), Image.Resampling.BOX)
        out = Image.new('RGBA', canvas.size, tuple(color) + (0,))
        out.putalpha(canvas)
        return out


def composite_opaque(base, overlay, pos, threshold=96):
    """Alpha-composite then force full alpha (contract: no partial alpha)."""
    layer = Image.new('RGBA', base.size, (0, 0, 0, 0))
    layer.paste(overlay, pos, overlay)
    out = Image.alpha_composite(base, layer)
    return out.convert('RGB').convert('RGBA')


def shadow_text(base, text_im, pos):
    a = text_im.split()[3]
    hm = Image.new('L', (text_im.width + 4, text_im.height + 4), 0)
    hm.paste(a, (2, 2))
    hm = hm.filter(ImageFilter.MaxFilter(3)).filter(ImageFilter.GaussianBlur(0.9)).point(lambda v: min(255, int(v * 1.6)))
    halo = Image.new('RGBA', hm.size, (0, 2, 8, 255))
    halo.putalpha(hm)
    base = composite_opaque(base, halo, (pos[0] - 2, pos[1] - 2))
    drop = Image.new('RGBA', text_im.size, (0, 0, 0, 255))
    drop.putalpha(a)
    base = composite_opaque(base, drop, (pos[0] + 1, pos[1] + 1))
    return composite_opaque(base, text_im, pos)


def title_wordmark(cache, frame_im):
    logo = cache.image(cache.tag('bitm', 'ui\\shell\\main_menu\\halo_logo')).convert('RGBA')
    # the widget shows the bitmap 1:1 on the 640-wide screen at y=28; the wordmark sits in x 60..590, y 90..175
    logo = logo.crop((0, 0, 640, 256))
    # scale 640x480 -> 240x160 : x 0.375, y 0.3333 (keep source aspect by using 0.36 both ways)
    w = 150
    scale = w / 530.0
    crop = logo.crop((55, 85, 595, 185))
    mark = crop.resize((int(540 * scale), int(100 * scale)), Image.Resampling.BOX)
    # the logo alpha is soft; harden the outer glow a little so it survives quantisation
    a = mark.split()[3].point(lambda v: min(255, int(v * 1.35)))
    mark.putalpha(a)
    x = (SCREEN[0] - mark.width) // 2
    y = 14
    # soft dark band behind the wordmark so it reads over the bright ring surface
    band = Image.new('L', frame_im.size, 0)
    bp = band.load()
    for yy in range(frame_im.height):
        d = abs(yy - (y + mark.height // 2 + 6)) / 34.0
        v = int(max(0.0, 1.0 - d * d) * 150)
        for xx in range(frame_im.width):
            bp[xx, yy] = v
    shade = Image.new('RGBA', frame_im.size, (6, 10, 24, 0))
    shade.putalpha(band)
    out = composite_opaque(frame_im, shade, (0, 0))
    out = shadow_text(out, mark, (x, y))
    font = SourceFont(cache)
    sub = font.render('COMBAT EVOLVED', scale=1.0, color=(240, 246, 255), spacing=2)
    out = shadow_text(out, sub, ((SCREEN[0] - sub.width) // 2, y + mark.height - 1))
    gba = font.render('GBA', scale=0.5, color=(255, 255, 255))
    out = shadow_text(out, gba, (SCREEN[0] - gba.width - 6, SCREEN[1] - gba.height - 3))
    return out, dict(x=x, y=y, w=mark.width, h=mark.height)


# ------------------------------------------------------------------ font8
def bake_font8_from_source(cache):
    """8x8 ASCII font downsampled from the source small_ui glyphs (kept for reference:
    at 7 px the lowercase and thin strokes break up, so the shipped sheet is hand-drawn)."""
    font = SourceFont(cache)
    cap = font.glyphs[ord('H')][0].height
    scale = 7.0 / cap
    sheet = Image.new('RGBA', (128, 48), (0, 0, 0, 0))
    sp = sheet.load()
    for code in range(32, 128):
        g = font.glyphs.get(code)
        if g is None:
            continue
        im, adv, ox, oy = g
        box = Image.new('L', (im.width + 2, cap + 4), 0)
        box.paste(im, (0, max(0, cap - oy + 1)), im)
        small = box.resize((max(1, int(round(box.width * scale))), max(1, int(round(box.height * scale)))), Image.Resampling.BOX)
        bits = [(x, y) for y in range(small.height) for x in range(small.width) if small.getpixel((x, y)) >= 92]
        if not bits:
            continue
        x0 = min(b[0] for b in bits); y0 = min(b[1] for b in bits)
        cx, cy = ((code - 32) % 16) * 8, ((code - 32) // 16) * 8
        for x, y in bits:
            if x - x0 < 7 and y - y0 < 7:
                sp[cx + x - x0, cy + y - y0] = (255, 255, 255, 255)
    return sheet


def bake_font8():
    """Original squared 5x7 ASCII set (font8_glyphs.py) laid out 16x6 in 8x8 cells, 1-bit white."""
    from font8_glyphs import G
    sheet = Image.new('RGBA', (128, 48), (0, 0, 0, 0))
    sp = sheet.load()
    for code in range(32, 128):
        rows = G.get(chr(code))
        if not rows:
            continue
        cx, cy = ((code - 32) % 16) * 8, ((code - 32) // 16) * 8
        for y, row in enumerate(rows[:7]):
            for x, ch in enumerate(row[:7]):
                if ch == '#':
                    sp[cx + 1 + x, cy + y] = (255, 255, 255, 255)
    return sheet


def font8_preview(sheet, text, scale=4):
    w = len(text) * 8
    out = Image.new('RGBA', (w, 8), (20, 30, 50, 255))
    for i, ch in enumerate(text):
        code = ord(ch)
        if not 32 <= code < 128:
            continue
        cell = sheet.crop((((code - 32) % 16) * 8, ((code - 32) // 16) * 8, ((code - 32) % 16) * 8 + 8, ((code - 32) // 16) * 8 + 8))
        out.alpha_composite(cell, (i * 8, 0))
    return out.resize((w * scale, 8 * scale), Image.Resampling.NEAREST)


# ------------------------------------------------------------------ map card
def bake_map_card(cache, plate=0, image=None):
    """96x64, <=64 colour card from a mp_map_grafix plate (or a given plate image)."""
    im = image if image is not None else cache.image(cache.tag('bitm', 'ui\\shell\\bitmaps\\mp_map_grafix'), plate).convert('RGBA')
    # the picture occupies the left part of the 256x128 plate; find its extent
    bbox = im.convert('RGB').point(lambda v: 255 if v > 8 else 0).convert('L').getbbox()
    pic = im.crop(bbox)
    # crop to 3:2
    w, h = pic.size
    if w / h > 1.5:
        nw = int(h * 1.5)
        pic = pic.crop(((w - nw) // 2, 0, (w - nw) // 2 + nw, h))
    else:
        nh = int(w / 1.5)
        pic = pic.crop((0, (h - nh) // 2, w, (h - nh) // 2 + nh))
    small = pic.resize((96, 64), Image.Resampling.BOX).convert('RGB').convert('RGBA')
    (q,), pal = pixel.quantise([small], 64)
    return q, len(pal)


# ------------------------------------------------------------------ layout
def read_layout(cache, title_box):
    def widget(name):
        t = cache.tag('DeLa', name)
        f = cache.fields('UIWidgetDefinition')
        bounds = struct.unpack('<4h', cache.read(t.address + f['bounds'], 8))  # top, left, bottom, right
        children = []
        cf = cache.fields('ChildWidgetReference')
        for a in cache.block(t.address + f['child widgets'], 'ChildWidgetReference', 32):
            dep = cache.dependency(a + cf['widget tag'])
            ho, vo = struct.unpack('<2h', cache.read(a + cf['vertical offset'], 4))  # vertical then horizontal in layout
            children.append(dict(name=cache.string(a + cf['name']), tag=dep.name if dep else None, vertical=ho, horizontal=vo))
        color = struct.unpack('<4f', cache.read(t.address + f['text color'], 16))
        return dict(bounds=bounds, children=children, text_color=color)

    menu = widget('ui\\shell\\main_menu\\main_menu')
    lst = widget('ui\\shell\\main_menu\\main_menu_select_list')
    item = widget('ui\\shell\\main_menu\\main_menu_item_load_camp')
    sx, sy = SCREEN[0] / 640.0, SCREEN[1] / 480.0
    rows = [c for c in lst['children'] if c['tag'] and 'main_menu_item' in c['tag']]
    rows.sort(key=lambda c: c['vertical'])
    row_h = (rows[1]['vertical'] - rows[0]['vertical']) if len(rows) > 1 else 36
    item_h = item['bounds'][2] - item['bounds'][0]
    item_w = item['bounds'][3] - item['bounds'][1]
    a, r, g, b = item['text_color']
    text = [int(round(c * 255)) for c in (r, g, b)]
    logo_child = next((c for c in menu['children'] if c['tag'] and 'halo_logo' in c['tag']), None)
    layout = {
        'screen': list(SCREEN),
        'frames': FRAMES,
        'source': 'ui.map DeLa ui\\shell\\main_menu\\{main_menu,main_menu_select_list,main_menu_item_load_camp,halo_logo} scaled 640x480->240x160',
        'title': dict(title_box, source_y_640x480=logo_child['vertical'] if logo_child else 28,
                      note='wordmark crop of ui\\shell\\main_menu\\halo_logo, placed by this baker'),
        'items': {
            'x': int(round(rows[0]['horizontal'] * sx)),
            'y': int(round(rows[0]['vertical'] * sy)),
            'row_height': int(round(row_h * sy)),
            'count': len(rows),
            'align': 'left',
            'item_w': int(round(item_w * sx)),
            'item_h': int(round(item_h * sy)),
            'source_rows_640x480': [[c['horizontal'], c['vertical']] for c in rows],
        },
        'colors': {
            'text': text,
            'selected': [255, 255, 255],
            'selected_estimated': True,
            'dim': [int(c * 0.55) for c in text],
            'dim_estimated': True,
        },
        'highlight': {
            'x': int(round(rows[0]['horizontal'] * sx)) - 2,
            'y': int(round(rows[0]['vertical'] * sy)) - 1,
            'w': int(round(item_w * sx)) + 4,
            'h': int(round(item_h * sy)) + 2,
            'color': [40, 90, 170],
            'estimated': True,
            'note': 'the source lights the focused item bitmap (menu_* bitmap frame 1); colour estimated from it',
        },
    }
    return layout


# ------------------------------------------------------------------ main
def main(frames=FRAMES, quick=False):
    cache = halo.Cache('ui')
    report = {}
    with Timer('menu scene'):
        scene = Scene(cache)
    images = []
    for i in range(frames):
        with Timer('menu frame %02d' % i):
            fr = scene.render(i / max(1, frames - 1))
            images.append(grade_space(frame_to_image(fr)))
    with Timer('menu palette'):
        pal = pixel.build_palette(images, 200)
        quant = [pixel.apply_palette(im, pal) for im in images]
        for i, q in enumerate(quant):
            pixel.save(q, out_path('menu/main_anim_%02d.png' % i))
    report['anim'] = dict(frames=frames, colours=len(pal))
    with Timer('title_bg'):
        title, box = title_wordmark(cache, images[0])
        (tq,), tpal = pixel.quantise([title], 200)
        pixel.save(tq, out_path('menu/title_bg.png'))
        report['title_bg'] = len(tpal)
    with Timer('menu_bg'):
        dark = pixel.grade(images[frames // 2], gain=0.55, saturation=0.8)
        (dq,), dpal = pixel.quantise([dark], 64)
        pixel.save(dq, out_path('menu/menu_bg.png'))
        report['menu_bg'] = len(dpal)
    with Timer('font8'):
        sheet = bake_font8()
        pixel.save(sheet, out_path('menu/font8.png'))
        report['font8'] = len(pixel.opaque_colours(sheet))
    with Timer('map card'):
        card, n = bake_map_card(cache)
        pixel.save(card, out_path('menu/map_battle_creek.png'))
        report['map_battle_creek'] = n
    layout = read_layout(cache, box)
    write_json('menu/layout.json', layout)
    report['layout'] = layout['items']
    return report


if __name__ == '__main__':
    n = int(sys.argv[1]) if len(sys.argv) > 1 else FRAMES
    print(main(n))
