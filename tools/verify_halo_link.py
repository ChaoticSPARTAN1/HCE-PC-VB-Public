"""Run two native ROMs against the shrooms-vb link-port emulation."""
import argparse
import json
import os
from pathlib import Path
import subprocess

from halo_import import MAPS, ROOT, read_json, sha
from verify_halo import debug_addresses


def rom_arguments(build):
    rom = ROOT / build["rom"]
    if build.get("status_version", 0) < 4 or sha(rom) != build["sha256"]:
        raise ValueError(f"Expected a verified System Link build: {rom}")
    symbols = ("_status_block", "_game", "_audio_tick", "_mode", "_link_status", "_profile", "_arena_pack")
    addresses = debug_addresses(ROOT / build["elf"], symbols)
    arenas = read_json(ROOT / build["import_receipt"])["arenas"]
    first_map = tuple(dict(MAPS)).index(arenas[0]["map"])
    return [str(rom), *(f"{address:x}" for address in addresses), str(first_map)]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, default=ROOT / "build/halo/latest.json")
    parser.add_argument("--other-manifest", type=Path, help="Different ROM pack for the rejection test")
    parser.add_argument("--evidence", type=Path, help="Separate directory for this run's executable and report")
    parser.add_argument("--case", action="append", help="Run only the named link test (repeatable)")
    parser.add_argument("--core", type=Path, required=True, help="Path to the shrooms-vb-core checkout")
    parser.add_argument("--cc", default="gcc", help="Host GCC executable")
    args = parser.parse_args()

    build = read_json(args.manifest)
    primary = rom_arguments(build)
    output = args.evidence.resolve() if args.evidence else Path(primary[0]).parent / "verification"
    output.mkdir(parents=True, exist_ok=True)
    exe = output / "verify-halo-link.exe"
    core = args.core.resolve() / "core"
    gen = Path(primary[0]).parent / "gen"
    receipt = read_json(ROOT / build["import_receipt"])
    menu_flags = ["-DHALO_CONFIRM_LINK_LEAVE"] if receipt["menu"].get("flow_version", 1) >= 3 else []
    env = os.environ.copy()
    if Path(args.cc).is_absolute():
        env["PATH"] = str(Path(args.cc).parent) + os.pathsep + env["PATH"]
    subprocess.run([args.cc, "-std=c99", "-O2", "-DHALO_IMPORT", *menu_flags,
                    *(f"-I{path}" for path in (core, gen, ROOT / "game", ROOT / "engine/include")),
                    str(ROOT / "tools/verify_halo_link.c"), str(core / "vb.c"), "-o", str(exe)],
                   env=env, check=True)

    cases = [("split", 0, primary), ("together", 1, primary)]
    if all("ctf" in arena["geometry"] for arena in receipt["arenas"]):
        cases.append(("ctf", 3, primary))
    if all("oddball" in arena["geometry"] for arena in receipt["arenas"]):
        cases.append(("oddball", 4, primary))
    first = receipt["arenas"][0]
    if (first["map"] == "beavercreek" and receipt["menu"].get("flow_version", 1) >= 2
            and len(first["geometry"].get("king", {}).get("hills", ())) > 1):
        cases.extend((("king", 5, primary), ("crazy_king", 6, primary)))
    if first["map"] == "beavercreek" and first["geometry"].get("race", {}).get("checkpoint_ids"):
        cases.extend((("race", 7, primary), ("rally", 8, primary), ("race_any_order", 9, primary)))
    if first["map"] == "beavercreek" and receipt["menu"].get("ffa_slayer"):
        cases.extend((("solo_slayer", 13, primary),
                      ("reject_solo_objective", 14, primary),
                      ("reject_solo_teams", 15, primary)))
    if first["map"] == "bloodgulch" and first["geometry"].get("pc_rules"):
        if first["geometry"]["pc_rules"].get("vehicle_mode_flags") == "allowed and default":
            cases.append(("pc_source_rules", 10, primary))
            cases.append(("pc_source_default", 11, primary))
        else:
            cases.append(("pc_source_rules", 12, primary))
    if args.other_manifest:
        other = read_json(args.other_manifest)
        if other["link_id"] == build["link_id"]:
            parser.error("The rejection test requires different System Link IDs")
        cases.append(("mismatch", 2, rom_arguments(other)))

    if args.case:
        unknown = set(args.case) - {name for name, _, _ in cases}
        if unknown:
            parser.error(f"Unavailable cases for this ROM: {', '.join(sorted(unknown))}")
        cases = [case for case in cases if case[0] in args.case]
    result = dict(rom_sha256=build["sha256"], link_id=build["link_id"], tests={})
    for name, index, peer in cases:
        process = subprocess.run([str(exe), str(index), *primary, *peer],
                                 env=env, text=True, capture_output=True, timeout=120)
        result["tests"][name] = dict(passed=process.returncode == 0, peer_sha256=sha(Path(peer[0])),
                                     output=process.stdout.strip(), error=process.stderr.strip())
        print(process.stdout + process.stderr, end="", flush=True)
    (output / "system-link.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    return 0 if all(case["passed"] for case in result["tests"].values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
