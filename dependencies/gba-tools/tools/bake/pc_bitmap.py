"""Read the images of a bitmap tag from the user's own retail Halo PC files (read only).

Used for the six PC-only multiplayer map cards: the retail PC ui.map (cache v7)
holds ui\\shell\\bitmaps\\mp_map_grafix with 21 plates, the Xbox ui.map only 14.
In the retail PC build the bitm tag and its "bitmap data" records sit in ui.map
(read through audio/pcmap.py), but images flagged "external" keep their pixels
in the shared bitmaps.map resource file. Their "pixel data offset" is then an
absolute offset into bitmaps.map, and "pixel data size" its length; every such
range is checked against bitmaps.map's resource table before it is read.

Checked on the user's retail files (build 01.00.00.0564): all 21 plates are
256x128 DXT1, flags 0x183 (power of two, compressed, "make it actually work",
external), no mipmaps, 16384 bytes each, one bitmaps.map resource apiece
(named <tag path>_<image index>). The swizzled flag is clear: PC pixels are
linear, so the CC0 decoder (cc0/bitmaps.py) decodes them as they are.
"""
import contextlib
import struct
import sys
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE / 'audio'))
from cc0 import bitmaps  # noqa: E402
import pcmap  # noqa: E402

FLAG_EXTERNAL = 1 << 8          # Invader BitmapDataFlags: "external" (data in bitmaps.map)
RESOURCE_BITMAPS = 1            # bitmaps.map header type
MAX_RESOURCES = 1 << 16
MAX_NAMES = 16 << 20
MAX_IMAGE = 16 << 20


def _resources(path):
    """[(offset, size, name)] of a retail PC bitmaps.map, from its header and tables only."""
    path = Path(path)
    total = path.stat().st_size
    with path.open('rb') as f:              # read-only
        head = f.read(16)
        if len(head) < 16:
            raise ValueError('%s: too small for a resource map' % path.name)
        kind, names_at, table_at, count = struct.unpack('<4I', head)
        if kind != RESOURCE_BITMAPS:
            raise ValueError('%s: resource map type %d, expected %d (bitmaps)' % (path.name, kind, RESOURCE_BITMAPS))
        if not 0 < count <= MAX_RESOURCES or table_at + count * 12 > total or names_at >= total:
            raise ValueError('%s: resource table outside the file' % path.name)
        f.seek(table_at)
        table = f.read(count * 12)
        names_end = table_at if table_at > names_at else total
        f.seek(names_at)
        names = f.read(min(names_end - names_at, MAX_NAMES))
    out = []
    for i in range(count):
        name_at, size, offset = struct.unpack_from('<3I', table, i * 12)
        if offset + size > total:
            raise ValueError('%s: resource %d outside the file' % (path.name, i))
        end = names.find(b'\0', name_at)
        name = names[name_at:end].decode('latin-1') if 0 <= name_at < len(names) and end >= 0 else ''
        out.append((offset, size, name))
    return out


def _records(folder, tag_name, defs=None):
    """(ui cache, [BitmapImage]) for the bitm tag `tag_name` in folder\\ui.map."""
    cache = pcmap.PCCache('ui', folder=folder, defs=defs)
    tag = cache.tag('bitm', tag_name)
    rows = cache.block(tag.address + cache.fields('Bitmap')['bitmap data'], 'BitmapData', 512)
    size = cache.size('BitmapData')
    images = []
    for r in rows:
        img = bitmaps.BitmapImage(cache.read(r, size))
        if not (0 < img.width <= 4096 and 0 < img.height <= 4096 and img.depth == 1):
            raise ValueError('%s: unsupported bitmap dimensions' % tag_name)
        images.append(img)
    return cache, images


def check_plates(folder, tag_name, defs=None):
    """['ok' or a reason] per image of the tag, without decoding (installer validation)."""
    folder = Path(folder)
    _, images = _records(folder, tag_name, defs)
    resources = None
    out = []
    for img in images:
        if not 0 < img.size <= MAX_IMAGE:
            out.append('pixel data size %d out of bounds' % img.size)
        elif img.flags & FLAG_EXTERNAL:
            if resources is None:
                if not (folder / 'bitmaps.map').is_file():
                    raise FileNotFoundError('bitmaps.map not found in %s' % folder)
                resources = _resources(folder / 'bitmaps.map')
            inside = any(o <= img.offset and img.offset + img.size <= o + n for o, n, _ in resources)
            out.append('ok' if inside else 'pixel data not inside a bitmaps.map resource')
        else:
            out.append('ok')
    return out


def read_plates(folder, tag_name, defs=None):
    """Return a list of PIL RGBA images, one per image of the bitm tag (full resolution)."""
    folder = Path(folder)
    cache, images = _records(folder, tag_name, defs)
    resources = None
    out = []
    external = any(i.flags & FLAG_EXTERNAL for i in images)
    with (open(folder / 'bitmaps.map', 'rb') if external else contextlib.nullcontext()) as f:   # read-only
        for i, img in enumerate(images):
            if not 0 < img.size <= MAX_IMAGE:
                raise ValueError('%s[%d]: pixel data size %d out of bounds' % (tag_name, i, img.size))
            if img.flags & FLAG_EXTERNAL:
                if resources is None:
                    resources = _resources(folder / 'bitmaps.map')
                if not any(o <= img.offset and img.offset + img.size <= o + n for o, n, _ in resources):
                    raise ValueError('%s[%d]: pixel data not inside a bitmaps.map resource' % (tag_name, i))
                f.seek(img.offset)
                blob = f.read(img.size)
            else:
                blob = cache.map.data[img.offset:img.offset + img.size]
            if len(blob) != img.size:
                raise ValueError('%s[%d]: pixel data truncated' % (tag_name, i))
            img.data, img.offset = blob, 0
            out.append(bitmaps.decode(SimpleNamespace(data=blob), img, max(img.width, img.height)).convert('RGBA'))
    return out

