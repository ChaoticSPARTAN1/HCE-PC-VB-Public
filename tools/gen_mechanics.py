#!/usr/bin/env python3
"""The one place Ironlight's numbers live.

Writes build/gen/mech.h for the code, and MECHANICS.md and mechanics.json for
people, so the three can't disagree. Every value is an original design choice
for this game; none is read from the reference project or any other game.
"""
import json
import os

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
SOURCE = "Ironlight design, tuned for this game"
TICK_HZ = 25

MOVEMENT = [
    ("walk speed", "WALK_SPEED", 4.6, "m/s"),
    ("crouch speed", "CROUCH_SPEED", 2.4, "m/s"),
    ("ground acceleration", "GROUND_ACCEL", 38.0, "m/s2"),
    ("air acceleration", "AIR_ACCEL", 9.0, "m/s2"),
    ("ground friction", "FRICTION", 12.0, "1/s"),
    ("gravity", "GRAVITY", 15.0, "m/s2"),
    ("jump speed", "JUMP_SPEED", 5.9, "m/s"),
    ("eye height standing", "EYE_STAND", 1.62, "m"),
    ("eye height crouched", "EYE_CROUCH", 1.0, "m"),
    ("actor radius", "ACTOR_RADIUS", 0.35, "m"),
    ("actor height", "ACTOR_HEIGHT", 1.8, "m"),
    ("step height", "STEP_HEIGHT", 0.45, "m"),
    ("safe fall", "SAFE_FALL", 7.0, "m"),
]

CAMERA = [
    ("field of view", None, 90, "degrees"),
    ("turn speed at sensitivity 5", "TURN_SPEED", 170.0, "degrees/s"),
    ("look speed at sensitivity 5", "LOOK_SPEED", 110.0, "degrees/s"),
    ("pitch limit", "PITCH_LIMIT", 70.0, "degrees"),
    ("eye separation", "EYE_HALF", 0.032, "m"),
]

SURVIVAL = [
    ("shield", "SHIELD_MAX", 100, "points"),
    ("health", "HEALTH_MAX", 100, "points"),
    ("shield recharge delay", "SHIELD_DELAY", 4.0, "s"),
    ("shield recharge rate", "SHIELD_RATE", 40, "points/s"),
    ("overcharge bonus shield", "OVERCHARGE", 100, "points"),
    ("repair kit", "REPAIR_AMOUNT", 60, "points"),
    ("respawn delay", "RESPAWN_DELAY", 3.0, "s"),
    ("spawn protection", "SPAWN_SHIELD", 1.5, "s"),
    ("melee damage", "MELEE_DAMAGE", 55, "points"),
    ("melee reach", "MELEE_REACH", 1.7, "m"),
    ("melee recovery", "MELEE_TIME", 0.6, "s"),
]

GRENADES = [
    ("grenade carry limit", "GRENADE_MAX", 3, "each type"),
    ("grenade throw speed", "GRENADE_SPEED", 13.0, "m/s"),
    ("frag fuse", "FRAG_FUSE", 2.4, "s"),
    ("frag damage", "FRAG_DAMAGE", 95, "points"),
    ("frag radius", "FRAG_RADIUS", 4.5, "m"),
    ("cling mine arm time", "MINE_ARM", 0.8, "s"),
    ("cling mine trigger radius", "MINE_TRIGGER", 2.2, "m"),
    ("cling mine damage", "MINE_DAMAGE", 120, "points"),
    ("cling mine radius", "MINE_RADIUS", 3.2, "m"),
    ("cling mine lifetime", "MINE_LIFE", 20.0, "s"),
]

# name, kind, damage, shield %, shot time s, magazine, reserve, reload s, spread deg,
# pellets, projectile speed m/s, splash radius m, range m, zoom x
# kinds: 0 hitscan, 1 rocket, 2 lobbed bomb, 3 flame, 4 heat beam, 5 charge rail, 6 swarm
WEAPONS = [
    ("SIDEARM",  0,  22, 100, 0.28, 12,  48, 1.4, 0.7, 1,  0, 0.0, 60, 2),
    ("CARBINE",  0,  11, 100, 0.10, 36, 144, 2.0, 2.4, 1,  0, 0.0, 45, 1),
    ("LONGSHOT", 0,  85, 120, 0.72,  5,  20, 2.4, 0.0, 1,  0, 0.0, 90, 4),
    ("BREACHER", 0,  12, 100, 0.84,  6,  24, 0.5, 6.0, 9,  0, 0.0, 14, 1),
    ("HAMMER",   1, 150, 100, 1.20,  2,   6, 3.0, 0.0, 1, 26, 4.0, 90, 1),
    ("LOBBER",   2, 110, 100, 0.90,  4,  12, 2.6, 0.0, 1, 17, 3.6, 60, 1),
    ("ARC RIFLE", 4,  9, 180, 0.12, 40,   0, 3.0, 1.0, 1,  0, 0.0, 32, 1),
    ("SCORCHER", 3,   7, 140, 0.08, 60, 120, 3.2, 8.0, 1,  0, 0.0,  9, 1),
    ("RAILPIN",  5, 125,  90, 1.40,  4,  12, 2.8, 0.0, 1,  0, 0.0, 90, 2),
    ("SWARM",    6,  34, 100, 0.20, 12,  24, 2.8, 3.5, 1, 18, 1.6, 55, 1),
]
WEAPON_FIELDS = ("kind damage shield_pct shot_time magazine reserve reload spread "
                 "pellets speed splash range zoom").split()

HEAT = [
    ("arc rifle heat per shot", "HEAT_PER_SHOT", 7, "percent"),
    ("arc rifle cooling", "HEAT_COOL", 22, "percent/s"),
    ("arc rifle overheat lockout", "HEAT_LOCK", 2.0, "s"),
    ("railpin charge time", "RAIL_CHARGE", 0.6, "s"),
    ("swarm homing turn rate", "SWARM_TURN", 120.0, "degrees/s"),
]

# name, seats, top speed m/s, accel m/s2, turn deg/s, health, flies, hover,
# radius m, gun weapon index (-1 none)
VEHICLES = [
    ("ROVER",   2, 15.0, 11.0, 120, 400, 0, 0, 1.5, 1),
    ("SKIMMER", 1, 19.0, 15.0, 170, 220, 0, 1, 1.0, 0),
    ("CRAWLER", 2,  8.0,  6.0,  70, 900, 0, 0, 2.0, 4),
    ("KITE",    1, 17.0, 10.0, 130, 260, 1, 1, 1.3, 1),
    ("SENTRY",  1,  0.0,  0.0, 110, 350, 0, 0, 0.8, 1),
]

MATCH = [
    ("players per match", "MAX_ACTORS", 4, "actors"),
    ("tick rate", "TICK_HZ", TICK_HZ, "per second"),
    ("pickup respawn", "PICKUP_RESPAWN", 20.0, "s"),
    ("vehicle respawn", "VEHICLE_RESPAWN", 60.0, "s"),
    ("zone score interval", "ZONE_INTERVAL", 1.0, "s"),
    ("beacon return time", "BEACON_RETURN", 15.0, "s"),
]

BOTS = [
    ("bot reaction, easy", "BOT_REACT_0", 0.9, "s"),
    ("bot reaction, normal", "BOT_REACT_1", 0.6, "s"),
    ("bot reaction, hard", "BOT_REACT_2", 0.35, "s"),
    ("bot reaction, brutal", "BOT_REACT_3", 0.2, "s"),
    ("bot aim error, easy", "BOT_AIM_0", 11.0, "degrees"),
    ("bot aim error, normal", "BOT_AIM_1", 7.0, "degrees"),
    ("bot aim error, hard", "BOT_AIM_2", 4.0, "degrees"),
    ("bot aim error, brutal", "BOT_AIM_3", 2.0, "degrees"),
    ("bot sight range", "BOT_SIGHT", 45.0, "m"),
]

# The owner's own radial design, read from the GBA project. Its 30 Hz tick counts
# become seconds here, so the wheel feels the same at Ironlight's 25 Hz.
WHEEL_SOURCE = ("radial_input 0x08019658 in halo-ce-gba-quick-battle.elf; constants read "
                "from Thumb compares and src/radial.c")
INTERFACE = [
    ("quick wheel opens after", "WHEEL_OPEN_TICKS", 0.133, "s"),
    ("quick wheel tap limit", "WHEEL_TAP_TICKS", 0.233, "s"),
]

GROUPS = [("interface", INTERFACE), ("movement", MOVEMENT), ("camera", CAMERA), ("survival", SURVIVAL),
          ("grenades", GRENADES), ("weapon behaviour", HEAT), ("match", MATCH), ("bots", BOTS)]

CONTROLS = [
    ("left pad up/down", "walk forward and back"),
    ("left pad left/right", "strafe"),
    ("right pad left/right", "turn"),
    ("right pad up/down", "look up and down"),
    ("right trigger", "fire"),
    ("left trigger", "throw grenade"),
    ("A", "jump"),
    ("B", "reload, or take the nearby item, or enter a vehicle"),
    ("Select, tapped", "swap weapons"),
    ("Select, held", "open the quick wheel; left pad points, release to act"),
    ("Start", "pause"),
    ("A + B together", "melee"),
]

WHEEL = ["zoom", "grenade type", "flashlight", "crouch", "scoreboard", "reload or pickup",
         "melee", "pause (next weapon in sandbox)"]


def ticks(seconds):
    return max(1, int(round(seconds * TICK_HZ)))


def header():
    out = ["/* Generated by tools/gen_mechanics.py. Edit that file, not this one. */",
           "#ifndef MECH_H", "#define MECH_H", ""]
    for _, table in GROUPS:
        for name, macro, value, unit in table:
            if macro is None or macro in ("MAX_ACTORS", "TICK_HZ"):
                if macro:
                    out.append("#define %s %d" % (macro, value))
                continue
            if unit == "s":
                out.append("#define %s %d /* ticks: %s s */" % (macro, ticks(value), value))
            elif unit in ("m", "m/s"):
                scale = 1.0 if unit == "m" else 1.0 / TICK_HZ
                out.append("#define %s %d /* 16.16 per tick: %s %s */" % (
                    macro, int(round(value * scale * 65536)), value, unit))
            elif unit == "m/s2":
                out.append("#define %s %d /* 16.16 per tick squared: %s %s */" % (
                    macro, int(round(value / TICK_HZ / TICK_HZ * 65536)), value, unit))
            elif unit == "1/s":
                out.append("#define %s %d /* 16.16 kept per tick: %s %s */" % (
                    macro, int(round(max(0.0, 1.0 - value / TICK_HZ) * 65536)), value, unit))
            elif unit == "degrees/s":
                out.append("#define %s %d /* angle units *16 per tick: %s %s */" % (
                    macro, int(round(value / 360 * 1024 / TICK_HZ * 16)), value, unit))
            elif unit == "degrees":
                out.append("#define %s %d /* angle units: %s %s */" % (
                    macro, int(round(value / 360 * 1024)), value, unit))
            elif unit == "points/s":
                out.append("#define %s %d /* points*16 per tick: %s %s */" % (
                    macro, int(round(value * 16 / TICK_HZ)), value, unit))
            elif unit == "percent/s":
                out.append("#define %s %d /* percent*16 per tick: %s %s */" % (
                    macro, int(round(value * 16 / TICK_HZ)), value, unit))
            else:
                out.append("#define %s %d /* %s */" % (macro, int(value), unit))
    out += ["", "#define WEAPON_COUNT %d" % len(WEAPONS),
            "#define VEHICLE_KINDS %d" % len(VEHICLES), "",
            "typedef struct {", "    const char *name;", "    uint8_t kind, pellets, zoom, pad;",
            "    int16_t damage, shield_pct;", "    uint16_t shot_ticks, magazine, reserve, reload_ticks;",
            "    int32_t spread, speed, splash, range;", "} weapon_def;", "",
            "typedef struct {", "    const char *name;", "    uint8_t seats, flies, hover, pad;",
            "    int16_t health, gun;", "    int32_t top, accel, turn, radius;", "} vehicle_def;", "",
            "static const weapon_def weapons[WEAPON_COUNT] = {"]
    for w in WEAPONS:
        (name, kind, dmg, pct, shot, mag, res, rel, spread, pel, speed, splash, rng, zoom) = w
        out.append('    { "%s", %d, %d, %d, 0, %d, %d, %d, %d, %d, %d, %d, %d, %d, %d },' % (
            name, kind, pel, zoom, dmg, pct, ticks(shot), mag, res, ticks(rel),
            int(round(spread / 360 * 1024)), int(round(speed / TICK_HZ * 65536)),
            int(round(splash * 65536)), int(round(rng * 65536))))
    out += ["};", "", "static const vehicle_def vehicles[VEHICLE_KINDS] = {"]
    for v in VEHICLES:
        name, seats, top, accel, turn, health, flies, hover, radius, gun = v
        out.append('    { "%s", %d, %d, %d, 0, %d, %d, %d, %d, %d, %d },' % (
            name, seats, flies, hover, health, gun, int(round(top / TICK_HZ * 65536)),
            int(round(accel / TICK_HZ / TICK_HZ * 65536)),
            int(round(turn / 360 * 1024 / TICK_HZ * 16)), int(round(radius * 65536))))
    out += ["};", "", "#endif", ""]
    return "\n".join(out)


def values():
    rows = []
    for group, table in GROUPS:
        for name, _, value, unit in table:
            rows.append({"name": name, "group": group, "value": value, "unit": unit,
                         "source": WHEEL_SOURCE if group == "interface" else SOURCE})
    for w in WEAPONS:
        for field, value in zip(WEAPON_FIELDS, w[1:]):
            rows.append({"name": "%s %s" % (w[0].lower(), field), "group": "weapons",
                         "value": value, "source": SOURCE})
    for v in VEHICLES:
        fields = "seats top_speed accel turn health flies hover radius gun".split()
        for field, value in zip(fields, v[1:]):
            rows.append({"name": "%s %s" % (v[0].lower(), field), "group": "vehicles",
                         "value": value, "source": SOURCE})
    for pad, action in CONTROLS:
        rows.append({"name": pad, "group": "controls", "value": action, "source": SOURCE})
    return rows


def sheet():
    out = ["# Ironlight mechanics", "",
           "Generated by `tools/gen_mechanics.py`; change the numbers there.", "",
           "## Where these values come from", "",
           "**Interface values** come from the owner's GBA project, at the addresses below.", "",
           "**Everything else is Ironlight's own design**, not a value recovered from a program. "
           "Those numbers are chosen, not measured, and nothing here should be read as "
           "proof that they match any other game.", "",
           "## What the decompile found", "",
           "| Program | Function | Finding |", "| --- | --- | --- |",
           "| mGBA.exe | `sub_14028a420` | Registers an NVIDIA SHIELD controller. No game rule |",
           "| mGBA.exe | `sub_14000dcc0` | The About dialog. No game rule |",
           "| GBA ELF | `radial_input` 0x08019658 | Quick wheel timings and rules, used here |", "",
           "`mGBA.exe` is the emulator, so it holds no rules for any game. Its strings name it an "
           "open-source Game Boy Advance emulator, and a search for weapon, shield, ammo, grenade "
           "and respawn found only emulator and library text.", "",
           "The GBA game's combat and movement values were deliberately not used. Its source says "
           "they come from Halo's weapon tags and biped data, so copying them would carry that "
           "game's tuning into this one under new names.", "",
           "Decompiler limits: Ghidra would not start, and the built-in decompiler and disassembler "
           "returned nothing usable for this Thumb code, so `radial_input`'s constants were checked "
           "by decoding its compare instructions (`tools/scan_thumb_cmp.py`) against `src/radial.c`.", ""]
    for group, table in GROUPS:
        out += ["## " + group.capitalize(), "", "| Value | Amount | Unit |", "| --- | --- | --- |"]
        out += ["| %s | %s | %s |" % (n, v, u) for n, _, v, u in table]
        out.append("")
    out += ["## Weapons", "",
            "| Weapon | Damage | Shield % | Shot time | Magazine | Reserve | Reload | Spread | Pellets | Speed | Splash | Range | Zoom |",
            "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
    for w in WEAPONS:
        out.append("| %s | %s | %s | %ss | %s | %s | %ss | %s deg | %s | %s m/s | %s m | %s m | %sx |" % (
            w[0], w[2], w[3], w[4], w[5], w[6], w[7], w[8], w[9], w[10], w[11], w[12], w[13]))
    out += ["", "## Vehicles", "",
            "| Vehicle | Seats | Top speed | Accel | Turn | Health | Flies | Hover | Radius |",
            "| --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
    for v in VEHICLES:
        out.append("| %s | %s | %s m/s | %s m/s2 | %s deg/s | %s | %s | %s | %s m |" % v[:9])
    out += ["", "## Controls", "", "| Input | Action |", "| --- | --- |"]
    out += ["| %s | %s |" % c for c in CONTROLS]
    out += ["", "Quick wheel, clockwise from up: " + ", ".join(WHEEL) + ".", ""]
    return "\n".join(out)


def main():
    os.makedirs(os.path.join(ROOT, "build", "gen"), exist_ok=True)
    with open(os.path.join(ROOT, "build", "gen", "mech.h"), "w") as f:
        f.write(header())
    with open(os.path.join(ROOT, "MECHANICS.md"), "w") as f:
        f.write(sheet())
    with open(os.path.join(ROOT, "mechanics.json"), "w") as f:
        json.dump({"version": 1, "values": values()}, f, indent=1)
    print("mechanics: %d values" % len(values()))


if __name__ == "__main__":
    main()
