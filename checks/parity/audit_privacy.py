"""Scan authored project source and docs for personal names, tool attributions, and machine paths."""
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[2]
AUTHORED_GLOBS = (
    "Install Halo Virtual Boy.pyw",
    "LICENSE",
    "README.md",
    "CREDITS.md",
    "STATUS-IRONLIGHT.md",
    "MECHANICS.md",
    "PORT-PLAN.md",
    "game/*.[ch]",
    "game/*.inc",
    "game/*.s",
    "game/*.ld",
    "engine/include/*.h",
    "engine/src/*.[ch]",
    "engine/host/*.c",
    "engine/vb/*",
    "tools/*.py",
    "tools/*.c",
    "tools/*.sh",
    "checks/parity/*.py",
    "dependencies/gba-tools/**/*.py",
    "dependencies/gba-tools/**/*.json",
    "dependencies/gba-tools/**/*.md",
    "dependencies/gba-tools/**/*.txt",
)

PATTERNS = (
    ("personal_path", re.compile(r"[A-Za-z]:[/\\]Users[/\\][^/\\\s\"']+", re.I)),
    ("machine_path", re.compile(r"[A-Za-z]:[/\\](?:msys64|ClaudeProjects|Program Files)[/\\]", re.I)),
    ("ai_url", re.compile(r"https?://(?:chatgpt\.com|claude\.ai|openai\.com|anthropic\.com)", re.I)),
    ("ai_attribution", re.compile(r"\b(?:claude[- ]?code|chatgpt|openai|anthropic|gemini|codex)\b", re.I)),
)


def scan():
    hits = []
    files = []
    for pattern in AUTHORED_GLOBS:
        files.extend(sorted(ROOT.glob(pattern)))
    seen = set()
    for path in files:
        if not path.is_file() or path in seen:
            continue
        seen.add(path)
        rel = path.relative_to(ROOT).as_posix()
        if rel == "checks/parity/audit_privacy.py":
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        for lineno, line in enumerate(text.splitlines(), 1):
            for kind, rx in PATTERNS:
                m = rx.search(line)
                if m:
                    hits.append(f"{rel}:{lineno}: [{kind}] {m.group(0)}")
    print(f"Scanned {len(seen)} authored files: {len(hits)} privacy/provenance hits")
    for h in hits:
        print(" ", h)
    return 0 if not hits else 1


if __name__ == "__main__":
    sys.exit(scan())
