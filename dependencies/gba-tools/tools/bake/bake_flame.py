"""Bake all original PC cloud-fire frames, never an authored gradient jet.

The source particle-system attachment/state contract is retained separately
from the explicit 18x18, 15-colour, alpha-coverage GBA representation.
"""
import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from flame_source import read_source, reduce_frames, source_digest, SIZE, FRAMES
from common import out_path, Timer


def main():
    with Timer('retail PC flame particle source'):
        frames, meta = read_source()
        atlas, data, palette = reduce_frames(frames)
    meta.update(source_contract_sha256=source_digest(meta),
                palette=palette, packed_sha256=hashlib.sha256(data).hexdigest(),
                packed_bytes=len(data), image='sprites/flame.png',
                cells={'cloud_%d' % i: {'x': i % 10 * SIZE, 'y': i // 10 * SIZE,
                                      'w': SIZE, 'h': SIZE} for i in range(FRAMES)},
                sequences={'cloud': ['cloud_%d' % i for i in range(FRAMES)]},
                decals={})  # Surface scorch comes from bake_decals, not a flame billboard.
    atlas.save(out_path('sprites/flame.png'), transparency=0)
    out_path('sprites/flame_source.4bpp').write_bytes(data)
    encoded = json.dumps(meta, indent=2) + '\n'
    out_path('sprites/flame_source.json').write_text(encoded)
    out_path('sprites/flame.json').write_text(encoded)
    print('    all %d source frames at %dx%d: %d packed bytes' % (FRAMES, SIZE, SIZE, len(data)))
    return meta


if __name__ == '__main__':
    main()
