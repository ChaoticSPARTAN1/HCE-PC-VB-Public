"""Read-only access to the owned Xbox caches: tags, bitmaps, models, animations.

Pure Python (struct + Pillow). The cache/tag-layout/bitmap readers are the CC0
Halo64 helpers in cc0/ (pinned by SHA-256 below); everything above them is
original to this project. Model/animation decoding follows the layouts Invader
documents: compressed vertex normals, triangle strips, node/parent hierarchies
and the uncompressed "node rotation/transform/scale" channel streams.
"""
import hashlib
import math
import struct
import sys
from pathlib import Path

from PIL import Image

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import sources  # noqa: E402
from cc0 import xboxmap, tagdefs, bitmaps  # noqa: E402

PINNED = {
    'xboxmap.py': '2c45a927aa5003782fbbdcd8db72e6b1c7b249c192135b3802b38f8202717def',
    'tagdefs.py': '35bad3a73437fd8dc057d747bcd29572d67d65370b92c3201272eae3dbaec9cc',
    'bitmaps.py': 'f361f41169a2cc9625e66bbdd692dc8dd0f689e61a92d3f93c53a1109b5b41c5',
}
for _name, _sha in PINNED.items():
    _got = hashlib.sha256((HERE / 'cc0' / _name).read_bytes()).hexdigest()
    if _got != _sha:
        raise RuntimeError('cc0/%s differs from the reviewed copy' % _name)

xboxmap.MAX_MAP_BYTES = 128 << 20
xboxmap.MAX_MAP_FILE_BYTES = 65 << 20
bitmaps.DEFINITIONS = sources.DEFINITIONS

_DEFS = None


def definitions():
    global _DEFS
    if _DEFS is None:
        _DEFS = tagdefs.TagDefinitions(sources.DEFINITIONS)
    return _DEFS


def unpack_normal(n):
    def signed(v, b):
        return (v - (1 << b) if v & (1 << (b - 1)) else v) / ((1 << (b - 1)) - 1)
    return (signed(n & 2047, 11), signed((n >> 11) & 2047, 11), signed((n >> 22) & 1023, 10))


class Cache:
    """One owned cache file plus Invader field layouts."""

    def __init__(self, name):
        self.name = name
        self.path = sources.cache_path(name)
        self.defs = definitions()
        self.map = xboxmap.XboxMap(self.path)
        self.by_name = {(t.group_name, t.name): t for t in self.map.tags}
        self._fields = {}
        self._images = {}

    # ---- raw access
    def read(self, address, size):
        return self.map.read(address, size)

    def fields(self, kind):
        if kind not in self._fields:
            self._fields[kind] = {f.name: o for o, f in self.defs.fields(kind)}
        return self._fields[kind]

    def size(self, kind):
        return self.defs.size(kind)

    def block(self, at, kind, limit=4096):
        count, pointer = struct.unpack('<iI', self.read(at, 8))
        if not 0 <= count <= limit:
            raise ValueError('block count %d outside limit for %s' % (count, kind))
        size = self.size(kind)
        if count:
            self.read(pointer, count * size)
        return [pointer + i * size for i in range(count)]

    def dependency(self, at, group=None):
        datum = struct.unpack('<I', self.read(at + 12, 4))[0]
        tag = self.map.tag(datum)
        if group and tag is not None and tag.group_name != group:
            raise ValueError('dependency is %s, wanted %s' % (tag.group_name, group))
        return tag

    def tag(self, group, name):
        t = self.by_name.get((group, name))
        if t is None:
            raise KeyError('%s %s not in %s.map' % (group, name, self.name))
        return t

    def find(self, group, needle):
        return [t for t in self.map.tags if t.group_name == group and needle in t.name]

    def value(self, address, kind, field, fmt):
        return struct.unpack(fmt, self.read(address + self.fields(kind)[field], struct.calcsize(fmt)))

    def string(self, address):
        return self.read(address, 32).split(b'\0')[0].decode('ascii', 'replace')

    # ---- bitmaps
    def bitmap_count(self, tag):
        return len(self.block(tag.address + self.fields('Bitmap')['bitmap data'], 'BitmapData', 512))

    def image(self, tag, index=0, target=2048):
        key = (tag.datum & 0xffffffff, index, target)
        if key not in self._images:
            rows = self.block(tag.address + self.fields('Bitmap')['bitmap data'], 'BitmapData', 512)
            img = bitmaps.BitmapImage(self.read(rows[index], self.size('BitmapData')))
            if not (0 < img.width <= 4096 and 0 < img.height <= 4096 and img.depth == 1):
                raise ValueError('unsupported bitmap dimensions')
            self._images[key] = bitmaps.decode(self.map, img, target).convert('RGBA')
        return self._images[key].copy()

    def sprites(self, tag, sequence):
        """Frames of one bitmap sequence as (image, meta) tuples (sprite plate crops or whole bitmaps)."""
        bf = self.fields('Bitmap')
        seqs = self.block(tag.address + bf['bitmap group sequence'], 'BitmapGroupSequence', 512)
        if not 0 <= sequence < len(seqs):
            raise IndexError('sequence %d of %s' % (sequence, tag.name))
        seq = seqs[sequence]
        sprites = self.block(seq + self.fields('BitmapGroupSequence')['sprites'], 'BitmapGroupSprite', 512)
        out = []
        if not sprites:
            first, count = self.value(seq, 'BitmapGroupSequence', 'first bitmap index', '<hh')
            for i in range(first, first + max(count, 0)):
                out.append((self.image(tag, i), dict(bitmap=i)))
            return out
        for sp in sprites:
            index = self.value(sp, 'BitmapGroupSprite', 'bitmap index', '<h')[0]
            left, right, top, bottom = struct.unpack('<4f', self.read(sp + 8, 16))
            rx, ry = struct.unpack('<2f', self.read(sp + 24, 8))
            im = self.image(tag, index)
            crop = (round(left * im.width), round(top * im.height), round(right * im.width), round(bottom * im.height))
            out.append((im.crop(crop), dict(bitmap=index, crop=crop, registration=(rx, ry))))
        return out

    # ---- fonts
    def font_glyphs(self, tag):
        """Glyphs of a font tag: {codepoint: (alpha image, advance, origin x, origin y)}."""
        ff = self.fields('Font')
        asc, desc, lead = struct.unpack('<3h', self.read(tag.address + ff['ascending height'], 6))
        chars = self.block(tag.address + ff['characters'], 'FontCharacter', 65536)
        psize, _, _, pptr, _ = struct.unpack('<5I', self.read(tag.address + ff['pixels'], 20))
        pixels = self.read(pptr, psize)
        glyphs = {}
        for a in chars:
            code, adv, bw, bh, ox, oy, _hw, _pad, off = struct.unpack('<HhhhhhHHi', self.read(a, 20))
            if bw <= 0 or bh <= 0 or off < 0 or off + bw * bh > len(pixels):
                continue
            im = Image.frombytes('L', (bw, bh), bytes(pixels[off:off + bw * bh]))
            glyphs[code] = (im, adv, ox, oy)
        return dict(ascent=asc, descent=desc, leading=lead, glyphs=glyphs)

    # ---- models
    def model_nodes(self, tag):
        nf = self.fields('ModelNode')
        nodes = []
        for a in self.block(tag.address + self.fields('Model')['nodes'], 'ModelNode', 64):
            parent = struct.unpack('<h', self.read(a + nf['parent node index'], 2))[0]
            trans = struct.unpack('<3f', self.read(a + nf['default translation'], 12))
            rot = struct.unpack('<4f', self.read(a + nf['default rotation'], 16))
            inv = struct.unpack('<13f', self.read(a + nf['scale'], 52))
            nodes.append(dict(name=self.string(a), parent=parent, translation=trans, rotation=rot, inverse=inv))
        return nodes

    def model(self, name, lod='super high', material_reader=None):
        """Parts of a 'mode' tag: dict(vertices=[(x,y,z, nx,ny,nz, u,v, node0,node1,weight)], triangles, material)."""
        tag = self.tag('mode', name)
        f = self.fields('Model')
        pf = self.fields('ModelGeometryPart')
        us, vs = struct.unpack('<2f', self.read(tag.address + f['base map u scale'], 8))
        us, vs = us or 1.0, vs or 1.0
        shader_tags = [self.dependency(a) for a in self.block(tag.address + f['shaders'], 'ModelShaderReference', 128)]
        materials = [(material_reader(self, t) if material_reader else t) for t in shader_tags]
        geometries = self.block(tag.address + f['geometries'], 'ModelGeometry', 256)
        rf = self.fields('ModelRegion')
        pp = self.fields('ModelRegionPermutation')
        lods = ['super high', 'high', 'medium', 'low', 'super low']
        order = lods[lods.index(lod):] + lods[:lods.index(lod)][::-1]
        selected = []
        regions = []
        for region in self.block(tag.address + f['regions'], 'ModelRegion', 64):
            perms = self.block(region + rf['permutations'], 'ModelRegionPermutation', 64)
            if not perms:
                continue
            for key in order:
                index = struct.unpack('<h', self.read(perms[0] + pp[key], 2))[0]
                if 0 <= index < len(geometries):
                    selected.append(index)
                    regions.append(self.string(region))
                    break
        if not selected:
            selected = list(range(len(geometries)))
            regions = [''] * len(selected)
        parts = []
        for region_name, gi in zip(regions, selected):
            for address in self.block(geometries[gi] + self.fields('ModelGeometry')['parts'], 'ModelGeometryPart', 128):
                raw = self.read(address, self.size('ModelGeometryPart'))
                shader = struct.unpack_from('<h', raw, pf['shader index'])[0]
                nv, entry, nt, ip = [struct.unpack_from('<I', raw, pf[k])[0] for k in
                                     ('vertex count', 'vertex offset', 'triangle count', 'triangle offset')]
                if not (0 <= shader < len(materials) and 0 < nv <= 32768 and nt <= 65536):
                    raise ValueError('model part bounds')
                vp = struct.unpack('<I', self.read(entry + 4, 4))[0]
                data = self.read(vp, nv * 32)
                vertices = []
                for i in range(nv):
                    x, y, z, n, _b, _t, u, v, n0, n1, w0 = struct.unpack_from('<3fIIIhhbbH', data, i * 32)
                    nx, ny, nz = unpack_normal(n)
                    vertices.append((x, y, z, nx, ny, nz, u / 32767 * us, v / 32767 * vs, n0, n1, w0))
                indices = struct.unpack('<' + 'H' * (nt + 2), self.read(ip, (nt + 2) * 2))
                triangles = []
                for i in range(nt):
                    a, b, c = indices[i:i + 3]
                    if i & 1:
                        a, b = b, a
                    if 0xffff in (a, b, c) or len({a, b, c}) < 3:
                        continue
                    triangles.append((a, b, c))
                parts.append(dict(vertices=vertices, triangles=triangles, material=materials[shader],
                                  shader=shader_tags[shader], region=region_name))
        return parts

    def markers(self, tag):
        mf = self.fields('Model')
        inst = self.fields('ModelMarkerInstance')
        out = []
        for marker in self.block(tag.address + mf['markers'], 'ModelMarker', 128):
            name = self.string(marker)
            for a in self.block(marker + self.fields('ModelMarker')['instances'], 'ModelMarkerInstance', 64):
                raw = self.read(a, self.size('ModelMarkerInstance'))
                out.append(dict(name=name, node=raw[inst['node index']],
                                translation=struct.unpack_from('<3f', raw, inst['translation']),
                                rotation=struct.unpack_from('<4f', raw, inst['rotation'])))
        return out

    # ---- animations
    def graph_nodes(self, graph):
        gf = self.fields('ModelAnimationsAnimationGraphNode')
        nodes = []
        for a in self.block(graph.address + self.fields('ModelAnimations')['nodes'], 'ModelAnimationsAnimationGraphNode', 64):
            parent = struct.unpack('<h', self.read(a + gf['parent node index'], 2))[0]
            nodes.append(dict(name=self.string(a), parent=parent if nodes else -1))
        return nodes

    def clip_names(self, graph):
        return [self.string(a) for a in self.block(graph.address + self.fields('ModelAnimations')['animations'],
                                                    'ModelAnimationsAnimation', 512)]

    def clip(self, graph, name):
        kf = self.fields('ModelAnimationsAnimation')
        rows = [a for a in self.block(graph.address + self.fields('ModelAnimations')['animations'],
                                      'ModelAnimationsAnimation', 512) if self.string(a) == name]
        if len(rows) != 1:
            raise KeyError('clip %r missing or ambiguous in %s' % (name, graph.name))
        a = rows[0]
        anim = {k: struct.unpack('<H', self.read(a + kf[k], 2))[0] for k in
                ('type', 'frame count', 'frame size', 'node count', 'flags')}
        if anim['flags'] & 1:
            raise ValueError('clip %r is compressed; not supported' % name)
        if anim['type'] == 1:
            size, _, _, pointer, _ = struct.unpack('<5I', self.read(a + kf['frame data'], 20))
            for k in ('node rotation flag data', 'node transform flag data', 'node scale flag data'):
                anim[k] = struct.unpack('<2I', self.read(a + kf[k], 8))
            return Overlay(name, anim, self.read(pointer, size))
        if anim['type'] != 0:
            raise ValueError('clip %r is a replacement animation; not supported' % name)
        for k in ('node rotation flag data', 'node transform flag data', 'node scale flag data'):
            anim[k] = struct.unpack('<2I', self.read(a + kf[k], 8))
        payload = []
        for k in ('default data', 'frame data'):
            size, _, _, pointer, _ = struct.unpack('<5I', self.read(a + kf[k], 20))
            payload.append(self.read(pointer, size))
        return Clip(name, anim, payload[0], payload[1])


class Overlay:
    """Uncompressed overlay animation (type 1): per flagged node a rotation (multiplied onto
    the base), translation (added) and/or scale (multiplied), one record per frame."""

    def __init__(self, name, anim, frames):
        self.name = name
        self.anim = anim
        self.count = anim['frame count']
        self.nodes = anim['node count']
        self.data = frames
        self.layout = []   # (node, has_rot, has_trans, has_scale)
        size = 0
        for node in range(self.nodes):
            flags = []
            for key, w in (('node rotation flag data', 8), ('node transform flag data', 12), ('node scale flag data', 4)):
                bits = anim[key]
                on = bool(bits[node // 32] & (1 << (node & 31)))
                flags.append(on)
                if on:
                    size += w
            self.layout.append((node,) + tuple(flags))
        if size != anim['frame size'] or len(frames) < size * self.count:
            raise ValueError('overlay channel layout mismatch in %s' % name)

    def frame(self, index):
        """{node: (quat or None, translation or None, scale or None)} for one frame."""
        index = max(0, min(index, self.count - 1))
        at = index * self.anim['frame size']
        out = {}
        for node, rot, trans, scale in self.layout:
            q = t = sc = None
            if rot:
                q = tuple(v / 32767 for v in struct.unpack_from('<4h', self.data, at)); at += 8
            if trans:
                t = struct.unpack_from('<3f', self.data, at); at += 12
            if scale:
                sc = struct.unpack_from('<f', self.data, at)[0]; at += 4
            if rot or trans or scale:
                out[node] = (q, t, sc)
        return out


def quat_mul(a, b):
    ax, ay, az, aw = a
    bx, by, bz, bw = b
    return (aw * bx + ax * bw + ay * bz - az * by,
            aw * by - ax * bz + ay * bw + az * bx,
            aw * bz + ax * by - ay * bx + az * bw,
            aw * bw - ax * bx - ay * by - az * bz)


def apply_overlay(channels, overlay_frame):
    """Base per-node (q, t, s) channels with an overlay frame applied as the game does."""
    out = list(channels)
    for node, (q, t, sc) in overlay_frame.items():
        bq, bt, bs = out[node]
        if q is not None:
            bq = quat_mul(q, bq)
        if t is not None:
            bt = (bt[0] + t[0], bt[1] + t[1], bt[2] + t[2])
        if sc is not None:
            bs = bs * sc
        out[node] = (bq, bt, bs)
    return out


class Clip:
    CHANNELS = (('node rotation flag data', '<4h', 8), ('node transform flag data', '<3f', 12),
                ('node scale flag data', '<f', 4))

    def __init__(self, name, anim, default, frames):
        self.name = name
        self.anim = anim
        self.default = default
        self.frames_data = frames
        self.count = anim['frame count']
        self.nodes = anim['node count']
        self.offsets = []
        fixed = dynamic = 0
        for node in range(self.nodes):
            entry = []
            for key, fmt, size in self.CHANNELS:
                bits = anim[key]
                moving = bool(bits[node // 32] & (1 << (node & 31)))
                entry.append((moving, dynamic if moving else fixed, fmt))
                if moving:
                    dynamic += size
                else:
                    fixed += size
            self.offsets.append(entry)
        if anim['frame size'] != dynamic or len(default) != fixed or len(frames) != dynamic * self.count:
            raise ValueError('animation channel layout mismatch in %s' % name)

    def frame(self, index):
        """Per-node (quaternion xyzw, translation, scale) at frame index."""
        index = max(0, min(index, self.count - 1))
        out = []
        for entry in self.offsets:
            ch = []
            for moving, offset, fmt in entry:
                data = self.frames_data if moving else self.default
                at = offset + (index * self.anim['frame size'] if moving else 0)
                ch.append(struct.unpack_from(fmt, data, at))
            q, t, s = ch
            out.append((tuple(v / 32767 for v in q), t, s[0]))
        return out


# ---- matrices (row-major 4x4 tuples)
def multiply(a, b):
    return tuple(tuple(sum(a[i][k] * b[k][j] for k in range(4)) for j in range(4)) for i in range(4))


def orientation(q, t, scale=1.0):
    x, y, z, w = (-q[0], -q[1], -q[2], q[3])
    rot = ((1 - 2 * y * y - 2 * z * z, 2 * x * y - 2 * z * w, 2 * x * z + 2 * y * w),
           (2 * x * y + 2 * z * w, 1 - 2 * x * x - 2 * z * z, 2 * y * z - 2 * x * w),
           (2 * x * z - 2 * y * w, 2 * y * z + 2 * x * w, 1 - 2 * x * x - 2 * y * y))
    return tuple(tuple(c * scale for c in rot[i]) + (t[i],) for i in range(3)) + ((0, 0, 0, 1),)


def inverse_bind(values):
    return tuple(tuple(values[1 + j * 3 + i] * values[0] for j in range(3)) + (values[10 + i],) for i in range(3)) + ((0, 0, 0, 1),)


def hierarchy(nodes, channels):
    matrices = []
    for i, (node, (q, t, s)) in enumerate(zip(nodes, channels)):
        local = orientation(q, t, s)
        p = node['parent']
        matrices.append(local if p < 0 or p >= i else multiply(matrices[p], local))
    return matrices


def transform_point(m, p):
    x, y, z = p
    return (m[0][0] * x + m[0][1] * y + m[0][2] * z + m[0][3],
            m[1][0] * x + m[1][1] * y + m[1][2] * z + m[1][3],
            m[2][0] * x + m[2][1] * y + m[2][2] * z + m[2][3])


def transform_vector(m, v):
    x, y, z = v
    return (m[0][0] * x + m[0][1] * y + m[0][2] * z,
            m[1][0] * x + m[1][1] * y + m[1][2] * z,
            m[2][0] * x + m[2][1] * y + m[2][2] * z)


def skin_parts(parts, matrices):
    """Pose model parts with per-node matrices (model node space -> world)."""
    out = []
    for p in parts:
        verts = []
        for v in p['vertices']:
            a, b, word = v[8], v[9], v[10]
            w = (word & 32767) / 32767 - (1 if word & 32768 else 0)
            na = a // 3 if a >= 0 else -1
            nb = b // 3 if b >= 0 else -1
            pos = [0.0, 0.0, 0.0]
            nrm = [0.0, 0.0, 0.0]
            for node, weight in ((na, w), (nb, 1 - w)):
                if weight <= 0 or node < 0 or node >= len(matrices):
                    continue
                m = matrices[node]
                px, py, pz = transform_point(m, v[:3])
                nx, ny, nz = transform_vector(m, v[3:6])
                pos[0] += weight * px; pos[1] += weight * py; pos[2] += weight * pz
                nrm[0] += weight * nx; nrm[1] += weight * ny; nrm[2] += weight * nz
            verts.append(tuple(pos) + tuple(nrm) + v[6:])
        out.append(dict(p, vertices=verts))
    return out


def bind_pose(cache, model_tag):
    """Skinning matrices that leave the model in its authored rest pose (identity skin)."""
    nodes = cache.model_nodes(model_tag)
    world = hierarchy(nodes, [(n['rotation'], n['translation'], 1.0) for n in nodes])
    return [multiply(w, inverse_bind(n['inverse'])) for w, n in zip(world, nodes)]


def posed_matrices(cache, model_tag, graph, clip, index, overlays=()):
    """Skinning matrices for one animation frame of a graph driving a model.
    overlays: (Overlay, frame index) pairs applied on top of the base clip's channels."""
    gnodes = cache.graph_nodes(graph)
    names = [n['name'] for n in gnodes]
    mnodes = cache.model_nodes(model_tag)
    channels = clip.frame(index)
    for ov, oi in overlays:
        channels = apply_overlay(channels, ov.frame(oi))
    world = hierarchy(gnodes, channels)
    out = []
    for n in mnodes:
        gi = names.index(n['name']) if n['name'] in names else -1
        w = world[gi] if gi >= 0 else orientation((0, 0, 0, 1), (0, 0, 0))
        out.append(multiply(w, inverse_bind(n['inverse'])))
    return out


def bounds(parts):
    lo = [math.inf] * 3
    hi = [-math.inf] * 3
    for p in parts:
        for v in p['vertices']:
            for i in range(3):
                lo[i] = min(lo[i], v[i]); hi[i] = max(hi[i], v[i])
    return lo, hi
