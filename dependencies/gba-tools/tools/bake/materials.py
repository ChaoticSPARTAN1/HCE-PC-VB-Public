"""Bounded reading of source shaders into flat material dicts for the rasterizer.

Only what a sprite bake needs: a base colour map (with UV scale/offset), whether
the surface is lit, an additive self-illumination colour, meter/glass special
cases and the Chicago first-layer map. This is a declared approximation, not
shader parity.
"""
import struct

from PIL import Image


class Texture:
    """Flat RGBA pixel list with wrap-around nearest sampling."""
    __slots__ = ('w', 'h', 'px')

    def __init__(self, image):
        image = image.convert('RGBA')
        self.w, self.h = image.size
        self.px = list(image.getdata())

    @classmethod
    def solid(cls, rgba):
        t = cls.__new__(cls)
        t.w = t.h = 1
        t.px = [tuple(rgba)]
        return t

    def sample(self, u, v):
        x = int(u * self.w) % self.w
        y = int(v * self.h) % self.h
        return self.px[y * self.w + x]

    def mean(self):
        n = len(self.px)
        r = sum(p[0] for p in self.px) / n
        g = sum(p[1] for p in self.px) / n
        b = sum(p[2] for p in self.px) / n
        return (r, g, b)


def _rgb(cache, address, field_map, key):
    return struct.unpack('<3f', cache.read(address + field_map[key], 12))


def read_material(cache, tag, target=512):
    """Material dict: texture, scale, offset, lit, emissive(rgb 0..1), spec, blend, alpha_test, glass."""
    m = dict(name=tag.name, group=tag.group_name, texture=None, scale=(1.0, 1.0), offset=(0.0, 0.0),
             lit=True, emissive=(0.0, 0.0, 0.0), spec=0.25, blend=None, alpha_test=0.5, two_sided=False, tint=None)
    g = tag.group_name
    if g == 'soso':
        f = cache.fields('ShaderModel')
        bitmap = cache.dependency(tag.address + f['base map'])
        us, vs = struct.unpack('<2f', cache.read(tag.address + f['map u scale'], 8))
        m['scale'] = (us or 1.0, vs or 1.0)
        if bitmap is not None:
            m['texture'] = Texture(cache.image(bitmap, target=target))
        lo = _rgb(cache, tag.address, f, 'animation color lower bound')
        hi = _rgb(cache, tag.address, f, 'animation color upper bound')
        illum = hi if any(hi) else lo
        multi = cache.dependency(tag.address + f['multipurpose map'])
        cube = cache.dependency(tag.address + f['reflection cube map'])
        pb = struct.unpack('<f', cache.read(tag.address + f['perpendicular brightness'], 4))[0]
        qb = struct.unpack('<f', cache.read(tag.address + f['parallel brightness'], 4))[0]
        perp = tuple(c * pb for c in _rgb(cache, tag.address, f, 'perpendicular tint color'))
        par = tuple(c * qb for c in _rgb(cache, tag.address, f, 'parallel tint color'))
        if multi is not None:
            # Xbox multipurpose order: red = reflection mask, green = self-illumination mask.
            m['multi'] = Texture(cache.image(multi, target=target))
            m['illum'] = tuple(illum)
            m['emissive'] = (0.0, 0.0, 0.0)
        else:
            m['emissive'] = tuple(c * 0.25 for c in illum)
        if cube is not None and (pb > 0 or qb > 0):
            env = tuple(c / 255.0 for c in Texture(cache.image(cube, target=32)).mean())
            m['reflect'] = (perp, par, env)
        flags = struct.unpack('<H', cache.read(tag.address + f['shader model flags'], 2))[0]
        m['alpha_test'] = 0.0 if flags & 4 else 0.5  # bit 2 = 'not alpha tested'
        m['two_sided'] = bool(flags & 2)
        m['spec'] = max(0.15, min(1.0, 0.2 + 0.6 * max(pb, qb)))
    elif g in ('schi', 'sotr'):
        kind = 'ShaderTransparentChicago' if g == 'schi' else 'ShaderTransparentGeneric'
        f = cache.fields(kind)
        mf = cache.fields(kind + 'Map')
        rows = cache.block(tag.address + f['maps'], kind + 'Map', 16)
        blend = struct.unpack('<H', cache.read(tag.address + f['framebuffer blend function'], 2))[0]
        m['blend'] = {0: None, 1: 'multiply', 2: 'multiply2', 3: 'add', 4: 'add_sign', 5: 'subtract', 6: 'min', 7: 'max', 8: 'alpha_multiply_add'}.get(blend)
        m['lit'] = False
        if rows:
            a = rows[0]
            bitmap = cache.dependency(a + mf['map'])
            us, vs = struct.unpack('<2f', cache.read(a + mf['map u scale'], 8))
            m['scale'] = (us or 1.0, vs or 1.0)
            m['offset'] = struct.unpack('<2f', cache.read(a + mf['map u offset'], 8))
            if bitmap is not None:
                m['texture'] = Texture(cache.image(bitmap, target=target))
        m['alpha_test'] = 0.3
    elif g == 'smet':
        f = cache.fields('ShaderTransparentMeter')
        bitmap = cache.dependency(tag.address + f['map'])
        if bitmap is not None:
            m['texture'] = Texture(cache.image(bitmap, target=target))
        m['lit'] = False
        m['emissive'] = (0.0, 0.0, 0.0)
        m['alpha_test'] = 0.0
        flags = struct.unpack('<H', cache.read(tag.address + f['meter flags'], 2))[0]
        srcs = {k: struct.unpack('<H', cache.read(tag.address + f[k], 2))[0] for k in
                ('meter brightness source', 'flash brightness source', 'value source', 'gradient source', 'flash extension source')}
        # shader_transparent_meter: the map's alpha is the fill threshold; a texel is lit when its
        # alpha <= the meter value (object function 'value source' = A..D out), coloured along
        # gradient min -> max (x tint), otherwise the background colour. Rendered here as band ids.
        m['meter'] = dict(tag=tag.name, map=bitmap.name if bitmap else None,
                          gradient_min=_rgb(cache, tag.address, f, 'gradient min color'),
                          gradient_max=_rgb(cache, tag.address, f, 'gradient max color'),
                          background=_rgb(cache, tag.address, f, 'background color'),
                          flash=_rgb(cache, tag.address, f, 'flash color'),
                          tint=_rgb(cache, tag.address, f, 'meter tint color'),
                          meter_transparency=struct.unpack('<f', cache.read(tag.address + f['meter transparency'], 4))[0],
                          background_transparency=struct.unpack('<f', cache.read(tag.address + f['background transparency'], 4))[0],
                          flags=dict(decal=bool(flags & 1), two_sided=bool(flags & 2), flash_color_is_negative=bool(flags & 4),
                                     tint_mode_2=bool(flags & 8), unfiltered=bool(flags & 16)),
                          sources=srcs)
        bg = m['meter']['background']
        m['meter_empty'] = (int(bg[0] * 255 * 0.45), int(bg[1] * 255 * 0.45), int(bg[2] * 255 * 0.45))
        # Meter map convention: alpha is the gauge's shape mask (alpha 0 is alpha-killed),
        # the colour intensity is the position along the meter (dark fills first, white last).
        # Band thresholds at the intensity quartiles of the gauge texels, so the four bands
        # cover equal gauge areas in fill order.
        alphas = sorted(max(q[0], q[1], q[2]) for q in m['texture'].px if q[3] >= 6)
        if alphas:
            n = len(alphas)
            q = [alphas[n // 4], alphas[n // 2], alphas[(3 * n) // 4]]
            if len(set(q)) < 3 or q[2] >= alphas[-1]:
                # the gauge's alpha is dominated by one value (e.g. a solid 'full' plate):
                # fall back to equal alpha steps so all four bands exist
                lo, hi = alphas[0], alphas[-1]
                q = [lo + (hi - lo) * 0.25, lo + (hi - lo) * 0.5, lo + (hi - lo) * 0.75]
                q = [min(v, hi - 1) for v in q]
            m['meter_bands'] = tuple(q)
        else:
            m['meter_bands'] = (64, 128, 192)
        m['meter']['band_alpha_thresholds'] = list(m['meter_bands'])
        m['two_sided'] = bool(flags & 2)
    elif g == 'sgla':
        f = cache.fields('ShaderTransparentGlass')
        tint = _rgb(cache, tag.address, f, 'perpendicular tint color')
        m['glass'] = True
        m['lit'] = True
        m['texture'] = Texture.solid((int(120 + 120 * tint[0]), int(120 + 120 * tint[1]), int(120 + 120 * tint[2]), 255))
        m['emissive'] = tuple(0.35 * c for c in tint)
        m['spec'] = 0.9
    else:
        m['texture'] = Texture.solid((128, 128, 128, 255))
    if m['texture'] is None:
        m['texture'] = Texture.solid((150, 150, 150, 255))
    return m


def solid_material(rgb, lit=True, spec=0.25, emissive=(0, 0, 0), key=None):
    """Material for original geometry (the soldier). key marks team-colour armour ('light'/'mid'/'dark')."""
    return dict(name='solid', group='orig', texture=Texture.solid(tuple(rgb) + (255,)), scale=(1.0, 1.0), offset=(0.0, 0.0),
                lit=lit, emissive=tuple(emissive), spec=spec, blend=None, alpha_test=0.0, two_sided=False, tint=None, key=key)
