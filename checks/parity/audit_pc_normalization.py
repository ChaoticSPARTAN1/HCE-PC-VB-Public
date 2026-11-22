"""Audit private PC converter outputs against the six owned retail map caches."""

import argparse
from collections import Counter
import json
from pathlib import Path
import struct
import sys

from audit_editions import compare, item_names, map_structure, pc_render_triangles, vehicle_names, xbox_render_triangles


def compare_rows(retail, normalized):
    rows = compare(retail, normalized)
    return dict(retail=rows["xbox"], normalized=rows["pc"], shared_exact=rows["shared_exact"],
                retail_only=rows["xbox_only"], normalized_only=rows["pc_only"])


def inventory(receipt, retail_maps, extracted_maps, extractor, pc_cache):
    normalized = json.loads(receipt.read_text(encoding="utf-8"))
    result = {}
    for key, source_digest in normalized["files"].items():
        package = extracted_maps / key
        meta = json.loads((package / "map.json").read_text(encoding="utf-8"))
        if meta["source"]["sha256"] != source_digest:
            raise ValueError(f"{key}: extracted map does not match the private converter receipt")
        cache = pc_cache(key, retail_maps)
        scenario, = [tag for tag in cache.map.tags if tag.group_name == "scnr"]
        source = extractor.__new__(extractor)
        source.c, source.scen = cache, scenario.address
        raw_spawns = source.spawns()
        raw_flags = source.netgame_flags()
        raw_items = source.items()
        raw_vehicles = source.objects()["vehicles"]["instances"]
        pc_collision = map_structure(cache, source, source.rows(source.scen, "Scenario", "structure bsps", limit=64))
        pc_faces = pc_render_triangles(cache, source)
        files = tuple(json.loads((package / filename).read_text(encoding="utf-8")) for filename in
                      ("spawns.json", "netgame.json", "items.json", "objects.json", "collision.json"))
        spawns, flags, items, objects, collision = files
        normalized_faces = xbox_render_triangles((package / "render_mesh.bin").read_bytes())
        normalized_vehicles = objects["vehicles"]["instances"]
        result[key] = dict(retail_version=struct.unpack_from("<I", cache.map.data, 4)[0],
                           normalized_version=meta["source"]["version"], normalized_sha256=source_digest,
                           triangles=dict(retail=pc_faces.total(), normalized=normalized_faces.total(),
                                          shared_exact=(pc_faces & normalized_faces).total()),
                           collision_equal={field: pc_collision[field] == collision[field] for field in pc_collision},
                           collision_material_changes=[dict(index=index, retail=retail, normalized=converted)
                               for index, (retail, converted) in enumerate(zip(pc_collision["materials"],
                                   collision["materials"], strict=True)) if retail != converted],
                           spawns=compare_rows(raw_spawns, spawns), flags=compare_rows(raw_flags, flags["flags"]),
                           items=compare_rows(raw_items, items["equipment"]),
                           vehicles=compare_rows(raw_vehicles, normalized_vehicles),
                           retail_item_names=item_names(raw_items), normalized_item_names=item_names(items["equipment"]),
                           retail_vehicle_names=vehicle_names(raw_vehicles),
                           normalized_vehicle_names=vehicle_names(normalized_vehicles),
                           original_race_checkpoints=Counter(row["type"] for row in raw_flags)[3])
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gba", type=Path, required=True)
    parser.add_argument("--retail-maps", type=Path, required=True)
    parser.add_argument("--extracted-maps", type=Path, required=True)
    parser.add_argument("--converter-receipt", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    tools = args.gba / "tools"
    sys.path[:0] = [str(tools / "extract"), str(tools / "bake/audio")]
    from extract_map import Extractor
    from pcmap import PCCache

    result = inventory(args.converter_receipt, args.retail_maps, args.extracted_maps, Extractor, PCCache)
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(f"Audited retail source conversions for {len(result)} PC maps")


if __name__ == "__main__":
    main()
