"""Capture read-only local lane sources and inventories for a future GBA port.

Set HCE_GBA_SNES_PROJECT and HCE_GBA_SMG_PROJECT to the local project directories.
"""
import ast
import hashlib
import json
import os
import shutil
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "private" / "prep-2026-10-28"
SNES = Path(os.environ.get("HCE_GBA_SNES_PROJECT") or ROOT / "assets-local/inputs/snes-project")
SMG = Path(os.environ.get("HCE_GBA_SMG_PROJECT") or ROOT / "assets-local/inputs/gba-project")


def sha(data):
    return hashlib.sha256(data).hexdigest()


def main():
    captured = []

    def copy(source, lane, relative):
        destination = OUT / "local-base" / lane / relative
        data = source.read_bytes()
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(data)
        captured.append({"source": str(source), "snapshot": str(destination.relative_to(ROOT)), "bytes": len(data), "sha256": sha(data)})

    source_manifest = SNES / "runtime/current/source-manifest.json"
    before = sha(source_manifest.read_bytes())
    for directory in ("runtime/current", "src", "tools"):
        for source in sorted((SNES / directory).rglob("*")):
            if source.is_file() and source.suffix.lower() in {".py", ".asm", ".inc", ".json", ".md", ".h", ".c"}:
                copy(source, "halo-snes", source.relative_to(SNES))
    for name in ("AGENTS.md", "PROJECT-BRIEF.md", "RESOURCES.md", "HANDOFF-LATEST.md", "FEATURE-MATRIX.md", "HARDWARE.md", "SYSTEM-OWNERSHIP.md", "ENGINE-CONTRACTS.md", "POLISH-STABILITY-GOAL-2026-10-28.md", "MAP-CONVERSION-STATUS.md", "LICENSE", "NOTICE"):
        source = SNES / name
        if source.is_file():
            copy(source, "halo-snes", Path(name + ".reference.txt"))
    for folder in ("private/api-worker/2026-10-26-portable-schema", "private/polish-stability-20261028"):
        for name in ("RESULT.md", "PROGRESS.md", "API-CONTRACT.json", "CHECKPOINT-20261028-2055Z.md", "CURRENT-CHECKPOINT.json"):
            source = SNES / folder / name
            if source.is_file():
                copy(source, "halo-snes", Path(folder) / (name + ".reference.txt"))
    for name in ("README.md", "Makefile", "gba.ld", "tools/asset_compiler/main.c", "src/graphics/frame.h", "src/graphics/raster.s", "src/graphics/visibility.c", "src/graphics/visibility_bvh.s", "src/graphics/visibility_indexed.s", "src/gba/display.c", "src/gba/hardware.c"):
        copy(SMG / "smg-gba" / name, "smg-gba-local", Path(name))
    for source in sorted((SMG / "patches").glob("*.patch")):
        copy(source, "smg-gba-local", Path("patches") / source.name)

    after = sha(source_manifest.read_bytes())
    manifest = {"captured_utc": datetime.now(timezone.utc).isoformat(), "purpose": "Read-only reference snapshot; not a coherent build export and contains no required raw media", "snes_manifest_before": before, "snes_manifest_after": after, "snes_manifest_stable_during_copy": before == after, "source_lane_active": True, "files": captured}
    (OUT / "local-base-manifest.json").write_text(json.dumps(manifest, indent=2), "utf-8")

    # Parse the literal map list without importing or executing any reference code.
    tree = ast.parse((SNES / "tools/map_source.py").read_text("utf-8"))
    maps = next(ast.literal_eval(n.value) for n in tree.body if isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "MULTIPLAYER" for t in n.targets))
    requirements = {"status": "REQUIREMENTS_ONLY_NOT_IMPLEMENTED", "source": "Halo SNES tools/map_source.py literal MULTIPLAYER list", "maps": [{"id": ident, "name": name, "origin": origin, "gba_status": "not-started", "acceptance": {key: "pending" for key in ("source", "geometry", "collision", "spawns", "objectives", "pickups", "bots", "vehicles", "render", "performance", "link", "hardware")}} for ident, name, origin in maps]}
    (ROOT / "data").mkdir(exist_ok=True)
    (ROOT / "data/map-coverage.json").write_text(json.dumps(requirements, indent=2), "utf-8")
    print(json.dumps({"snapshot_files": len(captured), "snapshot_bytes": sum(x["bytes"] for x in captured), "snes_manifest_stable_during_copy": before == after, "map_count": len(maps), "xbox": sum(m[2] == "xbox" for m in maps), "pc": sum(m[2] == "pc" for m in maps)}))


if __name__ == "__main__":
    main()
