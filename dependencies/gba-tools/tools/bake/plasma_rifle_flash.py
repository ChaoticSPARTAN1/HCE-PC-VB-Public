"""Plasma-rifle FP particles as original registered, perspective-projected quads.

This deliberately leaves the fixed pistol and all world/AR paths independent.
Source radius, reciprocal sprite width, registration, offsets and directions
define geometry. No screen-space minimum length, aspect stretch or origin shift.
"""
import hashlib
import struct

import ar_flash
import halo
import materials
import pixel
import raster

REVISION = 'source-registered-pr-quads-v1'


def layers(cache, variant=0):
    rows = []
    for source in ar_flash.source_layers(cache, True, variant, stem='plasma rifle'):
        row = dict(source)
        particle = cache.tag('part', row['particle'])
        fields = cache.fields('Particle')
        row['reciprocal_width'] = struct.unpack('<f', cache.read(particle.address + fields['sprite size'], 4))[0]
        row['radius_animation'] = list(struct.unpack('<2f', cache.read(particle.address + fields['radius animation'], 8)))
        row['lifespan'] = list(struct.unpack('<2f', cache.read(particle.address + fields['lifespan'], 8)))
        if row['radius_animation'] != [1.0, 1.0]:
            raise ValueError('PR flash requires source radius-animation sampling')
        if row['reciprocal_width'] <= 0:
            raise ValueError('Invalid original PR reciprocal sprite width')
        rows.append(row)
    return rows


def quads(cache, marker, camera, variant=0):
    parts, receipts = [], []
    for row in layers(cache, variant):
        particle = cache.tag('part', row['particle'])
        bitmap = cache.dependency(particle.address + cache.fields('Particle')['bitmap'], 'bitm')
        image, meta = cache.sprites(bitmap, row['seq'])[0]
        image = image.convert('RGBA')
        if 'registration' not in meta:
            raise ValueError('PR particle lacks original sprite registration')
        full = cache.image(bitmap, meta['bitmap'])
        registration = (meta['registration'][0] * full.width, meta['registration'][1] * full.height)
        origin = halo.transform_point(marker, row['offset'])
        direction = raster.normalize(halo.transform_vector(marker, row['direction']))
        if row['orient'] == 'screen':
            axis_u, axis_v = tuple(-v for v in camera.left), camera.up
        elif row['orient'] == 'parallel':
            axis_u = direction
            ray = tuple(origin[i] - camera.eye[i] for i in range(3))
            axis_v = raster.normalize(raster.cross(ray, axis_u))
            if sum(v*v for v in axis_v) < .99:
                raise ValueError('Degenerate original parallel PR particle')
        else:
            reference = (0, 0, 1)
            if abs(raster.dot(direction, reference)) > .99:
                reference = (1, 0, 0)
            axis_u = raster.normalize(raster.cross(direction, reference))
            axis_v = raster.normalize(raster.cross(axis_u, direction))
        unit = 2 * row['r'] * row['reciprocal_width']
        vertices = []
        for x, y, u, v in ((0,0,0,0), (image.width,0,1,0), (image.width,image.height,1,1), (0,image.height,0,1)):
            dx, dy = (x-registration[0])*unit, (registration[1]-y)*unit
            position = tuple(origin[i] + axis_u[i]*dx + axis_v[i]*dy for i in range(3))
            vertices.append(position + (0,0,1,u,v))
        source_pixels = hashlib.sha256(image.tobytes()).hexdigest()
        image.putdata([(round(r*row['tint'][0]), round(g*row['tint'][1]), round(b*row['tint'][2]), round(a*row['gain']))
                       for r,g,b,a in image.getdata()])
        material = dict(texture=materials.Texture(image), scale=(1,1), offset=(0,0), blend='add',
                        alpha_test=0, lit=False, emissive=(0,0,0), two_sided=True, tint=None)
        parts.append(dict(vertices=vertices, triangles=[(0,1,2),(0,2,3)], material=material))
        receipts.append(dict(row, sprite_size=list(image.size), source_registration_pixels=list(registration),
                             source_bitmap_size=list(full.size), source_bitmap=meta['bitmap'],
                             source_sprite_rgba_sha256=source_pixels, quad=[list(v[:3]) for v in vertices]))
    return parts, receipts


def composite(image, cache, marker, camera, ss, variant=0):
    if image.size != (camera.w//ss, camera.h//ss):
        raise ValueError('PR flash viewport mismatch')
    parts, _ = quads(cache, marker, camera, variant)
    frame, _ = raster.render(parts, camera, None, cull=None, lit=False)
    layer, _ = pixel.downsample(frame, ss, threshold=.45, edge_darken=0)
    result = image.copy()
    pixels = result.load()
    for y in range(result.height):
        for x in range(result.width):
            color = layer.getpixel((x,y))
            if color[3]:
                previous = pixels[x,y]
                pixels[x,y] = tuple(min(255, previous[i]+color[i]) for i in range(3)) + (255,)
    return result


def receipt(cache, marker, camera, ss):
    _, rows = quads(cache, marker, camera)
    return dict(renderer_revision=REVISION, effect=r'weapons\plasma rifle\effects\plasma rifle upper fire',
                cache=cache.name, camera='first person', layers=rows, marker=[list(row) for row in marker],
                placement='Original sprite registration, reciprocal width and full 3D source-oriented billboard quads',
                sequence_policy='Deterministic original sequence choice per emitting row; no plate reshaping',
                sprite_registration_exact=True, additive_before_reduction=True, native_coverage=.45,
                radius_scale=1.0, supersampling=ss, screen=[camera.w//ss,camera.h//ss],
                view=dict(eye=list(camera.eye), basis=[list(camera.forward),list(camera.left),list(camera.up)],
                          fov_v=camera.fov, center=[camera.cx,camera.cy]))


def original_context():
    """Resolve the actual FP fire sample, marker and source camera for checks."""
    import common
    import bake_viewmodels as viewmodels
    cache = common.weapon_cache('plasma rifle')
    _, model, graph = common.weapon_fp(cache, 'plasma rifle')
    fire = cache.clip(graph, common.FIRE_CLIPS['plasma rifle'])
    frame = max(1, fire.count//6)
    marker = viewmodels.marker_matrix(cache, model, graph, fire, frame, 'primary trigger')
    camera = raster.Camera((0,0,0), ((1,0,0),(0,1,0),(0,0,1)), viewmodels.FOV_V,
                           (viewmodels.SCREEN[0]*viewmodels.SS,viewmodels.SCREEN[1]*viewmodels.SS))
    return cache, marker, camera, viewmodels.SS


def original_receipt():
    """Re-read owned model/animation/effect/plate fields for strict stale-cache checks."""
    return receipt(*original_context())


def original_image():
    """Render the source again so a freshly rehashed legacy PNG cannot pass."""
    from PIL import Image
    cache, marker, camera, ss = original_context()
    image = composite(Image.new('RGBA',(camera.w//ss,camera.h//ss)),cache,marker,camera,ss)
    (quantized,), _ = pixel.quantise([image],8)
    return quantized
