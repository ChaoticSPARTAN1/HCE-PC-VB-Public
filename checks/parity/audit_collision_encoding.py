"""Independently compare packed ROM collision nodes against extracted originals."""

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import struct
import sys


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
from verify_halo import debug_addresses


def json_read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def source_plane(p):
    x, y, z, distance = p
    return tuple(round(value * 65536) for value in (x, z, -y, distance * 3.048))


def source_impact_families(collision):
    family_by_type = {0: 1, 1: 2, 2: 3, 5: 4, 6: 4, 7: 4, 28: 5, 29: 6}
    observed = [set() for _ in collision["planes"]]
    for reference, _, flags, _, material in collision["surfaces"]:
        if flags & 1:
            continue
        source = collision["materials"][material]["material_type"] if material >= 0 else -1
        observed[reference & 0x7FFFFFFF].add(family_by_type.get(source, 0))
    return [next(iter(group)) if len(group) == 1 else 0 for group in observed]


def audit(manifest):
    build = json_read(manifest)
    rom = (ROOT / build["rom"]).read_bytes()
    if hashlib.sha256(rom).hexdigest() != build["sha256"]:
        raise ValueError("ROM SHA-256 does not match the selected build")
    pack, = debug_addresses(ROOT / build["elf"], ("_arena_pack",))
    pack -= 0x07000000
    asset_path = ROOT / build["import_receipt"]
    receipt = json_read(asset_path)
    maps = {}
    for index, row in enumerate(receipt["arenas"]):
        key = row["map"]
        base = pack + struct.unpack_from("<I", rom, pack + 8 + 4 * index)[0]
        solid_offset, grid_offset = struct.unpack_from("<2I", rom, base + 72)
        at = base + solid_offset
        marked_count, plane_count = struct.unpack_from("<2I", rom, at)
        is_compact = bool(marked_count & (1 << 31))
        node_count = marked_count & 0x7FFFFFFF
        nodes = struct.Struct("<3H" if is_compact else "<3i")
        plane_offset = (at + 8 + node_count * nodes.size + 3) & ~3
        plane_end = plane_offset + 16 * plane_count
        impact_receipt = row["geometry"].get("collision_impact_materials")
        impact_bytes = (plane_count + 1) // 2 if impact_receipt is not None else 0
        impact_end = plane_end + impact_bytes
        if ((impact_end + 3) & ~3) != base + grid_offset:
            raise ValueError(f"{key}: invalid collision section size")
        extracted = asset_path.parent / ("" if key == "beavercreek" else key) / "extracted/collision.json"
        source = json_read(extracted)
        if len(source["nodes"]) != node_count or len(source["planes"]) != plane_count:
            raise ValueError(f"{key}: ROM/source collision counts differ")
        read_nodes = nodes.iter_unpack(rom[at + 8:at + 8 + node_count * nodes.size])
        for i, (actual, authored) in enumerate(zip(read_nodes, source["nodes"], strict=True)):
            plane, *children = authored
            expected = (plane, *(child if child >= 0 else 0xFFFF if child == -1 else 0xFFFE for child in children)) if is_compact else tuple(authored)
            if actual != expected:
                raise ValueError(f"{key}: collision branch {i} differs from the source")
        read_planes = struct.iter_unpack("<4i", rom[plane_offset:plane_end])
        if any(actual != source_plane(authored) for actual, authored in zip(read_planes, source["planes"], strict=True)):
            raise ValueError(f"{key}: ROM collision plane coefficients differ from the source conversion")
        impact_counts = None
        if impact_bytes:
            if impact_receipt["bytes"] != impact_bytes or any(rom[impact_end:base + grid_offset]):
                raise ValueError(f"{key}: invalid source impact material layout")
            actual = [(rom[plane_end + index // 2] >> (4 * (index & 1))) & 15 for index in range(plane_count)]
            if actual != source_impact_families(source):
                raise ValueError(f"{key}: ROM impact material table differs from source collision")
            impact_counts = dict(sorted(Counter(actual).items()))
        used = plane_end - at
        maps[key] = dict(packed=is_compact, node_count=node_count, plane_count=plane_count, bytes=used,
                         saved_bytes=8 + 12 * node_count + 16 * plane_count - used,
                         impact_material_bytes=impact_bytes, impact_material_planes=impact_counts)
    return dict(rom_sha256=build["sha256"], maps=maps)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = audit(args.manifest)
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    packed = sum(row["packed"] for row in result["maps"].values())
    print(f"Verified {len(result['maps'])} source collision trees, including {packed} packed trees")


if __name__ == "__main__":
    main()
