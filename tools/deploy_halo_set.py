"""Copy a Lemur-verified HyperFlash32 8-pack set to a HyperFlash32 SD card with SHA-256 backups."""
import argparse
from datetime import datetime
import json
from pathlib import Path
import shutil

from build_halo import ARENA_PACKS, HYPERFLASH_STEMS, read_json, sha


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("builds", type=Path, help="Staged HyperFlash32 builds.json")
    parser.add_argument("--card", type=Path, required=True, help="HyperFlash32 SD card root")
    parser.add_argument("--verification", type=Path, required=True, help="Lemur set verification.json")
    args = parser.parse_args()
    index = read_json(args.builds)
    proof = read_json(args.verification)
    packs = index.get("packs", index) if isinstance(index, dict) and "packs" in index else index
    card = args.card.resolve(strict=True)
    if card != Path(card.anchor):
        parser.error("Choose the card's drive root")
    roms = (card / "ROM").resolve(strict=True)
    labels = (card / "LABEL").resolve(strict=True)
    backup_root = card / "00 Halo Backup" / "Halo Builds"
    backup_root.mkdir(parents=True, exist_ok=True)
    backups = backup_root.resolve(strict=True)
    if any(not folder.is_dir() or not folder.is_relative_to(card) for folder in (roms, labels, backups)):
        parser.error("Expected ROM, LABEL and Halo backup folders on the card")
    if set(packs) != set(HYPERFLASH_STEMS) or not proof.get("passed"):
        parser.error("A complete passing HyperFlash32 set is required")

    source_revisions = set()
    updates = []
    files = []
    for pack, stem in HYPERFLASH_STEMS.items():
        row = packs[pack]
        if tuple(row["maps"]) != ARENA_PACKS[pack]:
            parser.error(f"Unexpected map roster in {pack}")
        if "source_sha256" in row:
            source_revisions.add(row["source_sha256"])
        checks = [f"{pack}/{key}/smoke" for key in row["maps"]]
        checks.append(f"{pack}/{row['maps'][0]}/weapons")
        for check in checks:
            test = proof["checks"].get(check, {})
            if not test.get("passed") or test.get("sha256") != row["sha256"]:
                parser.error(f"Exact build proof missing for {check}")
        for key in row["maps"]:
            for obj in ("ctf", "king", "oddball", "race"):
                obj_check = proof["checks"].get(f"{pack}/{key}/{obj}")
                if obj_check is not None and (not obj_check.get("passed") or obj_check.get("sha256") != row["sha256"]):
                    parser.error(f"Objective check failed or mismatched for {pack}/{key}/{obj}")
        pairs = [(row["rom"], roms / f"{stem}.vb", row["sha256"], 4 * 1024 * 1024)]
        if "label" in row:
            pairs.append((row["label"], labels / f"{stem}.bwr", row["label_sha256"], 11616))
        for relative, destination, digest, size in pairs:
            source = args.builds.parent / relative
            if source.name != destination.name or source.stat().st_size != size or sha(source) != digest:
                parser.error(f"Staged file does not match its manifest: {source}")
            if destination.exists():
                if not destination.is_file():
                    parser.error(f"Unexpected non-file at card destination: {destination}")
                if destination.resolve(strict=True).parent != destination.parent:
                    parser.error(f"The card file resolves outside its expected folder: {destination}")
                previous = sha(destination)
            else:
                previous = None
            files.append((destination, digest, previous))
            if previous != digest:
                updates.append((source, destination, digest, previous))

    if len(source_revisions) > 1:
        parser.error("HyperFlash32 packs were not built from a single common source revision")

    # Also archive any stray older numbered Halo ROMs (e.g. 08 Halo*.vb) outside the canonical 00-07 set.
    canonical_rom_names = {f"{stem}.vb" for stem in HYPERFLASH_STEMS.values()}
    canonical_label_names = {f"{stem}.bwr" for stem in HYPERFLASH_STEMS.values()}
    stray_old = []
    for existing in sorted(roms.glob("*.vb")):
        if existing.name not in canonical_rom_names and "halo" in existing.name.lower():
            stray_old.append((existing, sha(existing)))
    for existing in sorted(labels.glob("*.bwr")):
        if existing.name not in canonical_label_names and "halo" in existing.name.lower():
            stray_old.append((existing, sha(existing)))

    if not updates and not stray_old:
        print("The card already has this exact verified 8-pack set and labels")
        return

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup = backups / f"{stamp}-before-refresh"
    backup.mkdir()
    for _, destination, _, previous in updates:
        if previous is not None:
            saved = backup / destination.name
            shutil.copyfile(destination, saved)
            if sha(saved) != previous:
                raise OSError(f"Backup readback failed: {saved}")
    for existing, previous in stray_old:
        saved = backup / existing.name
        shutil.copyfile(existing, saved)
        if sha(saved) != previous:
            raise OSError(f"Backup readback failed for old file: {saved}")

    installed = []
    try:
        for source, destination, digest, previous in updates:
            if previous is not None and sha(destination) != previous:
                raise OSError(f"The card file changed during deployment: {destination}")
            temporary = destination.with_suffix(destination.suffix + ".pending")
            pending = temporary.open("xb")
            try:
                with pending, source.open("rb") as original:
                    shutil.copyfileobj(original, pending)
                if sha(temporary) != digest:
                    raise OSError(f"Staged card copy failed readback: {temporary}")
                temporary.replace(destination)
                installed.append((destination, previous))
                if sha(destination) != digest:
                    raise OSError(f"Installed card copy failed readback: {destination}")
            finally:
                temporary.unlink(missing_ok=True)
        for destination, digest, _ in files:
            if sha(destination) != digest:
                raise OSError(f"Final card readback failed: {destination}")
    except Exception:
        for destination, previous in installed:
            if previous is not None:
                shutil.copyfile(backup / destination.name, destination)
            else:
                destination.unlink(missing_ok=True)
        raise

    for existing, _ in stray_old:
        existing.unlink()

    result = {
        "schema": "halo-vb-hyperflash-deploy-v2",
        "completed": datetime.now().astimezone().isoformat(),
        "backup": str(backup),
        "archived_extra": [{"name": p.name, "sha256": d} for p, d in stray_old],
        "files": [
            {"path": str(destination), "sha256": digest, "previous_sha256": previous}
            for destination, digest, previous in files
        ],
    }
    (args.builds.parent / "deployment.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(f"Verified {len(installed)} updated files on {card} ({len(stray_old)} old extras archived). Backup: {backup}")


if __name__ == "__main__":
    main()
