"""Read exact release ROMs and compare their content to local source receipts."""

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import struct
import subprocess


ROOT = Path(__file__).resolve().parents[2]
NM = ROOT / "tools-local/vuengine-tools/win/gcc/bin/v810-nm.exe"
ROM_BASE = 0x07000000
ASSETS = {
    "arenas.bin": "_arena_pack",
    "rings.bin": "_halo_ring_pack",
    "menu_music.bin": "_halo_menu_pcm",
    "combat_audio.bin": "_halo_combat_pcm",
}
MODE_BITS = {"slayer": 0, "ctf": 1, "king": 2, "oddball": 3}


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def sha(data):
    return hashlib.sha256(data).hexdigest()


def offsets(elf):
    addresses = {}
    for line in subprocess.check_output([str(NM), "-n", str(elf)], text=True).splitlines():
        fields = line.split()
        if len(fields) == 3 and fields[2] in ASSETS.values():
            addresses[fields[2]] = int(fields[0], 16) - ROM_BASE
    if set(addresses) != set(ASSETS.values()) or min(addresses.values()) < 0:
        raise ValueError(f"Expected native asset symbols in {elf}")
    return addresses


def arena_content(rom, arena_offset, arenas):
    magic, count = struct.unpack_from("<2I", rom, arena_offset)
    if magic != 0x4B504E41 or count != len(arenas):
        raise ValueError("ROM arena table does not match the import receipt")
    result = {}
    for index, row in enumerate(arenas):
        relative, = struct.unpack_from("<I", rom, arena_offset + 8 + 4 * index)
        base = arena_offset + relative
        magic, title, *fields = struct.unpack_from("<I24s33I", rom, base)
        title = title.rstrip(b"\x00").decode("ascii")
        if magic != 0x414E5249 or title != row["title"].upper():
            raise ValueError(f"Arena header mismatch at index {index}: {title}")
        positions = fields[7]
        vehicle_offset = fields[17]
        teleports = fields[20]
        kind_mask = 15 if fields[10] >= 144 else 31
        by_kind = Counter()
        for vehicle in range(positions):
            *_, kind_mode, _ = struct.unpack_from("<3iHBB", rom, base + vehicle_offset + 16 * vehicle)
            by_kind[kind_mode & kind_mask] += 1
        result[row["map"]] = dict(title=title, pickups=fields[6], vehicle_positions=positions,
                                  vehicle_kinds=dict(sorted(by_kind.items())), teleport_routes=teleports)
    return result


def inspect_build(name, info):
    manifest = read_json(ROOT / info["manifest"])
    receipt_path = ROOT / manifest["import_receipt"]
    receipt = read_json(receipt_path)
    rom = (ROOT / manifest["rom"]).read_bytes()
    expected_bytes = (16 if name == "all-maps" else 4) * 1024 * 1024
    if sha(rom) != manifest["sha256"] or sha(rom) != info["sha256"] or len(rom) != expected_bytes:
        raise ValueError(f"Release ROM hash or size mismatch for {name}")

    addresses = offsets(ROOT / manifest["elf"])
    payloads = {}
    for filename, symbol in ASSETS.items():
        data = (receipt_path.parent / filename).read_bytes()
        offset = addresses[symbol]
        if not data or rom[offset:offset + len(data)] != data:
            raise ValueError(f"{name} contains different bytes from its generated {filename}")
        payloads[filename] = dict(bytes=len(data), sha256=sha(data))

    maps = arena_content(rom, addresses["_arena_pack"], receipt["arenas"])
    menu = receipt["menu"]["maps"]
    if list(maps) != info["maps"] or {row["map"] for row in menu if row["playable"]} != set(maps):
        raise ValueError(f"Incorrect playable map roster for {name}")
    if len(menu) != 19 or not all(row["preview"] for row in menu):
        raise ValueError(f"Incomplete map card roster for {name}")
    return dict(bytes=len(rom), sha256=info["sha256"], maps=maps, map_previews=len(menu), payloads=payloads,
                first_person_weapons=list(receipt["first_person_frames"]),
                third_person_weapons=list(receipt["third_person_frames"]))


def inspect_source(baked_maps, maps):
    result = {}
    for name in maps:
        folder = baked_maps / name
        flags = read_json(folder / "netgame.json")["flags"]
        vehicles = read_json(folder / "objects.json")["vehicles"]["instances"]
        spawns = read_json(folder / "spawns.json")
        allowed = {}
        default = {}
        for mode, bit in MODE_BITS.items():
            eligible = [row for row in vehicles if not row["not_placed"] & 1
                        and row["multiplayer_spawn_flags"] & (1 << (bit + 8))]
            allowed[mode] = dict(sorted(Counter(row["tag"] for row in eligible).items()))
            default[mode] = dict(sorted(Counter(row["tag"] for row in eligible
                                                if row["multiplayer_spawn_flags"] & (1 << bit)).items()))
        result[name] = dict(race_checkpoints=sum(row["type"] == 3 for row in flags),
                            race_vehicle_points=sum(row["type"] == 4 for row in flags),
                            race_player_starts=sum(bool(set(row["types"]) & {5, 12, 13}) for row in spawns),
                            vehicle_positions=dict(sorted(Counter(row["tag"] for row in vehicles).items())),
                            allowed_vehicles=allowed, default_vehicles=default)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("release", type=Path, help="Release builds.json")
    parser.add_argument("--baked-maps", type=Path, required=True, help="Local source map extraction receipts")
    parser.add_argument("--output", type=Path, required=True, help="Write results under a private build folder")
    args = parser.parse_args()
    builds = {name: inspect_build(name, info) for name, info in read_json(args.release).items()}
    bundle = builds["all-maps"]["maps"]
    packs = Counter(map_name for name, build in builds.items() if name != "all-maps"
                    for map_name in build["maps"])
    if len(builds) != 9 or packs != Counter(bundle.keys()) or len(bundle) != 19:
        raise ValueError("Eight cartridge packs must cover each of the 19 bundled maps exactly once")
    output = dict(builds=builds, source_scenarios=inspect_source(args.baked_maps, bundle))
    args.output.write_text(json.dumps(output, indent=2) + "\n", encoding="utf-8")
    print(f"Verified {len(packs)} maps in {len(builds) - 1} cartridge ROMs and one emulator ROM")


if __name__ == "__main__":
    main()
