"""Bind independently checked material and combat effects data to an exact ROM."""

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import struct
import sys


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
from halo_import import read_json
from verify_halo import debug_addresses


EXPECTED_EFFECTS = {
    0: "bullet_sparks", 2: "frag_explosion", 3: "plasma_grenade_det", 4: "rocket_explosion",
    5: "fuelrod_explosion", 6: "ar_tracer", 8: "sniper_trail", 9: "rocket_smoke",
    10: "tank_cannon_flash", 11: "tank_coax_flash", 12: "tank_shell_blast", 13: "plasma_splash",
    14: "pp_impact", 15: "overcharge_impact", 16: "bullet_dust", 17: "pellet_impact",
    18: "plasma_grenade_stick", 19: "needle_pop", 20: "needle_supercombine",
}


def inspect_materials(rom, arena_offset, receipt):
    result = {}
    for i, row in enumerate(receipt["arenas"]):
        at = arena_offset + struct.unpack_from("<I", rom, arena_offset + 8 + i * 4)[0]
        bsp = at + struct.unpack_from("<I", rom, at + 68)[0]
        magic, version, vertices, polygons = struct.unpack_from("<4I", rom, bsp)
        if (magic, version) != (0x50534256, 3) or polygons != row["geometry"]["render_polygons"]:
            raise ValueError(f"Unexpected BSP format for {row['map']}")
        at = bsp + 32 + 12 * vertices
        styles = Counter(style for _, _, _, style in struct.iter_unpack("<IBBH", rom[at:at + 8 * polygons]))
        material = row["geometry"].get("materials") or {}
        classes = material.get("source_triangles_by_class", {})
        decoded = [shader for shader in material.get("shaders", [])
                   if shader["mode"] == "emissive-environment" and shader["decoded_sha256"]]
        if classes.get("emissive-environment", 0) and not decoded:
            raise ValueError(f"Missing local decoded emission inputs in {row['map']}")
        result[row["map"]] = dict(classes=classes, compiled_styles=dict(styles),
                                  compiled_animated_water=sum(count for style, count in styles.items() if style & 4),
                                  emissive_shaders=[entry["shader"] for entry in decoded])
    return result


def inspect_fx(rom, offsets, receipt):
    addresses = dict(zip(EXPECTED_EFFECTS, offsets[1:], strict=True))
    effects = {}
    for index, name in EXPECTED_EFFECTS.items():
        pointer, frames, ticks, size = struct.unpack_from("<IBBB", rom, offsets[0] + 8 * index)
        if pointer != addresses[index] or not frames or not ticks or not size:
            raise ValueError(f"Missing source effect record {index} {name}")
        at = pointer - 0x07000000
        dims = []
        for frame in range(frames):
            w, h = struct.unpack_from("<HH", rom, at + 16 * frame)
            if not w or not h:
                raise ValueError(f"Invalid dimensions for effect {name} frame {frame}")
            dims.append([w, h])
        effects[name] = dict(frames=frames, ticks=ticks, size_quarters=size, sprite_dimensions=dims)
    gun_frames = receipt["first_person_frames"]
    if len(gun_frames) != 10 or any(not frames["flash"] for frames in gun_frames.values()):
        raise ValueError("Source first-person muzzle flash roster is incomplete")
    return dict(rom_effects=effects, weapon_muzzles={key: frames["flash"] for key, frames in gun_frames.items()},
                charged_discharge=gun_frames["plasma_pistol"].get("release_projectile") or
                                  gun_frames["plasma_pistol"].get("release_flash"),
                source_effects=receipt["combat_effects"],
                flame_audio=[name for name in receipt["audio"] if "flame" in name])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    build = read_json(args.manifest)
    rom, elf = (ROOT / build[key] for key in ("rom", "elf"))
    data = rom.read_bytes()
    if hashlib.sha256(data).hexdigest() != build["sha256"]:
        raise ValueError("ROM SHA-256 does not match the selected build")
    receipt = read_json(ROOT / build["import_receipt"])
    symbols = ("_arena_pack", "_halo_effects", *("_" + name for name in EXPECTED_EFFECTS.values()))
    address, fx_table, *fx_sprites = debug_addresses(elf, symbols)
    result = dict(rom_sha256=build["sha256"], materials=inspect_materials(data, address - 0x07000000, receipt),
                  effects=inspect_fx(data, [fx_table - 0x07000000, *fx_sprites], receipt))
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(f"Checked native BSP material classes on {len(result['materials'])} maps and {len(EXPECTED_EFFECTS)} effect records")


if __name__ == "__main__":
    main()
