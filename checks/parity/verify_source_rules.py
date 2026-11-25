"""Verify exact ROM PC placement data and select both editions in Lemur."""

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import socket
import struct
import subprocess
import sys
import time


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
from halo_import import read_json, sha
from lemur_run import Gdb
from verify_halo import HaloSession, debug_addresses


def table_counts(blob, offset, count, entry, index, mask):
    return Counter(row[index] & mask for row in entry.iter_unpack(blob[offset:offset + count * entry.size]))


def rom_scenarios(rom, elf, receipt):
    arena_address, = debug_addresses(elf, ("_arena_pack",))
    data = rom.read_bytes()
    pack_offset = arena_address - 0x07000000
    _, count = struct.unpack_from("<2I", data, pack_offset)
    tables = {}
    for index, arena in enumerate(receipt["arenas"]):
        relative, = struct.unpack_from("<I", data, pack_offset + 8 + index * 4)
        base = pack_offset + relative
        h = struct.unpack_from("<33I", data, base + 28)
        edition = h[29]
        offset = h[30]
        tables[arena["map"]] = dict(default=edition, has_alternate=bool(offset),
                                   xbox_pickups=table_counts(data, base + h[16], h[6], struct.Struct("<3iI"), 3, 255),
                                   xbox_vehicles=table_counts(data, base + h[17], h[7], struct.Struct("<3iHBB"), 4, 15))
        if not offset:
            continue
        pc = base + offset
        info = arena["geometry"]["pc_rules"]
        checks = struct.unpack_from("<15I", data, pc)
        end = pack_offset + struct.unpack_from("<I", data, pack_offset + 12 + index * 4)[0] if index + 1 < count else None
        if end is not None and pc + info["bytes"] > end:
            raise RuntimeError(f"Unexpected alternate data boundary for {arena['map']}")
        if hashlib.sha256(data[pc:pc + info["bytes"]]).hexdigest() != info["sha256"]:
            raise RuntimeError(f"Alternate data does not match import receipt for {arena['map']}")
        tables[arena["map"]].update(
            pc_pickups=table_counts(data, pc + checks[8], checks[1], struct.Struct("<3iI"), 3, 255),
            pc_vehicles=table_counts(data, pc + checks[9], checks[2], struct.Struct("<3iHBB"), 4, 15))
    return tables


def run_match(rom, elf, work, port, catalog, key, pc):
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", port))
    startup = subprocess.STARTUPINFO()
    startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startup.wShowWindow = subprocess.SW_HIDE
    process = subprocess.Popen([str(ROOT / "tools-local/lemur-0.16.1/lemur.exe"), "-d", str(port), str(rom)],
                               cwd=work, startupinfo=startup)
    gdb = None
    try:
        deadline = time.monotonic() + 15
        while gdb is None:
            try:
                gdb = Gdb(port)
            except OSError:
                if time.monotonic() >= deadline or process.poll() is not None:
                    raise
                time.sleep(.2)
        gdb.sock.settimeout(10)
        gdb.sock.sendall(b"+")
        gdb.ask("?")
        gdb.run()
        state_address, back_bank, game, arena = debug_addresses(
            elf, ("_status_block", "_back_bank", "_game", "_arena"))
        s = HaloSession(gdb, state_address)
        s.status_version = 4
        s.until(lambda state: state["frames"] >= 12)
        s.menu_press(0x1000, lambda state: state["page"] == 1)
        s.menu_press(0x400, lambda state: state["cursor"] == 1)
        s.menu_press(4, lambda state: state["page"] == 7)
        state = s.menu_press(4, lambda state: state["page"] == 6)
        selected = catalog.index(key)
        while state["map_choice"] != selected:
            current = state["map_choice"]
            state = s.menu_press(0x100, lambda state: state["map_choice"] != current)
        s.menu_press(4, lambda state: state["page"] == 8)
        state = s.menu_press(4, lambda state: state["page"] == 2)
        for expected in range(1, 9):
            state = s.menu_press(0x400, lambda state: state["cursor"] == expected)
        if pc:
            state_before = state["audio_events"]
            s.menu_press(0x100, lambda state: state["audio_events"] > state_before)
        s.capture(work / f"{key}-{'pc' if pc else 'xbox'}-setup.png", back_bank)
        s.menu_press(0x1000, lambda state: state["mode"] == 1)
        s.until(lambda state: state["alive"] and state["tick"] >= 4)
        gdb.stop()
        try:
            # 16 base setup bytes plus moving_hill and race_type.
            edition, = gdb.read(game + 18, 1)
            head, = struct.unpack("<I", gdb.read(arena, 4))
            items, vehicles = struct.unpack("<2I", gdb.read(head + 52, 8))
            bound_source, = struct.unpack("<I", gdb.read(head + 144, 4))
        finally:
            gdb.run()
        if edition != int(pc) or bound_source != edition:
            raise RuntimeError(f"Selected edition {int(pc)}, game started edition {edition}, bound {bound_source}")
        return dict(edition=edition, pickups=items, vehicle_positions=vehicles)
    finally:
        if gdb is not None:
            gdb.sock.close()
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--port", type=int, default=8876)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    manifest = read_json(args.manifest)
    rom, elf = ROOT / manifest["rom"], ROOT / manifest["elf"]
    if sha(rom) != manifest["sha256"]:
        raise RuntimeError("ROM hash does not match the supplied manifest")
    receipt = read_json(ROOT / manifest["import_receipt"])
    tables = rom_scenarios(rom, elf, receipt)
    key = "bloodgulch"
    if key not in tables or not tables[key]["has_alternate"]:
        raise RuntimeError("The test build must contain both Blood Gulch editions")
    source = tables[key]
    if source["xbox_pickups"][7] or source["xbox_vehicles"][0] or source["xbox_vehicles"][4]:
        raise RuntimeError("PC-exclusive items leaked into the Xbox scenario")
    if (source["pc_pickups"][7], source["pc_pickups"][5], source["pc_vehicles"][0], source["pc_vehicles"][4]) != (1, 1, 6, 2):
        raise RuntimeError("PC Blood Gulch omitted known exclusive source placements")
    args.output.mkdir(parents=True, exist_ok=True)
    catalog = [row["map"] for row in receipt["menu"]["maps"]]
    selected = {edition: run_match(rom, elf, args.output, args.port + pc, catalog, key, pc)
                for pc, edition in enumerate(("xbox", "pc"))}
    for edition, result in selected.items():
        if (result["pickups"], result["vehicle_positions"]) != (
            sum(source[f"{edition}_pickups"].values()), sum(source[f"{edition}_vehicles"].values())
        ):
            raise RuntimeError(f"Runtime {edition} placement counts differ from exact ROM tables")
    report = dict(rom_sha256=manifest["sha256"], runtime_selected=selected, maps=tables)
    (args.output / "source-rules.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
