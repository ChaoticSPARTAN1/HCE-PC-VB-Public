"""Bounded read-only Xbox ISO (XDVDFS) inventory and private map extraction."""
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import struct

from halo_import import MAPS, XBOX_MAP_COUNT

SECTOR = 2048
MAGIC = b"MICROSOFT*XBOX*MEDIA"
XBOX_CACHES = tuple(key + ".map" for key, _ in MAPS[:XBOX_MAP_COUNT]) + ("ui.map",)
MAX_IMAGE_BYTES = 16 << 30
MAX_DIR_BYTES = 1 << 20
MAX_ENTRIES = 100000
MAX_DEPTH = 32
MAX_FILE_BYTES = 512 << 20
MAX_OUTPUT_BYTES = 2 << 30
XBOX_V5_HEADER_MAGIC = b"daeh"
XBOX_V5_FOOTER_MAGIC = b"toof"


def _regular_file(path):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or path.is_symlink() or (getattr(info, "st_file_attributes", 0) & 0x400):
        raise ValueError(f"Xbox ISO must be a regular non-reparse file: {path}")
    return info


def _stable(before, after):
    return (before.st_size, before.st_mtime_ns, before.st_ino, before.st_dev) == (
        after.st_size, after.st_mtime_ns, after.st_ino, after.st_dev
    )


def _hash_stream(stream, size):
    stream.seek(0)
    hasher = hashlib.sha256()
    remaining = size
    while remaining:
        block = stream.read(min(1 << 20, remaining))
        if not block:
            raise ValueError("Xbox ISO ended unexpectedly while hashing")
        hasher.update(block)
        remaining -= len(block)
    return hasher.hexdigest()


def _read_extent(stream, image_size, offset, count):
    if offset < 0 or count < 0 or offset > image_size or count > image_size - offset:
        raise ValueError("XDVDFS extent escapes the Xbox ISO image")
    stream.seek(offset)
    data = stream.read(count)
    if len(data) != count:
        raise ValueError("XDVDFS extent is truncated")
    return data


def _detect_partition_offset(stream, image_size):
    """Support both XDVDFS game-partition images (0) and full Redump Xbox ISOs."""
    for base in (0, 0x18300000):
        vol_offset = base + 32 * SECTOR
        if vol_offset + SECTOR <= image_size:
            vol = _read_extent(stream, image_size, vol_offset, SECTOR)
            if vol[:20] == MAGIC and vol[-20:] == MAGIC:
                return base, vol
    raise ValueError("Expected a valid Xbox XDVDFS game-partition ISO image")


def _inventory(stream, image_size):
    base, volume = _detect_partition_offset(stream, image_size)
    root_sector, root_bytes = struct.unpack_from("<II", volume, 20)
    pending = [("", base + root_sector * SECTOR, root_bytes, 0)]
    visited_dirs = set()
    seen_paths = set()
    files = {}
    count = 0
    while pending:
        prefix, offset, length, depth = pending.pop()
        if depth > MAX_DEPTH or length <= 0 or length > MAX_DIR_BYTES:
            raise ValueError("XDVDFS directory exceeds depth or size bounds")
        if (offset, length) in visited_dirs:
            raise ValueError("XDVDFS directory graph contains a cycle")
        visited_dirs.add((offset, length))
        data = _read_extent(stream, image_size, offset, length)
        nodes, visited, occupied = [0], set(), []
        while nodes:
            at = nodes.pop()
            if at in visited or (at & 3) or at + 14 > len(data):
                raise ValueError("Invalid XDVDFS directory node offset")
            visited.add(at)
            left, right, sector, size, attributes, name_size = struct.unpack_from("<HHIIBB", data, at)
            end = at + 14 + name_size
            if not name_size or end > len(data) or any(at < b and end > a for a, b in occupied):
                raise ValueError("Truncated or overlapping XDVDFS directory entry")
            occupied.append((at, end))
            try:
                name = data[at + 14:end].decode("ascii")
            except UnicodeDecodeError as exc:
                raise ValueError("Non-ASCII filenames in Xbox ISO are not supported") from exc
            if name in (".", "..") or name[-1] in (" ", ".") or re.search(r'[\x00-\x1f<>:"/\\|?*]', name):
                raise ValueError(f"Unsafe filename in Xbox ISO: {name!r}")
            relative = prefix + name
            key = relative.casefold()
            if key in seen_paths:
                raise ValueError(f"Duplicate or case-colliding Xbox ISO path: {relative}")
            seen_paths.add(key)
            count += 1
            if count > MAX_ENTRIES:
                raise ValueError("Xbox ISO directory entry count exceeds limit")
            start = base + sector * SECTOR
            if start > image_size or size > image_size - start:
                raise ValueError(f"Xbox ISO entry escapes image bounds: {relative}")
            if attributes & 0x10:
                if size:
                    pending.append((relative + "/", start, size, depth + 1))
            else:
                files[key] = {"path": relative, "offset": start, "bytes": size}
            if right:
                nodes.append(right * 4)
            if left:
                nodes.append(left * 4)
    return base, files


def _verify_xbox_v5_cache(path, expected_name):
    size = path.stat().st_size
    if size < 2048:
        raise ValueError(f"Extracted Xbox map cache is too small: {expected_name}")
    with path.open("rb") as stream:
        header = stream.read(2048)
    head, version, file_len = struct.unpack_from("<4sII", header, 0)
    raw_name = header[32:64].split(b"\0", 1)[0].decode("ascii", errors="replace")
    raw_build = header[64:96].split(b"\0", 1)[0].decode("ascii", errors="replace")
    kind = struct.unpack_from("<I", header, 96)[0]
    foot = header[2044:2048]
    expected_kind = 2 if expected_name == "ui.map" else 1
    if (head != XBOX_V5_HEADER_MAGIC or foot != XBOX_V5_FOOTER_MAGIC or version != 5
            or raw_name + ".map" != expected_name or kind != expected_kind):
        raise ValueError(
            f"Unsupported Xbox cache identity for {expected_name}: version={version}, name={raw_name!r}, kind={kind}"
        )
    if file_len > size:
        raise ValueError(f"Extracted Xbox map cache is truncated: {expected_name}")
    return {"version": version, "name": raw_name, "build": raw_build, "kind": kind}


def _check_private_dir(root, target):
    root = Path(root).resolve(strict=True)
    target = Path(target).absolute()
    assets_local = (root / "assets-local").resolve()
    if not target.is_relative_to(root):
        raise ValueError("Xbox ISO extraction output must remain inside the project")
    cursor = target
    while cursor != root:
        if cursor.exists() and (cursor.is_symlink() or (getattr(cursor.lstat(), "st_file_attributes", 0) & 0x400)):
            raise ValueError("Reparse points or symlinks are not allowed in extraction paths")
        cursor = cursor.parent
    target.parent.mkdir(parents=True, exist_ok=True)
    if not target.parent.resolve().is_relative_to(assets_local):
        raise ValueError("Xbox ISO extraction output must stay under assets-local")
    return target


def extract_xbox_iso(image_path, root, *, output_root=None):
    """Extract and SHA-256 verify default.xbe + 13 Xbox MP maps + ui.map from an owned Xbox ISO.

    Reuses an existing verified extraction under assets-local/xbox-iso/<sha256[:16]> if all
    recorded file SHA-256 digests pass readback verification.
    """
    image = Path(image_path).resolve(strict=True)
    before = _regular_file(image)
    if before.st_size > MAX_IMAGE_BYTES:
        raise ValueError("Xbox ISO exceeds supported size limit")
    with image.open("rb") as stream:
        image_sha = _hash_stream(stream, before.st_size)
        partition_offset, files = _inventory(stream, before.st_size)
        xbe = files.get("default.xbe")
        if xbe is None:
            raise ValueError("Xbox ISO is missing root default.xbe")
        if not 0x178 <= xbe["bytes"] <= min(MAX_FILE_BYTES, 32 << 20):
            raise ValueError("Xbox ISO default.xbe size is out of bounds")
        xbe_bytes = _read_extent(stream, before.st_size, xbe["offset"], xbe["bytes"])
        if xbe_bytes[:4] != b"XBEH":
            raise ValueError("Xbox ISO default.xbe does not have a valid XBEH header")
        xbe_sha = hashlib.sha256(xbe_bytes).hexdigest()

        selected = []
        total_bytes = xbe["bytes"]
        for name in XBOX_CACHES:
            key = "maps/" + name
            if key not in files:
                raise ValueError(f"Xbox ISO is missing {key}")
            rec = files[key]
            total_bytes += rec["bytes"]
            if not 0 < rec["bytes"] <= MAX_FILE_BYTES or total_bytes > MAX_OUTPUT_BYTES:
                raise ValueError(f"Xbox ISO map {name} exceeds extraction bounds")
            selected.append((name, rec))

        base_out = Path(output_root or (Path(root) / "assets-local/xbox-iso"))
        dest = _check_private_dir(root, base_out / f"xbox-{image_sha[:16]}")
        receipt_path = dest / "EXTRACTION.json"
        maps_dir = dest / "maps"
        if receipt_path.is_file() and maps_dir.is_dir():
            try:
                existing = json.loads(receipt_path.read_text(encoding="utf-8"))
                if (existing.get("schema") == "halo-vb-xbox-iso-v1"
                        and existing.get("image_sha256") == image_sha
                        and existing.get("default_xbe", {}).get("sha256") == xbe_sha):
                    xbe_file = dest / "default.xbe"
                    if xbe_file.is_file() and hashlib.sha256(xbe_file.read_bytes()).hexdigest() == xbe_sha:
                        all_ok = True
                        for row in existing.get("files", []):
                            mp = maps_dir / row["output"]
                            if not mp.is_file():
                                all_ok = False
                                break
                            with mp.open("rb") as mf:
                                if hashlib.file_digest(mf, "sha256").hexdigest() != row["sha256"]:
                                    all_ok = False
                                    break
                        if all_ok and {r["output"] for r in existing.get("files", [])} == set(XBOX_CACHES):
                            print(f"Reusing verified Xbox ISO extraction: {maps_dir}", flush=True)
                            return maps_dir, receipt_path
            except (OSError, ValueError, KeyError):
                pass

        staging = _check_private_dir(root, base_out / f".staging-{image_sha[:16]}-{os.getpid()}")
        if staging.exists():
            raise ValueError(f"Staging folder already exists: {staging}")
        (staging / "maps").mkdir(parents=True, exist_ok=False)
        xbe_out = staging / "default.xbe"
        xbe_out.write_bytes(xbe_bytes)
        if hashlib.sha256(xbe_out.read_bytes()).hexdigest() != xbe_sha:
            raise ValueError("Extracted default.xbe failed readback verification")

        records = []
        for idx, (name, rec) in enumerate(selected, 1):
            print(f"Extracting Xbox ISO map {idx}/{len(selected)}: {name}", flush=True)
            stream.seek(rec["offset"])
            remaining = rec["bytes"]
            out_file = staging / "maps" / name
            hasher = hashlib.sha256()
            with out_file.open("xb") as dst:
                while remaining:
                    chunk = stream.read(min(1 << 20, remaining))
                    if not chunk:
                        raise ValueError(f"Xbox ISO truncated while reading {name}")
                    dst.write(chunk)
                    hasher.update(chunk)
                    remaining -= len(chunk)
            digest = hasher.hexdigest()
            with out_file.open("rb") as verify_f:
                if hashlib.file_digest(verify_f, "sha256").hexdigest() != digest:
                    raise ValueError(f"Readback hash mismatch for extracted {name}")
            identity = _verify_xbox_v5_cache(out_file, name)
            records.append({
                "path": rec["path"],
                "output": name,
                "offset": rec["offset"],
                "bytes": rec["bytes"],
                "sha256": digest,
                "identity": identity,
            })
        if _hash_stream(stream, before.st_size) != image_sha or not _stable(before, _regular_file(image)):
            raise ValueError("Xbox ISO changed during extraction")

        receipt = {
            "schema": "halo-vb-xbox-iso-v1",
            "status": "VERIFIED_EXTRACTION",
            "image_bytes": before.st_size,
            "image_sha256": image_sha,
            "partition_offset": partition_offset,
            "default_xbe": {"bytes": xbe["bytes"], "offset": xbe["offset"], "sha256": xbe_sha},
            "files": records,
        }
        (staging / "EXTRACTION.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
        if dest.exists():
            import shutil
            shutil.rmtree(dest)
        staging.rename(dest)
        print(f"Verified Xbox ISO extraction: {maps_dir}", flush=True)
        return maps_dir, receipt_path
