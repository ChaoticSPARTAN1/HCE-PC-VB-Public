"""Sample owned reflection cubemaps for baked first-person model shaders.

Xbox bitmap faces contain their mip chains separately, aligned to 128 bytes.
The face payloads use the Direct3D +X,-X,+Y,-Y,+Z,-Z order. Storage facts were
checked against Invader's bitmap compiler; no compiler code is copied here.
"""
import copy
import hashlib
import math
import struct

from cc0 import bitmaps
from materials import Texture

_CACHE = {}


class Cube:
    def __init__(self, faces, receipt):
        if len(faces) != 6 or any(face.size != faces[0].size for face in faces):
            raise ValueError('Reflection cubemap needs six equal faces')
        self.faces = [Texture(face) for face in faces]
        self.receipt = receipt

    def sample(self, direction):
        x, y, z = direction
        if not all(math.isfinite(value) for value in direction):
            raise ValueError('Invalid reflection direction')
        ax, ay, az = abs(x), abs(y), abs(z)
        if max(ax, ay, az) <= 0:
            raise ValueError('Zero reflection direction')
        if ax >= ay and ax >= az:
            face, u, v, major = (0, -z, -y, ax) if x >= 0 else (1, z, -y, ax)
        elif ay >= az:
            face, u, v, major = (2, x, z, ay) if y >= 0 else (3, x, -z, ay)
        else:
            face, u, v, major = (4, x, -y, az) if z >= 0 else (5, -x, -y, az)
        image = self.faces[face]
        # Bilinear filtering interpolates the supplied source texels. Clamp at
        # the face border; never wrap onto the opposite edge of one cube face.
        fx = max(0.0, min(image.w - 1.0, (u / major + 1.0) * .5 * image.w - .5))
        fy = max(0.0, min(image.h - 1.0, (v / major + 1.0) * .5 * image.h - .5))
        x0, y0 = int(fx), int(fy)
        x1, y1 = min(x0 + 1, image.w - 1), min(y0 + 1, image.h - 1)
        a, b = fx - x0, fy - y0
        samples = ((image.px[y0 * image.w + x0], (1 - a) * (1 - b)),
                   (image.px[y0 * image.w + x1], a * (1 - b)),
                   (image.px[y1 * image.w + x0], (1 - a) * b),
                   (image.px[y1 * image.w + x1], a * b))
        return tuple(sum(pixel[channel] * weight for pixel, weight in samples) / 255.0
                     for channel in range(3))


def read_cube(cache, tag, target=64):
    key = id(cache), tag.datum & 0xffffffff, target
    if key in _CACHE:
        return _CACHE[key]
    rows = cache.block(tag.address + cache.fields('Bitmap')['bitmap data'], 'BitmapData', 512)
    if not rows:
        raise ValueError('Reflection bitmap has no data: ' + tag.name)
    image = bitmaps.BitmapImage(cache.read(rows[0], cache.size('BitmapData')))
    if (image.type != 2 or image.depth != 1 or image.width != image.height or
            not 0 < image.width <= 4096 or image.width & (image.width - 1) or
            not 0 <= image.mipmaps <= image.width.bit_length() - 1 or
            not isinstance(target, int) or not 1 <= target <= 4096):
        raise ValueError('Expected a square source reflection cubemap: ' + tag.name)
    width, height = image.width, image.height
    face_bytes = 0
    for _ in range(image.mipmaps + 1):
        face_bytes += bitmaps._mip_size(image.format, width, height)
        width, height = max(1, width // 2), max(1, height // 2)
    stride = (face_bytes + 127) // 128 * 128
    raw = cache.map.data
    if image.size != stride * 6 or image.offset < 0 or image.offset + image.size > len(raw):
        raise ValueError('Unsupported or truncated Xbox reflection cubemap: ' + tag.name)
    faces = []
    for index in range(6):
        face = copy.copy(image)
        face.offset += index * stride
        face.size = face_bytes
        faces.append(bitmaps.decode(cache.map, face, target=target).convert('RGBA'))
    receipt = dict(bitmap=tag.name, cache=cache.name, dimensions=[image.width, image.height],
                   face_order=['+X', '-X', '+Y', '-Y', '+Z', '-Z'],
                   storage='Xbox separate face mip chains, 128-byte aligned',
                   face_stride=stride, native_face_bytes=face_bytes,
                   decoded_face_dimensions=list(faces[0].size),
                   source_bytes_sha256=hashlib.sha256(raw[image.offset:image.offset + image.size]).hexdigest(),
                   decoded_faces_sha256=[hashlib.sha256(face.tobytes()).hexdigest() for face in faces])
    cube = Cube(faces, receipt)
    _CACHE[key] = cube
    return cube


def apply(cache, tag, material):
    """Use tag reflection colors directly, with the actual source environment."""
    if tag.group_name != 'soso' or material.get('reflect') is None:
        return material
    fields = cache.fields('ShaderModel')
    cube_tag = cache.dependency(tag.address + fields['reflection cube map'], 'bitm')
    if cube_tag is None:
        raise ValueError('Reflective first-person material lacks its source cubemap')
    perpendicular = struct.unpack('<3f', cache.read(tag.address + fields['perpendicular tint color'], 12))
    parallel = struct.unpack('<3f', cache.read(tag.address + fields['parallel tint color'], 12))
    pb = struct.unpack('<f', cache.read(tag.address + fields['perpendicular brightness'], 4))[0]
    qb = struct.unpack('<f', cache.read(tag.address + fields['parallel brightness'], 4))[0]
    material['reflect'] = (tuple(c * pb for c in perpendicular), tuple(c * qb for c in parallel), (1.0, 1.0, 1.0))
    material['reflect_cube'] = read_cube(cache, cube_tag)
    material['perspective_reflection'] = True
    material['reflection_gain'] = 1.0
    lo, hi = min(perpendicular), max(perpendicular)
    material['palette_anchor_surface'] = hi > 0 and hi - lo >= hi * .2
    # This model shader uses its cubemap for specularity. Adding the baking
    # rig's unrelated white Blinn highlight would count specularity twice.
    material['spec'] = 0.0
    material['reflection_source'] = dict(revision='owned-fp-cubemap-v1', shader=tag.name,
        perpendicular_tint=list(perpendicular), parallel_tint=list(parallel),
        perpendicular_brightness=pb, parallel_brightness=qb,
        cube=material['reflect_cube'].receipt, authored_color_gain=False,
        view='Perspective ray at each source surface fragment')
    return material
