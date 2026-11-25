"""Stage bounded damage cases in Lemur and observe the native sound path."""
import os
from pathlib import Path
import shutil
import struct
import subprocess
import time

from halo_import import ROOT


def check_feedback(session, elf, receipt, output, *, case="feedback"):
    from halo_nav_bridge import find_host_gcc
    from verify_halo import check_effect_pcm, debug_addresses

    compiler = find_host_gcc()
    if not compiler:
        raise FileNotFoundError("Host GCC is required for feedback checks (set HCE_VB_HOST_GCC or add gcc to PATH)")
    fields = {
        "actors": "offsetof(game_state, actors)",
        "projectiles": "offsetof(game_state, proj)",
        "actor_size": "sizeof(actor)",
        "projectile_size": "sizeof(projectile)",
        "projectile_count": "MAX_PROJ",
        "shield_max": "SHIELD_MAX * 16",
        "health_max": "HEALTH_MAX * 16",
        "hit_shield": "16 * HALO_TURRET_BOLT_SHIELD_PCT / 100",
        "bots": "offsetof(game_state, setup) + offsetof(match_setup, bots)",
        "humans": "offsetof(game_state, setup) + offsetof(match_setup, humans)",
        "bolt": "PROJ_TURRET",
        "overcharge": "PROJ_OVERCHARGE",
    }
    for name in ("x", "y", "z", "shield", "health", "shield_wait", "spawn_guard",
                 "alive", "team", "respawn", "clip", "reserve", "slot"):
        fields["actor_" + name] = f"offsetof(actor, {name})"
    for name in ("x", "y", "z", "life", "kind", "owner", "attached", "damage"):
        fields["projectile_" + name] = f"offsetof(projectile, {name})"
    if case in ("pickups", "camo", "collections"):
        fields.update(pickups="offsetof(game_state, pickups)", pickup_size="sizeof(pickup)",
                      pickup_count="offsetof(game_state, pickup_count)",
                      actor_weapon="offsetof(actor, weapon)", shotgun="HALO_W_SHOTGUN",
                      shotgun_reserve="halo_weapon_rules[HALO_W_SHOTGUN].reserve_cap")
        for name in ("kind", "active", "wait", "clip", "reserve"):
            fields["pickup_" + name] = f"offsetof(pickup, {name})"
    if case == "camo":
        fields.update(camo="HALO_ITEM_CAMO", camo_duration="HALO_CAMO_TICKS",
                      bot_range="HALO_CAMO_BOT_RANGE", camo_fire="halo_weapon_rules[HALO_W_SHOTGUN].camo_fire")
        for name in ("camo_ticks", "camo_reveal", "target", "vx", "vy", "vz", "yaw16", "pitch16"):
            fields["actor_" + name] = f"offsetof(actor, {name})"
    if case == "collections":
        fields.update(collection="HALO_ITEM_COLLECTION", camo="HALO_ITEM_CAMO",
                      shield="HALO_ITEM_OVERSHIELD", health="HALO_ITEM_HEALTH",
                      rng="offsetof(game_state, rng)", item_count="offsetof(arena_head, items)",
                      item_offset="offsetof(arena_head, off_items)")
    source = output / f"{case}-layout.c"
    source.write_text('#include <stddef.h>\n#include <stdio.h>\n#include "game.h"\nint main(void) {\n' +
                      "\n".join(f'printf("{name}=%u\\n", (unsigned)({value}));'
                                for name, value in fields.items()) + '\nreturn 0;\n}\n')
    executable = source.with_suffix(".exe")
    env = dict(os.environ, PATH=str(Path(compiler).parent) + os.pathsep + os.environ["PATH"])
    subprocess.run([compiler, "-std=c99", "-DHALO_IMPORT", "-Igame", "-Iengine/include",
                    "-I" + str(elf.parent / "gen"), str(source), "-o", str(executable)],
                   cwd=ROOT, env=env, check=True, capture_output=True, text=True)
    layout = dict((key, int(value)) for key, value in
                  (line.split("=") for line in subprocess.check_output([str(executable)], env=env,
                                                                      text=True).splitlines()))
    game, mode, events, last_wave, samples, signal = debug_addresses(
        elf, ("_game", "_mode", "_halo_feedback_events", "_halo_last_feedback_wave",
              "_halo_feedback_samples", "_halo_feedback_signal"))
    results = {}

    def feedback():
        session.gdb.stop()
        try:
            return {key: struct.unpack("<I", session.gdb.read(address, 4))[0]
                    for key, address in (("events", events), ("wave", last_wave),
                                         ("samples", samples), ("signal", signal))}
        finally:
            session.gdb.run()

    def stage(*, shield, target=0, damage=1, projectile="bolt", guard=0, wait=100,
              empty_clip=False, victim_weapon=None, player_reserve=None, pickup_setup=None):
        before = session.sample()
        session.gdb.stop()
        session.gdb.write(mode, b"\x02")
        session.gdb.run()
        before = session.until(lambda state: state["mode"] == 2 and state["frames"] >= before["frames"] + 2)
        before_feedback = feedback()
        session.gdb.stop()
        try:
            actors = bytearray(session.gdb.read(game + layout["actors"], layout["actor_size"] * 4))
            for index in range(4):
                start = index * layout["actor_size"]
                actors[start + layout["actor_alive"]] = int(index == 0)
                actors[start + layout["actor_team"]] = 0 if index == 0 else 1
                struct.pack_into("<H", actors, start + layout["actor_respawn"], 0)
            start = target * layout["actor_size"]
            # Put the test target on the player's already validated ground.
            position = [struct.unpack_from("<i", actors, layout["actor_" + axis])[0] for axis in "xyz"]
            for axis, value in zip("xyz", position):
                struct.pack_into("<i", actors, start + layout["actor_" + axis], value)
            actors[start + layout["actor_alive"]] = 1
            for name, value in (("shield", shield), ("health", layout["health_max"]),
                                ("shield_wait", wait), ("spawn_guard", guard)):
                struct.pack_into("<H", actors, start + layout["actor_" + name], value)
            if empty_clip:
                slot = actors[start + layout["actor_slot"]]
                struct.pack_into("<H", actors, start + layout["actor_clip"] + slot * 2, 0)
                struct.pack_into("<H", actors, start + layout["actor_reserve"] + slot * 2, 32)
            if victim_weapon is not None:
                kind, clip, reserve = victim_weapon
                actors[start + layout["actor_slot"]] = 0
                actors[start + layout["actor_weapon"]] = kind
                actors[start + layout["actor_weapon"] + 1] = 0  # Keep a sidearm in the spare slot.
                struct.pack_into("<H", actors, start + layout["actor_clip"], clip)
                struct.pack_into("<H", actors, start + layout["actor_reserve"], reserve)
            if player_reserve is not None:
                slot = actors[layout["actor_slot"]]
                struct.pack_into("<H", actors, layout["actor_reserve"] + slot * 2, player_reserve)
            session.gdb.write(game + layout["actors"], actors)
            # Exclude AI decisions while retaining the projectile and damage paths.
            session.gdb.write(game + layout["bots"], b"\x00")
            session.gdb.write(game + layout["humans"], b"\x04")
            projectiles = bytearray(layout["projectile_size"] * layout["projectile_count"])
            if projectile:
                for axis, value in zip("xyz", position):
                    struct.pack_into("<i", projectiles, layout["projectile_" + axis],
                                     value + (58982 if axis == "y" else 0))
                struct.pack_into("<H", projectiles, layout["projectile_life"], 5)
                struct.pack_into("<h", projectiles, layout["projectile_damage"], damage)
                projectiles[layout["projectile_kind"]] = layout[projectile]
                projectiles[layout["projectile_owner"]] = target ^ 1
                projectiles[layout["projectile_attached"]] = 255
            session.gdb.write(game + layout["projectiles"], projectiles)
            if pickup_setup is not None:
                pickup_setup()
            session.gdb.write(mode, b"\x01")
        finally:
            session.gdb.run()
        return before, before_feedback

    if case == "pickups":
        return check_pickups(session, elf, receipt, stage, game, layout)
    if case == "camo":
        return check_camo(session, elf, receipt, output, stage, game, layout)
    if case == "collections":
        return check_collections(session, elf, receipt, stage, game, layout)

    def observe(name, cue, before):
        expected = receipt["combat_audio"]["samples"][cue]
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            after = feedback()
            if (after["wave"] == receipt["audio"].index(cue) and
                    after["events"] == before[1]["events"] + 1 and
                    after["samples"] == expected and after["signal"]):
                results[name] = dict(cue=cue, **after)
                return session.sample(), after
            time.sleep(.03)
        raise RuntimeError(f"{name} did not finish its independent PCM cue. Last state {after}")

    before = stage(shield=layout["shield_max"])
    observe("partial_hit", "shield_hit", before)
    before = stage(shield=layout["hit_shield"])
    observe("exact_depletion", "shield_down", before)
    before = stage(shield=layout["shield_max"], projectile="overcharge", damage=0)
    observe("overcharge_depletion", "shield_down", before)
    for name, kwargs in (("remote_damage_silent", dict(target=1)),
                         ("spawn_protection_silent", dict(guard=8))):
        before = stage(shield=layout["shield_max"], **kwargs)
        session.until(lambda state: state["tick"] >= before[0]["tick"] + 3, limit=15)
        after = feedback()
        if after["events"] != before[1]["events"]:
            raise RuntimeError(f"{name} incorrectly played local feedback")
        results[name] = dict(events=after["events"], passed=True)
    before = stage(shield=layout["shield_max"] // 2, projectile=None, wait=1, empty_clip=True)
    session.until(lambda state: state["tick"] >= before[0]["tick"] + 1)
    session.pad(0x8)
    try:
        session.until(lambda state: state["last_wave"] == receipt["audio"].index("reload_pistol") and
                      state["audio_events"] > before[0]["audio_events"])
    finally:
        session.pad(0)
    reload_pcm = check_effect_pcm(session, elf, receipt, "reload_pistol")
    overlapping = feedback()
    if (overlapping["events"] != before[1]["events"] + 1 or not overlapping["signal"] or
            not 0 < overlapping["samples"] < receipt["combat_audio"]["samples"]["shield_recharge"]):
        raise RuntimeError(f"Recharge did not continue alongside the complete reload cue. Last state {overlapping}")
    results["reload_overlap"] = dict(reload_pcm=reload_pcm, feedback=overlapping)
    after = observe("recharge", "shield_recharge", before)
    session.until(lambda state: state["tick"] >= after[0]["tick"] + 4, limit=15)
    if feedback()["events"] != after[1]["events"]:
        raise RuntimeError("Shield recharge cue restarted each tick")
    results["recharge"]["single_start"] = True
    before = stage(shield=1, damage=300)
    observe("lethal_hit", "death", before)
    music_counter, feedback_size = debug_addresses(elf, ("_halo_music_samples", "_feedback_size"))
    current_flow = receipt["menu"].get("flow_version", 1) >= 3
    if current_flow:
        pause_page, = debug_addresses(elf, ("_pause_page",))

    def menu_handoff(expect_music):
        before = stage(shield=layout["shield_max"] // 2, projectile=None, wait=1)
        session.until(lambda state: state["tick"] >= before[0]["tick"] + 1)
        session.pad(0x1000)
        try:
            paused = session.until(lambda state: state["mode"] == 2)
        finally:
            session.pad(0)
        session.until(lambda state: state["frames"] >= paused["frames"] + 2)
        session.pad(0x8)
        try:
            if current_flow:
                deadline = time.monotonic() + 4
                while time.monotonic() < deadline:
                    session.gdb.stop()
                    try:
                        confirm = session.gdb.read(pause_page, 1) == b"\x03"
                    finally:
                        session.gdb.run()
                    if confirm:
                        break
                    time.sleep(.01)
                else:
                    raise RuntimeError("Pause menu did not open the leave confirmation")
            else:
                menu = session.until(lambda state: state["mode"] == 0)
        finally:
            session.pad(0)
        if current_flow:
            session.pad(0x4)
            try:
                menu = session.until(lambda state: state["mode"] == 0)
            finally:
                session.pad(0)
        session.gdb.stop()
        try:
            music_before = struct.unpack("<I", session.gdb.read(music_counter, 4))[0]
            if struct.unpack("<I", session.gdb.read(feedback_size, 4))[0]:
                raise RuntimeError("Feedback retained the menu music channel")
        finally:
            session.gdb.run()
        feedback_before = feedback()["samples"]
        if not 0 < feedback_before < receipt["combat_audio"]["samples"]["shield_recharge"]:
            raise RuntimeError("The menu handoff test did not interrupt an active recharge cue")
        session.until(lambda state: state["frames"] >= menu["frames"] + 3)
        session.gdb.stop()
        try:
            music_after = struct.unpack("<I", session.gdb.read(music_counter, 4))[0]
        finally:
            session.gdb.run()
        if (music_after > music_before) != expect_music or feedback()["samples"] != feedback_before:
            raise RuntimeError("Menu audio did not respect the Music setting after leaving the match")
        if menu["page"] == 2:
            for page in (8, 6, 7, 1):
                session.menu_press(0x8, lambda state: state["page"] == page)
        return dict(music_samples=[music_before, music_after], feedback_stopped_at=feedback_before)

    def toggle_menu_music():
        for cursor in range(session.sample()["cursor"] + 1, 3):
            session.menu_press(0x400, lambda state: state["cursor"] == cursor)
        session.menu_press(0x4, lambda state: state["page"] == 3)
        for cursor in range(1, 6):
            session.menu_press(0x400, lambda state: state["cursor"] == cursor)
        selected = session.sample()["audio_events"]
        session.menu_press(0x100, lambda state: state["audio_events"] > selected)
        session.menu_press(0x8, lambda state: state["page"] == 1 and state["cursor"] == 2)

    results["menu_handoff"] = menu_handoff(True)
    toggle_menu_music()
    session.menu_press(0x800, lambda state: state["cursor"] == 1)
    for page in (7, 6, 8, 2):
        session.menu_press(0x4, lambda state: state["page"] == page)
    session.menu_press(0x1000, lambda state: state["mode"] == 1)
    results["muted_menu_handoff"] = menu_handoff(False)
    toggle_menu_music()
    return results


def check_pickups(session, elf, receipt, stage, game, layout):
    from verify_halo import check_effect_pcm

    gdb = session.gdb
    shotgun = layout["shotgun"]
    cap = layout["shotgun_reserve"]
    start = session.sample()
    gdb.stop()
    try:
        authored_count = gdb.read(game + layout["pickup_count"], 1)[0]
    finally:
        gdb.run()

    def address(index, name=""):
        return game + layout["pickups"] + index * layout["pickup_size"] + (
            layout["pickup_" + name] if name else 0)

    def read_pickup(index):
        row = gdb.read(address(index), layout["pickup_size"])
        return dict(index=index, kind=row[layout["pickup_kind"]], active=row[layout["pickup_active"]],
                    **{name: struct.unpack_from("<H", row, layout["pickup_" + name])[0]
                       for name in ("clip", "reserve", "wait")})

    def active_drops():
        gdb.stop()
        try:
            count = gdb.read(game + layout["pickup_count"], 1)[0]
            drops = []
            for index in range(authored_count, count):
                row = read_pickup(index)
                if row["active"]:
                    drops.append(row)
            return drops
        finally:
            gdb.run()

    authored_weapon = None

    def isolate_map_pickups():
        nonlocal authored_weapon
        for index in range(authored_count):
            if authored_weapon is None:
                row = read_pickup(index)
                if row["active"] and row["kind"] < 10 and row["reserve"]:
                    authored_weapon = row
            gdb.write(address(index, "active"), b"\x00")
            gdb.write(address(index, "wait"), b"\x00\x00")

    before, _ = stage(shield=0, target=1, damage=300, victim_weapon=(shotgun, 3, 11),
                      pickup_setup=isolate_map_pickups)
    session.until(lambda state: state["tick"] >= before["tick"] + 3)
    dropped = active_drops()
    if len(dropped) != 1 or (dropped[0]["kind"], dropped[0]["clip"], dropped[0]["reserve"]) != (shotgun, 3, 11):
        raise RuntimeError(f"Lethal damage did not drop the equipped shotgun with its ammunition: {dropped}")
    acquired = session.game_press(0x8)
    if (acquired["weapon"], acquired["clip"], acquired["reserve"]) != (shotgun, 3, 11):
        raise RuntimeError(f"B did not equip the dropped shotgun with its original ammunition: {acquired}")
    if acquired["last_wave"] != receipt["audio"].index("pickup_shotgun"):
        raise RuntimeError("The shotgun swap did not play its pickup cue")
    swap_pcm = check_effect_pcm(session, elf, receipt, "pickup_shotgun")
    replaced = active_drops()
    if len(replaced) != 1 or (replaced[0]["kind"], replaced[0]["clip"], replaced[0]["reserve"]) != (
            start["weapon"], start["clip"], start["reserve"]):
        raise RuntimeError(f"The swap did not drop the player's previous weapon: {replaced}")

    before, _ = stage(shield=0, target=1, damage=300, victim_weapon=(shotgun, 4, 11),
                      player_reserve=cap - 2)
    topped_up = session.until(lambda state: state["tick"] >= before["tick"] + 3 and state["reserve"] == cap)
    remaining = next((row for row in active_drops() if row["kind"] == shotgun), None)
    if not remaining or (remaining["clip"], remaining["reserve"], topped_up["clip"]) != (4, 9, 3):
        raise RuntimeError(f"A partial ammo pickup changed loaded rounds or lost the remainder: {remaining}")
    if topped_up["last_wave"] != receipt["audio"].index("pickup_ammo"):
        raise RuntimeError("The partial ammo pickup did not play its pickup cue")
    ammo_pcm = check_effect_pcm(session, elf, receipt, "pickup_ammo")
    before, _ = stage(shield=0, projectile=None, player_reserve=cap - 9)
    session.until(lambda state: state["tick"] >= before["tick"] + 3 and state["reserve"] == cap)
    if any(row["kind"] == shotgun for row in active_drops()):
        raise RuntimeError("The fully drained shotgun stayed active")

    def expire_replaced():
        gdb.write(address(replaced[0]["index"], "wait"), struct.pack("<H", 2))

    before, _ = stage(shield=0, projectile=None, pickup_setup=expire_replaced)
    session.until(lambda state: state["tick"] >= before["tick"] + 4)
    if active_drops():
        raise RuntimeError("A dropped weapon survived its expiry or respawned")

    if not authored_weapon:
        raise RuntimeError("This map has no active authored weapon with reserve ammo")
    index = authored_weapon["index"]

    def place_map_weapon():
        position = b"".join(gdb.read(game + layout["actors"] + layout["actor_" + axis], 4)
                            for axis in "xyz")
        gdb.write(address(index), position)
        gdb.write(address(index, "active"), b"\x01")

    before, _ = stage(shield=0, projectile=None, victim_weapon=(authored_weapon["kind"], 2, 0),
                      pickup_setup=place_map_weapon)
    collected = session.until(lambda state: state["tick"] >= before["tick"] + 3 and
                              state["reserve"] == authored_weapon["reserve"])
    gdb.stop()
    try:
        spent = read_pickup(index)
    finally:
        gdb.run()
    if spent["active"] or spent["wait"] < 2 or collected["clip"] != 2:
        raise RuntimeError(f"The authored pickup did not start its respawn timer: {spent}")

    def shorten_respawn():
        gdb.write(address(index, "wait"), struct.pack("<H", 2))

    # Equip a different weapon before the pickup returns so it keeps its reserve.
    before, _ = stage(shield=0, projectile=None, victim_weapon=(shotgun, 3, cap),
                      pickup_setup=shorten_respawn)
    session.until(lambda state: state["tick"] >= before["tick"] + 4)
    gdb.stop()
    try:
        respawned = read_pickup(index)
    finally:
        gdb.run()
    if not respawned["active"] or (respawned["clip"], respawned["reserve"]) != (
            authored_weapon["clip"], authored_weapon["reserve"]):
        raise RuntimeError(f"The authored pickup did not respawn with its starting ammo: {respawned}")
    return dict(death_drop=dropped[0], swapped_weapon=replaced[0], retained_ammo=remaining,
                fully_drained=True, expired=True, authored_respawn=respawned,
                shotgun_audio=swap_pcm, ammo_audio=ammo_pcm)


def check_camo(session, elf, receipt, output, stage, game, layout):
    from verify_halo import check_effect_pcm, debug_addresses

    gdb = session.gdb
    coverage, art, boards, count_addr, back_bank = debug_addresses(
        elf, ("_gun_coverage", "_art_items", "_boards", "_board_count", "_back_bank"))
    player = game + layout["actors"]
    enemy = player + layout["actor_size"]
    camo = layout["camo"]
    actor_offsets = {name: layout["actor_" + name] for name in
                     ("x", "y", "z", "vx", "vy", "vz", "yaw16", "pitch16", "camo_ticks", "camo_reveal", "target")}

    def put(base, name, fmt, value):
        gdb.write(base + actor_offsets[name], struct.pack(fmt, value))

    def observe():
        gdb.stop()
        try:
            ticks, reveal = struct.unpack("<HH", gdb.read(player + actor_offsets["camo_ticks"], 4))
            dx, dz = (abs(struct.unpack("<i", gdb.read(player + actor_offsets[axis], 4))[0] -
                          struct.unpack("<i", gdb.read(enemy + actor_offsets[axis], 4))[0]) for axis in "xz")
            hi, lo = max(dx, dz), min(dx, dz)
            return dict(ticks=ticks, reveal=reveal,
                        gun=struct.unpack("<I", gdb.read(coverage, 4))[0],
                        target=struct.unpack("<b", gdb.read(enemy + actor_offsets["target"], 1))[0],
                        actor_mask=gdb.read(boards + 29, 1)[0],
                        bot_distance=hi - (hi >> 5) + (lo >> 1) - (lo >> 4))
        finally:
            gdb.run()

    def place_camo():
        count = gdb.read(game + layout["pickup_count"], 1)[0]
        found = False
        for index in range(count):
            address = game + layout["pickups"] + index * layout["pickup_size"]
            kind, active = gdb.read(address + layout["pickup_kind"], 2)
            if kind == camo and active and not found:
                position = b"".join(gdb.read(player + actor_offsets[axis], 4) for axis in "xyz")
                gdb.write(address, position)
                found = True
            else:
                gdb.write(address + layout["pickup_active"], b"\x00")
                gdb.write(address + layout["pickup_wait"], b"\x00\x00")
        if not found:
            raise RuntimeError("This map has no active camouflage pickup")

    gdb.stop()
    try:
        art_sizes = [struct.unpack("<HH", gdb.read(art + 16 * i, 4)) for i in range(camo - 2, camo + 1)]
    finally:
        gdb.run()
    if art_sizes != [(16, 16)] * 3:
        raise RuntimeError(f"Source powerup sprites were missing: {art_sizes}")

    pickup_base = game + layout["pickups"]
    pickup_size = layout["pickup_size"]
    gdb.stop()
    try:
        pickup_count = gdb.read(game + layout["pickup_count"], 1)[0]
        original_pickups = gdb.read(pickup_base, pickup_count * pickup_size)
        original_angles = {axis: struct.unpack("<i", gdb.read(player + actor_offsets[axis], 4))[0]
                           for axis in ("yaw16", "pitch16")}
    finally:
        gdb.run()
    if pickup_count <= 24:
        raise RuntimeError("Too few authored pickups to exercise the sprite limit")
    sprite_counts = {}
    for name, depth in (("off_screen", -6), ("farther", 6)):
        def crowded_view():
            pos = [struct.unpack("<i", gdb.read(player + actor_offsets[axis], 4))[0] for axis in "xyz"]
            put(player, "yaw16", "<i", 0)
            put(player, "pitch16", "<i", 0)
            data = bytearray(original_pickups)
            for i in range(pickup_count):
                last = i == pickup_count - 1
                row = i * pickup_size
                struct.pack_into("<iii", data, row, *pos[:2], pos[2] + (4 if last else depth) * 65536)
                data[row + layout["pickup_kind"]] = camo if last else camo - 2
                data[row + layout["pickup_active"]] = 1
            gdb.write(pickup_base, data)

        before, _ = stage(shield=layout["shield_max"], projectile=None, pickup_setup=crowded_view)
        session.until(lambda s: s["tick"] >= before["tick"] + 3)
        gdb.stop()
        try:
            count = struct.unpack("<I", gdb.read(count_addr, 4))[0]
            sprites = [struct.unpack("<I", gdb.read(boards + 36 * i + 20, 4))[0] for i in range(count)]
        finally:
            gdb.run()
        if art + 16 * camo not in sprites or count != (1 if depth < 0 else 24):
            raise RuntimeError(f"The nearby powerup lost its billboard to {name} pickups")
        sprite_counts[name] = count

    def restore_and_place():
        gdb.write(pickup_base, original_pickups)
        for axis, angle in original_angles.items():
            put(player, axis, "<i", angle)
        place_camo()

    before, _ = stage(shield=layout["shield_max"], projectile=None,
                      victim_weapon=(layout["shotgun"], 3, 12), pickup_setup=restore_and_place)
    session.until(lambda s: s["tick"] > before["tick"] and s["last_wave"] == receipt["audio"].index("pickup_camo"))
    hidden = observe()
    if not layout["camo_duration"] - 25 < hidden["ticks"] <= layout["camo_duration"] or hidden["gun"] != 1:
        raise RuntimeError(f"Pickup did not enable 45-second camouflage and dither the gun: {hidden}")
    sound = check_effect_pcm(session, elf, receipt, "pickup_camo")
    session.capture(output / "camo-viewmodel.png", back_bank)
    before = session.sample()
    session.pad(0x10)
    try:
        session.until(lambda s: s["shots"] > before["shots"], interval=.02)
    finally:
        session.pad(0)
    fired = observe()
    if not 128 <= fired["reveal"] <= layout["camo_fire"] or fired["gun"] <= hidden["gun"]:
        raise RuntimeError(f"Firing did not reveal the camouflaged player: {fired}")
    session.until(lambda s: observe()["reveal"] == 0, limit=40)
    recovered = observe()
    if not recovered["ticks"] or recovered["gun"] != 1:
        raise RuntimeError("Camouflage did not recover after firing")
    before, _ = stage(shield=layout["shield_max"], damage=1)
    session.until(lambda s: s["tick"] >= before["tick"] + 2)
    damaged = observe()
    if damaged["reveal"] < 128:
        raise RuntimeError("Damage did not reveal the camouflaged player")

    def line_of_sight(dx, dz, yaw, *, concealed=False, render_only=False):
        def arrange():
            put(player, "camo_ticks", "<H", 100 if concealed else 0)
            put(player, "camo_reveal", "<H", 0)
            put(enemy, "camo_ticks", "<H", 100 if render_only else 0)
            put(enemy, "camo_reveal", "<H", 0)
            for axis, delta in zip("xyz", (dx, 0, dz)):
                coord = struct.unpack("<i", gdb.read(player + actor_offsets[axis], 4))[0]
                put(enemy, axis, "<i", coord + delta)
                put(enemy, "v" + axis, "<i", 0)
            put(enemy, "target", "<b", -1)
            put(player, "yaw16", "<i", yaw * 16)
            put(player, "pitch16", "<i", 0)
            if not render_only:
                gdb.write(game + layout["humans"], b"\x01")
        before, _ = stage(shield=layout["shield_max"], target=1, projectile=None, pickup_setup=arrange)
        session.until(lambda s: s["tick"] >= before["tick"] + 6, limit=20)
        return observe()

    dist = layout["bot_range"] + 2 * 65536
    for vector in ((0, dist, 0), (dist, 0, 256), (0, -dist, 512), (-dist, 0, 768)):
        if line_of_sight(*vector)["target"] == 0:
            break
    else:
        raise RuntimeError("No unobstructed control position for bot camouflage check")
    concealed = line_of_sight(*vector, concealed=True)
    if concealed["target"] != -1 or concealed["bot_distance"] <= layout["bot_range"]:
        raise RuntimeError(f"Bot concealment check failed at {vector}: {concealed}")
    remote = line_of_sight(*vector, render_only=True)
    if remote["actor_mask"] != 1:
        raise RuntimeError("The camouflaged actor did not submit a dithered billboard")
    session.capture(output / "camo-opponent.png", back_bank)

    def expire():
        put(player, "camo_ticks", "<H", 2)

    before, _ = stage(shield=layout["shield_max"], projectile=None, pickup_setup=expire)
    session.until(lambda s: s["tick"] >= before["tick"] + 4)
    expired = observe()
    if expired["ticks"] or expired["gun"] != 4:
        raise RuntimeError("Camouflage did not expire and restore opaque weapon rendering")
    return dict(art_sizes=art_sizes, sprite_counts=sprite_counts, pickup=hidden, source_audio=sound, fired=fired,
                recovered=recovered, damaged=damaged, bot_control_offset=vector[:2],
                bot_concealed=concealed, remote_actor=remote, expired=expired)


def check_collections(session, elf, receipt, stage, game, layout):
    from verify_halo import debug_addresses

    gdb = session.gdb
    arena, table = debug_addresses(elf, ("_arena", "_halo_powerup_collections"))
    map_index = session.sample()["arena"]
    source = receipt["arenas"][map_index]["geometry"]["mixed_powerups"]
    if len(source) != 1:
        raise RuntimeError("Collection check requires a map with one mixed powerup spawn")
    weights = source[0]["weights"]
    total = sum(weights.values())
    camo = weights["active camouflage"]
    expected = round(65536 * camo / total), round(65536 * (camo + weights["over shield"]) / total)

    def read_u32(address):
        return struct.unpack("<I", gdb.read(address, 4))[0]

    gdb.stop()
    try:
        head = read_u32(arena)
        count = read_u32(head + layout["item_count"])
        data = head + read_u32(head + layout["item_offset"])
        for i in range(count):
            raw_kind = read_u32(data + i * 16 + 12)
            kind = raw_kind & 255
            if kind >= layout["collection"]:
                break
        else:
            raise RuntimeError("Source collection was missing from the ROM map")
        limits = struct.unpack("<II", gdb.read(table + 8 * (kind - layout["collection"]), 8))
    finally:
        gdb.run()
    if limits != expected:
        raise RuntimeError(f"ROM collection weights differ from the source: {limits} versus {expected}")

    pickup = game + layout["pickups"] + i * layout["pickup_size"]
    choices = []
    for name, low, high in (("camo", 0, limits[0]), ("shield", limits[0], limits[1]), ("health", limits[1], 65536)):
        if low == high:
            continue
        for seed in range(1, 65536):
            rng = (seed ^ (seed << 13)) & 0xffffffff
            rng ^= rng >> 17
            rng = (rng ^ (rng << 5)) & 0xffffffff
            if low <= rng >> 16 < high:
                break
        else:
            raise RuntimeError(f"No test seed for {name}")

        def respawn():
            gdb.write(game + layout["rng"], struct.pack("<I", seed))
            gdb.write(pickup, struct.pack("<i", 2000 * 65536))
            gdb.write(pickup + layout["pickup_active"], b"\x00")
            gdb.write(pickup + layout["pickup_wait"], b"\x01\x00")

        before, _ = stage(shield=layout["shield_max"], projectile=None, pickup_setup=respawn)
        session.until(lambda s: s["tick"] >= before["tick"] + 3)
        gdb.stop()
        try:
            selected, active = gdb.read(pickup + layout["pickup_kind"], 2)
        finally:
            gdb.run()
        if selected != layout[name] or not active:
            raise RuntimeError(f"Collection roll {rng >> 16} did not spawn {name}")
        choices.append(dict(choice=name, roll=rng >> 16, item=selected))
    return dict(source_weights=weights, thresholds=limits, selected=choices)
