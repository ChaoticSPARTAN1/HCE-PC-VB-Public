"""Battle Creek world-material package from the owned beavercreek.map BSP.

Outputs (assets-local/baked/world/):
  mat_NN.png       one power-of-two texture (<= 64x64) per BSP material, in the
                   SNES lane's render-mesh.bin material order (lightmap block ->
                   material block, materials with no surfaces skipped);
  materials.json   per material: texture, uv scale, emissive/water/alpha-test/
                   two-sided/no-draw flags and the source shader;
  vertex_light.bin RGB u8 per rendered vertex in render-mesh.bin vertex order,
                   sampled from the BSP lightmap pages at the lightmap UVs;
  vertex_light.json receipt (+ vertex_light_positions.bin, 3 x f32, for
                   position matching).
Also sprites/powerups_glow.png: glowing health / overshield / camo / ammo, 2 frames each.

Shader compositing follows shader_environment: base x primary/secondary detail
(blended types pick between them with the base alpha) then the micro detail,
each with the double-biased multiply / multiply / double-biased add function.
Detail tiling that is far above the 64 px texture's Nyquist is folded to an
effective repeat count (recorded as detail_scale_baked); uv_scale stays [1,1]
(the texture covers base UV [0,1]).
"""
import json
import math
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from PIL import Image, ImageStat  # noqa: E402

import halo, pixel, materials, raster  # noqa: E402
from common import out_path, write_json, Timer  # noqa: E402
import bake_pickups  # noqa: E402

MAX_TEX = 64
NATIVE_DETAIL = True  # fine primary/secondary layers sampled near the camera by the GBA
DETAIL_FOLD = 4.0      # max repeats of a primary/secondary detail across the baked texture
MICRO_FOLD = 8.0       # max repeats of the micro detail across the baked texture
FUNCTIONS = {0: 'double biased multiply', 1: 'multiply', 2: 'double biased add'}
TYPES = {0: 'normal', 1: 'blended', 2: 'blended base specular'}


def box_rgba(im, size):
    """Box resize that keeps colour under transparent texels (PIL premultiplies RGBA otherwise)."""
    r, g, b, a = im.convert('RGBA').split()
    rgb = Image.merge('RGB', (r, g, b)).resize(size, Image.Resampling.BOX)
    return Image.merge('RGBA', rgb.split() + (a.resize(size, Image.Resampling.BOX),))


def pot_size(w, h):
    """Power-of-two size <= 64 keeping the aspect."""
    scale = MAX_TEX / max(w, h)
    tw = max(4, 1 << int(round(math.log2(max(1, w * scale)))))
    th = max(4, 1 << int(round(math.log2(max(1, h * scale)))))
    return (min(tw, MAX_TEX), min(th, MAX_TEX))


def sampler(cache, tag, repeats, out_size):
    """Return a function (u, v) -> rgba of the bitmap, pre-filtered for `repeats` tilings across out_size."""
    im = cache.image(tag, 0, target=2048).convert('RGBA')
    # texels of one repeat that land on one output texel
    foot = max(1, int(im.width * repeats / out_size[0]))
    tw = max(4, im.width // foot)
    th = max(4, im.height // foot)
    small = box_rgba(im, (tw, th))
    tex = materials.Texture(small)

    def f(u, v):
        return tex.sample(u * repeats, v * repeats)
    return f


def combine(base, detail, function):
    """Halo detail functions, components 0..255."""
    out = []
    for b, d in zip(base, detail):
        if function == 1:
            v = b * d / 255.0
        elif function == 2:
            v = b + (d - 127.5)
        else:  # double biased multiply
            v = b * d / 127.5
        out.append(min(255.0, max(0.0, v)))
    return out


def fold(scale, limit):
    """Effective repeat count across the baked texture (scale repeats per UV unit)."""
    if scale <= 0:
        return 1.0
    if scale <= limit:
        return scale
    # keep the fractional phase so the pattern does not line up with the texture edges unnaturally
    return limit


def bake_senv(cache, tag):
    f = cache.fields('ShaderEnvironment')
    a = tag.address
    flags = struct.unpack('<H', cache.read(a + f['shader environment flags'], 2))[0]
    kind = struct.unpack('<H', cache.read(a + f['shader environment type'], 2))[0]
    base = cache.dependency(a + f['base map'])
    dfn = struct.unpack('<H', cache.read(a + f['detail map function'], 2))[0]
    mfn = struct.unpack('<H', cache.read(a + f['micro detail map function'], 2))[0]
    ps = struct.unpack('<f', cache.read(a + f['primary detail map scale'], 4))[0]
    ss = struct.unpack('<f', cache.read(a + f['secondary detail map scale'], 4))[0]
    ms = struct.unpack('<f', cache.read(a + f['micro detail map scale'], 4))[0]
    prim = cache.dependency(a + f['primary detail map'])
    sec = cache.dependency(a + f['secondary detail map'])
    micro = cache.dependency(a + f['micro detail map'])
    matcol = struct.unpack('<3f', cache.read(a + f['material color'], 12))
    illum = [struct.unpack('<3f', cache.read(a + f[k], 12)) for k in ('primary on color', 'secondary on color', 'plasma on color')]
    illum_map = cache.dependency(a + f['map'])
    bim = cache.image(base, 0).convert('RGBA') if base else Image.new('RGBA', (16, 16), (128, 128, 128, 255))
    size = pot_size(bim.width, bim.height)
    bsmall = box_rgba(bim, size)
    bpx = bsmall.load()
    ps_eff, ss_eff, ms_eff = fold(ps or 1.0, DETAIL_FOLD), fold(ss or 1.0, DETAIL_FOLD), fold(ms or 1.0, MICRO_FOLD)
    sp = sampler(cache, prim, ps_eff, size) if prim else None
    ssamp = sampler(cache, sec, ss_eff, size) if sec else None
    native = bool(NATIVE_DETAIL and base and (prim or sec) and dfn in (0,1)
                  and all(not tag or 0 < scale <= 4095 and abs(scale-round(scale)) < .00001
                          for tag,scale in ((prim,ps or 1.0),(sec,ss or 1.0))))
    if native:
        # The far bake contains the actual detail-map mean. Sampling the
        # normalized source texture nearby restores detail without applying
        # the old, artificially low-frequency composite a second time.
        if prim:
            mean=tuple(ImageStat.Stat(cache.image(prim,0).convert('RGB')).mean)+(255,)
            sp=lambda u,v,color=mean:color
        if sec:
            mean=tuple(ImageStat.Stat(cache.image(sec,0).convert('RGB')).mean)+(255,)
            ssamp=lambda u,v,color=mean:color
    mp = sampler(cache, micro, ms_eff, size) if micro else None
    alpha_test = bool(flags & 1)
    out = Image.new('RGBA', size, (0, 0, 0, 0))
    opx = out.load()
    w, h = size
    for y in range(h):
        for x in range(w):
            b = bpx[x, y]
            u, v = (x + 0.5) / w, (y + 0.5) / h
            rgb = [b[0] * matcol[0], b[1] * matcol[1], b[2] * matcol[2]]
            if kind in (1, 2) and sp and ssamp:
                p = sp(u, v); s = ssamp(u, v)
                t = b[3] / 255.0  # alpha 1 -> primary detail, 0 -> secondary
                det = [p[i] * t + s[i] * (1 - t) for i in range(3)]
                rgb = combine(rgb, det, dfn)
            else:
                if sp:
                    rgb = combine(rgb, sp(u, v)[:3], dfn)
                if ssamp:
                    rgb = combine(rgb, ssamp(u, v)[:3], dfn)
            if mp:
                rgb = combine(rgb, mp(u, v)[:3], mfn)
            alpha = 255
            if alpha_test:
                alpha = 255 if b[3] >= 128 else 0
            opx[x, y] = (int(rgb[0]), int(rgb[1]), int(rgb[2]), alpha)
    emissive = [c for c in illum if any(c)]
    info = dict(shader_group='senv', shader_type=TYPES.get(kind, kind), alpha_test=alpha_test, two_sided=False,
                no_draw=False, water=False, emissive=bool(emissive), emissive_rgb=[int(255 * c) for c in (emissive[0] if emissive else (0, 0, 0))],
                base_map=base.name if base else None,
                detail=dict(function=FUNCTIONS.get(dfn, dfn), primary=prim.name if prim else None, primary_scale=ps, primary_scale_baked=ps_eff,
                            secondary=sec.name if sec else None, secondary_scale=ss, secondary_scale_baked=ss_eff,
                            micro=micro.name if micro else None, micro_function=FUNCTIONS.get(mfn, mfn), micro_scale=ms, micro_scale_baked=ms_eff,
                            self_illumination_map=illum_map.name if illum_map else None))
    if native:
        info['near_detail']=dict(primary=prim.name if prim else None,secondary=sec.name if sec else None,
            primary_scale=int(round(ps or 1)),secondary_scale=int(round(ss or 1)),function=dfn,kind=kind,
            base=base.name,far='source primary/secondary texture means',
            near='source detail UV scales; normalized luminance in the GBA palette')
    return out, info


def bake_transparent(cache, tag):
    """sotr/schi light panels: first map x tint, emissive, additive."""
    kind = 'ShaderTransparentGeneric' if tag.group_name == 'sotr' else 'ShaderTransparentChicago'
    f = cache.fields(kind)
    mf = cache.fields(kind + 'Map')
    sf = cache.fields('Shader')
    a = tag.address
    rows = cache.block(a + f['maps'], kind + 'Map', 16)
    blend = struct.unpack('<H', cache.read(a + f['framebuffer blend function'], 2))[0]
    tint = struct.unpack('<3f', cache.read(a + sf['tint color'], 12))
    emitted = struct.unpack('<3f', cache.read(a + sf['color of emitted light'], 12))
    bitmap = cache.dependency(rows[0] + mf['map']) if rows else None
    if bitmap:
        im = cache.image(bitmap, 0).convert('RGBA')
        size = pot_size(im.width, im.height)
        im = box_rgba(im, size)
    else:
        im = Image.new('RGBA', (8, 8), (255, 255, 255, 255))
    px = im.load()
    tint = tuple(c if any(tint) else 1.0 for c in tint)
    rgb = emitted if any(emitted) else tint
    w, h = im.size
    mean = sum(sum(px[x, y][:3]) for y in range(h) for x in range(w)) / (3.0 * w * h)
    for y in range(h):
        for x in range(w):
            r, g, b, al = px[x, y]
            k = al / 255.0 if blend != 3 else 1.0
            if mean < 8:
                # a black map (c10_inv) only emits through its stage colours: write the emitted light colour
                px[x, y] = tuple(int(255 * min(1.0, c)) for c in rgb) + (255,)
            else:
                px[x, y] = (int(min(255, r * tint[0] * k)), int(min(255, g * tint[1] * k)), int(min(255, b * tint[2] * k)), 255)
    # An additive shader whose map is black adds nothing on screen: these are the
    # maps' invisible light emitters ('black light', '*_inv_*', 'greenlight', light
    # cones). Its emitted-light colour only feeds the lightmaps. Under the strict
    # rules it is not drawn (it used to bake as a solid emitted-colour panel).
    # Likewise an additive or alpha-blended glow, field or beam whose map bakes to
    # one flat colour (teleporter shields, halogen glows, white light shafts):
    # opaque it would be a solid sheet, and the engine has no translucency yet.
    invisible = STRICT_EMISSIVE and blend == 3 and mean < 8
    if STRICT_EMISSIVE and blend in (0, 3) and len(set(im.getdata())) == 1:
        invisible = True
    info = dict(shader_group=tag.group_name, shader_type='transparent', alpha_test=False, two_sided=True, no_draw=invisible, water=False,
                emissive=not invisible, emissive_rgb=[int(255 * min(1.0, c)) for c in rgb], blend={3: 'add', 0: 'alpha', 1: 'multiply', 2: 'multiply2'}.get(blend, str(blend)),
                base_map=bitmap.name if bitmap else None)
    return im, info


def bake_water(cache, tag):
    f = cache.fields('ShaderTransparentWater')
    a = tag.address
    base = cache.dependency(a + f['base map'])
    pb = struct.unpack('<f', cache.read(a + f['view perpendicular brightness'], 4))[0]
    pt = struct.unpack('<3f', cache.read(a + f['view perpendicular tint color'], 12))
    qb = struct.unpack('<f', cache.read(a + f['view parallel brightness'], 4))[0]
    qt = struct.unpack('<3f', cache.read(a + f['view parallel tint color'], 12))
    ripple = cache.dependency(a + f['ripple maps'])
    tint = tuple((pt[i] * pb + qt[i] * qb) / 2 for i in range(3))
    im = cache.image(base, 0).convert('RGBA') if base else Image.new('RGBA', (32, 32), (120, 150, 220, 255))
    size = pot_size(im.width, im.height)
    im = box_rgba(im, size)
    px = im.load()
    w, h = im.size
    for y in range(h):
        for x in range(w):
            r, g, b, al = px[x, y]
            # the flow map's alpha masks the water channel (1) from its sandy banks (0):
            # tint the channel with the view tints, keep the banks as authored
            wet = al / 255.0
            tr, tg, tb = (r * 0.45 + 255 * tint[0] * 0.55, g * 0.45 + 255 * tint[1] * 0.55, b * 0.45 + 255 * tint[2] * 0.55)
            px[x, y] = (int(min(255, r * (1 - wet) + tr * wet)), int(min(255, g * (1 - wet) + tg * wet)), int(min(255, b * (1 - wet) + tb * wet)), 255)
    info = dict(shader_group='swat', shader_type='water', alpha_test=False, two_sided=False, no_draw=False, water=True,
                water_rgb=[int(255 * min(1.0, c)) for c in tint], water_bitmap=base.name if base else None, ripple_bitmap=ripple.name if ripple else None,
                emissive=False, emissive_rgb=[0, 0, 0], base_map=base.name if base else None)
    return im, info


def bsp_materials(cache):
    """Materials in render-mesh.bin order: (shader tag, lightmap page, nv, compressed vertex pointer, material address)."""
    bsp, _, _ = cache.map.load_bsp(0)
    bo = cache.fields('ScenarioStructureBSP'); lo = cache.fields('ScenarioStructureBSPLightmap'); mo = cache.fields('ScenarioStructureBSPMaterial')
    msize = cache.size('ScenarioStructureBSPMaterial')
    lm_bitmap = cache.dependency(bsp.address + bo['lightmaps bitmap'])
    out = []
    for la in cache.block(bsp.address + bo['lightmaps'], 'ScenarioStructureBSPLightmap', 256):
        page = struct.unpack('<h', cache.read(la + lo['bitmap'], 2))[0]
        for ma in cache.block(la + lo['materials'], 'ScenarioStructureBSPMaterial', 4096):
            raw = cache.read(ma, msize)
            first, count = struct.unpack_from('<ii', raw, mo['surfaces'])
            if count == 0:
                continue
            nv = struct.unpack_from('<I', raw, mo['rendered vertices count'])[0]
            nlv = struct.unpack_from('<I', raw, mo['lightmap vertices count'])[0]
            csize, _, _, cptr, _ = struct.unpack_from('<iIIII', raw, mo['compressed vertices'])
            if csize != nv * 32 + nlv * 8:
                raise ValueError('unexpected compressed vertex block size')
            shader = cache.dependency(ma + mo['shader'])
            out.append(dict(shader=shader, page=page, nv=nv, nlv=nlv, cptr=cptr, address=ma))
    return bsp, lm_bitmap, out


# Stricter emissive rules (opt-in; tools/extract/bake_map_world.py turns it on, so
# Battle Creek's bake_all output is unchanged):
#  * senv: self-illumination needs its map; the material is drawn fullbright only
#    when that map lights at least half of the surface (otherwise it stays lit).
#  * sotr/schi additive panels stay fullbright, but texels that add almost nothing
#    turn alpha-tested holes instead of drawing opaque black;
#  * multiply / double-multiply overlays are not light sources: lit, and the
#    neutral texels (white / mid grey) become holes.
STRICT_EMISSIVE = False
ILLUM_COVERAGE = 0.5
ADD_FLOOR = 40          # max channel below this adds ~nothing at 5 bits per channel


def _illum_coverage(cache, tag):
    f = cache.fields('ShaderEnvironment')
    m = cache.dependency(tag.address + f['map'])
    if not m:
        return 0.0
    im = cache.image(m, 0).convert('RGB')
    im = im.resize((min(64, im.width), min(64, im.height)), Image.BOX)
    px = list(im.getdata())
    return sum(max(p) for p in px) / (255.0 * len(px))


def strict_emissive(cache, tag, im, info):
    if tag.group_name == 'senv' and info.get('emissive'):
        cov = _illum_coverage(cache, tag)
        info['illum_coverage'] = round(cov, 3)
        if cov < ILLUM_COVERAGE:
            info['emissive'] = False
        return im, info
    if tag.group_name not in ('sotr', 'schi'):
        return im, info
    blend = info.get('blend')
    im = im.copy()
    px = im.load()
    w, h = im.size
    holes = 0
    for y in range(h):
        for x in range(w):
            r, g, b, a = px[x, y]
            if blend == 'add':
                hole = max(r, g, b) < ADD_FLOOR
            elif blend == 'multiply':
                hole = min(r, g, b) > 215
            elif blend == 'multiply2':
                hole = all(abs(c - 128) < 20 for c in (r, g, b))
            else:
                hole = a < 128
            if hole:
                px[x, y] = (r, g, b, 0)
                holes += 1
    if blend in ('multiply', 'multiply2'):
        info['emissive'] = False
    if 0 < holes < w * h:
        info['alpha_test'] = True
    info['hole_fraction'] = round(holes / float(w * h), 3)
    return im, info


def bake_materials(cache, mats):
    rows = []
    cache_by_name = {}
    for i, m in enumerate(mats):
        tag = m['shader']
        key = tag.name if tag else None
        if key not in cache_by_name:
            if tag is None:
                im, info = Image.new('RGBA', (8, 8), (128, 128, 128, 255)), dict(shader_group=None, no_draw=True, emissive=False, emissive_rgb=[0, 0, 0], water=False, alpha_test=False, two_sided=False)
            elif tag.group_name == 'senv':
                im, info = bake_senv(cache, tag)
            elif tag.group_name == 'swat':
                im, info = bake_water(cache, tag)
            elif tag.group_name in ('sotr', 'schi'):
                im, info = bake_transparent(cache, tag)
            else:
                im, info = Image.new('RGBA', (8, 8), (128, 128, 128, 255)), dict(shader_group=tag.group_name, no_draw=True, emissive=False, emissive_rgb=[0, 0, 0], water=False, alpha_test=False, two_sided=False)
            if STRICT_EMISSIVE and tag is not None:
                im, info = strict_emissive(cache, tag, im, info)
            cache_by_name[key] = (im, info)
        im, info = cache_by_name[key]
        name = 'mat_%02d.png' % i
        pixel.save(im, out_path('world/' + name))
        row = dict(index=i, shader=key, texture=name, size=list(im.size), uv_scale=[1.0, 1.0],
                   lightmap_page=m['page'], vertices=m['nv'])
        row.update(info)
        rows.append(row)
    return rows


def bilinear(px, w, h, u, v):
    x = (u % 1.0) * w - 0.5
    y = (v % 1.0) * h - 0.5
    x0 = int(math.floor(x)); y0 = int(math.floor(y))
    fx = x - x0; fy = y - y0
    out = [0.0, 0.0, 0.0]
    for dy, wy in ((0, 1 - fy), (1, fy)):
        for dx, wx in ((0, 1 - fx), (1, fx)):
            p = px[min(w - 1, max(0, x0 + dx)), min(h - 1, max(0, y0 + dy))]
            wgt = wx * wy
            out[0] += p[0] * wgt; out[1] += p[1] * wgt; out[2] += p[2] * wgt
    return out


def bake_vertex_light(cache, lm_bitmap, mats):
    pages = {}
    colours = []
    positions = []
    sampled = 0
    for m in mats:
        nv, nlv, ptr, page = m['nv'], m['nlv'], m['cptr'], m['page']
        data = cache.read(ptr, nv * 32 + nlv * 8)
        img = None
        if page >= 0 and lm_bitmap is not None:
            if page not in pages:
                im = cache.image(lm_bitmap, page).convert('RGBA')
                pages[page] = (im.load(), im.width, im.height)
            img = pages[page]
        for i in range(nv):
            x, y, z = struct.unpack_from('<3f', data, i * 32)
            positions.append((x, y, z))
            if img is not None and i < nlv:
                _n, u, v = struct.unpack_from('<Ihh', data, nv * 32 + i * 8)
                c = bilinear(img[0], img[1], img[2], u / 32767.0, v / 32767.0)
                sampled += 1
            else:
                c = [255.0, 255.0, 255.0]  # unlit (emissive / water) material: full bright
            colours.append(c)
    lums = sorted(0.299 * c[0] + 0.587 * c[1] + 0.114 * c[2] for c, m in zip(colours, _expand(mats)) if m >= 0)
    median = lums[len(lums) // 2] if lums else 128.0
    gain = min(3.0, max(0.5, 153.0 / max(median, 1.0)))
    blob = bytearray()
    for c, page in zip(colours, _expand(mats)):
        k = gain if page >= 0 else 1.0
        blob.extend(bytes(int(min(255, max(0, v * k))) for v in c))
    out_path('world/vertex_light.bin').write_bytes(bytes(blob))
    out_path('world/vertex_light_positions.bin').write_bytes(b''.join(struct.pack('<3f', *p) for p in positions))
    receipt = dict(vertices=len(colours), order='render-mesh.bin (lightmap block -> material -> rendered vertex; SNES convert_beavercreek.py order)',
                   format='RGB u8 per vertex', positions='vertex_light_positions.bin, 3 x f32 Halo x,y,z per vertex (render-mesh.bin stores x,z,y)',
                   source_lightmap_bitmap=lm_bitmap.name if lm_bitmap else None, pages_used=sorted(pages),
                   method='bilinear sample of the BSP lightmap page at each compressed lightmap vertex UV (int16/32767); unlit materials (page -1) written as 255; lit values scaled by %.3f so the median luminance is ~153/255' % gain,
                   sampled=sampled, median_before_gain=round(median, 1), gain=round(gain, 3))
    write_json('world/vertex_light.json', receipt)
    return receipt


def _expand(mats):
    for m in mats:
        for _ in range(m['nv']):
            yield m['page']


# ------------------------------------------------------------ glowing powerups
def radial_glow(image, rgb, radius, strength=1.0):
    """Add a soft additive halo around the opaque pixels (before alpha binarisation)."""
    w, h = image.size
    src = image.load()
    glow = Image.new('RGBA', (w, h), (0, 0, 0, 0))
    gp = glow.load()
    opaque = [(x, y) for y in range(h) for x in range(w) if src[x, y][3]]
    if not opaque:
        return image
    cx = sum(p[0] for p in opaque) / len(opaque)
    cy = sum(p[1] for p in opaque) / len(opaque)
    for y in range(h):
        for x in range(w):
            d = math.sqrt((x - cx) ** 2 + (y - cy) ** 2)
            k = max(0.0, 1.0 - d / radius) ** 1.3 * strength
            if k <= 0:
                continue
            r, g, b, a = src[x, y]
            if a:
                # bright core: lift toward white at the centre, glow colour over the body
                c = max(0.0, 1.0 - d / (radius * 0.45))
                gp[x, y] = (min(255, int(r + rgb[0] * k * 0.6 + 200 * c)), min(255, int(g + rgb[1] * k * 0.6 + 200 * c)),
                            min(255, int(b + rgb[2] * k * 0.6 + 200 * c)), 255)
            elif k > 0.22:
                kk = min(1.0, (k - 0.22) / 0.5)
                gp[x, y] = (int(rgb[0] * (0.35 + 0.65 * kk)), int(rgb[1] * (0.35 + 0.65 * kk)), int(rgb[2] * (0.35 + 0.65 * kk)), 255)
    return glow


def blob_texture(cache, material, tint_dark, tint_light):
    """The energy blob as the source draws it: 'shield noise' clouds (veins) shaped by the
    'shield mask' alpha (jellyfish dome with a hole), tinted dark->light along the noise."""
    f = cache.fields('ShaderTransparentGeneric'); mf = cache.fields('ShaderTransparentGenericMap')
    tag = cache.tag('sotr', material['name'])
    rows = cache.block(tag.address + f['maps'], 'ShaderTransparentGenericMap', 16)
    maps = [cache.dependency(a + mf['map']) for a in rows]
    noise = cache.image(maps[0], 0, target=128).convert('RGBA')
    mask = cache.image(maps[3], 0, target=128).convert('RGBA').resize(noise.size)
    npx, mpx = noise.load(), mask.load()
    out = Image.new('RGBA', noise.size)
    op = out.load()
    for y in range(noise.height):
        for x in range(noise.width):
            n = npx[x, y][0] / 255.0
            m = mpx[x, y][3] / 255.0
            # veins (low noise) dark, cloud bodies light; contrast pushed so veins read at 24 px
            t = min(1.0, max(0.0, (n - 0.25) / 0.6)) ** 1.3
            rgb = tuple(int(tint_dark[i] + (tint_light[i] - tint_dark[i]) * t) for i in range(3))
            op[x, y] = rgb + (255 if m > 0.45 else 0,)
    return materials.Texture(out)


def bake_powerups_glow(cache):
    """192x24 sheet: health x2, overshield x2, active camo x2, ammo x2 (two pulse frames each).

    Source (beavercreek scenario -> netgame equipment -> item collections -> equipment -> model):
    the OVERSHIELD equipment ('powerups\\over shield', collection 'powerup super shield') uses
    the model 'powerups\\active camoflage\\active camoflage' = the CUBE (12-tri glass, 576-tri
    bracket frame); the ACTIVE CAMO equipment ('powerups\\active camouflage', 'powerup
    invisibility') uses 'powerups\\over shield\\over shield' = the PYRAMID (6-tri glass, 296-tri
    frame). The model names are swapped relative to their contents; this follows the equipment.
    Each is drawn as CE shows it: gunmetal corner brackets (lit 'powerup edge'), a dark smoky
    glass shell (sparse ordered dither of a dark tint, rim in a lighter tint of the hue) and
    inside the veined jellyfish energy blob (sotr 'shield noise' x 'shield mask', unlit,
    saturated: red-orange for the overshield, cyan-blue for camo), two pulse frames.
    """
    import bake_pickups as bp
    specs = [
        ('powerups\\healthpack\\healthpack', 'health'),
        ('powerups\\active camoflage\\active camoflage', 'shield'),   # cube model: overshield
        ('powerups\\over shield\\over shield', 'camo'),               # pyramid model: active camo
        ('powerups\\assault rifle ammo\\assault rifle ammo', 'ammo'),
    ]
    LOOK = {  # blob dark (veins), blob light (edges), glass tint, rim, halo
        'shield': ((255, 70, 10), (255, 140, 30), (70, 40, 30), (255, 140, 60), (255, 100, 30)),
        'camo': ((10, 90, 255), (80, 200, 255), (35, 50, 80), (110, 190, 255), (40, 150, 255)),
    }
    RED_CROSS = (230, 20, 20)
    WHITE = (255, 255, 255)
    reserved = [c for look in LOOK.values() for c in look[:2]] + [RED_CROSS]
    cells = []
    size = (bp.GLOW_CELL[0] * bp.SS, bp.GLOW_CELL[1] * bp.SS)
    for name, kind in specs:
        for pulse in range(2):
            parts = bp.load_world(cache, name)   # fresh materials per frame (they are edited below)
            if kind == 'ammo':
                im = bp.render_cell(parts, (0.7, 1.0, 0.55) if pulse == 0 else (0.95, 1.0, 0.5), cell=bp.GLOW_CELL, fill=0.9, edge=0.2)
                im = pixel.grade(im, gamma=1.4, gain=1.3, lift=18)
            elif kind == 'health':
                cam = bp.fit_camera(parts, (0.9, 0.8, 0.5), size, 0.72)
                body = bp.render_frame(parts, cam)
                im, _ = pixel.downsample(body, bp.SS, threshold=0.5, edge_darken=0.12)
                im = pixel.grade(im, gain=1.05 + 0.08 * pulse, lift=6 + 2 * pulse)
                hp = im.load()
                for yy in range(im.height):
                    for xx in range(im.width):
                        r, g, b, a = hp[xx, yy]
                        if a and r > 120 and r > g + 35 and r > b + 35:
                            hp[xx, yy] = RED_CROSS + (255,)
                layer = bp.shell_layer(body, bp.SS, cam.forward)
                im = bp.composite_shell(im, layer, WHITE, WHITE, density=0.0, rim_cut=0.78, interior_density=0.0, pure=True)
                im = bp.dither_halo(im, (235, 240, 250), radius=8.0 + 1.5 * pulse, strength=0.14 + 0.08 * pulse, phase=pulse, pure=True)
            else:
                blob_dark, blob_light, glass_tint, rim_rgb, halo_rgb = LOOK[kind]
                cam = bp.fit_camera(parts, (1.0, 0.45, 0.4), size, 0.8)
                shell, rest = bp.split_parts(parts, lambda m: m.get('glass_powerup'))
                blob, brackets = bp.split_parts(rest, lambda m: m.get('group') == 'sotr')
                # pulse: the blob brightens and its veins drift (uv shift along the clouds)
                k = 1.0 if pulse == 0 else 1.18
                light = tuple(min(255, int(c * k)) for c in blob_light)
                for p in blob:
                    m = p['material']
                    m['texture'] = blob_texture(cache, m, blob_dark, light)
                    m['emissive'] = (0.0, 0.0, 0.0)
                    m['blend'] = None
                    m['lit'] = False
                    m['alpha_test'] = 0.5
                    m['two_sided'] = True
                    m['offset'] = (0.0, 0.08 * pulse)
                    m.pop('multi', None); m.pop('reflect', None); m.pop('illum', None)
                for p in brackets:
                    m = p['material']
                    m['spec'] = 0.6
                    m.pop('reflect', None)
                # brackets (lit metal) + blob (unlit) in one z-buffered pass
                frame = bp.render_frame(brackets + blob, cam, glow=False)
                im, _ = pixel.downsample(frame, bp.SS, threshold=0.45, edge_darken=0.15)
                # lift the metal so the brackets read as gunmetal, not black, at 24 px
                lp = im.load()
                for yy in range(im.height):
                    for xx in range(im.width):
                        r, g, b, a = lp[xx, yy]
                        if a and abs(r - g) < 18 and abs(g - b) < 18:
                            lp[xx, yy] = (min(255, int(r * 1.6 + 40)), min(255, int(g * 1.6 + 44)), min(255, int(b * 1.6 + 52)), 255)
                # dark smoky glass: sparse dither of a dark tint, rim = lighter tint of the hue
                shell_frame = bp.render_frame(shell, cam, glow=False)
                layer = bp.shell_layer(shell_frame, bp.SS, cam.forward)
                im = bp.composite_shell(im, layer, glass_tint, rim_rgb, density=0.5, rim_cut=0.76,
                                        interior_density=0.4 - 0.08 * pulse, phase=pulse, pure=True,
                                        spec_rgb=WHITE, spec_cut=0.975)
                # faint hue halo just outside the shell
                im = bp.dither_halo(im, halo_rgb, radius=11.0 + 1.5 * pulse, strength=0.3 + 0.1 * pulse, phase=pulse, pure=True)
            cells.append(im)
    (q,), pal = pixel.quantise([bp.sheet(cells, 8, bp.GLOW_CELL)], 32, reserved=reserved)
    pixel.save(q, out_path('sprites/powerups_glow.png'))
    return len(pal)


def main():
    cache = halo.Cache('beavercreek')
    with Timer('world materials'):
        bsp, lm_bitmap, mats = bsp_materials(cache)
        rows = bake_materials(cache, mats)
        summary = dict(count=len(rows), emissive=sum(1 for r in rows if r['emissive']), water=sum(1 for r in rows if r['water']),
                       alpha_test=sum(1 for r in rows if r['alpha_test']), no_draw=sum(1 for r in rows if r.get('no_draw')))
        write_json('world/materials.json', dict(
            source='beavercreek.map BSP %s; material order = SNES render-mesh.bin (lightmap block -> material, empty materials skipped)' % bsp.name,
            texture_note='each texture covers base UV [0,1] (uv_scale repeats per base UV unit); detail tilings above %.0f (micro %.0f) repeats per texture are folded to that count, see detail.*_scale_baked' % (DETAIL_FOLD, MICRO_FOLD),
            detail_functions='double biased multiply = base*detail/127.5, multiply = base*detail/255, double biased add = base+detail-127.5; blended types lerp primary (base alpha 1) / secondary (alpha 0) detail',
            summary=summary, materials=rows))
    with Timer('vertex light'):
        receipt = bake_vertex_light(cache, lm_bitmap, mats)
    with Timer('powerups glow'):
        npal = bake_powerups_glow(cache)
    print('  ', summary, 'vertices', receipt['vertices'], 'glow palette', npal)
    return summary


if __name__ == '__main__':
    main()
