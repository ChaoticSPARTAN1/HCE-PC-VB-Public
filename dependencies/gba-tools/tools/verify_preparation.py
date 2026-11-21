"""Verify prepared references and requirements without running game or vendor code."""
import ast
import hashlib
import json
import zipfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PREP = ROOT / "private/prep-2026-10-28"


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def main():
    failures = []
    downloads = json.loads((PREP / "downloads.json").read_text("utf-8"))
    checked_downloads = 0
    for item in downloads["items"]:
        if item["status"] != "downloaded":
            if item["status"] != "superseded-by-official-installer":
                failures.append(f"Unresolved download status: {item['id']} {item['status']}")
            continue
        archive = ROOT / item["archive"]
        if sha(archive) != item["sha256"] or archive.stat().st_size != item["bytes"]:
            failures.append(f"Download integrity: {item['id']}")
        if archive.suffix == ".zip":
            with zipfile.ZipFile(archive) as z:
                if z.testzip() is not None:
                    failures.append(f"Archive CRC: {item['id']}")
        checked_downloads += 1
    snapshot = json.loads((PREP / "local-base-manifest.json").read_text("utf-8"))
    for item in snapshot["files"]:
        if sha(ROOT / item["snapshot"]) != item["sha256"]:
            failures.append(f"Snapshot integrity: {item['snapshot']}")
    for item in json.loads((PREP / "everdrive-firmware-staged.json").read_text("utf-8")):
        if sha(ROOT / item["path"]) != item["sha256"]:
            failures.append(f"Firmware staging integrity: {item['path']}")
    maps = json.loads((ROOT / "data/map-coverage.json").read_text("utf-8"))["maps"]
    sandbox = json.loads((ROOT / "data/sandbox-coverage.json").read_text("utf-8"))
    if len(maps) != 19 or len({m["id"] for m in maps}) != 19 or sum(m["origin"] == "xbox" for m in maps) != 13 or sum(m["origin"] == "pc" for m in maps) != 6:
        failures.append("Map coverage inventory")
    if len(sandbox["handheld_weapons"]) != 10 or len(sandbox["grenades"]) != 2:
        failures.append("Sandbox coverage inventory")
    for source in (ROOT / "tools").glob("*.py"):
        ast.parse(source.read_text("utf-8"))
    essential = ["PORT-PLAN.md", "README.md", "AGENTS.md", "docs/BASELINE.md", "docs/TOOLS.md", "docs/SOURCE-INDEX.md", "tools-local/mgba/mGBA-0.10.5-win64/mGBA.exe", "tools-local/libresprite/libresprite.exe", "tools-local/edlink/edlink.exe"]
    for name in essential:
        if not (ROOT / name).is_file():
            failures.append(f"Missing prepared file: {name}")
    status = json.loads((ROOT / "PREPARATION-STATUS.json").read_text("utf-8"))
    if status["state"] != "HOLD_FOR_USER_REVIEW" or status["game_rom_built"] or status["automatic_resume_scheduled"]:
        failures.append("Hold state")
    result = {"verified_utc": datetime.now(timezone.utc).isoformat(), "result": "PASS" if not failures else "FAIL", "downloaded_archives_checked": checked_downloads, "snapshot_files_checked": len(snapshot["files"]), "map_count": len(maps), "handheld_weapon_count": len(sandbox["handheld_weapons"]), "firmware_files_checked": 2, "verification_scope": "File integrity, archive CRC, requirement inventory, preparation script syntax and presence only. No runtime, game, hardware or link acceptance.", "failures": failures}
    (PREP / "verification.json").write_text(json.dumps(result, indent=2), "utf-8")
    print(json.dumps(result, indent=2))
    raise SystemExit(bool(failures))


if __name__ == "__main__":
    main()
