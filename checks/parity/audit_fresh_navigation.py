"""Check the exact ROM traversal graph against the fresh source graph."""

import argparse
from collections import Counter
import json
from pathlib import Path
import struct
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools'))
from halo_import import read_json, sha
from verify_halo import debug_addresses


def graph(rom, base):
    header = struct.unpack_from('<33I', rom, base + 28)
    n = header[4]
    routes = base + header[14]
    points = base + header[13]
    if not 0 < n <= 4096 or points + n * 12 != routes:
        raise ValueError('Navigation position table does not match its header')
    pos = list(struct.iter_unpack('<3i', rom[points:routes]))
    offsets = struct.unpack_from(f'<{n + 1}H', rom, routes)
    path = struct.unpack_from(f'<{offsets[-1]}H', rom, routes + 2 * len(offsets))
    shift = 12 if n > 2048 else 11
    mask = (1 << shift) - 1
    ladder = 65535 >> shift
    edges = []
    end = routes + 2 * (len(offsets) + offsets[-1])
    spawns = base + header[15]
    if ((end + 3) & ~3) != spawns or any(rom[end:spawns]):
        raise ValueError('Navigation table does not terminate before the spawn table')
    if offsets[0] != 0 or tuple(sorted(offsets)) != offsets:
        raise ValueError('Incorrect navigation offsets')
    for start, stop in zip(offsets, offsets[1:]):
        if stop - start > 255:
            raise ValueError('Navigation adjacency exceeds the bot search mark size')
        edges.append([(e & mask, 31 if e >> shift == ladder else e >> shift) for e in path[start:stop]])
    if any(target >= n for row in edges for target, _ in row) or 65535 in path:
        raise ValueError('Incorrect navigation destination')
    return pos, edges, shift


def audit(manifest, fresh):
    build = read_json(manifest)
    rom = ROOT / build['rom']
    if sha(rom) != build['sha256']:
        raise ValueError('Selected ROM SHA changed')
    data = rom.read_bytes()
    receipt = read_json(ROOT / build['import_receipt'])
    addr, = debug_addresses(ROOT / build['elf'], ('_arena_pack',))
    base = addr - 0x07000000
    result = {}
    for index, row in enumerate(receipt['arenas']):
        key = row['map']
        location = base + struct.unpack_from('<I', data, base + 8 + index * 4)[0]
        baked_map = fresh / 'build/gen/maps' / key
        traversal = read_json(baked_map / 'traversal_cache.json')['result']
        stats = read_json(baked_map / 'world_stats.json')
        pos, edges, shift = graph(data, location)
        original_pos, differences = [], []
        ox, oy, oz = (round(value * 256) for value in stats.get('map_offset') or (0, 0, 0))
        coords = iter(traversal['nodes'])
        for x, y, z in zip(coords, coords, coords, strict=True):
            original_pos.append(tuple(round(value * 3.048 * 256) for value in (x + ox, y + oz, -z - oy)))
        if pos[:len(original_pos)] != original_pos:
            raise ValueError(f'{key}: ROM source navigation positions differ')
        kinds = traversal['kinds']
        source_total = 0
        for source, (first, end) in enumerate(zip(traversal['start'], traversal['start'][1:])):
            expected = Counter((traversal['list'][i], kinds[i]) for i in range(first, end))
            actual = Counter((target, 2 if kind == 31 else int(bool(kind))) for target, kind in edges[source]
                             if target < len(original_pos))
            moved_toward_goal = len([target for target, _ in edges[source] if target >= len(original_pos)])
            source_total += sum(expected.values())
            for (target, kind), count in expected.items():
                visit = kind if kind in (1, 2) else 0
                if actual[target, visit] < count:
                    differences.append((source, target, kind, moved_toward_goal))
        geometry = row['geometry']['traversal']
        if shift != geometry['index_bits'] or len(pos) != geometry['nodes']:
            raise ValueError(f'{key}: ROM navigation header and build receipt differ')
        blocked = {(row['start'], row['end']) for row in geometry.get('blocked_ladder_routes', [])}
        if {(source, target) for source, target, kind, _ in differences if kind == 2} != blocked:
            raise ValueError(f'{key}: missing ladder edges differ from the source barrier checks')
        if any(kind == 1 for _, _, kind, _ in differences):
            raise ValueError(f'{key}: source portal edge missing')
        result[key] = dict(encoding_bits=shift, source_points=len(original_pos), rom_points=len(pos),
                           source_edges=source_total, rom_edges=sum(map(len, edges)),
                           source_edges_removed=differences,
                           edges_per_point_max=max(map(len, edges)),
                           routed_race_checkpoints=len(geometry['race_routes']))
    return dict(rom_sha256=build['sha256'], maps=result)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('manifest', type=Path)
    parser.add_argument('fresh', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    result = audit(args.manifest, args.fresh)
    args.output.write_text(json.dumps(result, indent=2) + '\n', encoding='utf-8')
    print(f"Verified exact ROM traversal encoding across {len(result['maps'])} maps")


if __name__ == '__main__':
    main()
