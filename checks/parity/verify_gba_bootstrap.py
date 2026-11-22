"""Compare a fresh private GBA bake with source and run the native VB nav validator."""

import argparse
import json
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
from halo_import import navigation, teleport_data
from halo_source_prep import file_hash


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def compare(receipt_path, reference_baked, reference_import, rom_manifest=None):
    receipt = read(receipt_path)
    if receipt["schema"] != "halo-vb-gba-bake-v1":
        raise ValueError("Expected an isolated GBA bake receipt")
    workspace = receipt_path.parent
    baked = Path(receipt["baked"])
    if baked.resolve() != (workspace / "assets-local/baked").resolve():
        raise ValueError("The GBA bake receipt points outside its workspace")
    for filename, expected in receipt["inputs"].items():
        if file_hash(Path(filename)) != expected:
            raise ValueError(f"Private source input changed: {filename}")
    for filename, expected in receipt["tools"].items():
        if file_hash(workspace / filename) != expected:
            raise ValueError(f"Staged source tool changed: {filename}")
    for filename, expected in receipt["shared_assets"].items():
        if file_hash(workspace / filename) != expected:
            raise ValueError(f"Fresh shared asset changed: {filename}")
    rom = None
    if rom_manifest is not None:
        build = read(rom_manifest)
        native = read(ROOT / build["import_receipt"])
        bound = native["fresh_gba_bake"]
        if Path(bound["path"]).resolve() != receipt_path.resolve() or bound["sha256"] != file_hash(receipt_path):
            raise ValueError("The ROM import references a different local source bake")
        if file_hash(ROOT / build["rom"]) != build["sha256"]:
            raise ValueError("The ROM SHA-256 does not match its build manifest")
        arenas = {row["map"]: row for row in native["arenas"]}
        if not arenas.keys() <= receipt["maps"].keys():
            raise ValueError("The ROM uses maps outside its fresh bake inventory")
        if any(receipt["shared_assets"].get("assets-local/baked/" + name) != digest
               for name, digest in native["asset_sha256"].items()):
            raise ValueError("The ROM reads assets outside the fresh bake receipt")
        for key, arena in arenas.items():
            fresh = receipt["maps"][key]
            stats = workspace / "build/gen/maps" / key / "world_stats.json"
            stats_digest = fresh.get("world_stats_sha256") or file_hash(stats)
            if (arena["gba_source_cache_sha256"] != fresh["source"]["sha256"] or
                    (arena["cache_sha256"] != fresh["source"]["sha256"] and
                     arena["gba_matching_payload_sha256"] != fresh["payloads"]) or
                    arena["gba_navigation_sha256"] != fresh["world_sha256"] or
                    arena["gba_navigation_stats_sha256"] != stats_digest):
                raise ValueError(f"The ROM reads geometry outside the fresh bake receipt for {key}")
        rom = dict(manifest=str(rom_manifest.resolve()), sha256=build["sha256"], maps=list(arenas))

    maps = {}
    for key, entry in receipt["maps"].items():
        package = baked.parent / "maps" / key
        world = workspace / "build/gen/maps" / key / "world_data.c"
        flags = read(package / "netgame.json")["flags"]
        stats_digest = entry.get("world_stats_sha256")
        if (file_hash(world) != entry["world_sha256"] or
                (stats_digest is not None and file_hash(world.with_name("world_stats.json")) != stats_digest) or
                file_hash(world.with_name("traversal_cache.json")) != entry["traversal_sha256"]):
            raise ValueError(f"Fresh nav files changed for {key}")
        _, _, _, _, nav = navigation(world, read(package / "spawns.json"), flags, teleport_data(flags),
                                     read(package / "collision.json"), workspace, key)
        reference = reference_baked.parent / "maps" / key
        reference_world = reference_baked.parent.parent / "build/gen/maps" / key / "world_data.c"
        payloads = {}
        for filename, expected in entry["payloads"].items():
            actual = file_hash(package / filename)
            if actual != expected:
                raise ValueError(f"Fresh map package changed for {key}: {filename}")
            payloads[filename] = actual == file_hash(reference / filename)
        maps[key] = dict(vb_validated_navigation=nav, extraction_matches_reference=payloads,
                         same_world_sha256=file_hash(reference_world) == entry["world_sha256"],
                         same_traversal_sha256=file_hash(reference_world.with_name("traversal_cache.json")) ==
                         entry["traversal_sha256"])

    assets = {}
    for filename, expected in read(reference_import)["asset_sha256"].items():
        path = baked / filename
        digest = file_hash(path) if path.is_file() else None
        assets[filename] = dict(present=digest is not None, equal=digest == expected, sha256=digest,
                                reference_sha256=expected)
    return dict(bake_receipt=str(receipt_path.resolve()), rom=rom, maps=maps, assets=assets)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("receipt", type=Path)
    parser.add_argument("--reference-baked", type=Path, required=True)
    parser.add_argument("--reference-import", type=Path, required=True)
    parser.add_argument("--rom-manifest", type=Path, help="Build manifest with absolute or project-relative paths")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = compare(args.receipt, args.reference_baked, args.reference_import, args.rom_manifest)
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(f"VB validated {len(result['maps'])} fresh navigation graphs")
    print(f"Fresh VB prerequisite files: {sum(item['present'] for item in result['assets'].values())}/"
          f"{len(result['assets'])} present, {sum(item['equal'] for item in result['assets'].values())} byte-identical")


if __name__ == "__main__":
    main()
