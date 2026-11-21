"""Prepare private PC converter caches from a retail Halo installation."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]
PRIVATE_OUTPUT = ROOT / "assets-local"
PC_MAP_NAMES = ("dangercanyon", "deathisland", "gephyrophobia", "icefields", "infinity", "timberland")
INVADER_TOOLS = ("extract", "convert", "refactor", "bludgeon", "edit", "sound", "build")
CONVERTER_FILES = (
    "tools/prepare_pc_maps.py",
    "tools/extract/mapcache.py",
    "tools/bake/cc0/__init__.py",
    "tools/bake/cc0/tagdefs.py",
)


def source_settings(gba):
    config = Path(os.environ.get("HCE_GBA_INSTALLER_CONFIG", gba / "assets-local/installer.json"))
    try:
        settings = json.loads(config.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    if not isinstance(settings, dict):
        raise ValueError(f"Invalid GBA installer settings: {config}")
    return settings


def file_hash(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def prepare_pc_maps(gba, pc_maps, maps, *, invader_tools=None, invader_definitions=None,
                    ffmpeg=None, output_root=None):
    """Return the verified v5 maps folder under a new private conversion directory."""
    gba = Path(gba).resolve()
    pc_maps = Path(pc_maps).resolve()
    if not (pc_maps / "bitmaps.map").is_file() and (pc_maps / "maps" / "bitmaps.map").is_file():
        pc_maps = pc_maps / "maps"
    maps = tuple(dict.fromkeys(maps))
    if not maps or any(name not in PC_MAP_NAMES for name in maps):
        raise ValueError("Choose one or more original PC-exclusive multiplayer maps")
    if not pc_maps.is_dir():
        raise ValueError(f"Retail PC maps folder does not exist: {pc_maps}")

    settings = source_settings(gba)
    for filename in ("bitmaps.map", "sounds.map", *(name + ".map" for name in maps)):
        if not (pc_maps / filename).is_file():
            raise ValueError(f"Retail PC conversion needs {pc_maps / filename}")
    for filename in CONVERTER_FILES:
        if not (gba / filename).is_file():
            raise ValueError(f"The GBA converter checkout is missing {filename}")

    invader_tools = (invader_tools or os.environ.get("HCE_GBA_INVADER_TOOLS")
                     or settings.get("invader_tools"))
    if not invader_tools:
        invader_tools = next((p for project in (ROOT, gba)
                              for p in sorted((project / "tools-local").glob("invader*"), reverse=True)
                              if (p / "invader-build.exe").is_file()), None)
    if not invader_tools and (exe := shutil.which("invader-build.exe")):
        invader_tools = Path(exe).parent
    if not invader_tools:
        raise ValueError("Choose the folder containing the Invader command-line tools")
    invader_tools = Path(invader_tools).resolve()
    for tool in INVADER_TOOLS:
        if not (invader_tools / f"invader-{tool}.exe").is_file():
            raise ValueError(f"Missing Invader executable: {invader_tools / f'invader-{tool}.exe'}")

    invader_definitions = (invader_definitions or os.environ.get("HCE_GBA_INVADER_DEFS")
                           or settings.get("invader_definitions"))
    if not invader_definitions:
        raise ValueError("Choose the Invader source checkout's src/tag/hek/definition folder")
    invader_definitions = Path(invader_definitions).resolve()
    if not (invader_definitions / "bitmap.json").is_file() or not (
        invader_definitions.joinpath("../../../../include/invader/hek/fourcc.hpp").resolve().is_file()
    ):
        raise ValueError(f"Invader definitions or fourcc.hpp missing from checkout: {invader_definitions}")

    ffmpeg = ffmpeg or settings.get("ffmpeg") or shutil.which("ffmpeg")
    if not ffmpeg or not Path(ffmpeg).is_file():
        raise ValueError("Choose the FFmpeg executable required for PC sound conversion")
    ffmpeg = Path(ffmpeg).resolve()

    output_root = Path(output_root or PRIVATE_OUTPUT / "pc-conversion").resolve()
    if not output_root.is_relative_to(PRIVATE_OUTPUT.resolve()):
        raise ValueError("PC converter output must stay under the Virtual Boy project's assets-local folder")
    if any(output_root.is_relative_to(path) for path in (pc_maps, gba, invader_tools, invader_definitions)):
        raise ValueError("PC converter output overlaps the selected source or tool folders")
    output_root.mkdir(parents=True, exist_ok=True)
    workspace = Path(tempfile.mkdtemp(prefix="pc-", dir=output_root))
    normalized = workspace / "assets-local/pc-normalized"
    for filename in CONVERTER_FILES:
        target = workspace / filename
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(gba / filename, target)

    print(f"Preparing private PC converter caches in {workspace}", flush=True)
    subprocess.run([sys.executable, "-B", "-u", str(workspace / CONVERTER_FILES[0]),
                    "--source", str(pc_maps), "--tools", str(invader_tools),
                    "--definitions", str(invader_definitions), "--ffmpeg", str(ffmpeg),
                    "--out", str(normalized), "--maps", *maps], cwd=workspace, check=True)
    receipt = json.loads((normalized / "result.json").read_text(encoding="utf-8"))
    maps_folder = normalized / "maps"
    if (receipt.get("schema") != "hce-gba-pc-converter-v1"
            or receipt.get("converter_only") is not True
            or Path(receipt.get("maps", "")).resolve() != maps_folder.resolve()
            or set(receipt.get("files", {})) != set(maps)):
        raise ValueError("The private PC converter produced an invalid receipt")
    for name in maps:
        if file_hash(maps_folder / f"{name}.map") != receipt["files"][name]:
            raise ValueError(f"The private PC converter cache failed readback: {name}")
    print(f"Private normalized PC maps: {maps_folder}", flush=True)
    return maps_folder


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gba", type=Path, required=True, help="GBA source checkout with the PC converter")
    parser.add_argument("--pc-maps", type=Path, required=True, help="Owned retail PC install or maps folder")
    parser.add_argument("--maps", nargs="+", choices=PC_MAP_NAMES, default=PC_MAP_NAMES)
    parser.add_argument("--invader-tools", type=Path)
    parser.add_argument("--invader-definitions", type=Path)
    parser.add_argument("--ffmpeg", type=Path)
    parser.add_argument("--output-root", type=Path)
    args = parser.parse_args()
    try:
        prepare_pc_maps(args.gba, args.pc_maps, args.maps, invader_tools=args.invader_tools,
                        invader_definitions=args.invader_definitions, ffmpeg=args.ffmpeg,
                        output_root=args.output_root)
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
