"""Read the images of an owned Halo PC HEK bitmap tag file (big-endian tag layout).

Used only for the PC-exclusive multiplayer map cards, as the optional fallback
when the retail PC ui.map + bitmaps.map are not available (pc_bitmap.py is the
primary reader; bake_map_cards.py tries it first): the Xbox ui.map (and its
normalized PC v5 copy) carry 14 `mp_map_grafix` plates, while the user's PC
install's HEK tag of the same bitmap carries 21 (the six PC maps too). Tag body
fields are big-endian; block data follows the struct in field order; pixel data
is the 'processed pixel data' blob. Decoding reuses the CC0 bitmap decoder.
"""
import struct
import sys
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import halo  # noqa: E402
from cc0 import bitmaps  # noqa: E402

HEADER = 64


def _swap_record(defs, kind, raw):
    """Byte-swap one big-endian block record into the little-endian layout the decoder expects."""
    raw = bytearray(raw)
    for offset, field in defs.fields(kind):
        if field.swap > 1:
            n = field.size * field.count
            chunk = raw[offset:offset + n]
            raw[offset:offset + n] = b''.join(chunk[i:i + field.swap][::-1] for i in range(0, n, field.swap))
    return bytes(raw)


def read_bitmap_tag(path, defs=None):
    """Return a list of PIL RGBA images, one per bitmap in the HEK tag file."""
    defs = defs if defs is not None else halo.definitions()
    data = Path(path).read_bytes()
    if len(data) < HEADER + defs.size('Bitmap') or data[HEADER - 4:HEADER] != b'blam':
        raise ValueError('not a HEK tag file: %s' % path)
    cursor = HEADER + defs.size('Bitmap')
    blocks = {}
    base = HEADER

    def visit(address, kind, prefix):
        nonlocal cursor
        for offset, field in defs.fields(kind):
            at = address + offset
            key = prefix + '.' + field.name
            if field.kind == 'struct':
                visit(at, field.struct, key)
            elif field.kind in ('TagDataOffset', 'TagReflexive'):
                count = struct.unpack_from('>i', data, at)[0]
                start = cursor
                if field.kind == 'TagDataOffset':
                    cursor += count
                else:
                    cursor += count * defs.size(field.struct)
                blocks[key] = (start, count)
                if field.kind == 'TagReflexive':
                    for i in range(count):
                        visit(start + i * defs.size(field.struct), field.struct, key + '[%d]' % i)
            elif field.kind == 'TagDependency':
                count = struct.unpack_from('>i', data, at + 8)[0]
                if count:
                    cursor += count + 1
    visit(base, 'Bitmap', 'Bitmap')
    pix_at, pix_len = blocks['Bitmap.processed pixel data']
    rows_at, rows_n = blocks['Bitmap.bitmap data']
    size = defs.size('BitmapData')
    images = []
    for i in range(rows_n):
        rec = _swap_record(defs, 'BitmapData', data[rows_at + i * size: rows_at + (i + 1) * size])
        img = bitmaps.BitmapImage(rec)
        # HEK records store the pixel offset relative to the processed-pixel blob
        img.data = data[pix_at:pix_at + pix_len]
        if img.flags & bitmaps.FLAG_SWIZZLED:
            img.flags &= ~bitmaps.FLAG_SWIZZLED   # PC tag pixels are linear
        images.append(bitmaps.decode(SimpleNamespace(data=img.data), img, max(img.width, img.height)).convert('RGBA'))
    return images
