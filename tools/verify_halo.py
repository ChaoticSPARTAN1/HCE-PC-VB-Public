"""Run a bounded input-path check against the latest Battle Creek ROM in Lemur."""
import argparse
import json
from pathlib import Path
import socket
import struct
import subprocess
import time

import numpy as np

from halo_import import MAPS, ROOT, read_json, sha
from installer_paths import confined_path
from ref_compare import read_pgm
from lemur_play import Session, TEST_PAD
from lemur_run import Gdb, save_png

OUT = ROOT / "build/halo"


class HaloSession(Session):
    status_version = 2
    neutral_pad = 0x10000

    def pad(self, value):
        # A nonzero override with no pad bits masks physical emulator input.
        super().pad(value or self.neutral_pad)

    def sample(self, release_if=None):
        self.gdb.stop()
        try:
            state = self.read_state()
            if release_if is not None and release_if(state):
                self.gdb.write(self.address + TEST_PAD, struct.pack("<I", self.neutral_pad))
            return state
        finally:
            self.gdb.run()

    def read_state(self):
        count = 44 if self.status_version >= 4 else 43 if self.status_version >= 3 else 38
        raw = self.gdb.read(self.address, count * 4)
        words = struct.unpack(f"<{count}I", raw)
        yaw, pitch = struct.unpack_from("<2i", raw, 33*4)
        xyz = struct.unpack("<3i", raw[26*4:29*4])
        state = dict(frames=words[1], mode=words[6], frame_ms=words[2]/10,
                    simulation_ms=words[3]/10, rendering_ms=words[4]/10, arena=words[7],
                    page=words[37]&255, cursor=(words[37]>>8)&255,
                    map_choice=(words[37]>>16)&255, map_card=bool(words[37]>>24),
                    team_slots=[words[25]&255, (words[25]>>8)&255],
                    position_m=[v/65536 for v in xyz], clip=words[29]&65535,
                    weapon=(words[29]>>16)&255, alive=bool(words[29]>>31), tick=words[30],
                    audio_events=words[31], last_wave=words[32], yaw=yaw, pitch=pitch,
                    drawn_poses=words[35], frags=words[36]&255,
                    frag_projectiles=words[36]>>8, frag_blast_frames=words[37])
        if self.status_version >= 3:
            state.update(reserve=words[38] & 65535, heat=words[38] >> 16,
                         charge=words[39] & 65535, vent=words[39] >> 16, shots=words[40],
                         projectile=words[41] & 255, grenade_type=(words[41] >> 8) & 255,
                         plasmas=words[41] >> 16, zoom=words[42] & 255, plasma_sticks=words[42] >> 8)
        if self.status_version >= 4:
            state.update(local_player=words[43] & 1, linked=bool(words[43] & 256))
        return state

    def until(self, check, limit=8, interval=.08, release=False):
        deadline = time.monotonic() + limit
        while time.monotonic() < deadline:
            state = self.sample(check if release else None)
            if check(state):
                return state
            time.sleep(interval)
        raise RuntimeError(f"Expected state was not observed: {state}")

    def menu_press(self, buttons, check):
        self.pad(buttons)
        try:
            self.until(check, interval=.025)
        finally:
            self.pad(0)
        released = self.sample()["frames"]
        return self.until(lambda state: state["frames"] >= released + 2)

    def game_press(self, buttons, ticks=1):
        before = self.sample()
        self.pad(buttons)
        try:
            held = self.until(lambda state: state["tick"] >= before["tick"] + ticks and
                              state["frames"] >= before["frames"] + 2)
        finally:
            self.pad(0)
        return self.until(lambda state: state["tick"] > held["tick"] and
                          state["frames"] >= held["frames"] + 2)

    def capture(self, path, back_bank_address):
        path = confined_path(path.parent, path.name)
        self.gdb.stop()
        try:
            back = struct.unpack("<I", self.gdb.read(back_bank_address, 4))[0]
            shown = back ^ 1
            save_png(str(path), self.gdb, [f"L{shown}", f"R{shown}"])
        finally:
            self.gdb.run()


def debug_addresses(elf, names=("_status_block", "_back_bank")):
    nm = ROOT / "tools-local/vuengine-tools/win/gcc/bin/v810-nm.exe"
    addresses = {}
    for line in subprocess.check_output([str(nm), str(elf)], text=True).splitlines():
        fields = line.split()
        if len(fields) == 3 and fields[2] in names:
            addresses[fields[2]] = int(fields[0], 16)
    return tuple(addresses[name] for name in names)


def check_objective_billboards(s, elf, symbol, count_required):
    count_address, boards, sprites = debug_addresses(elf, ("_board_count", "_boards", symbol))
    # V810 vbe_billboard (36 bytes) and vbe_sprite (16 bytes).
    billboard = struct.Struct("<5iII B7x")
    expected = {sprites + i * 16 for i in range(count_required)}
    for _ in range(3):
        s.gdb.stop()
        try:
            count, = struct.unpack("<I", s.gdb.read(count_address, 4))
            if 2 <= count <= 24:
                queued = {row[5] for row in billboard.iter_unpack(s.gdb.read(boards, count * billboard.size))}
                if expected <= queued:
                    return count
        finally:
            s.gdb.run()
        time.sleep(.04)
    raise RuntimeError(f"Objective art was missing from the billboard list: {symbol}")


def check_music(s, elf, receipt):
    samples, position = debug_addresses(elf, ("_halo_music_samples", "_halo_music_position"))

    def read(address):
        return struct.unpack("<I", s.gdb.read(address, 4))[0]

    s.gdb.stop()
    try:
        before = read(samples)
        if before == 0:
            raise RuntimeError("Title music timer has not played any samples")
        frames = read(s.address + 4)
    finally:
        s.gdb.run()
    s.until(lambda state: state["frames"] >= frames + 12)
    s.gdb.stop()
    try:
        advanced = read(samples) - before
        if advanced < 1000:
            raise RuntimeError(f"Title music timer ran too slowly: {advanced} samples in 12 frames")
        intro, loop = (track["samples"] for track in receipt["tracks"])
        frames = read(s.address + 4)
        s.gdb.write(position, struct.pack("<I", intro + loop - 1))
    finally:
        s.gdb.run()
    s.until(lambda sample: sample["frames"] > frames)
    s.gdb.stop()
    try:
        looped = read(position)
        if not intro <= looped < intro + 4000:
            raise RuntimeError(f"Music did not return to the source loop: sample {looped}")
    finally:
        s.gdb.run()
    return samples, dict(title_samples=before, samples_in_12_frames=advanced, loop_position=looped)


def check_effect_pcm(s, elf, receipt, name):
    expected = receipt["combat_audio"]["samples"][name]
    sample_address, signal_address = debug_addresses(elf, ("_halo_effect_samples", "_halo_effect_signal"))
    try:
        completed, = debug_addresses(elf, ("_halo_effect_completed_signal",))
        completed += 2 * receipt["audio"].index(name)
    except (KeyError, RuntimeError, ValueError):
        completed = None
    deadline = time.monotonic() + 12
    while time.monotonic() < deadline:
        s.gdb.stop()
        try:
            if completed is not None:
                signal = struct.unpack("<H", s.gdb.read(completed, 2))[0]
                played = expected if signal else struct.unpack("<I", s.gdb.read(sample_address, 4))[0]
            else:
                played = struct.unpack("<I", s.gdb.read(sample_address, 4))[0]
                signal = struct.unpack("<I", s.gdb.read(signal_address, 4))[0]
        finally:
            s.gdb.run()
        if played == expected and signal:
            return dict(cue=name, samples=played, non_silent_samples=signal)
        time.sleep(.08)
    raise RuntimeError(f"{name}: PCM stopped at {played}/{expected} samples, {signal} non-silent")


def tap_select(s, elf):
    # A long press opens the wheel, so release once the simulation consumes
    # Select. Waiting two rendered frames can already exceed the tap window.
    address, = debug_addresses(elf, ("_pad_last",))
    s.pad(0x2000)
    try:
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            s.gdb.stop()
            try:
                pad, = struct.unpack("<I", s.gdb.read(address, 4))
            finally:
                s.gdb.run()
            if pad & 0x2000:
                return
            time.sleep(.02)
        raise RuntimeError("Simulation did not consume Select")
    finally:
        s.pad(0)


def check_roster(s, elf, receipt, rows, evidence_dir, back_bank_address):
    """Exercise all ten weapons from the regular Sandbox controller menu."""
    cases = (
        ("pistol", 0, 1, "fire_pistol"),
        ("assault_rifle", 0, 1, "fire_assault_rifle"),
        ("sniper_rifle", 0, 1, "fire_sniper_rifle"),
        ("shotgun", 0, 1, "fire_shotgun"),
        ("rocket_launcher", 1, 1, "fire_rocket_launcher"),
        ("fuel_rod", 2, 36, "fire_fuel_rod"),
        ("plasma_rifle", 6, 10, "fire_plasma_rifle"),
        ("flamethrower", 9, 1, "flame_start"),
        ("plasma_pistol", 7, 6, "fire_plasma_rifle"),
        ("needler", 3, 1, "fire_needler"),
    )
    waves = receipt["audio"]
    heat_weapons = {"plasma_rifle", "plasma_pistol", "fuel_rod"}
    try:
        debug_addresses(elf, ("_sequence_count",))
        protected_audio = True
    except KeyError:
        protected_audio = False
    for i, (name, projectile, cost, cue) in enumerate(cases):
        if i:
            s.game_press(0x2a00, ticks=2)
        before = s.until(lambda state: state["weapon"] == i and state["alive"], limit=14)
        if name == "needler":
            s.capture(evidence_dir / "needler-loaded-stereo.png", back_bank_address)
        if name == "sniper_rifle":
            for zoom in (1, 2, 0):
                s.game_press(0x2800, ticks=2)
                s.until(lambda state: state["zoom"] == zoom)
        if name in heat_weapons:
            # A large map can simulate several cooling ticks between frames.
            # Sample heat when the first shot is published, then release the trigger.
            s.pad(0x10)
            try:
                after = s.until(lambda state: state["shots"] > before["shots"] and
                                state["projectile"] == projectile, limit=12, interval=.01, release=True)
            finally:
                s.pad(0)
            if name == "plasma_pistol":
                s.until(lambda state: state["tick"] >= after["tick"] + 3 and state["charge"] == 0)
        else:
            released = s.game_press(0x10, ticks=3)
            after = s.until(lambda state: state["shots"] > before["shots"] and
                            state["tick"] >= released["tick"] + 3, limit=8)
        shots = after["shots"] - before["shots"]
        spent = before["clip"] - after["clip"]
        drain = (after["tick"] - before["tick"]) // 2 if name == "plasma_pistol" and after["charge"] == 15 else 0
        max_spent = cost * shots + drain
        if after["projectile"] != projectile or not cost * shots <= spent <= max_spent:
            raise RuntimeError(f"{name}: incorrect projectile or consumption: {before}, {after}")
        allowed_audio = {waves.index(cue)}
        if name == "shotgun" and "pump_shotgun" in waves:
            # Delayed pump-rack audio follows the initial shotgun blast within ~200 ms.
            allowed_audio.add(waves.index("pump_shotgun"))
        if name == "plasma_pistol":
            # A charge cue can supersede the normal shot within one frame.
            allowed_audio.add(waves.index("plasma_pistol_charge"))
            if "plasma_pistol_charge_start" in waves:
                allowed_audio.add(waves.index("plasma_pistol_charge_start"))
        if name == "needler":
            # A needle can already have hit and popped when the frame publishes.
            allowed_audio.update(waves.index(impact) for impact in ("needler_pop", "needler_supercombine")
                                 if impact in waves)
        explosion = {"rocket_launcher": "explode_rocket", "fuel_rod": "explode_fuel_rod"}.get(name)
        if explosion:
            explosion_wave = waves.index(explosion)
            allowed_audio.add(explosion_wave)
        if after["audio_events"] <= before["audio_events"] or after["last_wave"] not in allowed_audio:
            raise RuntimeError(f"{name}: expected source firing cue, got {after}")
        if name == "needler":
            s.capture(evidence_dir / "needler-after-fire-stereo.png", back_bank_address)
        evidence = {"fire": after}
        if name == "flamethrower" and receipt["first_person_frames"][name].get("muzzle"):
            if not after["drawn_poses"] & (1 << 20):
                raise RuntimeError("First-person flamethrower jet was never drawn")
        if explosion:
            # Keep this shot's impact cue out of the next weapon's audio window.
            evidence["projectile_settled"] = s.until(
                lambda state: state["last_wave"] == explosion_wave or
                              state["tick"] >= after["tick"] + 102, limit=55)
        if name in heat_weapons:
            if after["heat"] <= before["heat"]:
                raise RuntimeError(f"{name}: did not build heat")
        else:
            # The radial reload command avoids trading for a nearby map pickup.
            s.game_press(0x2600, ticks=2)
            reloaded = s.until(lambda state: state["weapon"] == i and state["clip"] == before["clip"], limit=48)
            if reloaded["reserve"] != before["reserve"] - cost * shots:
                raise RuntimeError(f"{name}: reload did not transfer inventory: {reloaded}")
            evidence["reload"] = reloaded
            if "combat_audio" in receipt:
                reload_cue = "pump_shotgun" if (name == "shotgun" and "pump_shotgun" in waves) else "reload_" + name
                evidence["reload_pcm"] = check_effect_pcm(s, elf, receipt, reload_cue)
        if name == "plasma_pistol":
            # A heavy frame can turn the previous shot into a full charge.
            # Use the shot count as the baseline because the projectile ID
            # persists after a prior shot.
            s.until(lambda state: state["vent"] == 0, limit=12)
            before_hold = s.sample()
            s.pad(0x10)
            try:
                ready = s.until(lambda state: state["charge"] > 0 and
                                state["last_wave"] == waves.index("plasma_pistol_charge"),
                                limit=16, release=True)
                if ready["shots"] != before_hold["shots"] and ready["projectile"] == 8:
                    raise RuntimeError(f"Overcharge launched before trigger release: {ready}")
            finally:
                s.pad(0)
            charged = s.until(lambda state: state["shots"] > ready["shots"] and
                              state["projectile"] == 8, limit=12)
            if charged["clip"] > ready["clip"] - 50:
                raise RuntimeError(f"Overcharge did not spend the battery: {charged}")
            cue = "fire_plasma_pistol_overcharge"
            if "combat_audio" in receipt:
                evidence["overcharge_pcm"] = check_effect_pcm(s, elf, receipt, cue)
            elif charged["last_wave"] != waves.index(cue):
                raise RuntimeError(f"Overcharge did not trigger its cue: {charged}")
            evidence["charge_ready"] = ready
            evidence["overcharge"] = charged
            if receipt["first_person_frames"][name].get("release"):
                released = s.until(lambda state: state["drawn_poses"] & (0xf << 16))
                evidence["release_poses"] = (released["drawn_poses"] >> 16) & 0xf
            if receipt["first_person_frames"][name].get("release_flash"):
                flashed = s.until(lambda state: state["drawn_poses"] & (1 << 21))
                evidence["release_flash"] = bool(flashed["drawn_poses"] & (1 << 21))
            if protected_audio:
                # The protected vent deliberately defers subsequent combat effects.
                evidence["vent_pcm"] = check_effect_pcm(s, elf, receipt, "overheat_plasma_pistol")
        rows[name] = evidence
    s.game_press(0x2900, ticks=2)
    before = s.until(lambda state: state["grenade_type"] == 1)
    explosion_cue = waves.index("explode_plasma")
    if "world_audio" in receipt.get("combat_audio", {}):
        count_address, wave_address = debug_addresses(
            elf, ("_halo_world_audio_events", "_halo_last_world_wave"))

        def read_world_cue():
            s.gdb.stop()
            try:
                count, = struct.unpack("<I", s.gdb.read(count_address, 4))
                wave, = struct.unpack("<I", s.gdb.read(wave_address, 4))
                return count, wave
            finally:
                s.gdb.run()

        before_count, _ = read_world_cue()

        def detonated(state):
            count, wave = read_world_cue()
            if count == before_count or wave != explosion_cue:
                return False
            state.update(world_audio_events=count, last_world_wave=wave)
            return True
    else:
        def detonated(state):
            return state["last_wave"] == explosion_cue

    s.game_press(0x20, ticks=3)
    launched = s.until(lambda state: state["projectile"] == 5 and state["plasmas"] == before["plasmas"] - 1, limit=12)
    stuck = s.until(lambda state: state["plasma_sticks"] > before["plasma_sticks"], limit=20)
    exploded = s.until(detonated, limit=35)
    s.game_press(0x2a00, ticks=2)
    wrapped = s.until(lambda state: state["weapon"] == 0 and state["alive"])
    return {"launch": launched, "stick": stuck, "detonate": exploded}, wrapped


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--port", type=int, default=8854)
    ap.add_argument("--map", choices=dict(MAPS))
    kind = ap.add_mutually_exclusive_group()
    kind.add_argument("--weapons", action="store_true", help="Test the full weapon roster in Sandbox")
    kind.add_argument("--smoke", action="store_true", help="Check one map's card, match startup, and movement")
    kind.add_argument("--feedback", action="store_true", help="Check native player shield and death audio")
    kind.add_argument("--pickups", action="store_true", help="Check dropped weapons, ammo transfer and pickup audio")
    kind.add_argument("--camo", action="store_true", help="Check active camouflage on Battle Creek")
    kind.add_argument("--collections", action="store_true", help="Check weighted respawns on Chiron TL-34")
    rules = ap.add_mutually_exclusive_group()
    rules.add_argument("--ctf", action="store_true", help="Launch Capture the Flag instead of Team Slayer")
    rules.add_argument("--king", action="store_true", help="Launch Team King of the Hill instead of Team Slayer")
    rules.add_argument("--oddball", action="store_true", help="Launch Team Oddball instead of Team Slayer")
    rules.add_argument("--race", action="store_true", help="Launch Team Race instead of Team Slayer")
    ap.add_argument("--manifest", type=Path, default=OUT / "latest.json")
    ap.add_argument("--evidence", type=Path, help="Write this check's captures and result to a separate directory")
    ap.add_argument("--fast-sandbox", action="store_true", help="Test weapons at 25 percent world resolution with 3D Depth off")
    args = ap.parse_args()
    if (args.ctf or args.king or args.oddball or args.race) and args.weapons:
        ap.error("--weapons runs the Team Slayer Sandbox")
    if args.fast_sandbox and not args.weapons:
        ap.error("--fast-sandbox requires --weapons")
    build = read_json(args.manifest)
    rom, elf = ROOT / build["rom"], ROOT / build["elf"]
    if sha(rom) != build["sha256"]:
        raise RuntimeError("ROM does not match the build receipt")
    receipt = read_json(ROOT / build["import_receipt"])
    has_oddball = "oddball" in receipt["menu"].get("game_type_icons", {})
    if args.oddball and not has_oddball:
        ap.error("This ROM has no Team Oddball")
    catalog = receipt["menu"]["maps"]
    map_names = dict(MAPS)
    if any(not isinstance(entry["map"], str) or entry["map"] not in map_names for entry in catalog):
        ap.error("Unsupported map name in the import receipt")
    if args.map is None:
        args.map = receipt["arenas"][0]["map"]
    if not isinstance(args.map, str) or args.map not in map_names:
        ap.error("Unsupported verification map")
    relative = Path("verification")
    if args.map != "beavercreek":
        relative /= args.map
    if args.ctf:
        relative /= "ctf"
    elif args.king:
        relative /= "king"
    elif args.oddball:
        relative /= "oddball"
    elif args.race:
        relative /= "race"
    if args.evidence is not None:
        evidence = args.evidence.resolve()
    else:
        evidence = confined_path(rom.parent, relative)
    evidence.mkdir(parents=True, exist_ok=True)
    result = {"rom_sha256": build["sha256"], "emulator": "Lemur v0.16.1", "map": args.map, "steps": {}}
    selected = next(i for i, entry in enumerate(catalog) if entry["map"] == args.map)
    if args.weapons and build.get("status_version", 1) < 3:
        ap.error("Roster testing needs status version 3")
    if not catalog[selected]["playable"]:
        ap.error(f"{args.map} is preview-only in this ROM")
    arena_index = catalog[selected].get("arena", int(args.map == "longest"))
    has_race = bool(receipt["arenas"][arena_index]["geometry"].get("race", {}).get("checkpoint_ids"))
    if args.race and not has_race:
        ap.error("This map has no imported Race checkpoints")
    first_preview_only = next((i for i, entry in enumerate(catalog) if not entry["playable"]), None)
    with socket.socket() as port:
        port.bind(("127.0.0.1", args.port))
    startup = subprocess.STARTUPINFO()
    startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startup.wShowWindow = subprocess.SW_HIDE
    process = subprocess.Popen([str(ROOT/"tools-local/lemur-0.16.1/lemur.exe"), "-d",
                                str(args.port), str(rom)], cwd=evidence, startupinfo=startup)
    gdb = None
    try:
        deadline = time.monotonic() + 15
        while gdb is None:
            try:
                gdb = Gdb(args.port)
            except OSError:
                if process.poll() is not None or time.monotonic() >= deadline:
                    raise RuntimeError("Lemur debug port did not open")
                time.sleep(.25)
        gdb.sock.settimeout(10)
        gdb.sock.sendall(b"+")
        gdb.ask("?")
        gdb.run()
        address, back_bank_address = debug_addresses(elf)
        s = HaloSession(gdb, address)
        s.status_version = build.get("status_version", 1)
        s.until(lambda state: state["frames"] >= 12)
        if not args.smoke and "menu_music" in receipt:
            music_counter, result["menu_music"] = check_music(s, elf, receipt["menu_music"])
        if not args.smoke:
            s.capture(evidence/"halo-title.png", back_bank_address)
        s.menu_press(0x1000, lambda state: state["page"] == 1)
        if not args.smoke:
            s.capture(evidence/"halo-main-menu.png", back_bank_address)
        if args.fast_sandbox:
            for cursor in (1, 2):
                s.menu_press(0x400, lambda state: state["page"] == 1 and state["cursor"] == cursor)
            s.menu_press(0x4, lambda state: state["page"] == 3)
            for cursor in (1, 2, 3):
                s.menu_press(0x400, lambda state: state["page"] == 3 and state["cursor"] == cursor)
            events = s.sample()["audio_events"]
            s.menu_press(0x100, lambda state: state["audio_events"] > events)
            if build.get("world_resolution", 50) != 25:
                for cursor in (4, 5, 6):
                    s.menu_press(0x400, lambda state: state["page"] == 3 and state["cursor"] == cursor)
                events = s.sample()["audio_events"]
                s.menu_press(0x100, lambda state: state["audio_events"] > events)
            s.menu_press(0x8, lambda state: state["page"] == 1 and state["cursor"] == 2)
            s.menu_press(0x800, lambda state: state["page"] == 1 and state["cursor"] == 1)
            s.menu_press(0x800, lambda state: state["page"] == 1 and state["cursor"] == 0)
            result["video_settings"] = {"world_resolution": 25, "stereo": False}
        moved = s.menu_press(0x400, lambda state: state["page"] == 1 and state["cursor"] == 1)
        if moved["last_wave"] != 5:
            raise RuntimeError("Menu movement did not trigger the source move cue")
        multiplayer = s.menu_press(0x4, lambda state: state["page"] in (6, 7))["page"]
        if multiplayer == 7:
            if not args.smoke:
                s.capture(evidence/"halo-multiplayer.png", back_bank_address)
            s.menu_press(0x4, lambda state: state["page"] == 6)
        if not args.smoke:
            parent = 7 if multiplayer == 7 else 1
            s.menu_press(0x8, lambda state: state["page"] == parent and state["last_wave"] == 6)
            s.menu_press(0x4, lambda state: state["page"] == 6)
        state = s.sample()
        i = state["map_choice"]
        displayed = []
        if args.smoke:
            distance = (selected - i) % len(catalog)
            direction = 1 if distance <= len(catalog) // 2 else -1
            pad = 0x100 if direction == 1 else 0x200
            while i != selected:
                i = (i + direction) % len(catalog)
                state = s.menu_press(pad, lambda state: state["map_choice"] == i)
        else:
            for i, entry in enumerate(catalog):
                if i:
                    state = s.menu_press(0x100, lambda state: state["map_choice"] == i)
                if state["page"] != 6 or state["map_choice"] != i or state["map_card"] != entry["preview"]:
                    raise RuntimeError(f"Wrong card in catalog at {i}: {state}")
                displayed.append(entry["map"])
                if i == first_preview_only:
                    events = state["audio_events"]
                    s.menu_press(0x4, lambda state: state["page"] == 6 and state["last_wave"] == 7
                                 and state["audio_events"] > events)
                    s.capture(evidence/"preview-pack.png", back_bank_address)
                if entry["map"] in ("beavercreek", "longest", "deathisland"):
                    s.capture(evidence/(entry["map"]+"-menu-card.png"), back_bank_address)
            result["catalog"] = displayed
            while i != selected:
                i = (i + 1) % len(catalog)
                state = s.menu_press(0x100, lambda state: state["map_choice"] == i)
        entry = catalog[selected]
        if state["page"] != 6 or state["map_choice"] != selected or state["map_card"] != entry["preview"]:
            raise RuntimeError(f"Wrong selected map card: {state}")
        if args.smoke:
            result["map_card"] = state["map_card"]
            s.capture(evidence/(entry["map"]+"-menu-card.png"), back_bank_address)
        flow = receipt.get("menu", {}).get("flow_version", 1)
        if flow >= 2:
            choice = s.menu_press(0x4, lambda state: state["page"] == 8 and state["last_wave"] == 3)
            if not args.smoke:
                s.menu_press(0x8, lambda state: state["page"] == 6 and state["map_choice"] == selected
                             and state["last_wave"] == 6)
                choice = s.menu_press(0x4, lambda state: state["page"] == 8)
            moves = ()
            if args.ctf:
                moves = ((0x100, 1),)
            elif args.oddball:
                moves = ((0x200, 4), (0x200, 3)) if has_race else ((0x200, 3),)
            elif args.race:
                moves = ((0x200, 4),)
            elif args.king:
                moves = ((0x100, 1), (0x100, 2)) if has_oddball else ((0x200, 2),)
            for pad, cursor in moves:
                choice = s.menu_press(pad, lambda state: state["page"] == 8 and state["cursor"] == cursor
                                      and state["last_wave"] == 5)
            result["steps"]["game_type_menu"] = choice
            if not args.smoke:
                s.capture(evidence/"halo-game-type.png", back_bank_address)
            s.menu_press(0x4, lambda state: state["page"] == 2 and state["last_wave"] == 3)
        else:
            s.menu_press(0x4, lambda state: state["page"] == 2)
        if flow < 2 and (args.ctf or args.king):
            changed = s.menu_press(0x400, lambda state: state["cursor"] == 1)
            s.menu_press(0x100 if args.ctf else 0x200,
                         lambda state: state["audio_events"] > changed["audio_events"])
        if args.weapons:
            for cursor in (1, 2):
                s.menu_press(0x400, lambda state: state["cursor"] == cursor)
            events = s.sample()["audio_events"]
            s.menu_press(0x100, lambda state: state["audio_events"] > events)
            for cursor in (3, 4, 5, 6, 7):
                s.menu_press(0x400, lambda state: state["cursor"] == cursor)
            events = s.sample()["audio_events"]
            s.menu_press(0x100, lambda state: state["audio_events"] > events)
        # Record the first published match frame before pickups or other audio
        # events can replace the start cue in the debug status block.
        start_frame = s.sample()["frames"]
        s.pad(0x1000)
        try:
            started = s.until(lambda state: state["mode"] == 1 and state["frames"] > start_frame,
                              interval=.01, release=True)
        finally:
            s.pad(0)
        start = s.until(lambda state: state["mode"] == 1 and state["tick"] >= 4)
        expected_teams = [1, 0] if args.weapons else [2, 2]
        if start["team_slots"] != expected_teams or start["arena"] != arena_index:
            raise RuntimeError("Match did not start with two combatants per team")
        if build.get("status_version", 1) >= 2 and not start["alive"]:
            raise RuntimeError(f"Player died during match startup: {start}")
        result["steps"]["match"] = start
        result["steps"]["match_start"] = started
        if args.ctf or args.king or args.oddball or args.race:
            address_game, = debug_addresses(elf, ("_game",))
            gdb.stop()
            try:
                # The first bytes of game_state are match_setup.arena and rule.
                mode = gdb.read(address_game + 1, 1)[0]
            finally:
                gdb.run()
            if args.oddball:
                if mode != 3:
                    raise RuntimeError("The selected Team Oddball rules were missing")
                result["rule"] = "team-oddball"
            elif args.race:
                if mode != 4 or started["last_wave"] != receipt["audio"].index("race_start"):
                    raise RuntimeError("The selected Team Race rules or source start cue were missing")
                result["rule"] = "team-race"
            elif args.ctf:
                rule, cue, symbol, sprites = "capture-the-flag", "ctf_start", "_halo_flag_sprites", 2
            else:
                rule, cue, symbol, sprites = "king-of-the-hill", "king_start", "_halo_hill_marker", 1
            if not args.oddball and not args.race:
                if mode != (2 if args.ctf else 1) or started["last_wave"] != receipt["audio"].index(cue):
                    raise RuntimeError(f"The selected {rule} rules or source start cue were missing")
                result["rule"] = rule
                if args.king or "flag_cloth_decoded_sha256" in receipt:
                    result["king_billboards" if args.king else "ctf_billboards"] = check_objective_billboards(s, elf, symbol, sprites)
        if not args.smoke and "menu_music" in receipt:
            gdb.stop()
            try:
                before = gdb.read(music_counter, 4)
            finally:
                gdb.run()
            s.until(lambda state: state["tick"] >= start["tick"] + 5)
            gdb.stop()
            try:
                if gdb.read(music_counter, 4) != before:
                    raise RuntimeError("Title music kept advancing during the match")
                result["menu_music"]["stopped_in_match"] = True
            finally:
                gdb.run()
        s.capture(evidence/(args.map+"-match.png"), back_bank_address)

        if args.feedback or args.pickups or args.camo or args.collections:
            from halo_feedback_check import check_feedback

            case = ("collections" if args.collections else "camo" if args.camo else
                    "pickups" if args.pickups else "feedback")
            result[case] = check_feedback(s, elf, receipt, evidence, case=case)
            result["passed"] = True
            return 0

        if args.weapons:
            result["weapons"] = {}
            result["plasma_grenade"], result["next_gun_wrap"] = check_roster(
                s, elf, receipt, result["weapons"], evidence, back_bank_address)
            result["passed"] = True
            return 0

        # Exercise movement on the imported map through the native controller path.
        moved = False
        attempts = []
        for pad in (0x800, 0x100, 0x400, 0x200):
            state = s.game_press(pad, ticks=8)
            dx, _, dz = [b-a for a,b in zip(start["position_m"],state["position_m"])]
            attempts.append({"pad": pad, "position_m": state["position_m"], "tick": state["tick"]})
            if dx*dx + dz*dz > .25:
                moved = True
                break
        if not moved or state["mode"] != 1:
            raise RuntimeError(f"Could not move within the imported match: {attempts}")
        if build.get("status_version", 1) >= 2 and not state["alive"]:
            raise RuntimeError(f"Player died during movement check: {state}")
        result["steps"]["walk"] = state
        if args.smoke or args.ctf or args.king or args.oddball or args.race or args.map != "beavercreek":
            result["passed"] = True
            return 0

        before = s.sample()
        strafe = s.game_press(0x100, ticks=8)
        dx, _, dz = [b-a for a,b in zip(before["position_m"],strafe["position_m"])]
        if dx*dx + dz*dz <= .04 or strafe["yaw"] != before["yaw"]:
            raise RuntimeError("Left D-pad right did not strafe independently of aim")
        result["steps"]["strafe"] = strafe

        right = s.game_press(0x80, ticks=4)
        left = s.game_press(0x4000, ticks=4)
        up = s.game_press(0x40, ticks=4)
        down = s.game_press(0x8000, ticks=8)
        if not (right["yaw"] > strafe["yaw"] and left["yaw"] < right["yaw"] and
                up["pitch"] > left["pitch"] and down["pitch"] < up["pitch"]):
            raise RuntimeError("Right D-pad did not aim in all four directions")
        result["steps"]["aim"] = {key: [state["yaw"], state["pitch"]]
                                   for key, state in zip(("right", "left", "up", "down"),
                                                         (right, left, up, down))}
        s.capture(evidence/"battle-creek-ground-stereo.png", back_bank_address)
        # Host captures contain geometry only. A wide strip below the horizon
        # should show parallax somewhere across the 12 sampled viewpoints.
        geometry = read_json(ROOT / build["import_receipt"])["geometry"]
        frames = rom.parent / "gen" / ("geometry-" + geometry["geometry_variant"])
        floor_deltas = [
            int(np.count_nonzero(read_pgm(frames/f"cam{i:02d}_L.pgm")[112:] !=
                                 read_pgm(frames/f"cam{i:02d}_R.pgm")[112:]))
            for i in range(12)]
        no_visible_reference_disparity = []
        if not all(floor_deltas):
            from ref_compare import basis, expected_pixels, load_obj, render

            polys = load_obj(frames.parent / "battle-creek-reference.obj")
            for poly in polys:
                poly["v"] = np.array(poly["v"])
                poly["p0"] = poly["v"][0]
                poly["n"] = np.array(poly["n"])
            cameras = (frames.parent / "battle-creek-cameras.txt").read_text().splitlines()
            for i, difference in enumerate(floor_deltas):
                if difference:
                    continue
                x, y, z, yaw, pitch, half = cameras[i].split()
                pos = np.array([float(x), float(y), float(z)])
                right, up, forward = basis(int(yaw), int(pitch))
                eyes = [expected_pixels(render(polys, pos + sign * right * float(half), right, up, forward))
                        for sign in (-1, 1)]
                if np.any(eyes[0][112:] != eyes[1][112:]):
                    raise RuntimeError(f"Lower-half geometry lost reference stereo separation in camera {i}")
                no_visible_reference_disparity.append(i)
            if not any(floor_deltas):
                raise RuntimeError("The geometry camera set did not exercise visible stereo separation")
        result["geometry_stereo"] = {"lower_half_different_pixels": floor_deltas,
                                     "no_visible_reference_disparity": no_visible_reference_disparity,
                                     "reference_images": 24}
        s.game_press(0x40, ticks=4)

        def fire(expected_weapon, expected_wave):
            before = s.sample()
            if before["weapon"] != expected_weapon:
                raise RuntimeError("Unexpected equipped weapon")
            s.game_press(0x10)
            return s.until(lambda state: state["clip"] < before["clip"] and
                           state["audio_events"] > before["audio_events"] and
                           state["last_wave"] == expected_wave, limit=3)

        pistol = fire(0, 0)
        result["steps"]["pistol_fire"] = s.until(lambda state: state["drawn_poses"] & 0x2)
        s.game_press(0x8)
        result["steps"]["reload"] = s.until(lambda state: state["clip"] > pistol["clip"] and
                                            state["audio_events"] > pistol["audio_events"] and
                                            state["last_wave"] == 2, limit=40)
        if "combat_audio" in receipt:
            result["reload_pcm"] = check_effect_pcm(s, elf, receipt, "reload_pistol")
        s.game_press(0xC)
        result["steps"]["melee"] = s.until(lambda state: state["last_wave"] == 4 and
                                          state["drawn_poses"] & 0x78, limit=14)

        recovered = result["steps"]["melee"]["tick"] + 10
        before = s.until(lambda state: state["tick"] >= recovered)
        s.game_press(0x20, ticks=2)
        result["steps"]["frag_throw"] = s.until(lambda state: state["frags"] == before["frags"] - 1 and
                                               state["frag_projectiles"] > 0 and
                                               state["drawn_poses"] & 0x3800, limit=15)
        result["steps"]["frag_blast"] = s.until(lambda state: state["frag_blast_frames"] and
                                               not state["frag_projectiles"], limit=35)

        # The game counts Select hold time in simulation ticks.
        tap_select(s, elf)
        equipped = s.until(lambda state: state["weapon"] == 1)
        rifle_screen = "screen" in receipt.get("first_person_frames", {}).get("assault_rifle", {})
        before = s.until(lambda state: state["tick"] >= max(equipped["tick"] + 9,
                                        result["steps"]["frag_blast"]["tick"] + 9))
        if rifle_screen:
            s.capture(evidence/"battle-creek-rifle-full.png", back_bank_address)
        result["steps"]["assault_rifle_fire"] = fire(1, 1)
        if rifle_screen:
            fired = result["steps"]["assault_rifle_fire"]
            s.until(lambda state: state["tick"] >= fired["tick"] + 7)
        s.capture(evidence/"battle-creek-rifle-stereo.png", back_bank_address)
        if rifle_screen:
            ammo = s.sample()
            turned = s.game_press(0x80, ticks=8)
            s.capture(evidence/"battle-creek-rifle-compass.png", back_bank_address)
            result["rifle_screen"] = {"rounds": [before["clip"], ammo["clip"]],
                                      "yaw": [ammo["yaw"], turned["yaw"]]}
        before = s.sample()
        started = time.monotonic()
        s.pad(0x800 | 0x80)
        time.sleep(8)
        s.pad(0)
        after = s.sample()
        elapsed = time.monotonic() - started
        if after["mode"] != 1 or after["frames"] <= before["frames"]:
            raise RuntimeError("Timed match did not advance")
        result["sampled_play"] = {"frames": after["frames"]-before["frames"],
                                   "elapsed_seconds": round(elapsed, 2),
                                   "fps": round((after["frames"]-before["frames"])/elapsed, 2)}
        result["passed"] = True
    except (OSError, RuntimeError) as exc:
        result["passed"] = False
        result["error"] = str(exc)
    finally:
        if gdb is not None:
            gdb.sock.close()
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
        filename = "lemur-roster.json" if args.weapons else (
            "lemur.json" if args.map == "beavercreek" else f"lemur-{args.map}.json")
        if args.ctf:
            filename = "lemur-ctf.json"
        elif args.king:
            filename = "lemur-king.json"
        elif args.oddball:
            filename = "lemur-oddball.json"
        elif args.race:
            filename = "lemur-race.json"
        elif args.feedback:
            filename = "lemur-feedback.json"
        elif args.pickups:
            filename = "lemur-pickups.json"
        elif args.camo:
            filename = "lemur-camo.json"
        elif args.collections:
            filename = "lemur-collections.json"
        confined_path(evidence, filename).write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

