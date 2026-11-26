"""One local build pipeline for the command line and installer GUI."""
import argparse
import hashlib
from datetime import datetime, timezone
import json
import math
import os
import re
import shutil
from pathlib import Path
import subprocess
import tempfile
import sys

from halo_import import ARENA_PACKS, MAPS, ROOT, SCALE, WEAPONS, XBOX_MAP_COUNT, generate, read_json, sha
from installer_paths import INSTALLER_RESULT_PREFIX, local_build_folder

BUNDLED_GBA = ROOT / "dependencies/gba-tools"
DEFAULT_GBA = BUNDLED_GBA if BUNDLED_GBA.is_dir() else ROOT.parent / "Halo CE GBA"
BAKED_REL = "private/content-026-20261102/project/assets-local/baked"
OUT = ROOT / "build/halo"
BIN = ROOT / "tools-local/vuengine-tools/win/gcc/bin"
BUILD_SCRIPTS = ("build_halo.py", "halo_import.py", "halo_materials.py", "halo_ring.py", "halo_wall_textures.py",
                 "halo_nav_bridge.py", "halo_nav_probe.c", "halo_xiso.py",
                 "halo_surface_textures.py",
                 "halo_viewmodels.py", "halo_pc_scenario.py", "halo_source_prep.py", "halo_gba_bake.py",
                 "halo_vehicle_source.py", "halo_vehicle_frames.py", "gen_art.py", "gen_mechanics.py",
                 "bspc.py", "ref_compare.py", "installer_paths.py")
HYPERFLASH_STEMS = {
    "classic": "00 Halo Classic",
    "xbox-outdoor": "01 Halo Outdoor",
    "xbox-large": "02 Halo Large",
    "pc-canyon": "03 Halo PC Canyon",
    "pc-ice-fields": "04 Halo PC Ice",
    "pc-gephyrophobia": "05 Halo PC Geo",
    "pc-death-island": "06 Halo PC Island",
    "pc-infinity": "07 Halo PC Infinity",
}


def source_folder(gba, name):
    result = subprocess.check_output(
        [sys.executable, "-B", "-c",
         "import sys; sys.path.insert(0, sys.argv[1]); import sources; print(getattr(sources, sys.argv[2]))",
         str(gba / "tools/bake"), name], text=True, cwd=ROOT)
    return Path(result.strip())


def mechanics(baked, gen):
    import gen_mechanics as mech

    tuning = read_json(baked / "weapons/tuning.json")
    cooked = baked.parent.parent / "build/gen/tuning_data.h"
    cooked_text = cooked.read_text()
    defines = dict((key, int(value)) for key, value in
                   re.findall(r"^#define (TW_\w+|TUNE_NEEDLE_FUSE|TUNE_SUPER_COUNT) (-?\d+)", cooked_text, re.M))
    camo = {}
    for name in ("ding", "regrow", "hit"):
        match = re.search(rf"tune_camo_{name}\[10\]\s*=\s*\{{([^}}]+)\}}", cooked_text)
        if match is None:
            raise ValueError(f"Missing source active camouflage tuning: {name}")
        camo[name] = [int(value) for value in match[1].split(",")]
        if len(camo[name]) != 10 or any(not 0 <= value <= 255 for value in camo[name]):
            raise ValueError(f"Invalid source active camouflage tuning: {name}")
    # The GBA bake orders these differently from the VB inventory.
    gba_ids = dict(zip(("pistol", "assault_rifle", "sniper_rifle", "rocket_launcher",
                        "needler", "plasma_rifle", "shotgun", "plasma_pistol",
                        "fuel_rod", "flamethrower"), range(10)))
    result, rules = [], []

    def spin_step(seconds):
        return min(255, math.ceil(255 / max(1, round(seconds * mech.TICK_HZ))))

    for (key, name), current in zip(WEAPONS, mech.WEAPONS, strict=True):
        numbers = tuning["key_numbers"][key]
        source_id = gba_ids[key]
        row = list(current)
        row[0] = name
        damage, shield = numbers["damage_vs_flesh"], numbers["damage_vs_shield"]
        if damage and shield:
            row[2], row[3] = round(damage), round(shield * 100 / damage)
        elif key == "needler":
            row[2] = round(defines["TW_DAMAGE_4"] * .75)  # reverse GBA health scaling
        row[4] = defines[f"TW_RATE_{source_id}"] / tuning["tick_hz"]
        row[5] = defines[f"TW_MAG_{source_id}"]
        row[6] = defines[f"TW_RESSTART_{source_id}"]
        row[7] = defines[f"TW_RELOAD_{source_id}"] / tuning["tick_hz"]
        row[8] = defines[f"TW_SPREAD_{source_id}"] * 360 / 65536
        row[9] = numbers["projectiles_per_shot"] or 1
        velocity = defines[f"TW_SPEED_{source_id}"]
        if key == "flamethrower":
            velocity = 700  # GBA flame emitter, Q12 world units per source tick
        row[10] = velocity * SCALE * tuning["tick_hz"] / 4096
        row[13] = 1 if not numbers["zoom_levels"] else (4 if key == "sniper_rifle" else 2)
        if key == "rocket_launcher":
            row[11] = numbers["aoe_radius"] * SCALE
        elif key == "fuel_rod":
            row[2], row[11] = 150, 420 * SCALE / 256  # GBA fuel rod blast, CE health scale
        elif key == "flamethrower":
            row[2], row[3] = 3, 100  # GBA contact damage, CE health scale
        result.append(tuple(row))
        cost = {"plasma_rifle": 10, "plasma_pistol": 6}.get(key, 1)
        vent = {"plasma_rifle": 45, "plasma_pistol": 60, "fuel_rod": 45}.get(key, 0)
        trigger = tuning["weapons"][key]["triggers"][0]
        if key == "fuel_rod":
            cost = round(trigger["age_generated_per_round"] * row[5])
            if cost <= 0 or math.ceil(row[5] / cost) != trigger["shots_to_depleted_battery"]:
                raise ValueError("Fuel Rod battery consumption disagrees with the source trigger")
        low, high = trigger["rounds_per_second"]

        rules.append(dict(id=key, cost=cost, heat=defines[f"TW_HEAT_{source_id}"] * 16,
                          vent_ticks=round(vent * mech.TICK_HZ / tuning["tick_hz"]),
                          reserve_cap=max(0, defines[f"TW_RESMAX_{source_id}"]),
                          rate_low=round(256 * low), rate_range=round(256 * (high - low)),
                          spin_up=spin_step(trigger["acceleration_time"]),
                          spin_down=spin_step(trigger["deceleration_time"]),
                          automatic=int(trigger["automatic"]),
                          camo_fire=camo["ding"][source_id], camo_hit=camo["hit"][source_id],
                          camo_recover=round(camo["regrow"][source_id] * tuning["tick_hz"] / mech.TICK_HZ)))
    mech.WEAPONS = result
    vehicle_source = read_json(baked / "vehicles/vehicles.json")["vehicles"]
    hog = vehicle_source["rwarthog"]
    warthog = vehicle_source["warthog"]
    pc_warthog = vehicle_source["warthog_mp"]
    turret = vehicle_source["turret"]
    ghost = vehicle_source["ghost"]
    scout = ghost["vehicle"]
    banshee = vehicle_source["banshee"]
    fighter = banshee["vehicle"]
    scorpion = vehicle_source["scorpion"]
    tank = scorpion["vehicle"]
    movement = hog["vehicle"]
    gun = hog["weapons"][0]
    magazine = gun["magazines"][0]
    rocket = gun["triggers"][0]["projectile"]
    rocket_damage = rocket["impact_damage"]
    hog_gunner = next(row for row in hog["seats"] if row["marker"] == "gunner")
    markers = {marker["name"]: marker["model_space"] for marker in hog["model_markers"]}
    seat = next(row for row in hog["seats"] if row["marker"] == "passenger")
    seat_markers = (seat["marker"], seat["camera_marker"], "passenger enter")
    rider_markers = ("driver", "gunner")
    for source in (warthog, vehicle_source["warthog_mp"]):
        model_markers = {row["name"]: row["model_space"] for row in source["model_markers"]}
        if any(model_markers[name] != markers[name] for name in (*seat_markers, *rider_markers)):
            raise ValueError("Warthog variants disagree on rider markers")
    mech.VEHICLES = [("ROCKET WARTHOG", len(hog["seats"]), movement["maximum_forward_speed"] * SCALE * 30,
                      movement["speed_acceleration"] * SCALE * 30**2, movement["turn_rate"],
                      round(hog["collision"]["maximum_body_vitality"]), 0, 0,
                      hog["object"]["bounding_radius"] * SCALE / 2, -1),
                     ("GUN TURRET", 1, 0, 0, turret["seats"][0]["yaw_rate_deg_s"],
                      round(turret["collision"]["maximum_body_vitality"]), 0, 0,
                      turret["object"]["bounding_radius"] * SCALE / 2, -1),
                     ("WARTHOG", len(warthog["seats"]), warthog["vehicle"]["maximum_forward_speed"] * SCALE * 30,
                      warthog["vehicle"]["speed_acceleration"] * SCALE * 30**2, warthog["vehicle"]["turn_rate"],
                      round(warthog["collision"]["maximum_body_vitality"]), 0, 0,
                      warthog["object"]["bounding_radius"] * SCALE / 2, -1),
                     ("GHOST", 1, scout["maximum_forward_speed"] * SCALE * 30,
                      scout["speed_acceleration"] * SCALE * 30**2, ghost["seats"][0]["yaw_rate_deg_s"],
                      round(ghost["collision"]["maximum_body_vitality"]), 0, 1,
                      ghost["object"]["bounding_radius"] * SCALE / 2, -1),
                     ("BANSHEE", 1, fighter["maximum_forward_speed"] * SCALE * 30,
                      fighter["speed_acceleration"] * SCALE * 30**2, 0,
                      round(banshee["collision"]["maximum_body_vitality"]), 1, 1,
                      banshee["object"]["bounding_radius"] * SCALE / 2, -1),
                     # The source MP biped graph supports the driver and left-front rider.
                     ("SCORPION", 2, tank["maximum_forward_speed"] * SCALE * 30,
                      tank["speed_acceleration"] * SCALE * 30**2, scorpion["seats"][0]["yaw_rate_deg_s"],
                      round(scorpion["collision"]["maximum_body_vitality"]), 0, 0,
                      scorpion["object"]["bounding_radius"] * SCALE / 2, -1)]
    (gen / "mech.h").write_text(mech.header(), encoding="ascii")
    receipt = read_json(gen / "import.json")
    pcm = receipt["combat_audio"]
    pp_shot_samples = pcm["samples"]["fire_plasma_pistol_overcharge"]
    pp_vent_delay = (pp_shot_samples * mech.TICK_HZ + pcm["rate"] - 1) // pcm["rate"]
    ids = ", ".join("HALO_W_" + row["id"].upper() for row in rules)
    code = [f"enum {{ {ids} }};",
            "typedef struct {",
            "    uint16_t cost, heat, vent_ticks, reserve_cap, rate_low, rate_range;",
            "    uint8_t spin_up, spin_down, automatic, camo_fire, camo_hit, camo_recover;",
            "} halo_weapon_rule;",
            "static const halo_weapon_rule halo_weapon_rules[WEAPON_COUNT] = {"]
    for row in rules:
        code.append("    {" + ", ".join(str(row[key]) for key in (
            "cost", "heat", "vent_ticks", "reserve_cap", "rate_low", "rate_range",
            "spin_up", "spin_down", "automatic", "camo_fire", "camo_hit", "camo_recover")) + "},")
    pp_release = receipt["first_person_packing"]["framing"]["plasma_pistol_effects"]["source_ticks"]
    code += ["};",
             f"#define HALO_CAMO_BOT_RANGE {round(2 * SCALE * 65536)}",
             "enum { HALO_V_ROCKET_HOG, HALO_V_GUN_TURRET, HALO_V_WARTHOG, HALO_V_GHOST, HALO_V_BANSHEE, HALO_V_SCORPION };",
             f"#define HALO_HOG_REVERSE {round(movement['maximum_reverse_speed'] * SCALE * 30 / mech.TICK_HZ * 65536)}",
             f"#define HALO_HOG_SHOT {round(mech.TICK_HZ / gun['triggers'][0]['rounds_per_second'][0])}",
             f"#define HALO_HOG_ROUNDS {magazine['rounds_loaded_maximum']}",
             f"#define HALO_HOG_CHAMBER {round(magazine['chamber_time'] * mech.TICK_HZ)}",
             f"#define HALO_HOG_RIDER_DAMAGE {round(hog['unit']['rider_damage_fraction'] * 100)}",
             f"#define HALO_HOG_DRIVER_Y {round(markers['driver'][2] * SCALE * 65536)}",
             f"#define HALO_HOG_GUNNER_Y {round(markers['gunner'][2] * SCALE * 65536)}",
             f"#define HALO_HOG_CAMERA_Y {round(markers['camera gunner'][2] * SCALE * 65536)}",
             f"#define HALO_HOG_CAMERA_FORWARD {round(markers['camera gunner'][0] * SCALE * 65536)}",
             f"#define HALO_HOG_GUNNER_TURN {round(hog_gunner['yaw_rate_deg_s'] * 16384 / (360 * mech.TICK_HZ))}",
             f"#define HALO_HOG_GUNNER_PITCH_MIN {round(hog_gunner['pitch_range_deg'][0] * 16384 / 360)}",
             f"#define HALO_HOG_GUNNER_PITCH_MAX {round(hog_gunner['pitch_range_deg'][1] * 16384 / 360)}",
             f"#define HALO_HOG_PASSENGER_YAW {round(seat['yaw_max_deg'] * 16384 / 360)}",
             f"#define HALO_HOG_PASSENGER_PITCH_MIN {round(seat['pitch_range_deg'][0] * 16384 / 360)}",
             f"#define HALO_HOG_PASSENGER_PITCH_MAX {round(seat['pitch_range_deg'][1] * 16384 / 360)}",
             f"#define HALO_NEEDLE_FUSE {round(defines['TUNE_NEEDLE_FUSE'] * mech.TICK_HZ / tuning['tick_hz'])}",
             f"#define HALO_NEEDLE_SUPER {defines['TUNE_SUPER_COUNT']}",
             f"#define HALO_PP_CHARGE {round(tuning['weapons']['plasma_pistol']['triggers'][0]['charging_time'] * mech.TICK_HZ)}",
             f"#define HALO_PP_RELEASE_TICKS {round(pp_release * mech.TICK_HZ / tuning['tick_hz'])}",
             f"#define HALO_PP_VENT_DELAY {pp_vent_delay}",
             f"#define HALO_VIEWMODEL_X_CROP {receipt['first_person_packing']['framing']['overscan_x']}",
             f"#define HALO_FLAME_LIFE {round(14 * mech.TICK_HZ / tuning['tick_hz'])}",
             f"#define HALO_FUEL_GRAVITY {round(7 * 16 * SCALE * (tuning['tick_hz'] / mech.TICK_HZ)**2)}"]
    trigger = turret["weapons"][0]["triggers"][0]
    bolt = trigger["projectile"]
    turret_markers = turret["model_markers"]
    seat = next(marker["model_space"] for marker in turret_markers if marker["name"] == "gunner")
    turret_right, turret_up, turret_front = read_json(baked / "vehicles/turret_far.json")["pivot"]
    to_fixed = lambda value: round(value * SCALE * 65536)

    def marker_code(key, point):
        front, left, up = point
        return (f"static const int32_t {key}[3] = "
                f"{{{to_fixed(-left)}, {to_fixed(up)}, {to_fixed(front)}}};")

    code.append("static const int32_t halo_chase_points[VEHICLE_KINDS][9][3] = {")
    for camera in receipt["vehicle_cameras"]:
        code.append("    {")
        for point in camera["points"]:
            forward, left, up = point["position"]
            code.append(f"        {{{to_fixed(-left)}, {to_fixed(up)}, {to_fixed(forward)}}},")
        code.append("    },")
    code.append("};")
    code.append("static const int32_t halo_vehicle_sight_ranges[VEHICLE_KINDS] = {"
                + ", ".join(str(to_fixed(camera["sight_range"])) for camera in receipt["vehicle_cameras"]) + "};")
    contact = receipt["vehicle_contact"]
    contact_mask = sum(1 << i for i, role in enumerate(contact["roles"]) if role["enabled"])
    contact_effect = contact["damage_effects"][0]
    code += [
        f"#define HALO_VEHICLE_CONTACT_MASK {contact_mask}u",
        f"#define HALO_VEHICLE_CONTACT_DAMAGE {round(contact_effect['damage'] * contact_effect['armor_multiplier'])}",
        f"#define HALO_VEHICLE_CONTACT_SHIELD_PCT {round(100 * contact_effect['shield_multiplier'] / contact_effect['armor_multiplier'])}",
        f"#define HALO_VEHICLE_CONTACT_BODY_SPEED {to_fixed(contact['source_body_speed_wu_per_second'] / mech.TICK_HZ)}",
        f"#define HALO_VEHICLE_CONTACT_REL_SPEED {to_fixed(contact['source_relative_speed_wu_per_second'] / mech.TICK_HZ)}",
        f"#define HALO_VEHICLE_EXIT_PROTECT {contact['source_disembark_protection_seconds'] * mech.TICK_HZ}",
    ]
    right, up, front = read_json(baked / "vehicles/rwarthog_far.json")["pivot"]
    rocket_pivot = (front, -right, up)
    relative = [value - origin for value, origin in zip(markers["primary trigger"], rocket_pivot, strict=True)]
    code += [
        marker_code("halo_rocket_hog_pivot", rocket_pivot),
        marker_code("halo_rocket_hog_muzzle", relative),
        f"#define HALO_HOG_ROCKET_SPEED {to_fixed(rocket['initial_velocity'] * 30 / mech.TICK_HZ)}",
        f"#define HALO_HOG_ROCKET_LIFE {math.ceil(rocket['maximum_range'] * mech.TICK_HZ / (rocket['initial_velocity'] * 30))}",
        f"#define HALO_HOG_ROCKET_DAMAGE {round(rocket_damage['typical_vs_flesh'])}",
        f"#define HALO_HOG_ROCKET_EDGE {round(rocket_damage['damage_lower_bound'])}",
        f"#define HALO_HOG_ROCKET_CORE {to_fixed(rocket_damage['radius'][0])}",
        f"#define HALO_HOG_ROCKET_RADIUS {to_fixed(rocket_damage['radius'][1])}",
        f"#define HALO_WARTHOG_PC_TOP {to_fixed(pc_warthog['vehicle']['maximum_forward_speed'] * 30 / mech.TICK_HZ)}",
        f"#define HALO_WARTHOG_PC_ACCEL {to_fixed(pc_warthog['vehicle']['speed_acceleration'] * (30 / mech.TICK_HZ)**2)}",
        f"#define HALO_WARTHOG_PC_REVERSE {to_fixed(pc_warthog['vehicle']['maximum_reverse_speed'] * 30 / mech.TICK_HZ)}",
        f"#define HALO_WARTHOG_DECEL {to_fixed(warthog['vehicle']['speed_deceleration'] * (30 / mech.TICK_HZ)**2)}",
        f"#define HALO_WARTHOG_GRIP {round(65536 * (1 - (1 - warthog['physics']['ground_friction'])**(30 / mech.TICK_HZ)))}",
        f"#define HALO_WARTHOG_PC_GRIP {round(65536 * (1 - (1 - pc_warthog['physics']['ground_friction'])**(30 / mech.TICK_HZ)))}",
        f"#define HALO_ROCKET_HOG_GRIP {round(65536 * (1 - (1 - hog['physics']['ground_friction'])**(30 / mech.TICK_HZ)))}",
    ]
    for key, name in zip(("seat", "eye", "entry"), seat_markers, strict=True):
        code.append(marker_code(f"halo_hog_passenger_{key}", markers[name]))
    for key in rider_markers:
        code.append(marker_code(f"halo_hog_{key}_seat", markers[key]))
    code.append(marker_code("halo_turret_gunner_seat", seat))
    ghost_trigger = ghost["weapons"][0]["triggers"][0]
    ghost_bolt = ghost_trigger["projectile"]
    ghost_markers = ghost["model_markers"]
    ghost_driver = next(row["model_space"] for row in ghost_markers if row["name"] == "driver")
    code.append(marker_code("halo_ghost_driver_seat", ghost_driver))
    ghost_muzzles = sorted({tuple(row["model_space"]) for row in ghost_markers if row["name"] == "primary trigger"})
    if len(ghost_muzzles) != 2:
        raise ValueError("The Ghost model must provide two muzzle positions")
    ghost_sprite = read_json(baked / "vehicles/sprites/ghost_far.json")["cells"][0]
    ghost_damage = ghost_bolt["impact_damage"]
    low, high = ghost_trigger["rounds_per_second"]
    code += [
        f"#define HALO_GHOST_RIDER_DAMAGE {round(100 * ghost['unit']['rider_damage_fraction'])}",
        f"#define HALO_GHOST_DRIVER_Y {to_fixed(ghost_driver[2])}",
        f"#define HALO_GHOST_WIDTH {to_fixed(ghost_sprite['w'] / ghost_sprite['px_per_wu'])}",
        f"#define HALO_GHOST_REST {to_fixed(24 / 256)}",  # GBA hover suspension rest and ride heights
        f"#define HALO_GHOST_HOVER {to_fixed(72 / 256)}",
        f"#define HALO_GHOST_FRICTION {round(65536 * (1 - ghost['physics']['air_friction'])**(30 / mech.TICK_HZ))}",
        f"#define HALO_GHOST_ROF_MIN {round(low)}",
        f"#define HALO_GHOST_ROF_RANGE {round(high - low)}",
        f"#define HALO_GHOST_SPIN_MAX {round(ghost_trigger['acceleration_time'] * mech.TICK_HZ)}",
        f"#define HALO_GHOST_SPIN_DOWN {round(ghost_trigger['acceleration_time'] / ghost_trigger['deceleration_time'])}",
        f"#define HALO_GHOST_BOLT_SPEED {to_fixed(ghost_bolt['initial_velocity'] * 30 / mech.TICK_HZ)}",
        f"#define HALO_GHOST_BOLT_LIFE {round(ghost_bolt['maximum_range'] * mech.TICK_HZ / (ghost_bolt['initial_velocity'] * 30))}",
        f"#define HALO_GHOST_BOLT_DAMAGE {round(ghost_damage['typical_vs_flesh'])}",
        f"#define HALO_GHOST_BOLT_SHIELD_PCT {round(100 * ghost_damage['typical_vs_shield'] / ghost_damage['typical_vs_flesh'])}",
        "static const int32_t halo_ghost_muzzles[2][3] = {",
        *(f"    {{{to_fixed(-side)}, {to_fixed(height)}, {to_fixed(forward)}}},"
          for forward, side, height in ghost_muzzles),
        "};",
    ]
    banshee_gun = banshee["weapons"][0]
    primary, secondary = banshee_gun["triggers"]
    bolt = primary["projectile"]
    fuel = secondary["projectile"]
    for key in ("rounds_per_second", "acceleration_time", "deceleration_time"):
        if primary[key] != ghost_trigger[key]:
            raise ValueError(f"Ghost and Banshee differ in shared plasma trigger field {key}")
    for key in ("typical_vs_flesh", "typical_vs_shield"):
        if bolt["impact_damage"][key] != ghost_damage[key]:
            raise ValueError(f"Ghost and Banshee differ in shared plasma damage field {key}")
    anchors = banshee["model_markers"]
    primary_muzzles = sorted({tuple(row["model_space"]) for row in anchors if row["name"] == "primary trigger"})
    if len(primary_muzzles) != 2:
        raise ValueError("The Banshee model must provide two plasma muzzle positions")
    secondary_muzzle = next(row["model_space"] for row in anchors if row["name"] == "secondary trigger")
    driver = next(row["model_space"] for row in anchors if row["name"] == "driver")
    sprite = read_json(baked / "vehicles/sprites/banshee_far.json")["cells"][0]
    chamber = banshee_gun["magazines"][secondary["magazine"]]["chamber_time"]
    code += [
        f"#define HALO_BANSHEE_DRIVER_Y {to_fixed(driver[2])}",
        f"#define HALO_BANSHEE_WIDTH {to_fixed(sprite['w'] / sprite['px_per_wu'])}",
        f"#define HALO_BANSHEE_RIDER_DAMAGE {round(100 * banshee['unit']['rider_damage_fraction'])}",
        f"#define HALO_BANSHEE_GAIN {round(65536 * fighter['turn_rate'] / math.pi * 30 / mech.TICK_HZ)}",
        f"#define HALO_BANSHEE_GUN_PITCH {round(fighter['fixed_gun_pitch'] * 16384 / math.tau)}",
        f"#define HALO_BANSHEE_REVERSE {to_fixed(fighter['maximum_reverse_speed'] * 30 / mech.TICK_HZ)}",
        f"#define HALO_BANSHEE_DECEL {to_fixed(fighter['speed_deceleration'] * (30 / mech.TICK_HZ)**2)}",
        f"#define HALO_BANSHEE_HOVER {to_fixed(192 / 256)}",  # GBA flight floor clearance
        f"#define HALO_BANSHEE_FRICTION {round(65536 * (1 - banshee['physics']['air_friction'])**(30 / mech.TICK_HZ))}",
        f"#define HALO_BANSHEE_BOLT_SPEED {to_fixed(bolt['initial_velocity'] * 30 / mech.TICK_HZ)}",
        f"#define HALO_BANSHEE_BOLT_LIFE {round(bolt['maximum_range'] * mech.TICK_HZ / (bolt['initial_velocity'] * 30))}",
        f"#define HALO_BANSHEE_FUEL_SPEED {to_fixed(fuel['initial_velocity'] * 30 / mech.TICK_HZ)}",
        f"#define HALO_BANSHEE_FUEL_CHAMBER {round(chamber * mech.TICK_HZ)}",
        f"#define HALO_BANSHEE_FUEL_DAMAGE {round(fuel['impact_damage']['typical_vs_flesh'])}",
        f"#define HALO_BANSHEE_FUEL_EDGE {round(fuel['impact_damage']['damage_lower_bound'])}",
        f"#define HALO_BANSHEE_FUEL_CORE {to_fixed(fuel['impact_damage']['radius'][0])}",
        f"#define HALO_BANSHEE_FUEL_RADIUS {to_fixed(fuel['impact_damage']['radius'][1])}",
        f"#define HALO_BANSHEE_FUEL_GRAVITY_Q16 {round(fuel['air_gravity_scale'] * 65536)}",
        "static const int32_t halo_banshee_muzzles[3][3] = {",
        *(f"    {{{to_fixed(-side)}, {to_fixed(height)}, {to_fixed(forward)}}},"
          for forward, side, height in (*primary_muzzles, secondary_muzzle)),
        "};",
    ]
    bolt = trigger["projectile"]
    hog_trigger = warthog["weapons"][0]["triggers"][0]
    bullet = hog_trigger["projectile"]
    low_rate, high_rate = hog_trigger["rounds_per_second"]
    spin_up = round(hog_trigger["acceleration_time"] * mech.TICK_HZ)
    spin_down = round(hog_trigger["deceleration_time"] * mech.TICK_HZ)
    hog_markers = {marker["name"]: marker["model_space"] for marker in warthog["model_markers"]}
    _, pivot_y, pivot_forward = read_json(baked / "vehicles/sprites/warthog_far.json")["pivot"]
    muzzle_forward, _, muzzle_y = hog_markers["primary trigger"]
    code += [
        f"#define HALO_WARTHOG_REVERSE {to_fixed(warthog['vehicle']['maximum_reverse_speed'] * 30 / mech.TICK_HZ)}",
        f"#define HALO_WARTHOG_PIVOT_Y {to_fixed(pivot_y)}",
        f"#define HALO_WARTHOG_PIVOT_FORWARD {to_fixed(pivot_forward)}",
        f"#define HALO_WARTHOG_MUZZLE_Y {to_fixed(muzzle_y - pivot_y)}",
        f"#define HALO_WARTHOG_MUZZLE_FORWARD {to_fixed(muzzle_forward - pivot_forward)}",
        f"#define HALO_WARTHOG_ROF_MIN {round(low_rate)}",
        f"#define HALO_WARTHOG_ROF_RANGE {round(high_rate - low_rate)}",
        f"#define HALO_WARTHOG_SPIN_UP {spin_down // spin_up}",
        f"#define HALO_WARTHOG_SPIN_MAX {spin_down}",
        f"#define HALO_WARTHOG_BULLET_SPEED {to_fixed(bullet['initial_velocity'] * 30 / mech.TICK_HZ)}",
        f"#define HALO_WARTHOG_DAMAGE {round(bullet['impact_damage']['typical_vs_flesh'])}",
        f"#define HALO_WARTHOG_TRACE_EVERY {hog_trigger['projectiles_between_contrails'] + 1}",
        f"#define HALO_WARTHOG_SPREAD_MIN {round(hog_trigger['error_angle_deg'][0] * 1024 / 360)}",
        f"#define HALO_WARTHOG_SPREAD_MAX {round(hog_trigger['error_angle_deg'][1] * 1024 / 360)}",
    ]
    code += [
        f"#define HALO_TURRET_RIDER_DAMAGE {round(turret['unit']['rider_damage_fraction'] * 100)}",
        f"#define HALO_TURRET_SEAT_Y {to_fixed(seat[2])}",
        f"#define HALO_TURRET_PIVOT_Y {to_fixed(turret_up)}",
        f"#define HALO_TURRET_PIVOT_FORWARD {to_fixed(turret_front)}",
        f"#define HALO_TURRET_MIN_PITCH {round(turret['seats'][0]['pitch_range_deg'][0] * 16384 / 360)}",
        f"#define HALO_TURRET_MAX_PITCH {round(turret['seats'][0]['pitch_range_deg'][1] * 16384 / 360)}",
        f"#define HALO_TURRET_ROF {round(trigger['rounds_per_second'][0])}",
        f"#define HALO_TURRET_BOLT_SPEED {to_fixed(bolt['initial_velocity'] * 30 / mech.TICK_HZ)}",
        f"#define HALO_TURRET_BOLT_DAMAGE {round(bolt['impact_damage']['typical_vs_flesh'])}",
        f"#define HALO_TURRET_BOLT_SHIELD_PCT {round(100 * bolt['impact_damage']['typical_vs_shield'] / bolt['impact_damage']['typical_vs_flesh'])}",
        "static const int32_t halo_turret_muzzles[3][3] = {",
    ]
    for marker in turret_markers:
        if marker["name"] == "primary trigger":
            x, y, z = marker["model_space"]
            code.append(f"    {{{to_fixed(-y - turret_right)}, {to_fixed(z - turret_up)}, {to_fixed(x - turret_front)}}},")
    code.append("};")
    cannon = scorpion["weapons"][0]
    shell, coax = cannon["triggers"]
    shell_damage = shell["projectile"]["impact_damage"]
    gun = coax["projectile"]
    seats = scorpion["seats"]
    driver, rider = seats[:2]
    anchors = {row["name"]: row["model_space"] for row in scorpion["model_markers"]}
    nodes = scorpion["model_nodes"]
    pivot = list(next(row for row in nodes if row["name"] == "frame turret")["translation"])
    index = next(row for row in nodes if row["name"] == "frame turret")["parent"]
    while index >= 0:
        node = nodes[index]
        pivot = [a + b for a, b in zip(pivot, node["translation"], strict=True)]
        index = node["parent"]
    scorpion_cells = read_json(baked / "vehicles/sprites/scorpion_far.json")["cells"]
    cell = next(row for row in scorpion_cells if row["sheet"] == "scorpion_far.png")
    track_offsets = [abs(row["position"][1]) for row in scorpion["physics"]["mass_points"]
                     if row["name"].startswith("tread")]
    yaw16 = lambda degrees: round(degrees * 16384 / 360)
    code += [
        f"#define HALO_SCORPION_REVERSE {to_fixed(tank['maximum_reverse_speed'] * 30 / mech.TICK_HZ)}",
        f"#define HALO_SCORPION_DECEL {to_fixed(tank['speed_deceleration'] * (30 / mech.TICK_HZ)**2)}",
        f"#define HALO_SCORPION_TRACK {to_fixed(2 * sum(track_offsets) / len(track_offsets))}",
        f"#define HALO_SCORPION_GRIP {round(65536 * (1 - (1 - scorpion['physics']['ground_friction'])**(30 / mech.TICK_HZ)))}",
        f"#define HALO_SCORPION_RIDER_DAMAGE {round(100 * scorpion['unit']['rider_damage_fraction'])}",
        f"#define HALO_SCORPION_WIDTH {to_fixed(cell['w'] / cell['px_per_wu'])}",
        f"#define HALO_SCORPION_HEIGHT {to_fixed(scorpion['object']['bounding_radius'] / 2)}",
        f"#define HALO_SCORPION_GROUND_DEPTH {to_fixed(scorpion['physics']['ground_depth'])}",
        f"#define HALO_SCORPION_TURRET_TURN {round(scorpion['unit']['aiming_velocity_maximum_deg_s'] * 16384 / (360 * mech.TICK_HZ))}",
        f"#define HALO_SCORPION_PITCH_MIN {yaw16(driver['pitch_range_deg'][0])}",
        f"#define HALO_SCORPION_PITCH_MAX {yaw16(driver['pitch_range_deg'][1])}",
        f"#define HALO_SCORPION_PASS_YAW {yaw16(rider['yaw_max_deg'])}",
        f"#define HALO_SCORPION_PASS_PITCH_MIN {yaw16(rider['pitch_range_deg'][0])}",
        f"#define HALO_SCORPION_PASS_PITCH_MAX {yaw16(rider['pitch_range_deg'][1])}",
        f"#define HALO_SCORPION_CHAMBER {round(cannon['magazines'][shell['magazine']]['chamber_time'] * mech.TICK_HZ)}",
        f"#define HALO_SCORPION_SHELL_SPEED {to_fixed(shell['projectile']['initial_velocity'] * 30 / mech.TICK_HZ)}",
        f"#define HALO_SCORPION_SHELL_LIFE {round(shell['projectile']['maximum_range'] * mech.TICK_HZ / (shell['projectile']['initial_velocity'] * 30))}",
        f"#define HALO_SCORPION_SHELL_DAMAGE {round(shell_damage['damage_upper_bound'][0])}",
        f"#define HALO_SCORPION_SHELL_EDGE {round(shell_damage['damage_lower_bound'])}",
        f"#define HALO_SCORPION_SHELL_CORE {to_fixed(shell_damage['radius'][0])}",
        f"#define HALO_SCORPION_SHELL_RADIUS {to_fixed(shell_damage['radius'][1])}",
        f"#define HALO_SCORPION_COAX_ROF {round(coax['rounds_per_second'][0])}",
        f"#define HALO_SCORPION_COAX_SPEED {to_fixed(gun['initial_velocity'] * 30 / mech.TICK_HZ)}",
        f"#define HALO_SCORPION_COAX_LIFE {math.ceil(gun['maximum_range'] * mech.TICK_HZ / (gun['initial_velocity'] * 30))}",
        f"#define HALO_SCORPION_COAX_DAMAGE {round(gun['impact_damage']['typical_vs_flesh'])}",
        f"#define HALO_SCORPION_COAX_TRACE {coax['projectiles_between_contrails'] + 1}",
        f"#define HALO_SCORPION_COAX_SPREAD_MIN {round(coax['error_angle_deg'][0] * 1024 / 360)}",
        f"#define HALO_SCORPION_COAX_SPREAD_MAX {round(coax['error_angle_deg'][1] * 1024 / 360)}",
        f"#define HALO_SCORPION_COAX_SPIN_UP {spin_step(coax['error_acceleration_time'])}",
        f"#define HALO_SCORPION_COAX_SPIN_DOWN {spin_step(coax['error_deceleration_time'])}",
        marker_code("halo_scorpion_pivot", pivot),
    ]
    for key, name in (("driver", driver['marker']), ("entry", driver['marker'] + ' enter'),
                      ("rider", rider['marker']), ("rider_entry", rider['marker'] + ' enter'),
                      ("rider_eye", rider['camera_marker'])):
        code.append(marker_code(f"halo_scorpion_{key}", anchors[name]))
    for name, key in (("primary trigger", "shell"), ("secondary trigger", "coax")):
        relative = [a - b for a, b in zip(anchors[name], pivot, strict=True)]
        code.append(marker_code(f"halo_scorpion_{key}_muzzle", relative))
    (gen / "halo_rules.h").write_text("\n".join(code) + "\n", encoding="ascii")
    receipt["weapon_tuning"] = {"gba_cooked_sha256": sha(cooked), "rules": rules}
    (gen / "import.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")


def build_sources():
    return (list((ROOT / "game").glob("*.[ch]")) + list((ROOT / "game").glob("*.inc")) +
            [ROOT / "game/vb_game.ld"] + list((ROOT / "engine/src").glob("*.[ch]")) +
            list((ROOT / "engine/include").glob("*.h")) +
            [ROOT / "engine/vb/crt0.s", ROOT / "engine/host/host_main.c"] +
            [ROOT / "tools" / name for name in BUILD_SCRIPTS])


def source_hashes():
    return {str(path.relative_to(ROOT)): sha(path) for path in sorted(build_sources())}


def source_digest(source_revision):
    return hashlib.sha256(json.dumps(source_revision, sort_keys=True).encode()).hexdigest()


def validate_gba_bake_metadata(baked, receipt):
    if (receipt.get("schema") != "halo-vb-gba-bake-v1" or receipt.get("navigation_only") is not False
            or Path(receipt.get("baked", "")).resolve() != baked.resolve()):
        raise ValueError("The private GBA bake receipt does not match the selected build assets")


def existing_gba_bake_receipt(baked):
    if baked.name != "baked" or baked.parent.name != "assets-local":
        return None
    workspace = baked.parent.parent
    receipt_path = workspace / "receipt.json"
    if not receipt_path.is_file():
        return None
    receipt = read_json(receipt_path)
    if receipt.get("schema") != "halo-vb-gba-bake-v1":
        return None
    validate_gba_bake_metadata(baked, receipt)
    return receipt_path


def bind_gba_bake(gen, baked, receipt_path):
    receipt = read_json(receipt_path)
    validate_gba_bake_metadata(baked, receipt)
    path = gen / "import.json"
    imported = read_json(path)
    shared = receipt["shared_assets"]
    for name, digest in imported["asset_sha256"].items():
        if shared.get("assets-local/baked/" + name) != digest:
            raise ValueError(f"Freshly derived GBA asset changed before ROM import: {name}")
    portal = imported.get("portal_fields", {})
    regenerated = portal.get("regenerated", {})
    for key in ("cache", "recipe"):
        if regenerated and sha(Path(regenerated[key])) != regenerated[f"{key}_sha256"]:
            raise ValueError(f"Source teleporter {key} changed before ROM import")
    for name, digest in portal.get("assets", {}).items():
        expected = shared.get("assets-local/traversal/" + name)
        if regenerated and expected is None:
            expected = sha(gen / "portal-source" / name)
        if expected != digest:
            raise ValueError(f"Freshly derived GBA teleporter field changed before ROM import: {name}")
    for arena in imported["arenas"]:
        source = receipt["maps"].get(arena["map"])
        if (source is None or source["source"]["sha256"] != arena["gba_source_cache_sha256"] or
                (source["source"]["sha256"] != arena["cache_sha256"] and
                 source["payloads"] != arena["gba_matching_payload_sha256"]) or
                source["world_sha256"] != arena["gba_navigation_sha256"] or
                source["world_stats_sha256"] != arena["gba_navigation_stats_sha256"]):
            raise ValueError(f"Freshly derived GBA map changed before ROM import: {arena['map']}")
    if shared.get("build/gen/tuning_data.h") != imported["weapon_tuning"]["gba_cooked_sha256"]:
        raise ValueError("Freshly derived weapon tuning changed before ROM import")
    imported["fresh_gba_bake"] = {"path": str(receipt_path), "sha256": sha(receipt_path)}
    path.write_text(json.dumps(imported, indent=2) + "\n", encoding="utf-8")


def build(cache, xbox_maps, pc_maps, pc_v5_maps, gba, baked, playable_maps, *,
          pack="custom", isolated=False, world_resolution=50, shared_viewmodels=None, gba_bake_receipt=None,
          battle_creek_renderer=None, chiron_navigation=True, xbox_iso_receipt=None):
    if battle_creek_renderer and (tuple(playable_maps) != ("beavercreek",) or not isolated):
        raise ValueError("Experimental renderer requires an isolated Battle Creek build")
    run_chiron_bridge = bool(chiron_navigation and "putput" in playable_maps)
    root = local_build_folder(ROOT, "runs")
    source_revision = source_hashes()
    rom_size = (16 if pack == "all-maps" else 4) * 1024 * 1024
    packed_collision = rom_size == 4 * 1024 * 1024 and any(
        key in ("deathisland", "infinity") for key in playable_maps)
    root.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out = Path(tempfile.mkdtemp(prefix=stamp + "-", dir=root))
    print(f"Build directory {out}", flush=True)
    print(f"Initial world resolution {world_resolution}% (adjustable in-game)", flush=True)
    gen = out / "gen"
    gen.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PATH"] = str(BIN) + os.pathsep + env["PATH"]

    def run(program, *args):
        subprocess.run([str(program), *map(str, args)], cwd=ROOT, env=env, check=True)

    import_options = {}
    if shared_viewmodels is not None:
        import_options["shared_viewmodels"] = shared_viewmodels
    if packed_collision:
        import_options["packed_collision"] = True
    if battle_creek_renderer in ("textured", "advanced"):
        import_options["wall_textures"] = True
    if battle_creek_renderer in ("advanced", "surfaces"):
        import_options["distant_ring"] = True
    if battle_creek_renderer == "surfaces":
        import_options["surface_textures"] = True
    arenas = generate(cache, xbox_maps, pc_maps, pc_v5_maps, gba, baked, gen, playable_maps, **import_options)
    nav_capacity = max(arena["geometry"]["navigation_nodes"] for arena in arenas)
    node_capacity = 4096
    for arena in arenas:
        ring = arena["sky_ring"] or {}
        node_capacity = max(node_capacity, arena["geometry"]["render_nodes"], ring.get("nodes", 0),
                            ring.get("distant_lod", {}).get("nodes", 0))
    for arena in arenas:
        geometry = arena["geometry"]
        print(f'{arena["title"]}: {geometry["render_nodes"]} render nodes, '
              f'{geometry["navigation_nodes"]} bot navigation points', flush=True)
    mechanics(baked, gen)
    if gba_bake_receipt is not None:
        bind_gba_bake(gen, baked, gba_bake_receipt)
    if run_chiron_bridge:
        from halo_nav_bridge import repair

        index = playable_maps.index("putput")
        results = repair(ROOT, gen, index, arenas[index])
        receipt_path = gen / "import.json"
        receipt = read_json(receipt_path)
        receipt["arenas"] = arenas
        if not index:
            receipt["geometry"] = arenas[index]["geometry"]
        receipt_path.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
        print(f"Chiron source collision accepted {results['added']} directed walk edges", flush=True)
    if source_hashes() != source_revision:
        raise RuntimeError("Project sources changed during asset import. Run the build again.")
    link_inputs = (list((ROOT / "game").glob("*.[ch]")) +
                   list((ROOT / "game").glob("*.inc")) +
                   list((ROOT / "engine/src").glob("*.[ch]")) +
                   list((ROOT / "engine/include").glob("*.h")) +
                   [ROOT / "engine/vb/crt0.s", ROOT / "tools/build_halo.py"] +
                   list(gen.glob("*.h")) + list(gen.glob("*.c")) + list(gen.glob("*.bin")))
    fingerprint = hashlib.sha256()
    if battle_creek_renderer:
        fingerprint.update(battle_creek_renderer.encode("ascii"))
    for path in sorted(link_inputs, key=lambda p: (p.parent.name, p.name)):
        fingerprint.update(bytes.fromhex(sha(path)))
    link_id = fingerprint.hexdigest()[:8]
    (gen / "halo_link_id.h").write_text(f"#define LINK_BUILD_ID 0x{link_id}u\n", encoding="ascii")
    gcc = BIN / "v810-gcc.exe"
    asm = BIN / "v810-as.exe"
    flags = ["-mv810", "-std=gnu99", "-O2", "-ffreestanding", "-fomit-frame-pointer",
             "-fno-delete-null-pointer-checks", "-DHALO_IMPORT", "-DVBE_COMPACT_NODES",
             "-DVBE_PACKED_BOUNDS", "-DVBE_XSHIFT=1", "-DVBE_RUNTIME_XSHIFT",
             "-DVBE_EDGE_SPANS", "-DHALO_PIPELINED_FLIP", "-DHALO_COOPERATIVE_RENDER",
             f"-DHALO_PACKED_COLLISION={int(packed_collision)}",
             f"-DHALO_DEFAULT_FAST_WORLD={int(world_resolution == 25)}",
             f"-DHALO_MAX_NAV={nav_capacity}",
             "-DVBE_OCC_MIN=4", f"-DVBE_MAX_NODES={node_capacity}", "-DVBE_NO_STATS", "-Iengine/include", "-Iengine/src",
             "-Igame", "-I" + str(gen)]
    if battle_creek_renderer in ("textured", "advanced"):
        flags.append("-DVBE_WALL_TEXTURES")
    if battle_creek_renderer in ("advanced", "surfaces"):
        flags.extend(("-DVBE_STEREO_SPANS", "-DHALO_DISTANT_RING"))
    if battle_creek_renderer == "surfaces":
        flags.extend(("-DVBE_SURFACE_STYLES", "-DVBE_SURFACE_TEXTURES", "-DVBE_SURFACE_SPAN_FAST"))
    run(asm, "engine/vb/crt0.s", "-o", out / "crt0.o")
    blob = gen / "blob.s"
    blob.write_text(
        '.section .rodata\n.align 4\n.global _arena_pack\n_arena_pack:\n'
        '.incbin "arenas.bin"\n.align 4\n.global _halo_ring_pack\n_halo_ring_pack:\n'
        '.incbin "rings.bin"\n.align 4\n.global _halo_menu_pcm\n_halo_menu_pcm:\n'
        '.incbin "menu_music.bin"\n.align 4\n.global _halo_combat_pcm\n_halo_combat_pcm:\n'
        '.incbin "combat_audio.bin"\n', encoding="ascii")
    if battle_creek_renderer in ("advanced", "surfaces"):
        with blob.open("a", encoding="ascii") as stream:
            stream.write('.align 4\n.global _halo_distant_ring, _halo_distant_ring_end\n'
                         '_halo_distant_ring:\n.incbin "distant_ring.bin"\n_halo_distant_ring_end:\n')
    run(asm, "-I", gen, blob, "-o", out / "blob.o")
    objects = [out / "crt0.o", out / "blob.o"]
    sources = ["engine/src/vbe.c", gen / "art.c", gen / "halo_waves.c", gen / "halo_menu_art.c"]
    sources += ["game/" + n + ".c" for n in
                ("main", "menu", "hud", "view", "sim", "bots", "vehicle", "world",
                 "fixmath", "halo_audio", "link", "platform_vb")]
    for source in sources:
        obj = out / (Path(source).stem + ".o")
        source_flags = (["-O3" if flag == "-O2" else flag for flag in flags]
                        if source in ("engine/src/vbe.c", "game/world.c", "game/hud.c") else flags)
        run(gcc, *source_flags, "-c", source, "-o", obj)
        objects.append(obj)
    basename = "halo-combat-evolved" if world_resolution == 50 else "halo-combat-evolved-25pct"
    elf = out / f"{basename}.elf"
    rom = out / f"{basename}.vb"
    pending = out / f"{basename}.pending"
    run(gcc, "-mv810", "-nostartfiles", "-nostdlib", f"-Wl,--defsym,halo_rom_size={rom_size}", "-T", "game/vb_game.ld",
        *objects, "-lgcc", "-Wl,-Map=" + str(out / f"{basename}.map"), "-o", elf)
    run(BIN / "v810-objcopy.exe", "-O", "binary", "--gap-fill", "0xFF",
        "-j", ".text", "-j", ".data", "-j", ".rominfo", "-j", ".vbvectors", elf, pending)
    if pending.stat().st_size != rom_size:
        raise ValueError("Unexpected ROM size")
    sizes = subprocess.check_output([str(BIN / "v810-size.exe"), "-A", str(elf)], cwd=ROOT, env=env, text=True)
    sections = {row[0]: int(row[1]) for line in sizes.splitlines()
                if len(row := line.split()) == 3 and row[0] in (".text", ".data", ".bss")}
    rom_margin = rom_size - 0x220 - sections[".text"] - sections[".data"]
    stack_margin = 65536 - 64 - sections[".data"] - sections[".bss"]
    if stack_margin < 12288:
        raise ValueError(f"ROM leaves only {stack_margin} bytes of WRAM for the stack")
    if source_hashes() != source_revision:
        raise RuntimeError("Project sources changed during this build. Run the build again.")
    print(sizes, flush=True)
    pending.replace(rom)
    digest = sha(rom)
    manifest = {"schema": "halo-vb-build-v2", "pack": pack, "rom_size": rom_size,
                "rom": str(rom.relative_to(ROOT)), "elf": str(elf.relative_to(ROOT)),
                "import_receipt": str((gen / "import.json").relative_to(ROOT)), "sha256": digest,
                "link_id": link_id, "status_version": 5, "world_resolution": world_resolution,
                "chiron_bridge": run_chiron_bridge,
                "rom_margin_bytes": rom_margin, "stack_margin_bytes": stack_margin,
                "source_sha256": source_digest(source_revision)}
    if xbox_iso_receipt is not None:
        manifest["xbox_iso_receipt"] = str(xbox_iso_receipt.relative_to(ROOT))
    if battle_creek_renderer:
        manifest["battle_creek_renderer"] = battle_creek_renderer
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    if not isolated:
        with tempfile.NamedTemporaryFile(dir=OUT, delete=False, mode="w", encoding="utf-8") as file:
            json.dump(manifest, file, indent=2)
            file.write("\n")
        Path(file.name).replace(OUT / "latest.json")
    print(f"ROM {rom}\nSHA-256 {digest}", flush=True)
    return rom


def build_hyperflash_set(cache, xbox_maps, pc_maps, pc_v5_maps, gba, baked, world_resolution, *,
                         gba_bake_receipt=None, chiron_navigation=True, xbox_iso_receipt=None):
    """Build and stage all cartridge packs from one selection of local inputs."""
    if set(HYPERFLASH_STEMS) != set(ARENA_PACKS):
        raise ValueError("HyperFlash32 names must cover every cartridge pack")
    maps = [key for pack in HYPERFLASH_STEMS for key in ARENA_PACKS[pack]]
    if sorted(maps) != sorted(dict(MAPS)):
        raise ValueError("HyperFlash32 packs must cover every map exactly once")
    local_build_folder(ROOT, "runs")
    root = local_build_folder(ROOT, "hyperflash32")
    source_revision = source_hashes()
    revision_digest = source_digest(source_revision)
    label_source = ROOT / "assets-local/hyperflash32/packs"
    root.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    with tempfile.TemporaryDirectory(prefix="pending-", dir=root) as temp:
        staging = Path(temp) / "set"
        shared_viewmodels = Path(temp) / "viewmodels"
        roms = staging / "ROM"
        labels = staging / "LABEL"
        roms.mkdir(parents=True)
        have_labels = all((label_source / f"{stem}.bwr").is_file() for stem in HYPERFLASH_STEMS.values())
        if have_labels:
            labels.mkdir()
        manifests = {}
        for number, (pack, stem) in enumerate(HYPERFLASH_STEMS.items(), 1):
            print(f"HyperFlash32 pack {number}/{len(HYPERFLASH_STEMS)}: {stem}", flush=True)
            rom = build(cache, xbox_maps, pc_maps, pc_v5_maps, gba, baked, ARENA_PACKS[pack],
                        pack=pack, isolated=True, world_resolution=world_resolution,
                        shared_viewmodels=shared_viewmodels, gba_bake_receipt=gba_bake_receipt,
                        chiron_navigation=chiron_navigation, xbox_iso_receipt=xbox_iso_receipt)
            manifest = rom.parent / "manifest.json"
            result = read_json(manifest)
            if result["source_sha256"] != revision_digest:
                raise RuntimeError(f"Project sources changed before building {pack}. Build the set again.")
            imported = read_json(ROOT / result["import_receipt"])
            if tuple(arena["map"] for arena in imported["arenas"]) != ARENA_PACKS[pack]:
                raise ValueError(f"Unexpected imported maps for {pack}")
            name = stem + ".vb"
            staged_rom = roms / name
            shutil.copyfile(rom, staged_rom)
            if staged_rom.stat().st_size != 4 * 1024 * 1024 or sha(staged_rom) != result["sha256"]:
                raise ValueError(f"HyperFlash32 pack failed staged ROM readback: {name}")
            entry = dict(schema="halo-vb-pack-v2", manifest=str(manifest.relative_to(ROOT)), rom=f"ROM/{name}",
                         sha256=result["sha256"], source_sha256=result["source_sha256"], maps=list(ARENA_PACKS[pack]))
            if have_labels:
                label = label_source / f"{stem}.bwr"
                target = labels / label.name
                expected = sha(label)
                shutil.copyfile(label, target)
                if target.stat().st_size != 11616 or sha(target) != expected:
                    raise ValueError(f"Invalid local HyperFlash32 label: {label.name}")
                entry.update(label=f"LABEL/{label.name}", label_sha256=expected)
            manifests[pack] = entry
        (staging / "builds.json").write_text(json.dumps(manifests, indent=2) + "\n", encoding="utf-8")
        if source_hashes() != source_revision:
            raise RuntimeError("Project sources changed during this set. Build the set again.")
        destination = root / f"{stamp}-{Path(temp).name.removeprefix('pending-')}"
        staging.rename(destination)
    print(f"HyperFlash32 set {destination}", flush=True)
    return destination


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--cache", type=Path, help="Owned Beaver Creek v5 cache")
    ap.add_argument("--xbox-iso", type=Path, help="Owned Xbox Halo ISO image (extracts default.xbe + 13 Xbox maps + ui.map)")
    ap.add_argument("--xbox-maps", type=Path, help="Owned Xbox maps folder including ui.map")
    ap.add_argument("--pc-maps", type=Path, help="Owned PC maps folder including ui.map and bitmaps.map")
    ap.add_argument("--pc-v5-maps", type=Path, help="Normalized PC map caches for geometry and PC weapons")
    ap.add_argument("--pc-campaign-maps", type=Path, help="Optional separate PC campaign maps folder for a fresh asset bake")
    ap.add_argument("--invader-tools", type=Path, help="Invader executables for retail PC normalization")
    ap.add_argument("--invader-definitions", type=Path, help="Invader tag definitions for owned source extraction")
    ap.add_argument("--ffmpeg", type=Path, help="FFmpeg executable for retail PC normalization")
    ap.add_argument("--blender", type=Path, help="Optional Blender executable for fresh vehicle sprite rendering")
    ap.add_argument("--host-gcc", type=Path, help="Optional host GCC executable for geometry and navigation validation")
    pack = ap.add_mutually_exclusive_group()
    pack.add_argument("--pack", choices=ARENA_PACKS, default="classic")
    pack.add_argument("--arena", choices=dict(MAPS), action="append", help="Build a custom pack")
    pack.add_argument("--all-maps", action="store_true", help="Build all 19 maps for a 16 MiB cartridge or emulator")
    pack.add_argument("--hyperflash-set", action="store_true", help="Stage all eight HyperFlash32 ROMs")
    ap.add_argument("--gba", type=Path, default=DEFAULT_GBA)
    bake = ap.add_mutually_exclusive_group()
    bake.add_argument("--baked", type=Path, help="Validated GBA asset bake folder")
    bake.add_argument("--derive-bake", action="store_true", help="Generate a fresh private asset bake from selected sources")
    ap.add_argument("--world-resolution", type=int, choices=(50, 25), default=50,
                    help="Initial horizontal world resolution in percent (default: 50, adjustable in-game)")
    ap.add_argument("--isolated", action="store_true", help="Keep the existing latest build pointer")
    ap.add_argument("--prepare-only", action="store_true", help="Extract, normalize, and validate owned inputs without building a ROM")
    ap.add_argument("--installer-result", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--chiron-navigation", action="store_true", default=True,
                    help="Verify and append Chiron bot walk links whenever Chiron is included (default: enabled)")
    ap.add_argument("--no-chiron-bridge", action="store_true",
                    help="Disable the Chiron bot walk-link bridge for A/B comparison")
    ap.add_argument("--battle-creek-renderer", choices=("flat", "textured", "advanced", "surfaces"),
                    help="Build the Battle Creek span-walker or packed-texture experiment")
    args = ap.parse_args()
    if args.host_gcc:
        os.environ["HCE_VB_HOST_GCC"] = str(args.host_gcc.resolve())
    try:
        local_build_folder(ROOT, "runs")
        if args.hyperflash_set:
            local_build_folder(ROOT, "hyperflash32")
    except ValueError as exc:
        ap.error(str(exc))
    gba = args.gba.resolve()
    xbox_iso_receipt = None
    if args.xbox_iso:
        from halo_xiso import extract_xbox_iso

        try:
            xbox_maps, xbox_iso_receipt = extract_xbox_iso(args.xbox_iso, ROOT)
        except (OSError, ValueError) as exc:
            ap.error(f"Xbox ISO extraction failed: {exc}")
    else:
        xbox_maps = (args.xbox_maps or (args.cache.parent if args.cache else source_folder(gba, "XBOX_MAPS"))).resolve()
    pc_maps = (args.pc_maps or source_folder(gba, "PC_MAPS")).resolve()
    if not (pc_maps / "ui.map").is_file() and (pc_maps / "maps" / "ui.map").is_file():
        pc_maps /= "maps"
    cache = (args.cache or xbox_maps / "beavercreek.map").resolve()
    if args.all_maps or args.hyperflash_set:
        maps = tuple(dict(MAPS))
        selected_pack = "all-maps"
    elif args.arena:
        maps = tuple(dict.fromkeys(args.arena))
        selected_pack = "custom"
    else:
        maps = ARENA_PACKS[args.pack]
        selected_pack = args.pack
    if args.battle_creek_renderer and maps != ("beavercreek",):
        ap.error("--battle-creek-renderer requires --arena beavercreek")
    chiron_bridge = not args.no_chiron_bridge
    xbox_keys = {key for key, _ in MAPS[:XBOX_MAP_COUNT]}
    required = [xbox_maps / "ui.map", xbox_maps / "bloodgulch.map", cache,
                pc_maps / "ui.map", pc_maps / "bitmaps.map",
                pc_maps / "dangercanyon.map", pc_maps / "sounds.map"]
    required.extend(xbox_maps / f"{key}.map" for key in maps
                    if key in xbox_keys and key not in ("beavercreek", "bloodgulch"))
    if args.all_maps or args.hyperflash_set:
        required.extend(pc_maps / f"{key}.map" for key, _ in MAPS[:XBOX_MAP_COUNT])
    for path in required:
        if not path.is_file():
            ap.error(f"Required source file is missing: {path}")
    baked = (args.baked or gba / BAKED_REL).resolve()
    derive_bake = bool(args.derive_bake)
    if not derive_bake and not (baked / "weapons/tuning.json").is_file():
        local_bakes = sorted(
            (p / "assets-local/baked" for p in (ROOT / "assets-local/gba-bake").glob("gba-*")
             if (p / "assets-local/baked/weapons/tuning.json").is_file()),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        ) if (ROOT / "assets-local/gba-bake").is_dir() else []
        if local_bakes and not args.baked:
            baked = local_bakes[0].resolve()
        elif not args.baked:
            derive_bake = True
        else:
            ap.error(f"A matching local asset bake is required: {baked}")
    # Every pack imports PC weapon/audio bindings and the authored mounted
    # camera tracks, even when its playable maps are all Xbox originals.
    bake_maps = ("dangercanyon", "deathisland")
    pc_keys = tuple(dict.fromkeys((*bake_maps, *(key for key in maps if key not in xbox_keys))))
    pc_v5_maps = args.pc_v5_maps
    if pc_v5_maps is None and args.pc_maps is None:
        configured = source_folder(gba, "PC_V5_MAPS")
        if all((configured / f"{key}.map").is_file() for key in pc_keys):
            pc_v5_maps = configured
    if pc_v5_maps is None:
        from halo_source_prep import prepare_pc_maps

        print(f"Preparing private PC caches for {', '.join(pc_keys)}", flush=True)
        try:
            pc_v5_maps = prepare_pc_maps(gba, pc_maps, pc_keys, invader_tools=args.invader_tools,
                                        invader_definitions=args.invader_definitions, ffmpeg=args.ffmpeg)
        except (OSError, ValueError, subprocess.CalledProcessError) as exc:
            ap.error(f"Retail PC cache preparation failed: {exc}")
    pc_v5_maps = pc_v5_maps.resolve()
    for key in pc_keys:
        if not (pc_v5_maps / f"{key}.map").is_file():
            ap.error(f"Required normalized PC cache is missing: {pc_v5_maps / f'{key}.map'}")
    # The sibling decoders are imported only when asset cooking starts. Give
    # them the same selected source folders as the Virtual Boy importer.
    os.environ.update(HCE_GBA_XBOX_MAPS=str(xbox_maps), HCE_GBA_PC_MAPS=str(pc_maps),
                      HCE_GBA_PC_V5_MAPS=str(pc_v5_maps))
    if args.invader_definitions:
        os.environ["HCE_GBA_INVADER_DEFS"] = str(args.invader_definitions.resolve())
    gba_bake_receipt = None
    if derive_bake:
        from halo_gba_bake import prepare_gba_bake

        caches = {key: (cache if key == "beavercreek" else
                        (xbox_maps if key in xbox_keys else pc_v5_maps) / f"{key}.map") for key in maps}
        try:
            baked, gba_bake_receipt = prepare_gba_bake(gba, xbox_maps, pc_maps, pc_v5_maps, caches,
                                                        invader_definitions=args.invader_definitions,
                                                        pc_campaign_maps=args.pc_campaign_maps, blender=args.blender)
        except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as exc:
            ap.error(f"Fresh private GBA bake failed: {exc}")
        print(f"GBA bake receipt: {gba_bake_receipt}", flush=True)
    elif args.baked or baked.is_relative_to(ROOT / "assets-local/gba-bake"):
        try:
            gba_bake_receipt = existing_gba_bake_receipt(baked)
        except (OSError, ValueError) as exc:
            ap.error(f"Existing private GBA bake failed validation: {exc}")
        if gba_bake_receipt is not None:
            print(f"Reusing private GBA bake receipt: {gba_bake_receipt}", flush=True)
    if args.prepare_only:
        print(f"Prepared & validated owned assets for {len(maps)} maps (Xbox={xbox_maps}, PC={pc_maps}, V5={pc_v5_maps})", flush=True)
        return
    if args.hyperflash_set:
        destination = build_hyperflash_set(cache, xbox_maps, pc_maps, pc_v5_maps, gba, baked,
                                           args.world_resolution, gba_bake_receipt=gba_bake_receipt,
                                           chiron_navigation=chiron_bridge, xbox_iso_receipt=xbox_iso_receipt)
        kind, manifest = "set", destination / "builds.json"
    else:
        rom = build(cache, xbox_maps, pc_maps, pc_v5_maps, gba, baked, maps,
                    pack=selected_pack, isolated=args.isolated or args.all_maps or bool(args.battle_creek_renderer),
                    world_resolution=args.world_resolution, gba_bake_receipt=gba_bake_receipt,
                    battle_creek_renderer=args.battle_creek_renderer, chiron_navigation=chiron_bridge,
                    xbox_iso_receipt=xbox_iso_receipt)
        kind, manifest = "rom", rom.parent / "manifest.json"
    if args.installer_result:
        result = {"kind": kind, "manifest": manifest.relative_to(OUT).as_posix()}
        print(INSTALLER_RESULT_PREFIX + json.dumps(result), flush=True)


if __name__ == "__main__":
    main()

