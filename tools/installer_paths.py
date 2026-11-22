"""Constrain generated paths and transport the installer build result."""

import json
from pathlib import Path


INSTALLER_RESULT_PREFIX = "HCE_VB_INSTALLER_RESULT "
_RESULT_LOCATIONS = {
    "rom": ("runs", "manifest.json"),
    "set": ("hyperflash32", "builds.json"),
}


def confined_path(root, relative, *, must_exist=False):
    """Resolve a plain child path without following a redirected component."""
    if not isinstance(relative, (str, Path)):
        raise ValueError("Expected a relative path")
    root = Path(root).resolve()
    relative = Path(relative)
    if relative.anchor or not relative.parts or any(part == ".." or ":" in part for part in relative.parts):
        raise ValueError(f"Expected a relative path below {root}")
    candidate = root / relative
    try:
        resolved = candidate.resolve(strict=must_exist)
    except (OSError, RuntimeError) as exc:
        raise ValueError(f"Could not resolve a path below {root}") from exc
    if not resolved.is_relative_to(root) or resolved != candidate or candidate.is_symlink():
        raise ValueError(f"Redirected path below {root}: {relative}")
    return resolved


def local_build_folder(root, subfolder):
    """Validate a build destination before creating it or using it for output."""
    folder = confined_path(confined_path(root, "build/halo"), subfolder)
    if folder.exists() and not folder.is_dir():
        raise ValueError(f"The build folder path is not a directory: {folder}")
    return folder


def read_installer_result(root, line):
    """Return the kind and existing local manifest named in a builder result."""
    if not line.startswith(INSTALLER_RESULT_PREFIX):
        raise ValueError("Missing installer build result")
    result = json.loads(line.removeprefix(INSTALLER_RESULT_PREFIX))
    if not isinstance(result, dict) or result.keys() != {"kind", "manifest"}:
        raise ValueError("Invalid installer build result")
    kind, name = result["kind"], result["manifest"]
    if not isinstance(kind, str) or kind not in _RESULT_LOCATIONS or not isinstance(name, str):
        raise ValueError("Invalid installer build result")
    relative = Path(name)
    subfolder, filename = _RESULT_LOCATIONS[kind]
    if len(relative.parts) != 3 or relative.parts[0] != subfolder or relative.name != filename:
        raise ValueError("Unexpected installer build manifest location")
    manifest = confined_path(confined_path(root, "build/halo"), relative, must_exist=True)
    if not manifest.is_file():
        raise ValueError("Installer build manifest is not a file")
    return kind, manifest
