"""Shared names, paths and small helpers for the bakers."""
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import sources  # noqa: E402

OUT = sources.OUT

# (asset name, source weapon tag stem). The tag lives at weapons\\<stem>\\<stem>.
WEAPONS = [
    ('pistol', 'pistol'),
    ('assault_rifle', 'assault rifle'),
    ('sniper_rifle', 'sniper rifle'),
    ('rocket_launcher', 'rocket launcher'),
    ('needler', 'needler'),
    ('plasma_rifle', 'plasma rifle'),
    ('shotgun', 'shotgun'),
    ('plasma_pistol', 'plasma pistol'),
    ('fuel_rod', 'plasma_cannon'),        # Halo PC's fuel rod gun tag name
    ('flamethrower', 'flamethrower'),
]
# Which owned cache holds each weapon's tags: the Xbox Battle Creek cache for the
# originals; the user's Invader-normalized v5 copy of a PC multiplayer map
# (sources.PC_V5_MAPS) for the PC-only fuel rod gun (flamethrower also has its
# fire/overheat clips only there).
WEAPON_MAP = {'plasma_cannon': 'dangercanyon', 'flamethrower': 'dangercanyon'}
FIRE_CLIPS = {
    'pistol': 'first-person fire-1',
    'assault rifle': 'first-person firing',
    'sniper rifle': 'first-person fire-1',
    'rocket launcher': 'first-person fire-1',
    'needler': 'first-person fire-1',
    'plasma rifle': 'first-person fire-1',
    'shotgun': 'first-person fire-1',
    'plasma pistol': 'first-person fire-1',
    'plasma_cannon': 'first-person fire-1',
    'flamethrower': 'first-person idle',   # firing is an overlay: idle pose + flame stream
}
# Held overcharge state for the plasma pistol (weapons/plasma_pistol_charge.png).
CHARGE_CLIPS = {'plasma pistol': 'first-person overcharged'}
MUZZLE_FLASH = {
    'pistol': ('effects\\particles\\flash\\bitmaps\\flash h pistol', 0, 1.0),
    'assault rifle': ('effects\\particles\\flash\\bitmaps\\flash h ar fp', 0, 1.0),
    'sniper rifle': ('effects\\particles\\flash\\bitmaps\\flash h generic muzzle', 0, 1.2),
    'rocket launcher': ('effects\\particles\\flash\\bitmaps\\flash h generic muzzle', 0, 1.4),
    'needler': None,
    'plasma rifle': ('effects\\particles\\energy\\bitmaps\\flash c generic muzzle', 0, 0.9),
    'shotgun': ('effects\\particles\\flash\\bitmaps\\flash h generic muzzle', 0, 1.5),
    'plasma pistol': ('effects\\particles\\energy\\bitmaps\\flash c generic muzzle', 0, 0.9),
    'plasma_cannon': ('effects\\particles\\energy\\bitmaps\\flash c generic muzzle', 0, 1.3),
    'flamethrower': ('effects\\particles\\flash\\bitmaps\\burning flame', 0, 1.6),
}
# Biped animation class per weapon (cyborg MP graph: 'stand <class> idle' / 'move-front').
BIPED_CLASS = {
    'pistol': 'pistol', 'assault rifle': 'rifle', 'sniper rifle': 'rifle', 'rocket launcher': 'missile',
    'needler': 'rifle', 'plasma rifle': 'rifle', 'shotgun': 'rifle', 'plasma pistol': 'pistol',
    'plasma_cannon': 'cannon', 'flamethrower': 'flame',
}

_CACHES = {}


def weapon_cache(stem):
    """The halo.Cache that holds this weapon's tags (shared instances)."""
    import halo
    name = WEAPON_MAP.get(stem, 'beavercreek')
    if name not in _CACHES:
        _CACHES[name] = halo.Cache(name)
    return _CACHES[name]


def out_path(rel):
    p = OUT / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def write_json(rel, data):
    p = out_path(rel)
    p.write_text(json.dumps(data, indent=2) + '\n')
    return p


class Timer:
    def __init__(self, label):
        self.label = label

    def __enter__(self):
        self.t = time.time()
        return self

    def __exit__(self, *a):
        print('  %-40s %.1fs' % (self.label, time.time() - self.t), flush=True)


def weapon_fp(cache, stem):
    """(weapon tag, fp model tag, fp animation graph) for a weapon tag stem like 'assault rifle'."""
    wt = cache.tag('weap', 'weapons\\%s\\%s' % (stem, stem))
    wf = cache.fields('Weapon')
    graph = cache.dependency(wt.address + wf['first person animations'], 'antr')
    model = cache.dependency(wt.address + wf['first person model'], 'mode')
    return wt, model, graph
