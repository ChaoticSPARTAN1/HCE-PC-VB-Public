"""Build the Virtual Boy's GBA-derived prerequisites in a private workspace."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

from halo_source_prep import PRIVATE_OUTPUT, ROOT, file_hash, source_settings


EXTRACTION_FILES = ("render_mesh.bin", "collision.json", "materials.json", "items.json",
                    "spawns.json", "netgame.json", "objects.json")
SHARED_STAGES = ("soldier_weapons", "soldier_seated", "player_palette", "pickups", "effects2",
                 "vehicle_fx", "streaks", "flame", "powerfx", "impacts", "supercombine",
                 "decals", "tuning", "hud", "vehicle_hud", "menu", "sky", "world", "scenery")
VEHICLES = ("warthog", "ghost", "scorpion", "banshee", "rwarthog", "turret")
ACTOR_SHEETS = ("pistol", "assault_rifle", "sniper_rifle", "rocket_launcher", "needler",
                "plasma_rifle", "shotgun", "plasma_pistol", "fuel_rod", "flamethrower", "seated")


def _run(workspace, env, script, *args):
    print(f"Preparing {script}: {' '.join(map(str, args))}", flush=True)
    command = [sys.executable, "-B", "-u", script, *map(str, args)]
    subprocess.run(command, cwd=workspace, env=env, check=True)


def _source_inventory(paths):
    return {str(path): file_hash(path) for path in sorted(paths)}


def _stage_tools(gba, workspace):
    tools = gba / "tools"
    recipes = list(tools.glob("*.py"))
    recipes.extend(path for folder in ("bake", "extract") for path in (tools / folder).rglob("*.py"))
    recipes.extend((tools / "bake/vehicle_pipeline/params").glob("*.json"))
    recipes.append(gba / "art/hud/hud.json")
    tool_hashes, source_hashes = {}, {}
    for source in sorted(recipes):
        if not source.resolve().is_relative_to(gba):
            raise ValueError(f"GBA recipe resolves outside the selected checkout: {source}")
        relative = source.relative_to(gba)
        target = workspace / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        digest = file_hash(target)
        if file_hash(source) != digest:
            raise ValueError(f"GBA recipe changed during staging: {source}")
        tool_hashes[relative.as_posix()] = digest
        source_hashes[str(source)] = digest
    return tool_hashes, source_hashes


def _tool_env(workspace, xbox_maps, pc_maps, pc_v5_maps, pc_campaign_maps, definitions):
    env = dict(os.environ)
    for key in tuple(env):
        if key.startswith(("HCE_GBA_", "HCE_BV_", "HCE_VEH_", "HCE_FIDELITY_")) or key in (
                "PYTHONPATH", "SPRITE_ENGINE", "SPRITE_LIMIT"):
            env.pop(key)
    env.update(PYTHONDONTWRITEBYTECODE="1", PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8",
               HCE_GBA_REQUIRE_BAKED="1", HCE_GBA_XBOX_MAPS=str(xbox_maps),
               HCE_GBA_PC_MAPS=str(pc_maps), HCE_GBA_PC_CAMPAIGN_MAPS=str(pc_campaign_maps),
               HCE_GBA_PC_V5_MAPS=str(pc_v5_maps), HCE_GBA_INVADER_DEFS=str(definitions),
               HCE_GBA_INSTALLER_CONFIG=str(workspace / "assets-local/installer.json"),
               HCE_GBA_BAKED_OUT=str(workspace / "assets-local/baked"),
               HCE_FIDELITY_OUT=str(workspace / "build/vehicle-fidelity"))
    return env


def _extract_navigation(workspace, env, caches):
    sky = ("import sys; from pathlib import Path; sys.path.insert(0, 'tools/bake'); "
           "import sources; from bake_sky import main; key, cache = sys.argv[1:]; "
           "lookup = sources.cache_path; sources.cache_path = lambda name: Path(cache) if name == key else lookup(name); "
           "sys.exit(main(key))")
    # VB consumes the navigation/spawn arrays and source collision tables.
    # GBA PVS is emitted later in the cooker and is independent of those
    # arrays. Supply an all-visible cell in this private prerequisite cook.
    cook = ("import sys; sys.path.insert(0, 'tools'); import cook_map, pvs_battle_creek; "
            "pvs_battle_creek.compute = lambda *args, **kwargs: (1, 1, [None]); "
            "sys.exit(cook_map.main(sys.argv[1:]))")
    traversal = ("import sys; sys.path.insert(0, 'tools'); from pack_maps import read_cook, traversal; "
                 "traversal(read_cook(sys.argv[1]), print)")
    for name, cache in caches.items():
        _run(workspace, env, "tools/extract/extract_map.py", name, "--cache", cache)
        if name != "beavercreek":
            _run(workspace, env, "tools/extract/bake_map_world.py", name, "--cache", cache)
            _run(workspace, env, "-c", sky, name, cache)
        _run(workspace, env, "-c", cook, name, "--low-priority")
        _run(workspace, env, "-c", traversal, name)


def _cook_shared(workspace, env):
    _run(workspace, env, "tools/bake/bake_all.py", *SHARED_STAGES)
    _run(workspace, env, "tools/bake/bake_teleporter.py")
    _run(workspace, env, "tools/bake_palette_basis.py")
    _run(workspace, env, "tools/finalize_player_palette.py")
    _run(workspace, env, "tools/bake_player_directions.py")


def _cook_weapons_and_audio(workspace, env):
    _run(workspace, env, "tools/bake/bake_all.py", "viewmodels", "melee")
    _run(workspace, env, "tools/bake_reload.py")
    _run(workspace, env, "tools/bake/audio/check_decoder.py")
    _run(workspace, env, "tools/bake/audio/bake_audio.py")
    _run(workspace, env, "tools/bake/audio/check_audio.py")


def _find_blender():
    executable = shutil.which("blender")
    if executable:
        return Path(executable)
    program_files = os.environ.get("ProgramFiles")
    if program_files:
        versions = Path(program_files) / "Blender Foundation"
        return next((path for path in sorted(versions.glob("Blender */blender.exe"), reverse=True)
                     if path.is_file()), None)
    return None


def _render_vehicle(workspace, env, blender, work, key):
    print(f"Rendering private {key} far sprites", flush=True)
    command = [str(blender), "--background", "--factory-startup", "--threads", "2",
               "--python-exit-code", "1", "--python", str(ROOT / "tools/halo_vehicle_frames.py"),
               "--", str(workspace), key]
    log_path = work / f"{key}-blender.log"
    started = time.monotonic()
    with log_path.open("w", encoding="utf-8") as log:
        result = subprocess.run(command, cwd=workspace, env=env, stdout=log, stderr=subprocess.STDOUT)
    if result.returncode:
        raise RuntimeError(f"Blender failed rendering {key}, see {log_path}")
    print(f"Rendered {key} in {time.monotonic() - started:.1f}s", flush=True)
    _run(workspace, env, "tools/bake/vehicle_pipeline/sprite_sheet.py", key)


def _cook_vehicles(workspace, env, blender, maps):
    """Use the original far-cell producer without the GBA-only mesh tiers."""
    pipeline = Path("tools/bake/vehicle_pipeline")
    work = workspace / "assets-local/baked/vehicle_work/virtual-boy-far"
    work.mkdir(parents=True)
    env = dict(env, HCE_BV_ROOT=str(work), HCE_VEH_PROJ=str(workspace),
               HCE_VEH_SUBDIR="vehicles", OPENBLAS_NUM_THREADS="2", OMP_NUM_THREADS="2")
    _run(workspace, env, "tools/bake/bake_vehicle_metadata.py", *maps)
    _run(workspace, env, "tools/bake/vehicle_fidelity.py", "tune", *VEHICLES)
    _run(workspace, env, "tools/bake/bake_vehicles.py", *VEHICLES)
    _run(workspace, env, pipeline / "extract_source.py", *VEHICLES)
    _run(workspace, env, pipeline / "cinematic_plus.py", *VEHICLES)
    target = workspace / "assets-local/baked/vehicles"
    for key in VEHICLES:
        _render_vehicle(workspace, env, blender, work, key)
        for suffix in (".json", "_far.json"):
            shutil.copyfile(work / "out" / (key + "_cinematic" + suffix), target / (key + suffix))
        atlas = work / "work/cinematic" / f"{key}_atlas_refl.png"
        if atlas.is_file():
            shutil.copyfile(atlas, target / f"{key}_atlas.png")
    shutil.copytree(work / "sprites", target / "sprites", dirs_exist_ok=True)
    _run(workspace, env, ROOT / "tools/halo_vehicle_source.py", workspace, target / "vehicles.json")


def prepare_gba_bake(gba, xbox_maps, pc_maps, pc_v5_maps, caches, *, invader_definitions=None,
                     pc_campaign_maps=None, blender=None, output_root=None, navigation_only=False):
    """Return a private baked folder and receipt. The source checkout stays read-only."""
    gba = Path(gba).resolve(strict=True)
    xbox_maps, pc_maps, pc_v5_maps = (Path(path).resolve(strict=True)
                                     for path in (xbox_maps, pc_maps, pc_v5_maps))
    caches = {name: Path(path).resolve(strict=True) for name, path in caches.items()}
    if not caches or any(not name.isascii() or not name.isalnum() or name != name.lower() for name in caches):
        raise ValueError("Select at least one named multiplayer cache")
    battle_creek = (xbox_maps / "beavercreek.map").resolve()
    if caches.get("beavercreek", battle_creek) != battle_creek:
        raise ValueError("Fresh GBA source bakes require Battle Creek in the selected Xbox maps folder")
    settings = source_settings(gba)
    definitions = invader_definitions or os.environ.get("HCE_GBA_INVADER_DEFS") or settings.get("invader_definitions")
    if not definitions:
        raise ValueError("Choose the Invader tag definitions required by the GBA source baker")
    definitions = Path(definitions).resolve(strict=True)
    fourcc = definitions.joinpath("../../../../include/invader/hek/fourcc.hpp").resolve()
    if not (definitions / "bitmap.json").is_file() or not fourcc.is_file():
        raise ValueError(f"Invader tag definitions or fourcc.hpp missing from checkout: {definitions}")
    if pc_campaign_maps is None:
        pc_campaign_maps = pc_maps if (pc_maps / "a50.map").is_file() else settings.get("pc_campaign_maps") or pc_maps
    pc_campaign_maps = Path(pc_campaign_maps).resolve(strict=True)
    if not (pc_campaign_maps / "a50.map").is_file() and (pc_campaign_maps / "maps/a50.map").is_file():
        pc_campaign_maps /= "maps"
    inputs = {xbox_maps / f"{name}.map" for name in ("beavercreek", "bloodgulch", "ui", "wizard")}
    inputs.update(pc_v5_maps / f"{name}.map" for name in ("dangercanyon", "deathisland"))
    inputs.update(pc_maps / f"{name}.map" for name in ("bitmaps", "sounds", "ui", "dangercanyon"))
    inputs.update(pc_campaign_maps / f"{name}.map" for name in ("a50", "bitmaps", "sounds"))
    if not navigation_only:
        blender = blender or settings.get("blender") or _find_blender()
        if not blender:
            raise ValueError("Choose a Blender executable for the GBA vehicle sprite bake")
        blender = Path(blender).resolve(strict=True)
        if not blender.is_file():
            raise ValueError(f"Choose a Blender executable, received {blender}")
        inputs.add(blender)
    inputs.update(caches.values())
    inputs.update(definitions.glob("*.json"))
    inputs.add(fourcc)
    inputs.update(ROOT / "tools" / name for name in ("halo_gba_bake.py", "halo_source_prep.py",
                                                      "halo_vehicle_source.py", "halo_vehicle_frames.py"))
    inputs = {path.resolve(strict=True) for path in inputs}
    input_hashes = _source_inventory(inputs)

    output_root = Path(output_root or PRIVATE_OUTPUT / "gba-bake").resolve()
    if not output_root.is_relative_to(PRIVATE_OUTPUT.resolve()):
        raise ValueError("The GBA bake must stay under the Virtual Boy project's assets-local folder")
    if any(output_root.is_relative_to(path) for path in (gba, xbox_maps, pc_maps, pc_v5_maps, pc_campaign_maps, definitions)):
        raise ValueError("The GBA bake output overlaps a selected source or tool folder")
    output_root.mkdir(parents=True, exist_ok=True)
    workspace = Path(tempfile.mkdtemp(prefix="gba-", dir=output_root))
    print(f"Preparing a private GBA bake in {workspace}", flush=True)
    tool_hashes, staged_sources = _stage_tools(gba, workspace)
    inputs.update(Path(path) for path in staged_sources)
    input_hashes.update(staged_sources)
    env = _tool_env(workspace, xbox_maps, pc_maps, pc_v5_maps, pc_campaign_maps, definitions)

    if navigation_only:
        _cook_shared(workspace, env)
    else:
        # These producers write separate outputs. Navigation starts after all
        # three, because the world cook also samples the source vehicle atlases.
        with ThreadPoolExecutor(max_workers=3) as pool:
            producers = (pool.submit(_cook_shared, workspace, env),
                         pool.submit(_cook_weapons_and_audio, workspace, env),
                         pool.submit(_cook_vehicles, workspace, env, blender, caches))
            for producer in producers:
                producer.result()
        _run(workspace, env, "tools/bake_needler_world.py", "--baked", "assets-local/baked", "--out", "assets-local/baked")
        _run(workspace, env, "tools/cook_tuning.py")
        _run(workspace, env, "tools/bake/check_baked.py")
    _extract_navigation(workspace, env, caches)

    return _finish_receipt(workspace, caches, inputs, input_hashes, tool_hashes, navigation_only)


def _finish_receipt(workspace, caches, inputs, input_hashes, tool_hashes, navigation_only):

    if input_hashes != _source_inventory(inputs):
        raise ValueError("A source cache or tool input changed while preparing the private GBA bake")
    if any(file_hash(workspace / name) != digest for name, digest in tool_hashes.items()):
        raise ValueError("A staged GBA recipe changed while preparing the private bake")
    baked = workspace / "assets-local/baked"
    if not navigation_only:
        required = ["weapons/tuning.json", "weapons/reload.json", "weapons/reload_magazines.json",
                    "audio/manifest.json", "hud/hud.png", "hud/hud.json", "hud/weapon_icons.json",
                    "menu/menu_bg.png", "vehicles/vehicles.json", "vehicles/turret_far.json",
                    "vehicles/rwarthog_far.json",
                    "sprites/pickups.png", "sprites/powerups.png", "sprites/impacts.png", "sprites/effects2.png",
                    "sprites/effects.png", "sprites/flame.png", "sprites/flame_source.json", "sprites/streaks.png"]
        required.extend(f"sprites/soldier_{key}.{suffix}" for key in ACTOR_SHEETS for suffix in ("png", "json"))
        required.extend(f"vehicles/sprites/{key}_far.{suffix}" for key in VEHICLES for suffix in ("png", "json"))
        required.extend(f"menu/main_anim_{index:02d}.png" for index in range(0, 16, 2))
        for relative in required:
            if not (baked / relative).is_file():
                raise ValueError(f"Fresh GBA bake is missing {relative}")
        if not (workspace / "build/gen/tuning_data.h").is_file():
            raise ValueError("Fresh GBA bake is missing the cooked weapon tuning")
    maps = {}
    for name, cache in caches.items():
        package = workspace / "assets-local/maps" / name
        generated = workspace / "build/gen/maps" / name
        source = json.loads((package / "map.json").read_text(encoding="utf-8"))["source"]
        if source["sha256"] != input_hashes[str(cache)]:
            raise ValueError(f"The GBA extraction receipt has the wrong source SHA-256 for {name}")
        nav = json.loads((generated / "traversal_cache.json").read_text(encoding="utf-8"))
        maps[name] = dict(source=source, payloads={key: file_hash(package / key) for key in EXTRACTION_FILES},
                          world_sha256=file_hash(generated / "world_data.c"),
                          world_stats_sha256=file_hash(generated / "world_stats.json"),
                          traversal_sha256=file_hash(generated / "traversal_cache.json"),
                          traversal_key=nav["key"], nodes=len(nav["result"]["nodes"]) // 3,
                          edges=len(nav["result"]["list"]))
    receipt = workspace / "receipt.json"
    shared = {path.relative_to(workspace).as_posix(): file_hash(path)
              for folder in ("audio", "hud", "menu", "sprites", "vehicles/hud", "vehicles/sprites", "weapons")
              for path in sorted((baked / folder).glob("*")) if path.is_file()}
    shared.update({path.relative_to(workspace).as_posix(): file_hash(path) for path in
                   (baked / "vehicles/vehicles.json", baked / "vehicles/turret_far.json",
                    baked / "vehicles/warthog_far.json", baked / "vehicles/rwarthog_far.json",
                    workspace / "build/gen/tuning_data.h") if path.is_file()})
    if not navigation_only:
        for name in ("shield.json", "shield_static.png", "shield_plasma.png"):
            path = baked.parent / "traversal" / name
            shared[path.relative_to(workspace).as_posix()] = file_hash(path)
    receipt.write_text(json.dumps(dict(schema="halo-vb-gba-bake-v1", baked=str(baked),
                                      navigation_only=navigation_only, gba_render_pvs=False, inputs=input_hashes,
                                      tools=tool_hashes, maps=maps, shared_assets=shared), indent=2) + "\n", encoding="utf-8")
    return baked, receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gba", type=Path, required=True)
    parser.add_argument("--xbox-maps", type=Path, required=True)
    parser.add_argument("--pc-maps", type=Path, required=True)
    parser.add_argument("--pc-v5-maps", type=Path, required=True)
    parser.add_argument("--pc-campaign-maps", type=Path)
    parser.add_argument("--cache", nargs=2, action="append", metavar=("MAP", "PATH"), required=True)
    parser.add_argument("--invader-definitions", type=Path)
    parser.add_argument("--blender", type=Path)
    parser.add_argument("--output-root", type=Path)
    parser.add_argument("--navigation-only", action="store_true")
    args = parser.parse_args()
    try:
        _, receipt = prepare_gba_bake(args.gba, args.xbox_maps, args.pc_maps, args.pc_v5_maps, dict(args.cache),
                                      invader_definitions=args.invader_definitions, pc_campaign_maps=args.pc_campaign_maps,
                                      blender=args.blender,
                                      output_root=args.output_root,
                                      navigation_only=args.navigation_only)
        print(f"GBA bake receipt: {receipt}", flush=True)
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
