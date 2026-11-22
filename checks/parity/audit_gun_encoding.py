"""Round-trip exact ROM first-person column dictionaries and frame references."""

import argparse
import hashlib
import json
from pathlib import Path
import re
import struct
import subprocess


ROOT = Path(__file__).resolve().parents[2]
NM = ROOT / "tools-local/vuengine-tools/win/gcc/bin/v810-nm.exe"
ROM_BASE = 0x07000000


def symbols(elf):
    result = {}
    for line in subprocess.check_output([str(NM), "--print-size", str(elf)], text=True).splitlines():
        fields = line.split()
        if len(fields) == 4:
            address, size, _, name = fields
            if name.startswith("_"):
                result[name[1:]] = (int(address, 16) - ROM_BASE, int(size, 16))
    return result


def table(rom, syms, name, width):
    offset, size = syms[name]
    if not 0 <= offset < offset + size <= len(rom) or size % width:
        raise ValueError(f"Invalid ROM symbol extent for {name}")
    return struct.unpack_from(f"<{size // width}{'H' if width == 2 else 'I'}", rom, offset)


def audit(manifest):
    build = json.loads(manifest.read_text(encoding="utf-8"))
    paths = {name: ROOT / build[name] for name in ("rom", "elf", "import_receipt")}
    rom = paths["rom"].read_bytes()
    if hashlib.sha256(rom).hexdigest() != build["sha256"]:
        raise ValueError("ROM SHA-256 does not match the selected build")
    syms = symbols(paths["elf"])
    pixels = table(rom, syms, "halo_gun_pixel_words", 4) if "halo_gun_pixel_words" in syms else None
    column_width = 2 if pixels is not None else 4
    words = table(rom, syms, "halo_gun_columns", column_width)
    columns, offset = {}, 0
    while offset < len(words):
        mask = words[offset]
        end = offset + 1 + mask.bit_count()
        if not 0 < mask < 1 << 14 or end > len(words):
            raise ValueError(f"Invalid occupied word mask at column offset {offset}")
        refs = words[offset + 1:end]
        if pixels is not None:
            if max(refs) >= len(pixels):
                raise ValueError(f"Invalid pixel dictionary reference at {offset}")
            refs = tuple(pixels[index] for index in refs)
        columns[offset] = (mask, *refs)
        offset = end

    frames = {}
    art = paths["import_receipt"].parent / "art.c"
    pattern = (r"^static const uint32_t ((?:gun_|throw_|pp_|flame_muzzle_|needler_|"
               r"flag_carried_|oddball_|ar_)[\w]+)\[\] = \{([\d,]+)\};$")
    for name, initializer in re.findall(pattern, art.read_text(encoding="ascii"), re.M):
        refs = tuple(map(int, initializer.split(",")))
        if not refs[0] == len(refs) - 1 or name not in syms or not refs[1:]:
            continue
        if any((head >> 9) not in columns for head in refs[1:]):
            raise ValueError(f"Frame {name} references an invalid column offset")
        stored = table(rom, syms, name, 4)
        if stored != refs:
            raise ValueError(f"Compiled frame {name} differs from its generated references")
        decoded = hashlib.sha256()
        for head in stored[1:]:
            pixels_in_column = (head & 511, *columns[head >> 9])
            decoded.update(struct.pack(f"<{len(pixels_in_column)}I", *pixels_in_column))
        frames[name] = decoded.hexdigest()
    if len(frames) < 100:
        raise ValueError("The expected first-person frame roster was not recovered")

    return dict(rom_sha256=build["sha256"], column_index_bytes=column_width,
                column_bytes=len(words) * column_width, palette_bytes=len(pixels or ()) * 4,
                column_count=len(columns), frame_hashes=frames)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--compare", type=Path, help="Reference build manifest to compare frame pixels")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = audit(args.manifest)
    if args.compare:
        before = audit(args.compare)
        common = before["frame_hashes"].keys() & result["frame_hashes"].keys()
        result["compare"] = dict(rom_sha256=before["rom_sha256"], shared_frames=len(common),
                                 different_frames=sorted(name for name in common
                                                         if before["frame_hashes"][name] != result["frame_hashes"][name]),
                                 before_bytes=before["column_bytes"] + before["palette_bytes"])
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(f"Decoded {result['column_count']} columns and {len(result['frame_hashes'])} ROM frames")


if __name__ == "__main__":
    main()
