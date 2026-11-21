"""Where the owned, read-only source data lives.

Nothing here is written to. The Xbox caches are the user's own disc extraction
(staged by the sibling SNES lane); the tag layouts are Invader's JSON
definitions (GPL-3.0 data, read at run time, never copied into this repo).
Override with environment variables when the folders move:

  HCE_GBA_XBOX_MAPS      folder holding ui.map, beavercreek.map, ...
  HCE_GBA_INVADER_DEFS   invader/src/tag/hek/definition
  HCE_GBA_PC_MAPS        retail PC v7 maps (ui.map, bitmaps.map, the PC MP maps)
  HCE_GBA_PC_HEK_TAGS    optional extracted PC HEK tags (map card fallback)
"""
import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(os.environ.get('HCE_GBA_BAKED_OUT', ROOT / 'assets-local' / 'baked')).resolve()
def is_output_path(path):
    try:parts=Path(path).resolve().relative_to(ROOT).parts
    except ValueError:return False
    return bool(parts) and parts[0] in ('assets-local','build','private')
if not is_output_path(OUT):raise ValueError('Bake output must remain in this project\'s ignored output folders')
PROJECTS = Path(r'C:\Users\Kevin Boggs\Desktop\ClaudeProjects')
SNES = PROJECTS / 'HaloSNES-SuperFX'

# Installer settings (assets-local/installer.json, ignored; see installer/ and
# docs/INSTALLER.md). Precedence: environment variable > installer.json > the
# historical defaults below. HCE_GBA_INSTALLER_CONFIG names another file.
INSTALLER_CONFIG = Path(os.environ.get('HCE_GBA_INSTALLER_CONFIG', ROOT / 'assets-local' / 'installer.json'))


def _installer_settings():
    try:
        data = json.loads(INSTALLER_CONFIG.read_text(encoding='utf-8'))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


_CFG = _installer_settings()


def _setting(env, key, default):
    if os.environ.get(env):
        return Path(os.environ[env])
    if _CFG.get(key):
        return Path(_CFG[key])
    return Path(default)


XBOX_MAPS = _setting('HCE_GBA_XBOX_MAPS', 'xbox_maps',
                     SNES / 'build/installer-v042-owned-sources/staging/xbox/maps')
# PC multiplayer maps (fuel rod gun, flamethrower ...) as the user's own Invader-normalized
# Xbox-v5 intermediates; retail PC v7 caches are not read directly.
PC_V5_MAPS = _setting('HCE_GBA_PC_V5_MAPS', 'pc_v5_maps',
                      PROJECTS / 'Halo64-PC-Expansion/source/build/xbox/disc/maps')
DEFINITIONS = _setting('HCE_GBA_INVADER_DEFS', 'invader_definitions',
                       PROJECTS / 'Halo64/dependencies/invader/src/tag/hek/definition')
# Optional fallback for the six PC-only multiplayer map cards: the user's PC install's
# extracted HEK UI tags (only used when PC_MAPS has no ui.map + bitmaps.map).
PC_HEK_TAGS = _setting('HCE_GBA_PC_HEK_TAGS', 'pc_hek_tags', PROJECTS / 'Halo64-PC-Expansion/assets/tags-pc-ui')
# Retail PC v7 caches (optional): the fuel rod gun's sounds (audio/pcmap.py) and, from ui.map +
# bitmaps.map, the six PC-only multiplayer map cards (pc_bitmap.py).
PC_MAPS = _setting('HCE_GBA_PC_MAPS', 'pc_maps', XBOX_MAPS.parent.parent / 'pc' / 'maps')
PC_CAMPAIGN_MAPS = _setting('HCE_GBA_PC_CAMPAIGN_MAPS', 'pc_campaign_maps', PC_MAPS)


def cache_path(name):
    p = XBOX_MAPS / (name + '.map')
    if not p.is_file() and (PC_V5_MAPS / (name + '.map')).is_file():
        p = PC_V5_MAPS / (name + '.map')
    if not p.is_file():
        raise FileNotFoundError('Owned Xbox cache not found: %s (set HCE_GBA_XBOX_MAPS)' % p)
    return p


def check():
    missing = []
    for name in ('ui', 'beavercreek'):
        if not (XBOX_MAPS / (name + '.map')).is_file():
            missing.append(str(XBOX_MAPS / (name + '.map')))
    if not (DEFINITIONS / 'bitmap.json').is_file():
        missing.append(str(DEFINITIONS))
    return missing
