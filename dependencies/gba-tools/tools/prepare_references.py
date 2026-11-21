"""Download review references only. Does not build, install, flash, or update other projects."""
import hashlib
import json
import shutil
import subprocess
import urllib.request
import zipfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PRIVATE = ROOT / "private" / "prep-2026-10-28"
DOWNLOADS = PRIVATE / "downloads"
SOURCES = PRIVATE / "sources"
RECEIPT = PRIVATE / "downloads.json"
HEADERS = {"User-Agent": "HaloCE-GBA-local-reference-preparation", "Accept": "application/vnd.github+json"}


def get_json(url):
    with urllib.request.urlopen(urllib.request.Request(url, headers=HEADERS), timeout=45) as response:
        return json.load(response)


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def download(url, path):
    if path.exists():
        return
    partial = path.with_suffix(path.suffix + ".partial")
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": HEADERS["User-Agent"]}), timeout=60) as response:
        with partial.open("wb") as target:
            shutil.copyfileobj(response, target)
    partial.replace(path)


def unpack_source(archive, target):
    if target.exists():
        return
    target.mkdir(parents=True)
    with zipfile.ZipFile(archive) as z:
        for entry in z.infolist():
            parts = Path(entry.filename).parts
            if len(parts) < 2:
                continue
            destination = (target / Path(*parts[1:])).resolve()
            if not destination.is_relative_to(target.resolve()):
                raise ValueError("Unsafe archive member")
            if entry.is_dir():
                destination.mkdir(parents=True, exist_ok=True)
            else:
                destination.parent.mkdir(parents=True, exist_ok=True)
                with z.open(entry) as source, destination.open("wb") as output:
                    shutil.copyfileobj(source, output)


def main():
    DOWNLOADS.mkdir(parents=True, exist_ok=True)
    SOURCES.mkdir(parents=True, exist_ok=True)
    previous = json.loads(RECEIPT.read_text("utf-8")) if RECEIPT.exists() else {"items": []}
    items = {item["id"]: item for item in previous["items"]}

    def save():
        RECEIPT.write_text(json.dumps({"checked_utc": datetime.now(timezone.utc).isoformat(), "scope": "Preparation only; source and portable downloads; no device writes", "items": list(items.values())}, indent=2), "utf-8")

    repos = {
        "everdrive-gba-pro": "krikzz/gba-pro-pub",
        "edlink": "krikzz/edlink",
        "halo-matching-decomp": "punpckhdq/halo",
        "opence": "OpenCommunityEdition/OpenCE",
        "smg-gba-upstream": "TobiasFriedly/smg-gba",
        "gba-link-connection": "afska/gba-link-connection",
        "libtonc": "devkitPro/libtonc",
        "gba-examples": "devkitPro/gba-examples",
        "tonc-docs": "gbadev-org/tonc",
        "gbadoc": "gbadev-org/gbadoc",
        "butano": "GValiente/butano",
        "grit": "devkitPro/grit",
    }
    for ident, repo in repos.items():
        if ident in items and items[ident].get("status") == "downloaded":
            print(f"Present: {ident}", flush=True)
            continue
        try:
            metadata = get_json(f"https://api.github.com/repos/{repo}")
            commit = get_json(f"https://api.github.com/repos/{repo}/commits/{metadata['default_branch']}")
            sha = commit["sha"]
            url = f"https://codeload.github.com/{repo}/zip/{sha}"
            archive = DOWNLOADS / f"{ident}-{sha[:12]}.zip"
            download(url, archive)
            target = SOURCES / ident
            unpack_source(archive, target)
            items[ident] = {"id": ident, "kind": "source-reference", "repository": metadata["html_url"], "default_branch": metadata["default_branch"], "commit": sha, "commit_date": commit["commit"]["committer"]["date"], "url": url, "archive": str(archive.relative_to(ROOT)), "source": str(target.relative_to(ROOT)), "bytes": archive.stat().st_size, "sha256": digest(archive), "github_license": (metadata.get("license") or {}).get("spdx_id"), "root_notices": [p.name for p in target.iterdir() if p.is_file() and any(term in p.name.lower() for term in ("license", "licence", "copying", "notice"))], "status": "downloaded"}
            print(f"Downloaded: {ident} {sha[:12]} ({archive.stat().st_size} bytes)", flush=True)
        except Exception as error:
            items[ident] = {"id": ident, "repository": f"https://github.com/{repo}", "status": "failed", "error": str(error)}
            print(f"FAILED: {ident}: {error}", flush=True)
        save()

    releases = {
        "mgba-portable": ("mgba-emu/mgba", lambda n: n.endswith("win64.7z")),
        "tiled-installer": ("mapeditor/tiled", lambda n: "Windows-10+_x86_64" in n and n.endswith(".msi")),
        "libresprite-zip": ("LibreSprite/LibreSprite", lambda n: "windows" in n.lower() and n.endswith(".zip")),
        "devkitpro-installer": ("devkitPro/installer", lambda n: n.endswith(".exe")),
    }
    for ident, (repo, predicate) in releases.items():
        if ident in items and items[ident].get("status") == "downloaded":
            continue
        try:
            release = get_json(f"https://api.github.com/repos/{repo}/releases/latest")
            candidates = [a for a in release["assets"] if predicate(a["name"])]
            if not candidates:
                items[ident] = {"id": ident, "status": "no-matching-asset", "release": release["html_url"], "assets": [a["name"] for a in release["assets"]]}
            else:
                asset = candidates[0]
                archive = DOWNLOADS / asset["name"]
                download(asset["browser_download_url"], archive)
                sha = digest(archive)
                published = asset.get("digest")
                if published and published != "sha256:" + sha:
                    raise ValueError("Published release digest mismatch")
                items[ident] = {"id": ident, "kind": "portable-tool" if "installer" not in ident else "installer-not-run", "tag": release["tag_name"], "published_at": release["published_at"], "release": release["html_url"], "url": asset["browser_download_url"], "archive": str(archive.relative_to(ROOT)), "bytes": archive.stat().st_size, "sha256": sha, "published_digest": published, "status": "downloaded"}
                print(f"Downloaded: {ident} {release['tag_name']} ({archive.stat().st_size} bytes)", flush=True)
        except Exception as error:
            items[ident] = {"id": ident, "repository": f"https://github.com/{repo}", "status": "failed", "error": str(error)}
            print(f"FAILED: {ident}: {error}", flush=True)
        save()


if __name__ == "__main__":
    main()
