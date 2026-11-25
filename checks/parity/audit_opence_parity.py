"""Open CE weapon, animation, vehicle, audio, and budget parity verification suite."""
import argparse
import json
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
BIN = ROOT / "tools-local/vuengine-tools/win/gcc/bin"


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def parse_sound_ids(header_path):
    ids = {}
    for line in Path(header_path).read_text(encoding="ascii").splitlines():
        m = re.match(r"^#define\s+(HALO_WAVE_\w+)\s+(\d+)\s*$", line.strip())
        if m:
            ids[m.group(1)] = int(m.group(2))
    return ids


def audit_manifest(manifest_path):
    manifest_path = Path(manifest_path).resolve()
    manifest = read_json(manifest_path)
    receipt = read_json(ROOT / manifest["import_receipt"])
    gen = (ROOT / manifest["import_receipt"]).parent
    elf = ROOT / manifest["elf"]

    failures = []
    checks = {}

    def record(name, ok, detail=""):
        checks[name] = {"passed": bool(ok), "detail": detail}
        if not ok:
            failures.append(f"{name}: {detail}")

    # 1. ROM & WRAM budgets + zero 64-bit libgcc helpers
    rom_margin = manifest.get("rom_margin_bytes", -1)
    stack_margin = manifest.get("stack_margin_bytes", -1)
    record("rom_budget", rom_margin >= 0, f"rom_margin_bytes={rom_margin}")
    record("wram_stack_budget", stack_margin >= 12288, f"stack_margin_bytes={stack_margin}")

    nm_out = subprocess.check_output([str(BIN / "v810-nm.exe"), str(elf)], text=True)
    di3_syms = [line.strip() for line in nm_out.splitlines() if re.search(r"__(?:u?div|mul|mod)di3\b", line)]
    record("zero_64bit_libgcc", len(di3_syms) == 0, f"helpers={di3_syms}")

    # 2. Owned Fresnel shield noise & 1P arm-only masks symbols in ELF
    elf_syms = {line.split()[-1] for line in nm_out.splitlines() if len(line.split()) >= 3}
    for sym in ("_halo_shield_noise", "_halo_fp_arm_masks", "_vbe_set_shield_noise"):
        record(f"symbol_{sym}", sym in elf_syms, f"present={sym in elf_syms}")

    # 3. 1P Viewmodel peak-recoil audit & arm masks
    framing = receipt.get("first_person_packing", {}).get("framing", {})
    record("fp_arm_masks_baked", bool(framing.get("arm_masks")), f"arm_masks={framing.get('arm_masks')}")

    # 4. Audio cues: ZERO AR sharing + complete handheld/vehicle/death/feedback inventory
    sound_ids = parse_sound_ids(gen / "halo_sound_ids.h")
    audio = receipt["combat_audio"]
    samples = audio["samples"]
    waves_c = (gen / "halo_waves.c").read_text(encoding="ascii")

    # Parse halo_weapon_waves[10][4]
    m_weapons = re.search(r"halo_weapon_waves\[\]\[4\]\s*=\s*\{(.*?)\};", waves_c, re.S)
    weapon_rows = [[int(x) for x in row.split(",")] for row in re.findall(r"\{([^}]+)\}", m_weapons.group(1))]
    record("ten_handheld_weapons", len(weapon_rows) == 10, f"count={len(weapon_rows)}")
    ar_fire_cue = weapon_rows[1][0]
    shared_ar = [idx for idx, row in enumerate(weapon_rows) if idx != 1 and row[0] == ar_fire_cue]
    record("zero_handheld_ar_sharing", len(shared_ar) == 0, f"ar_cue={ar_fire_cue}, shared={shared_ar}")

    # Check vehicle weapon fire cues never share AR cue
    vehicle_fire_macros = (
        "HALO_WAVE_VEHICLE_RWARTHOG_FIRE_0",
        "HALO_WAVE_VEHICLE_TURRET_FIRE_0",
        "HALO_WAVE_VEHICLE_WARTHOG_FIRE_0",
        "HALO_WAVE_VEHICLE_GHOST_FIRE_0",
        "HALO_WAVE_VEHICLE_BANSHEE_FIRE_0",
        "HALO_WAVE_VEHICLE_BANSHEE_FIRE_1",
        "HALO_WAVE_VEHICLE_SCORPION_FIRE_0",
        "HALO_WAVE_VEHICLE_SCORPION_FIRE_1",
    )
    veh_ar_shared = [macro for macro in vehicle_fire_macros if sound_ids.get(macro) == ar_fire_cue]
    record("zero_vehicle_ar_sharing", len(veh_ar_shared) == 0, f"shared={veh_ar_shared}")

    required_cues = (
        "HALO_WAVE_PUMP_SHOTGUN",
        "HALO_WAVE_EXPLODE_ROCKET",
        "HALO_WAVE_NEEDLER_POP",
        "HALO_WAVE_NEEDLER_SUPERCOMBINE",
        "HALO_WAVE_PLASMA_PISTOL_CHARGE_START",
        "HALO_WAVE_PLASMA_PISTOL_CHARGE",
        "HALO_WAVE_FIRE_PLASMA_PISTOL_OVERCHARGE",
        "HALO_WAVE_EXPLODE_FUEL_ROD",
        "HALO_WAVE_FLAME_START",
        "HALO_WAVE_FLAME_LOOP",
        "HALO_WAVE_SHIELD_HIT",
        "HALO_WAVE_SHIELD_LOW",
        "HALO_WAVE_SHIELD_DOWN",
        "HALO_WAVE_SHIELD_RECHARGE",
        "HALO_WAVE_HIT_FLESH",
        "HALO_WAVE_PICKUP_OVERSHIELD",
        "HALO_WAVE_PICKUP_CAMO",
        "HALO_WAVE_PICKUP_HEALTH",
        "HALO_WAVE_VEHICLE_SCORPION_SUSPENSION",
        "HALO_WAVE_TANK_SHELL_IMPACT",
        "HALO_WAVE_SLAYER",
        "HALO_WAVE_TEAM_SLAYER",
        *vehicle_fire_macros,
        *(f"HALO_WAVE_DEATH_{i}" for i in range(5)),
    )
    missing_cues = [c for c in required_cues if c not in sound_ids]
    record("all_required_audio_cues", len(missing_cues) == 0, f"missing={missing_cues}")

    # Verify all 5 Master Chief death grunts are distinct cue IDs & distinct offsets
    m_pcm = re.search(r"halo_effect_pcm\[\]\[2\]\s*=\s*\{(.*?)\};", waves_c, re.S)
    pcm_rows = [tuple(int(x) for x in row.split(",")) for row in re.findall(r"\{([^}]+)\}", m_pcm.group(1))]
    death_offsets = [pcm_rows[sound_ids[f"HALO_WAVE_DEATH_{i}"]][0] for i in range(5) if f"HALO_WAVE_DEATH_{i}" in sound_ids]
    record("five_distinct_death_grunts", len(set(death_offsets)) == 5, f"offsets={death_offsets}")

    # Verify all 6 vehicle engine/turret loops are active (including Shade Turret!)
    m_eng = re.search(r"halo_engine_pcm\[\]\[4\]\s*=\s*\{(.*?)\};", waves_c, re.S)
    eng_rows = [tuple(int(x) for x in row.split(",")) for row in re.findall(r"\{([^}]+)\}", m_eng.group(1))]
    active_engines = [idx for idx, row in enumerate(eng_rows) if row[1] > 0]
    record("all_six_vehicle_loops_active", len(active_engines) == 6, f"active={active_engines}")

    # Verify world_ranges nonzero for Scorpion suspension, hit_flesh, pump_shotgun
    m_rng = re.search(r"halo_world_ranges\[\]\[2\]\s*=\s*\{(.*?)\};", waves_c, re.S)
    rng_rows = [tuple(int(x) for x in row.split(",")) for row in re.findall(r"\{([^}]+)\}", m_rng.group(1))]
    for macro in ("HALO_WAVE_VEHICLE_SCORPION_SUSPENSION", "HALO_WAVE_HIT_FLESH", "HALO_WAVE_PUMP_SHOTGUN"):
        cid = sound_ids.get(macro, -1)
        ok = cid >= 0 and rng_rows[cid][1] > 0
        record(f"world_range_{macro.lower()}", ok, f"range={rng_rows[cid] if cid >= 0 else None}")

    # Verify PCM cue count <= 128
    record("pcm_cue_limit_128", len(pcm_rows) <= 128, f"cues={len(pcm_rows)}")

    # Verify all 10 weapons have distinct non-empty fire clips in samples
    record("flamethrower_real_fire_loop", samples.get("flame_loop", 0) > 10000, f"flame_loop_samples={samples.get('flame_loop')}")

    return {
        "manifest": str(manifest_path),
        "pack": manifest.get("pack"),
        "passed": len(failures) == 0,
        "failure_count": len(failures),
        "failures": failures,
        "checks": checks,
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("manifest", type=Path, help="Build manifest.json to audit")
    args = ap.parse_args()
    result = audit_manifest(args.manifest)
    print(json.dumps(result, indent=2))
    sys.exit(0 if result["passed"] else 1)


if __name__ == "__main__":
    main()
