"""Read-only access to the owned retail PC caches (version 7) for sounds that
the Xbox caches do not carry (the fuel rod gun's audio lives only in the PC
multiplayer maps). Same method surface as halo.Cache so xbox_sound.SoundTag
works unchanged; tag layouts still come from the Invader definitions.

Retail PC caches are uncompressed. Tag data loads at PC_TAG_BASE. Sound
permutation sample flag 1 selects external sounds.map resources; clear flags
select inline cache bytes. Each external range is checked against that
resource map's type-2 directory before reading it.
"""
import os
import re
import struct
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import halo  # noqa: E402
import sources  # noqa: E402

PC_TAG_BASE = 0x40440000
PC_MAPS = getattr(sources, 'PC_MAPS', None) or Path(os.environ.get('HCE_GBA_PC_MAPS', sources.XBOX_MAPS.parent.parent / 'pc' / 'maps'))
MAX_FILE = 64 << 20


class _Tag:
    __slots__ = ('index', 'datum', 'group', 'name', 'address')

    @property
    def group_name(self):
        return self.group.to_bytes(4, 'big').decode('latin-1')

    def __repr__(self):
        return '<%s %s @%#x>' % (self.group_name, self.name, self.address)


class _Map:
    def __init__(self, path):
        self.path = Path(path)
        size = self.path.stat().st_size
        if not 2048 < size <= MAX_FILE:
            raise ValueError('PC cache size outside supported bounds')
        self.data = self.path.read_bytes()
        h = self.data[:2048]
        if h[:4] != b'daeh' or h[-4:] != b'toof':
            raise ValueError('not a Halo cache header')
        version, declared, _, tag_offset, tag_size = struct.unpack_from('<5I', h, 4)
        if version != 7:
            raise ValueError('expected retail PC cache version 7, got %d' % version)
        if declared != size or tag_offset < 2048 or tag_offset + tag_size > size:
            raise ValueError('PC cache tag bounds invalid')
        raw = h[0x20:0x40]
        self.name = raw.split(b'\0', 1)[0].decode('latin-1')
        if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,30}', self.name):
            raise ValueError('unsafe PC cache name')
        self.build = h[0x40:0x60].split(b'\0')[0].decode('latin-1')
        self.tag_data = self.data[tag_offset:tag_offset + tag_size]
        array, scenario, _, count = struct.unpack_from('<IiII', self.tag_data, 0)
        if not 0 < count < 8192:
            raise ValueError('PC cache tag count invalid')
        self.tags = []
        for i in range(count):
            o = array - PC_TAG_BASE + i * 32
            group, _p1, _p2, datum, name, address, _ext, _pad = struct.unpack_from('<IIIiIIII', self.tag_data, o)
            t = _Tag()
            t.index, t.datum, t.group, t.address = i, datum, group, address
            t.name = self.cstring(name)
            self.tags.append(t)

    def read(self, address, size):
        o = address - PC_TAG_BASE
        if not 0 <= o <= o + size <= len(self.tag_data):
            raise KeyError('%#x+%#x outside PC tag data' % (address, size))
        return self.tag_data[o:o + size]

    def cstring(self, address):
        o = address - PC_TAG_BASE
        return self.tag_data[o:self.tag_data.index(b'\0', o)].decode('latin-1')

    def tag(self, datum):
        if datum in (0xFFFFFFFF, -1):
            return None
        i = datum & 0xFFFF
        return self.tags[i] if 0 <= i < len(self.tags) else None


class PCCache:
    """halo.Cache look-alike over one retail PC cache."""

    def __init__(self, name, folder=None, defs=None):
        self.name = name
        self.path = Path(folder if folder is not None else PC_MAPS) / (name + '.map')
        if not self.path.is_file():
            raise FileNotFoundError('Owned PC cache not found: %s (set HCE_GBA_PC_MAPS)' % self.path)
        self.defs = defs if defs is not None else halo.definitions()
        self.map = _Map(self.path)
        self.by_name = {(t.group_name, t.name): t for t in self.map.tags}
        self._fields = {}
        self._sound_resources = None
        self._images = {}
        self._bitmap_resources = None

    value = halo.Cache.value
    sprites = halo.Cache.sprites

    def image(self, tag, index=0, target=2048):
        from types import SimpleNamespace
        from cc0 import bitmaps
        import pc_bitmap
        key = (tag.datum & 0xffffffff, index, target)
        if key not in self._images:
            rows = self.block(tag.address + self.fields('Bitmap')['bitmap data'], 'BitmapData', 512)
            if not 0 <= index < len(rows): raise IndexError('PC bitmap index outside the tag')
            image = bitmaps.BitmapImage(self.read(rows[index], self.size('BitmapData')))
            if not (0 < image.width <= 4096 and 0 < image.height <= 4096 and image.depth == 1 and 0 < image.size <= 16 << 20):
                raise ValueError('Unsupported PC bitmap dimensions/size')
            if image.flags & pc_bitmap.FLAG_EXTERNAL:
                path = self.path.parent / 'bitmaps.map'
                if self._bitmap_resources is None: self._bitmap_resources = pc_bitmap._resources(path)
                if not any(at <= image.offset and image.offset + image.size <= at + n for at, n, _ in self._bitmap_resources):
                    raise ValueError('PC bitmap pixels outside the resource directory')
                with path.open('rb') as stream:
                    stream.seek(image.offset); pixels = stream.read(image.size)
            else:
                pixels = self.map.data[image.offset:image.offset + image.size]
            if len(pixels) != image.size: raise ValueError('Truncated PC bitmap pixels')
            image.offset = 0
            self._images[key] = bitmaps.decode(SimpleNamespace(data=pixels), image, target).convert('RGBA')
        return self._images[key].copy()

    def read_sound_samples(self, flags, offset, count):
        if not 0 <= count <= 24 << 20:
            raise ValueError('PC sample size exceeds supported bounds')
        if not flags & 1:
            if not 0 <= offset <= offset + count <= len(self.map.data):
                raise ValueError('PC sound payload outside the cache')
            return bytes(self.map.data[offset:offset + count])
        resource = self.path.parent / 'sounds.map'
        if self._sound_resources is None:
            size = resource.stat().st_size
            with resource.open('rb') as stream:
                head = stream.read(16)
                if len(head) != 16: raise ValueError('Truncated sounds.map header')
                kind, names_at, table_at, n = struct.unpack('<4I', head)
                if kind != 2 or not 0 < n <= 65536 or table_at + n * 12 > size or names_at >= size:
                    raise ValueError('Invalid sounds.map resource table')
                stream.seek(table_at); table = stream.read(n * 12)
            resources = []
            for i in range(n):
                _, length, at = struct.unpack_from('<3I', table, i * 12)
                if at + length > size: raise ValueError('Sound resource outside sounds.map')
                resources.append((at, length))
            self._sound_resources = resources
        if not any(at <= offset and offset + count <= at + length for at, length in self._sound_resources):
            raise ValueError('PC sample is not contained in a sounds.map resource')
        with resource.open('rb') as stream:
            stream.seek(offset); payload = stream.read(count)
        if len(payload) != count: raise ValueError('Truncated sounds.map sample')
        return payload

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

    def string(self, address):
        return self.read(address, 32).split(b'\0')[0].decode('ascii', 'replace')
