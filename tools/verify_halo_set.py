"""Run Lemur map and sandbox checks on exact builds from a local ROM set."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
import os
from pathlib import Path
import subprocess
import sys

from halo_import import ARENA_PACKS, MAPS, ROOT, WEAPONS, read_json, sha
from installer_paths import confined_path

OBJECTIVE_CHECKS = {
    "ctf": ("lemur-ctf.json", "capture-the-flag"),
    "king": ("lemur-king.json", "king-of-the-hill"),
    "oddball": ("lemur-oddball.json", "team-oddball"),
    "race": ("lemur-race.json", "team-race"),
}


def verify(job, evidence, port):
    pack, key, check, manifest, digest = job
    folder = confined_path(evidence, Path(pack) / key / check)
    folder.mkdir(parents=True, exist_ok=True)
    objective = OBJECTIVE_CHECKS.get(check)
    if objective:
        receipt_name = objective[0]
        flags = ["--smoke", f"--{check}"]
    else:
        receipt_name = ("lemur-roster.json" if check == "weapons" else
                        "lemur.json" if key == "beavercreek" else f"lemur-{key}.json")
        flags = [f"--{check}"]
    for attempt in range(2):
        receipt = confined_path(folder, receipt_name)
        log_path = confined_path(folder, f"lemur-{attempt + 1}.log")
        receipt.unlink(missing_ok=True)
        try:
            with log_path.open("w", encoding="utf-8") as log:
                env = dict(os.environ, PYTHONIOENCODING="utf-8")
                run = subprocess.run(
                    [sys.executable, "-B", "-u", str(ROOT / "tools/verify_halo.py"),
                     "--manifest", str(manifest), "--map", key, *flags,
                     "--port", str(port + attempt * 200), "--evidence", str(folder)], cwd=ROOT,
                    stdout=log, stderr=subprocess.STDOUT, env=env, timeout=240)
        except subprocess.TimeoutExpired:
            continue
        if run.returncode or not receipt.is_file():
            continue
        result = read_json(confined_path(folder, receipt_name, must_exist=True))
        if not result["passed"] or result["rom_sha256"] != digest or result["map"] != key:
            continue
        if check == "weapons":
            if (len(result["weapons"]) != len(WEAPONS) or result["next_gun_wrap"]["weapon"] != 0
                    or result["catalog"] != list(dict(MAPS))):
                continue
        elif not result["map_card"] or result["steps"]["match"]["team_slots"] != [2, 2]:
            continue
        elif objective and result.get("rule") != objective[1]:
            continue
        return str(receipt)
    return None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("builds", type=Path, nargs="?", help="HyperFlash32 builds.json")
    builds = parser.add_mutually_exclusive_group()
    builds.add_argument("--all-maps", type=Path, help="16 MiB build manifest")
    builds.add_argument("--manifest", type=Path, help="One ROM build manifest")
    parser.add_argument("--objectives", action="store_true", help="Also start each of the four objective modes on every playable map")
    parser.add_argument("--evidence", type=Path, help="Directory for reports and captures")
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--port", type=int, default=56200)
    args = parser.parse_args()
    if args.jobs < 1:
        parser.error("Use at least one Lemur worker")
    single = args.all_maps or args.manifest
    if not args.builds and not single:
        parser.error("Provide a HyperFlash32 set or a ROM manifest")
    index = read_json(args.builds) if args.builds else {}
    if args.builds and set(index) != set(ARENA_PACKS):
        parser.error("A complete eight-pack HyperFlash32 set is required")
    evidence = (args.evidence or (args.builds or single).parent / "verification").resolve()
    jobs = []
    revisions = set()
    modes = ("smoke", *OBJECTIVE_CHECKS) if args.objectives else ("smoke",)
    for pack, row in index.items():
        maps = ARENA_PACKS[pack]
        manifest = ROOT / row["manifest"]
        staged = args.builds.parent / row["rom"]
        build = read_json(manifest)
        revisions.add(build.get("source_sha256"))
        if (tuple(row["maps"]) != maps or staged.stat().st_size != 4 * 1024 * 1024
                or sha(staged) != build["sha256"] or row["sha256"] != build["sha256"]):
            parser.error(f"ROM or roster mismatch in {pack}")
        if "label" in row:
            label = args.builds.parent / row["label"]
            if label.stem != staged.stem or label.stat().st_size != 11616 or sha(label) != row["label_sha256"]:
                parser.error(f"HyperFlash32 label mismatch in {pack}")
        jobs.extend((pack, key, mode, manifest, row["sha256"]) for key in maps for mode in modes)
        jobs.append((pack, maps[0], "weapons", manifest, row["sha256"]))
    if single:
        manifest = single.resolve()
        build = read_json(manifest)
        pack = build["pack"]
        if not isinstance(pack, str) or pack not in {*ARENA_PACKS, "all-maps", "custom"}:
            parser.error("Unsupported pack in ROM manifest")
        revisions.add(build.get("source_sha256"))
        imported = read_json(ROOT / build["import_receipt"])
        maps = tuple(row["map"] for row in imported["arenas"])
        if args.all_maps and (build["rom_size"] != 16 * 1024 * 1024 or maps != tuple(dict(MAPS))):
            parser.error("The emulator build must include all 19 maps")
        if not maps or len(set(maps)) != len(maps) or not set(maps) <= set(dict(MAPS)):
            parser.error("The ROM manifest must contain distinct playable maps")
        if pack in index:
            parser.error(f"The set already contains {pack}")
        jobs.extend((pack, key, mode, manifest, build["sha256"]) for key in maps for mode in modes)
        jobs.append((pack, maps[0], "weapons", manifest, build["sha256"]))
    if len(revisions) > 1:
        parser.error("ROMs must come from the same project source revision")
    if not 1 <= args.port <= 65536 - len(jobs):
        parser.error("The verification jobs require a valid consecutive range of ports")

    try:
        result_path = confined_path(evidence, "verification.json")
    except ValueError as exc:
        parser.error(str(exc))
    evidence.mkdir(parents=True, exist_ok=True)
    for pack, key, check, _, _ in jobs:
        confined_path(evidence, Path(pack) / key / check).mkdir(parents=True, exist_ok=True)
    results = {}
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        active = {pool.submit(verify, job, evidence, args.port + i): job for i, job in enumerate(jobs)}
        for future in as_completed(active):
            pack, key, check, _, digest = active[future]
            try:
                receipt = future.result()
            except ValueError as exc:
                parser.error(str(exc))
            print("PASS" if receipt else "FAIL", pack, key, check, flush=True)
            results[f"{pack}/{key}/{check}"] = {"passed": bool(receipt), "receipt": receipt, "sha256": digest}
    passed = all(row["passed"] for row in results.values())
    result_path.write_text(
        json.dumps({"passed": passed, "checks": results}, indent=2) + "\n", encoding="utf-8")
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
