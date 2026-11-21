"""Copy an exact Lemur-verified set to an existing HyperFlash32 card."""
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
    card = args.card.resolve(strict=True)
    if card != Path(card.anchor):
        parser.error("Choose the card's drive root")
    roms = (card / "ROM").resolve(strict=True)
    labels = (card / "LABEL").resolve(strict=True)
    backups = (card / "00 Halo Backup/Halo Builds").resolve(strict=True)
    if any(not folder.is_dir() or not folder.is_relative_to(card) for folder in (roms, labels, backups)):
        parser.error("Expected ROM, LABEL and Halo backup folders on the card")
    if set(index) != set(HYPERFLASH_STEMS) or not proof.get("passed"):
        parser.error("A complete passing HyperFlash32 set is required")
    updates = []
    files = []
    for pack, stem in HYPERFLASH_STEMS.items():
        row = index[pack]
        if tuple(row["maps"]) != ARENA_PACKS[pack]:
            parser.error(f"Unexpected map roster in {pack}")
        checks = [f"{pack}/{key}/smoke" for key in row["maps"]]
        checks.append(f"{pack}/{row['maps'][0]}/weapons")
        for check in checks:
            test = proof["checks"].get(check, {})
            if not test.get("passed") or test.get("sha256") != row["sha256"]:
                parser.error(f"Exact build proof missing for {check}")
        pairs = [(row["rom"], roms / f"{stem}.vb", row["sha256"], 4 * 1024 * 1024)]
        if "label" in row:
            pairs.append((row["label"], labels / f"{stem}.bwr", row["label_sha256"], 11616))
        for relative, destination, digest, size in pairs:
            source = args.builds.parent / relative
            if source.name != destination.name or source.stat().st_size != size or sha(source) != digest:
                parser.error(f"Staged file does not match its manifest: {source}")
            if not destination.is_file():
                parser.error(f"Expected the existing Halo file on the card: {destination}")
            if destination.resolve(strict=True).parent != destination.parent:
                parser.error(f"The card file resolves outside its expected folder: {destination}")
            previous = sha(destination)
            files.append((destination, digest, previous))
            if previous != digest:
                updates.append((source, destination, digest, previous))
    if not updates:
        print("The card already has this exact set")
        return

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup = backups / f"{stamp}-before-refresh"
    backup.mkdir()
    for _, destination, _, previous in updates:
        saved = backup / destination.name
        shutil.copyfile(destination, saved)
        if sha(saved) != previous:
            raise OSError(f"Backup readback failed: {saved}")
    installed = []
    try:
        for source, destination, digest, previous in updates:
            if sha(destination) != previous:
                raise OSError(f"The card file changed during deployment: {destination}")
            temporary = destination.with_suffix(destination.suffix + ".pending")
            pending = temporary.open("xb")
            try:
                with pending, source.open("rb") as original:
                    shutil.copyfileobj(original, pending)
                if sha(temporary) != digest:
                    raise OSError(f"Staged card copy failed readback: {temporary}")
                temporary.replace(destination)
                installed.append(destination)
                if sha(destination) != digest:
                    raise OSError(f"Installed card copy failed readback: {destination}")
            finally:
                temporary.unlink(missing_ok=True)
        for destination, digest, _ in files:
            if sha(destination) != digest:
                raise OSError(f"Final card readback failed: {destination}")
    except Exception:
        for destination in installed:
            shutil.copyfile(backup / destination.name, destination)
        raise
    result = {"completed": datetime.now().astimezone().isoformat(), "backup": str(backup),
              "files": [{"path": str(destination), "sha256": digest, "previous_sha256": previous}
                        for destination, digest, previous in files]}
    (args.builds.parent / "deployment.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(f"Verified {len(installed)} updated files on {card}. Previous copies: {backup}")


if __name__ == "__main__":
    main()
