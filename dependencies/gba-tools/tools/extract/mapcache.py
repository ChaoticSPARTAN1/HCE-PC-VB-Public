"""Open and validate owned Halo CE caches by path (read-only).

Header checks read only the first 2 KB; nothing here ever opens a cache for
writing. Full decoding goes through tools/bake/halo.py (the reviewed CC0 readers
and Invader field layouts) via PathCache, a halo.Cache that takes a file path
instead of resolving a name through tools/bake/sources.py.
"""
import struct
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
BAKE = ROOT / 'tools' / 'bake'
if str(BAKE) not in sys.path:
    sys.path.insert(0, str(BAKE))

# Halo CE multiplayer set: cache name, display name, origin (same registry as the
# SNES lane's tools/map_source.py, restated here; nothing is imported from it).
MULTIPLAYER = [
    ('beavercreek', 'Battle Creek', 'xbox'), ('bloodgulch', 'Blood Gulch', 'xbox'),
    ('boardingaction', 'Boarding Action', 'xbox'), ('carousel', 'Derelict', 'xbox'),
    ('chillout', 'Chill Out', 'xbox'), ('damnation', 'Damnation', 'xbox'),
    ('hangemhigh', "Hang 'Em High", 'xbox'), ('longest', 'Longest', 'xbox'),
    ('prisoner', 'Prisoner', 'xbox'), ('putput', 'Chiron TL-34', 'xbox'),
    ('ratrace', 'Rat Race', 'xbox'), ('sidewinder', 'Sidewinder', 'xbox'),
    ('wizard', 'Wizard', 'xbox'),
    ('dangercanyon', 'Danger Canyon', 'pc'), ('deathisland', 'Death Island', 'pc'),
    ('gephyrophobia', 'Gephyrophobia', 'pc'), ('icefields', 'Ice Fields', 'pc'),
    ('infinity', 'Infinity', 'pc'), ('timberland', 'Timberland', 'pc'),
]
DISPLAY = {n: d for n, d, _ in MULTIPLAYER}
ORIGIN = {n: o for n, _, o in MULTIPLAYER}
MAX_FILE = 65 << 20          # compressed Xbox caches of the MP set are 14..35 MB
MAX_PC_FILE = 160 << 20      # retail PC v7 caches are uncompressed


class CacheError(ValueError):
    pass


def header(path):
    """Parse the 2 KB cache header. Returns dict(version, name, build, type, size, declared)."""
    path = Path(path)
    size = path.stat().st_size
    if size <= 2048:
        raise CacheError('%s: too small for a cache' % path.name)
    with path.open('rb') as f:          # read-only
        h = f.read(2048)
    if h[:4] != b'daeh' or h[2044:2048] != b'toof':
        raise CacheError('%s: not a Halo cache (header/footer signature)' % path.name)
    version, declared = struct.unpack_from('<II', h, 4)
    name = h[32:64].split(b'\0', 1)[0].decode('ascii', 'replace')
    build = h[64:96].split(b'\0', 1)[0].decode('ascii', 'replace')
    kind = struct.unpack_from('<H', h, 96)[0]
    return dict(version=version, name=name, build=build, type=kind, size=size, declared=declared)


def validate(path, expect_name=None, versions=(5,), multiplayer=True):
    """Header-level validation. Returns the header dict or raises CacheError."""
    h = header(path)
    if h['version'] not in versions:
        raise CacheError('%s: cache version %d, expected %s' % (Path(path).name, h['version'], '/'.join(map(str, versions))))
    limit = MAX_FILE if h['version'] == 5 else MAX_PC_FILE
    if h['size'] > limit:
        raise CacheError('%s: %d bytes exceeds the %d MB bound' % (Path(path).name, h['size'], limit >> 20))
    if expect_name and h['name'] != expect_name:
        raise CacheError('%s: internal name %r differs from %r' % (Path(path).name, h['name'], expect_name))
    if multiplayer and h['type'] != 1:
        raise CacheError('%s: not a multiplayer cache (type %d)' % (Path(path).name, h['type']))
    return h


def scan_folder(folder, names, versions=(5,)):
    """{name: (path, header) or (path, error string)} for each expected cache name."""
    out = {}
    folder = Path(folder)
    for n in names:
        p = folder / (n + '.map')
        if not p.is_file():
            out[n] = (p, 'missing')
            continue
        try:
            out[n] = (p, validate(p, n, versions, multiplayer=(n != 'ui')))
        except (OSError, CacheError) as e:
            out[n] = (p, str(e))
    return out


def open_cache(path, name=None):
    import halo
    from cc0 import xboxmap

    class PathCache(halo.Cache):
        def __init__(self, path, name=None):          # mirrors halo.Cache.__init__, path given
            self.path = Path(path)
            self.name = name or self.path.stem
            self.defs = halo.definitions()
            self.map = xboxmap.XboxMap(self.path)
            self.by_name = {(t.group_name, t.name): t for t in self.map.tags}
            self._fields = {}
            self._images = {}

    return PathCache(path, name)
