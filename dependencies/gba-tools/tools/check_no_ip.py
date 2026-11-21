"""No-IP guard: fail if retail-derived content sits in the project tree.

    python -B tools/check_no_ip.py [--root DIR] [--verbose]

Scans every file except the ignored output/private folders (assets-local/,
build/, private/, tools-local/, plus .git/ and __pycache__/). Exit 1 on any
finding, 0 when clean.

Always a failure, even for files .gitignore covers (they must live in an
excluded folder instead):
  - Halo cache files (header 'daeh'...'toof') whatever their extension
  - audio: RIFF/WAVE, raw .pcm/.brr/.adpcm/.xma/.ogg/.mp3/.flac/.wav files
  - mesh / package blobs with this project's or the SNES lane's magic
    (HCEMESH1, HFXMESH1)
  - .map files, disc images (.iso/.xiso/.xbe/.rvz), ROMs and saves (.gba/.sav/.srm)
Failures unless .gitignore covers the file:
  - other binary blobs (NUL bytes) that are not images or the allowed archives
  - images over IMAGE_LIMIT bytes
  - C/C++/assembly sources whose brace initialisers hold more than
    ARRAY_LIMIT numeric literals (generated data tables) or that .incbin data
"""
import argparse
import fnmatch
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXCLUDED_DIRS = {'assets-local', 'build', 'private', 'tools-local'}
SKIP_ANYWHERE = {'.git', '__pycache__'}
IMAGE_EXT = {'.png', '.gif', '.jpg', '.jpeg', '.bmp', '.ico', '.webp', '.tga', '.dds'}
IMAGE_LIMIT = 160 * 1024
ARRAY_LIMIT = 4096
ALWAYS_BAD_EXT = {'.map', '.wav', '.pcm', '.brr', '.adpcm', '.xma', '.ogg', '.mp3', '.flac', '.iso', '.xiso',
                  '.xbe', '.rvz', '.gba', '.sav', '.srm'}
MAGIC = [(b'HCEMESH1', 'extracted render mesh'), (b'HFXMESH1', 'SNES-lane render mesh')]
SOURCE_EXT = {'.c', '.h', '.cpp', '.hpp', '.inc', '.s', '.S'}
NUM = re.compile(rb'(?<![\w.])-?(?:0x[0-9a-fA-F]+|\d+(?:\.\d*)?(?:[eE][-+]?\d+)?)[uUlLfF]*(?![\w.])')


def gitignore_patterns(root):
    pats = []
    gi = root / '.gitignore'
    if gi.is_file():
        for line in gi.read_text(encoding='utf-8', errors='replace').splitlines():
            line = line.strip()
            if line and not line.startswith('#') and not line.startswith('!'):
                pats.append(line)
    return pats


def ignored(rel, pats):
    parts = rel.split('/')
    for p in pats:
        anchored = p.startswith('/')
        p = p.strip('/') if p.endswith('/') or anchored else p
        if '/' in p or anchored:
            if fnmatch.fnmatch(rel, p) or fnmatch.fnmatch(rel, p + '/*') or rel.startswith(p + '/'):
                return True
        else:
            if any(fnmatch.fnmatch(part, p) for part in parts):
                return True
    return False


def biggest_initialiser(data):
    """Largest count of numeric literals inside one top-level { ... } initialiser."""
    best = 0
    n = len(data)
    for m in re.finditer(rb'=\s*\{', data):
        depth, i = 1, m.end()
        while i < n and depth:
            c = data[i]
            if c == 0x7b:
                depth += 1
            elif c == 0x7d:
                depth -= 1
            i += 1
        best = max(best, len(NUM.findall(data, m.end(), i)))
    return best


def scan(root=ROOT, verbose=False):
    root = Path(root).resolve()
    pats = gitignore_patterns(root)
    fails, notes = [], []
    for path in sorted(root.rglob('*')):
        rel = path.relative_to(root).as_posix()
        parts = rel.split('/')
        if parts[0] in EXCLUDED_DIRS or any(p in SKIP_ANYWHERE for p in parts):
            continue
        if not path.is_file():
            continue
        ext = path.suffix.lower()
        size = path.stat().st_size
        with path.open('rb') as f:
            head = f.read(8192)
        is_ignored = ignored(rel, pats)
        reasons = []
        if size >= 2048 and head[:4] == b'daeh':
            with path.open('rb') as f:
                f.seek(2044)
                if f.read(4) == b'toof':
                    reasons.append('Halo cache file')
        if head[:4] == b'RIFF' and head[8:12] == b'WAVE':
            reasons.append('WAV audio')
        for magic, what in MAGIC:
            if head.startswith(magic):
                reasons.append(what)
        if ext in ALWAYS_BAD_EXT:
            reasons.append('%s file' % ext)
        if reasons:
            fails.append((rel, ', '.join(reasons) + (' (even though .gitignore covers it)' if is_ignored else '')))
            continue
        soft = []
        if ext in IMAGE_EXT:
            if size > IMAGE_LIMIT:
                soft.append('image of %d KB (limit %d KB)' % (size >> 10, IMAGE_LIMIT >> 10))
        elif b'\0' in head:
            soft.append('binary blob (%d KB)' % (size >> 10))
        elif ext in SOURCE_EXT:
            data = path.read_bytes()
            if b'.incbin' in data:
                soft.append('.incbin of binary data')
            n = biggest_initialiser(data)
            if n > ARRAY_LIMIT:
                soft.append('generated data table (%d numeric literals in one initialiser)' % n)
        if soft:
            if is_ignored:
                notes.append((rel, '; '.join(soft) + ' - ignored by .gitignore, keep it out of commits'))
            else:
                fails.append((rel, '; '.join(soft)))
    return fails, notes


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--root', type=Path, default=ROOT)
    ap.add_argument('--verbose', action='store_true')
    a = ap.parse_args(argv)
    fails, notes = scan(a.root, a.verbose)
    for rel, why in notes:
        print('note: %s: %s' % (rel, why))
    for rel, why in fails:
        print('FAIL: %s: %s' % (rel, why))
    if fails:
        print('check_no_ip: %d finding(s). Move retail-derived files into assets-local/, build/ or private/.' % len(fails))
        return 1
    print('check_no_ip: clean (%s; excluded %s)' % (a.root, ', '.join(sorted(EXCLUDED_DIRS))))
    return 0


if __name__ == '__main__':
    sys.exit(main())
