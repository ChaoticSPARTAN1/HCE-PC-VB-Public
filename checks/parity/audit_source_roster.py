"""Check native scenario placement coordinates against the selected local backups."""

import argparse
from collections import Counter
import json
import math
from pathlib import Path
import struct
import sys


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
from halo_import import MAPS, XBOX_MAP_COUNT, read_json, sha
from halo_pc_scenario import retail_scenario
from verify_halo import debug_addresses


VEHICLE_TYPES = {"rwarthog": 0, "c gun turret_mp": 1, "warthog": 2, "mp_warthog": 2,
                 "ghost_mp": 3, "banshee_mp": 4, "scorpion_mp": 5}
PC_WEAPONS = {"plasma cannon": 5, "plasma_cannon": 5, "fuel rod": 5, "fuel_rod": 5,
              "flame thrower": 7, "flamethrower": 7}
MODES = {1: {1, 12}, 2: {2, 12, 13, 14}, 3: {3, 12, 13, 14},
         4: {4, 12, 13, 14}, 5: {5, 12, 13}}


def world_position(row):
    x, y, z = row["position"]
    return tuple(round(value * 3.048 * 65536) for value in (x, z, -y))


def heading(radians):
    return round((radians + math.pi / 2) * 1024 / math.tau) % 1024


def read_table(data, base, offset, count, fmt):
    row = struct.Struct(fmt)
    start = base + offset
    stop = start + row.size * count
    if offset <= 0 or stop > len(data):
        raise ValueError("Scenario table points outside the ROM")
    return list(row.iter_unpack(data[start:stop]))


def compare(label, expected, actual):
    if Counter(expected) != Counter(actual):
        raise ValueError(f"{label}: ROM placement rows differ from the selected source")
    return len(actual)


def check_scenario(data, base, counts, offsets, source, label, xbox):
    spawns, flags, items, vehicles = source
    source_modes = [set(row["types"]) for row in spawns]
    slayer_teams = Counter(row["team"] for row, modes in zip(spawns, source_modes, strict=True)
                           if modes & MODES[2])
    split = min(slayer_teams[0], slayer_teams[1]) >= 2
    starts = []
    for row, modes in zip(spawns, source_modes, strict=True):
        team = row["team"]
        bits = sum(1 << bit for bit, rule in ((0, 2), (3, 4), (4, 3), (5, 5)) if modes & MODES[rule])
        if team in (0, 1) and modes & MODES[1]:
            bits |= 2 << team
        if bits:
            display_team = team if split and team in (0, 1) else 255
            starts.append((*world_position(row), heading(row["facing"]), display_team, bits))

    source_vehicles = []
    for row in vehicles:
        flags_by_mode = row["multiplayer_spawn_flags"]
        if row["not_placed"] & 1 or ((flags_by_mode or not xbox) and not flags_by_mode & 0x0F0F):
            continue
        flag = flags_by_mode or 0x0F0F
        kind = VEHICLE_TYPES[row["tag"].rsplit(chr(92), 1)[-1]]
        team = row["multiplayer_team"]
        source_vehicles.append((*world_position(row), heading(row["rotation"][0]),
                                ((flag >> 4) & 0xF0) | kind, ((flag << 4) & 0xF0) | (team if team in (0, 1) else 3)))

    ctf = [(*world_position(row), row["usage_id"]) for row in flags if row["type"] == 0]
    source_oddball = [row for row in flags if row["type"] == 2]
    primary_oddball = [world_position(row) for row in source_oddball if row["usage_id"] == 0]
    race = [world_position(row) for row in sorted(flags, key=lambda row: row["usage_id"]) if row["type"] == 3]
    race_vehicles = [(*world_position(row), heading(row["facing"]), 0, 255) for row in flags if row["type"] == 4]
    pc_items = []
    for row in items:
        if len(row["items"]) != 1:
            continue
        item = row["items"][0]["item"]
        kind = PC_WEAPONS.get(item.rsplit(chr(92), 1)[-1]) if item else None
        if kind is None:
            continue
        modes = set(row["types"])
        bits = sum(1 << bit for bit, rule in ((27, 5), (28, 3), (29, 2), (30, 1), (31, 4))
                   if modes & MODES[rule])
        if bits:
            pc_items.append((*world_position(row), bits | (row["respawn_seconds"] << 8) | kind))

    starts_count, item_count, vehicle_count, ctf_count, _, race_count, race_vehicle_count = counts
    start_at, items_at, vehicles_at, ctf_at, _, oddball_at, race_at, race_vehicles_at = offsets
    actual_items = [row for row in read_table(data, base, items_at, item_count, "<3iI") if row[3] & 255 in (5, 7)]
    checks = dict(
        starts=(starts, start_at, starts_count, "<3iHBB"),
        vehicles=(source_vehicles, vehicles_at, vehicle_count, "<3iHBB"),
        ctf=(ctf, ctf_at, ctf_count, "<3iI"),
        oddball=(primary_oddball[:1], oddball_at, 1, "<3i"),
        race=(race, race_at, race_count, "<3i"),
        race_vehicles=(race_vehicles, race_vehicles_at, race_vehicle_count, "<3iHBB"),
    )
    result = {key: compare(f"{label}/{key}", expected, read_table(data, base, offset, count, row_format))
              for key, (expected, offset, count, row_format) in checks.items()}
    if race != read_table(data, base, race_at, race_count, "<3i"):
        raise ValueError(f"{label}: Race checkpoint order differs from the selected source")
    compare(f"{label}/PC weapons", pc_items, actual_items)
    result["oddball_source_markers"] = dict(sorted(Counter(row["usage_id"] for row in source_oddball).items()))
    result["pc_weapons"] = dict(Counter("Fuel Rod" if row[3] & 255 == 5 else "Flamethrower" for row in actual_items))
    result["vehicle_kinds"] = dict(Counter(row[4] & 15 for row in source_vehicles))
    return result


def audit(manifest, baked_maps, gba, pc_maps):
    build = read_json(manifest)
    rom = ROOT / build["rom"]
    if sha(rom) != build["sha256"]:
        raise ValueError("Selected ROM does not match the build manifest")
    data = rom.read_bytes()
    pack, = debug_addresses(ROOT / build["elf"], ("_arena_pack",))
    pack -= 0x07000000
    imported = read_json(ROOT / build["import_receipt"])
    catalog = [key for key, _ in MAPS]
    if [row["map"] for row in imported["arenas"]] != catalog:
        raise ValueError("Expected the complete 19-map roster in source menu order")
    if [row["map"] for row in imported["menu"]["maps"] if row["playable"] and row["preview"]] != catalog:
        raise ValueError("Source map previews or menu order are incomplete")
    result = {}
    for index, row in enumerate(imported["arenas"]):
        key = row["map"]
        arena = pack + struct.unpack_from("<I", data, pack + 8 + 4 * index)[0]
        header = struct.unpack_from("<31I", data, arena + 28)
        pc_spawns, pc_flags, pc_items, pc_vehicles, pc_receipt = retail_scenario(gba, pc_maps, key)
        pc = pc_spawns, pc_flags, pc_items, pc_vehicles
        is_xbox = index < XBOX_MAP_COUNT
        if bool(header[29]) == is_xbox or bool(header[30]) != is_xbox:
            raise ValueError(f"{key}: ROM source edition or alternate table differs from the roster")
        counts = (*header[5:10], header[25], header[27])
        offsets = (*header[15:20], header[22], header[26], header[28])
        if is_xbox:
            package = baked_maps / key
            source = read_json(package / "map.json")["source"]
            if row["cache_sha256"] != source["sha256"]:
                raise ValueError(f"{key}: selected Xbox map differs from the baked map package")
            xbox = (read_json(package / "spawns.json"), read_json(package / "netgame.json")["flags"],
                    read_json(package / "items.json")["equipment"], read_json(package / "objects.json")["vehicles"]["instances"])
            primary = check_scenario(data, arena, counts, offsets, xbox, f"{key}/Xbox", True)
            alternate = arena + header[30]
            tables = struct.unpack_from("<15I", data, alternate)
            if row["geometry"]["pc_rules"]["cache_sha256"] != pc_receipt["cache_sha256"]:
                raise ValueError(f"{key}: selected retail PC map differs from the alternate edition receipt")
            result[key] = dict(xbox=primary, pc=check_scenario(data, alternate, tables[:7], tables[7:], pc, f"{key}/PC", False))
        else:
            result[key] = dict(pc=check_scenario(data, arena, counts, offsets, pc, f"{key}/PC", False))
            if set(result[key]["pc"]["pc_weapons"]) != {"Fuel Rod", "Flamethrower"}:
                raise ValueError(f"{key}: a source PC-exclusive weapon is missing")
    return dict(rom_sha256=build["sha256"], maps=result)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--baked-maps", type=Path, required=True)
    parser.add_argument("--gba", type=Path, required=True)
    parser.add_argument("--pc-maps", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = audit(args.manifest, args.baked_maps, args.gba, args.pc_maps)
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(f"Verified source scenario coordinates on {len(result['maps'])} maps and 13 alternate PC rules")


if __name__ == "__main__":
    main()
