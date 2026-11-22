"""Compare original Xbox extraction data with original retail PC scenarios."""

import argparse
from collections import Counter
import json
from pathlib import Path
import struct
import sys


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def freeze(row):
    return json.dumps(row, sort_keys=True, separators=(",", ":"))


def compare(left, right):
    left_rows = Counter(map(freeze, left))
    right_rows = Counter(map(freeze, right))
    return dict(xbox=len(left), pc=len(right), shared_exact=sum((left_rows & right_rows).values()),
                xbox_only=sum((left_rows - right_rows).values()), pc_only=sum((right_rows - left_rows).values()))


def item_names(items):
    return Counter(item["item"].rsplit(chr(92), 1)[-1] for row in items for item in row["items"] if item["item"])


def vehicle_names(vehicles):
    return Counter(row["tag"].rsplit(chr(92), 1)[-1] for row in vehicles if row["tag"])


def map_structure(cache, source, bsp_rows):
    if len(bsp_rows) != 1:
        raise ValueError(f"{cache.name}: expected one retail PC multiplayer BSP")
    row, = bsp_rows
    start, size, base = struct.unpack("<iiI", cache.read(row, 12))
    if start < 2048 or size < 4 or start + size > len(cache.map.data):
        raise ValueError(f"{cache.name}: invalid retail PC BSP segment")
    data = cache.map.data[start:start + size]
    tag = cache.dependency(row + cache.fields("ScenarioBSP")["structure bsp"])
    tag.address, = struct.unpack_from("<I", data)
    tag_read = cache.read

    def read(address, size):
        relative = address - base
        if 0 <= relative <= relative + size <= len(data):
            return data[relative:relative + size]
        return tag_read(address, size)

    cache.read = read
    source.bsp = tag
    source.bo = cache.fields("ScenarioStructureBSP")
    return source.collision()


def xbox_render_triangles(mesh):
    header, vertex_count, triangle_count, _ = struct.unpack_from("<8s3I", mesh)
    if header != b"HCEMESH1" or len(mesh) != 20 + 52 * vertex_count + 16 * triangle_count:
        raise ValueError("Invalid Xbox geometry extraction")
    vertices = [row[:3] for row in struct.iter_unpack("<13f", mesh[20:20 + 52 * vertex_count])]
    return Counter(tuple(sorted(vertices[i] for i in row[:3]))
                   for row in struct.iter_unpack("<4I", mesh[20 + 52 * vertex_count:]))


def pc_render_triangles(cache, source):
    result = Counter()
    fields = cache.fields("ScenarioStructureBSPMaterial")
    lightmaps = cache.fields("ScenarioStructureBSPLightmap")
    surface_rows = source.rows(source.bsp.address, "ScenarioStructureBSP", "surfaces", limit=200000)
    surfaces = tuple(struct.iter_unpack("<3h", cache.read(surface_rows[0], len(surface_rows) * 6)))
    for lightmap in source.rows(source.bsp.address, "ScenarioStructureBSP", "lightmaps", limit=256):
        for material in cache.block(lightmap + lightmaps["materials"], "ScenarioStructureBSPMaterial"):
            first, count = struct.unpack("<ii", cache.read(material + fields["surfaces"], 8))
            if not count:
                continue
            vertices, = struct.unpack("<I", cache.read(material + fields["rendered vertices count"], 4))
            byte_count, _, _, pointer, _ = struct.unpack("<5I", cache.read(material + fields["uncompressed vertices"], 20))
            if not 0 <= first <= first + count <= len(surfaces) or not 0 < vertices <= 65535 or byte_count < 56 * vertices:
                raise ValueError(f"{cache.name}: invalid retail PC material vertex block")
            positions = [row[:3] for row in struct.iter_unpack("<14f", cache.read(pointer, 56 * vertices))]
            for face in surfaces[first:first + count]:
                if min(face) < 0 or max(face) >= vertices:
                    raise ValueError(f"{cache.name}: invalid retail PC material triangle")
                result[tuple(sorted(positions[i] for i in face))] += 1
    return result


def compare_editions(xbox_maps, pc_maps, names, extractor, pc_cache):
    result = {}
    for name in names:
        folder = xbox_maps / name
        cache = pc_cache(name, pc_maps)
        scenario = next(tag for tag in cache.map.tags if tag.group_name == "scnr")
        source = extractor.__new__(extractor)
        source.c = cache
        source.scen = scenario.address
        pc = dict(spawns=source.spawns(), flags=source.netgame_flags(), items=source.items(), objects=source.objects())
        xbox = dict(spawns=read_json(folder / "spawns.json"), flags=read_json(folder / "netgame.json")["flags"],
                    items=read_json(folder / "items.json")["equipment"], objects=read_json(folder / "objects.json"))
        xbox_vehicles = xbox["objects"]["vehicles"]["instances"]
        pc_vehicles = pc["objects"]["vehicles"]["instances"]
        objects = {kind: compare(xbox["objects"][kind]["instances"], pc["objects"][kind]["instances"])
                   for kind in xbox["objects"]}
        bsp_rows = source.rows(source.scen, "Scenario", "structure bsps", limit=64)
        bsp_offset = cache.fields("ScenarioBSP")["structure bsp"]
        pc_bsps = [cache.dependency(row + bsp_offset).name for row in bsp_rows]
        pc_collision = map_structure(cache, source, bsp_rows)
        xbox_collision = read_json(folder / "collision.json")
        xbox_faces = xbox_render_triangles((folder / "render_mesh.bin").read_bytes())
        pc_faces = pc_render_triangles(cache, source)
        geometry = dict(xbox_triangles=xbox_faces.total(), pc_triangles=pc_faces.total(),
                        matching_triangle_positions=(xbox_faces & pc_faces).total(),
                        collision_fields_equal={key: xbox_collision[key] == value for key, value in pc_collision.items()
                                                if key in xbox_collision and isinstance(value, list)})
        result[name] = dict(spawns=compare(xbox["spawns"], pc["spawns"]), flags=compare(xbox["flags"], pc["flags"]),
                            items=compare(xbox["items"], pc["items"]), objects=objects, geometry=geometry,
                            xbox_items=dict(sorted(item_names(xbox["items"]).items())),
                            pc_items=dict(sorted(item_names(pc["items"]).items())),
                            xbox_vehicles=dict(sorted(vehicle_names(xbox_vehicles).items())),
                            pc_vehicles=dict(sorted(vehicle_names(pc_vehicles).items())),
                            xbox_bsp=read_json(folder / "map.json")["bsp_tag"], pc_bsp=pc_bsps,
                            raw_pc_cache_version=struct.unpack_from("<I", cache.map.data, 4)[0])
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gba", type=Path, required=True)
    parser.add_argument("--xbox-extractions", type=Path, required=True)
    parser.add_argument("--pc-maps", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    tools = args.gba / "tools"
    sys.path[:0] = [str(tools / "extract"), str(tools / "bake/audio")]
    from extract_map import Extractor
    from mapcache import MULTIPLAYER
    from pcmap import PCCache

    names = [name for name, _, edition in MULTIPLAYER if edition == "xbox"]
    result = compare_editions(args.xbox_extractions, args.pc_maps, names, Extractor, PCCache)
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(f"Compared scenario placements on {len(result)} maps shared by the two original editions")


if __name__ == "__main__":
    main()
