"""Battle Creek sky as a 360-degree cylindrical panorama (616x120, <= 40 colours).

Source: beavercreek.map scenario -> sky tag -> model `sky\\mp clear afternoon`:
the sky dome (radial 'sky clear blue' gradient), the cloud layer (cloud mask
alpha over the 'clouds puffy light' colour map), the Halo ring and the two
planets (alpha-masked plates), all used exactly as authored, centred on the
camera, unlit (the textures carry their shading). The sky tag's outdoor fog
colour fills the rows below the horizon.

Mapping: 616 px = 360 degrees (1.7111 px/deg, same vertically); column 0 looks
along +Halo-Y, yaw increases clockwise seen from above (toward +X); row 80 is
the horizon, row 0 is +46.8 degrees up, row 119 is -22.8 degrees down.
"""
import math
import re
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from PIL import Image  # noqa: E402

import halo, raster, pixel  # noqa: E402
from materials import Texture  # noqa: E402
from common import out_path, write_json, Timer  # noqa: E402

W, H = 616, 120
HORIZON = 80
PPD = W / 360.0                 # 1.7111 px per degree
SS = 2                          # panorama supersample
VIEWS = 12                      # perspective views stitched into the cylinder
VIEW_PPD = PPD * SS * 1.6       # render density of each view
COLOURS = 40
SEAM_BLEND = 4                  # columns blended either side of the wrap seam
SKY_MODEL = r'sky\mp clear afternoon\mp clear afternoon'


def sky_tag(cache):
    sc = cache.map.scenario
    skies = cache.block(sc.address + cache.fields('Scenario')['skies'], 'ScenarioSky', 8)
    return cache.dependency(skies[0], 'sky ') if skies else None


def fog_colour(cache, sky):
    if sky is None:
        return (0, 0, 0)  # No scenario sky: an enclosed map has no outdoor sky colour.
    f = cache.fields('Sky')
    rgb = struct.unpack('<3f', cache.read(sky.address + f['outdoor fog color'], 12))
    return tuple(int(round(c * 255)) for c in rgb)


def _maps(cache, tag):
    kind = 'ShaderTransparentChicago' if tag.group_name == 'schi' else 'ShaderTransparentGeneric'
    ff = cache.fields(kind)
    mf = cache.fields(kind + 'Map')
    out = []
    for a in cache.block(tag.address + ff['maps'], kind + 'Map', 16):
        b = cache.dependency(a + mf['map'])
        us, vs = struct.unpack('<2f', cache.read(a + mf['map u scale'], 8))
        out.append((b, us or 1.0, vs or 1.0))
    return out


def composed(colour_im, colour_scale, mask_im, size=512):
    """Texture whose RGB is colour_im tiled colour_scale times and alpha is mask_im's alpha."""
    col = colour_im.convert('RGBA').resize((size, size), Image.Resampling.BILINEAR)
    mask = mask_im.convert('RGBA').resize((size, size), Image.Resampling.BILINEAR).getchannel('A')
    out = Image.new('RGBA', (size, size))
    op = out.load(); cp = col.load(); mp = mask.load()
    for y in range(size):
        for x in range(size):
            sx = int(x * colour_scale) % size
            sy = int(y * colour_scale) % size
            r, g, b, _ = cp[sx, sy]
            op[x, y] = (r, g, b, mp[x, y])
    return Texture(out)


def sky_material(cache, tag):
    """Original bounded reading of the five sky shaders into one texture each."""
    m = dict(name=tag.name, group=tag.group_name, scale=(1.0, 1.0), offset=(0.0, 0.0), lit=False,
             emissive=(0.0, 0.0, 0.0), spec=0.0, blend=None, alpha_test=0.35, two_sided=True, tint=None)
    maps = _maps(cache, tag) if tag.group_name in ('schi', 'sotr') else []
    short = tag.name.split('\\')[-1]
    role = shader_role(tag.name)
    if not maps:
        # other maps' skies may use other shader kinds: the base map (senv) opaque, else grey
        base = cache.dependency(tag.address + cache.fields('ShaderEnvironment')['base map']) if tag.group_name == 'senv' else None
        im = cache.image(base, target=256).convert('RGBA') if base else Image.new('RGBA', (8, 8), (128, 128, 128, 255))
        im.putalpha(255)
        m['texture'] = Texture(im)
        m['alpha_test'] = 0.0
    elif role in ('sky', 'space'):
        # dome: the gradient map is the last Chicago stage (stars/twinkle are night detail)
        grad = cache.image(maps[-1][0], target=256).convert('RGBA')
        grad.putalpha(255)
        m['texture'] = Texture(grad)
        m['alpha_test'] = 0.0
        if role == 'space':
            m['scale'] = maps[-1][1:]
    elif role == 'clouds' and len(maps) >= 2:
        mask, _, _ = maps[0]
        colour, us, _ = maps[1]
        m['texture'] = composed(cache.image(colour, target=256), us, cache.image(mask, target=256))
        m['alpha_test'] = 0.08
        m['blend'] = 'alpha'      # soft cloud edges (alpha blend, no depth write)
    else:
        m['texture'] = Texture(cache.image(maps[0][0], target=512))
        m['alpha_test'] = 0.04
        m['blend'] = 'alpha'      # the plates' authored alpha fades the ring base into the haze
    if role in ('space','galaxy') and tag.group_name in ('schi','sotr'):
        kind = 'ShaderTransparentChicago' if tag.group_name == 'schi' else 'ShaderTransparentGeneric'
        blend = struct.unpack('<H', cache.read(tag.address + cache.fields(kind)['framebuffer blend function'], 2))[0]
        if blend == 3:
            m['blend'] = 'add'
    m['sky_role'] = role
    m['source_bitmaps'] = [row[0].name for row in maps if row[0]]
    m['selected_bitmap'] = (maps[-1][0].name if role in ('sky','space') else maps[0][0].name) if maps and maps[0][0] else None
    return m


def shader_role(name):
    """The PC shader names prefix the layer with a map name, unlike Xbox names."""
    words = re.split(r'[ _]+', name.split('\\')[-1].lower())
    return next((role for role in ('sky', 'clouds', 'ring', 'threshold', 'basis', 'space', 'galaxy', 'horizon') if role in words), 'other')


def part_role(part):
    role = part['region'].split('.')[-1]
    return role if role in ('sky', 'clouds', 'ring', 'threshold', 'basis', 'space', 'galaxy', 'horizon') else part['material']['sky_role']


def direction(yaw_deg, pitch_deg):
    y, p = math.radians(yaw_deg), math.radians(pitch_deg)
    return (math.sin(y) * math.cos(p), math.cos(y) * math.cos(p), math.sin(p))


def render_views(parts):
    """Perspective views around the horizon, returned with their cameras."""
    top_deg = HORIZON / PPD                    # degrees above the horizon covered
    bottom_deg = (H - HORIZON) / PPD           # below
    span_v = top_deg + bottom_deg + 8.0        # margin
    centre_pitch = (top_deg - bottom_deg) / 2
    step = 360.0 / VIEWS
    span_h = step + 10.0
    vw = int(span_h * VIEW_PPD)
    vh = int(span_v * VIEW_PPD)
    fov_v = math.radians(span_v)
    views = []
    for k in range(VIEWS):
        yaw = k * step
        # raster.basis_from_angles measures yaw from +x toward +y; ours is from +y toward +x
        basis = raster.basis_from_angles(math.radians(90.0 - yaw), math.radians(centre_pitch))
        cam = raster.Camera((0.0, 0.0, 0.0), basis, fov_v, (vw, vh))
        # The dome is a backdrop: the ring and planets sit beyond it (the source blends the dome
        # over them), and the cloud layer is nearest. Draw back to front, clearing depth between.
        frame = None
        for layer in (('sky', 'space'), ('galaxy',), ('ring', 'threshold', 'basis'), ('horizon', 'clouds')):
            sel = [p for p in parts if part_role(p) in layer]
            frame, _ = raster.render(sel, cam, raster.default_rig(), frame=frame, cull=None, lit=False)
            frame.z = [math.inf] * (frame.w * frame.h)
        views.append((yaw, cam, frame))
    return views


def stitch(views, fog, flat=False):
    """Sample every panorama pixel (at SS) from the view whose yaw is nearest."""
    pw, ph = W * SS, H * SS
    out = Image.new('RGBA', (pw, ph))
    px = out.load()
    step = 360.0 / VIEWS
    horizon_rgb = [None] * pw
    for c in range(pw):
        yaw = c / (PPD * SS)
        k = int(round(yaw / step)) % VIEWS
        _, cam, frame = views[k]
        for r in range(ph):
            pitch = (HORIZON * SS - r - 0.5) / (PPD * SS)
            if pitch < 0:
                continue
            d = direction(yaw, pitch)
            cx, cy, cz = cam.to_camera(d)
            if cz <= 0:
                continue
            sx, sy = cam.project((cx, cy, cz))
            ix, iy = int(sx), int(sy)
            if 0 <= ix < frame.w and 0 <= iy < frame.h:
                i = iy * frame.w + ix
                if frame.a[i] > 0:
                    col = (int(frame.r[i]), int(frame.g[i]), int(frame.b[i]), 255)
                    px[c, r] = col
                    horizon_rgb[c] = col
    # below the horizon: the sky's mean horizon haze fading to the fog colour (a uniform base,
    # so the ring's bright base plate does not print a rectangle into the ground haze);
    # any gap above the horizon takes the column's own horizon colour.
    known = [h for h in horizon_rgb if h]
    mean = tuple(sum(h[i] for h in known) // max(1, len(known)) for i in range(3)) + (255,) if known else fog + (255,)
    for c in range(pw):
        own = fog + (255,) if flat else horizon_rgb[c] or mean
        for r in range(ph):
            if px[c, r][3] == 0:
                if r < HORIZON * SS:
                    px[c, r] = own
                else:
                    base = fog + (255,) if flat else mean
                    t = min(1.0, (r - HORIZON * SS) / float(ph - HORIZON * SS))
                    t = t ** 0.7
                    px[c, r] = tuple(int(base[i] * (1 - t) + fog[i] * t) for i in range(3)) + (255,)
    return out


def sky_model_name(cache, sky):
    m = cache.dependency(sky.address + cache.fields('Sky')['model'])
    return m.name if m else None


def main(name='beavercreek'):
    cache = halo.Cache(name)
    sky = sky_tag(cache)
    fog = fog_colour(cache, sky)
    model = SKY_MODEL if name == 'beavercreek' else sky_model_name(cache, sky) if sky else None
    fallback = not model
    source_cache = cache
    if fallback:
        # Explicit small backdrop for maps without source sky geometry. Reuse the
        # owned ring plate, never an invented silhouette or an uninitialised sky.
        source_cache = halo.Cache('beavercreek')
        model = SKY_MODEL
    with Timer('sky model'):
        parts = source_cache.model(model, material_reader=sky_material)
        if fallback:
            parts = [p for p in parts if part_role(p) == 'ring']
        if not parts:
            raise ValueError('Sky has no supported source layers: '+name)
    with Timer('sky views x%d' % VIEWS):
        views = render_views(parts)
    with Timer('sky stitch'):
        big = stitch(views, fog, flat=fallback)
    with Timer('sky downsample + palette'):
        width,height,horizon = (W//2,H//2,HORIZON//2) if fallback else (W,H,HORIZON)
        small = big.resize((width, height), Image.Resampling.BOX).convert('RGBA')
        small.putalpha(255)
        # Circular continuity before quantisation: the panorama wraps (column W-1 is the
        # neighbour of column 0), so cross-fade the SEAM_BLEND columns either side toward the
        # seam mean so the wrap difference is no larger than an ordinary neighbour step.
        spx = small.load()
        for y in range(height):
            a, b = spx[0, y], spx[width - 1, y]
            seam = tuple((a[i] + b[i]) / 2.0 for i in range(3))
            for k in range(SEAM_BLEND):
                w = (SEAM_BLEND - k) / float(SEAM_BLEND + 1)
                for c in (k, width - 1 - k):
                    q = spx[c, y]
                    spx[c, y] = tuple(int(round(q[i] * (1 - w) + seam[i] * w)) for i in range(3)) + (255,)
        pal = pixel.build_palette([small], COLOURS)
        final = pixel.apply_palette(small, pal)
        # After quantisation every row's wrap step must stay within the row's median neighbour
        # step + 12 (check_baked rule); re-snap the last column where the palette split the seam.
        fpx = final.load()
        for y in range(height):
            diffs = sorted(sum(abs(fpx[c, y][i] - fpx[c + 1, y][i]) for i in range(3)) for c in range(width - 1))
            limit = diffs[len(diffs) // 2] + 12
            a = fpx[0, y]
            if sum(abs(a[i] - fpx[width - 1, y][i]) for i in range(3)) > limit:
                mean = tuple((a[i] + fpx[width - 2, y][i]) // 2 for i in range(3))
                q = pal[pixel.nearest(pal, mean)]
                if sum(abs(a[i] - q[i]) for i in range(3)) > limit:
                    q = a[:3]
                fpx[width - 1, y] = tuple(q) + (255,)
    pixel.save(final, out_path('sky/%s_sky.png' % name))
    colours = sorted(pixel.opaque_colours(final))
    write_json('sky/%s_sky.json' % name, dict(
        width=width, height=height, horizon_row=horizon, px_per_degree=round(width/360, 4),
        yaw0='+Halo-Y, clockwise from above toward +X',
        pitch='row 80 = 0 deg, same px/deg vertically: row 0 = +%.1f deg, row 119 = -%.1f deg' % (HORIZON / PPD, (H - HORIZON - 1) / PPD),
        colors=['#%02X%02X%02X' % c for c in colours], fog_color=list(fog),
        source=dict(cache='%s.map' % name, sky=sky.name if sky else None, model=model, model_cache=source_cache.name),
        fallback=fallback, fallback_rule='flat scenario outdoor fog colour plus owned ring plate' if fallback else None,
        source_layers=[dict(region=p['region'],shader=p['material']['name'],role=part_role(p),selected_bitmap=p['material']['selected_bitmap']) for p in parts],
        assumptions=('Sky model used as authored (node "frame sky" identity), centred on the camera with no '
                     'scenario rotation; the sky animation graph is ignored (static frame). Dome colour = the '
                     'final sky/space Chicago stage, with animated star masks/twinkle omitted. '
                     'Two-stage clouds combine the source mask and colour scale; single-stage clouds use their source RGBA. Ring/planet plates use their texture alpha. '
                     'No distance fog on the sky itself; rows below the horizon fade from the horizon colour to the '
                     'outdoor fog colour. Stitched from %d perspective views, nearest-view sampling, 2x box filter.' % VIEWS)))
    print('  sky colours', len(colours))
    return 0


if __name__ == '__main__':
    sys.exit(main(*sys.argv[1:2]))
