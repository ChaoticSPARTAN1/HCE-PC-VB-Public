"""Per-map ROM budget gate: report each packed map's ROM bytes and refuse a ROM over budget.

    python -B tools/map_budget.py build/halo-ce-gba-quick-battle.elf beavercreek bloodgulch ...

Budget (docs: bigmaps survey): at most 1.0 MB of ROM for a small map and
2.0 MB for a large outdoor map (tools/cook_map.py PROFILES), 3.0 MB for the two
largest (Death Island, Infinity: their collision and geometry alone are about
2 MB; the bigmaps survey estimated ~3 MB each before trimming), and the whole
ROM within the 32 MB cartridge window. Per-map bytes are the sizes of the
<map>_* symbols in the linked ELF (tools/pack_maps.py names them that way).
MAP_BUDGET=warn reports without failing.
"""
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.dont_write_bytecode = True

SMALL, LARGE, XLARGE, ROM_MAX = 1 << 20, 2 << 20, 3 << 20, 32 << 20
XL_MAPS = {'deathisland', 'infinity'}


def main(argv):
    if len(argv) < 2:
        raise SystemExit(__doc__)
    elf, keys = Path(argv[0]), argv[1:]
    try:
        from cook_map import PROFILES
    except Exception:                     # cooker deps missing: treat every map as small
        PROFILES = {}
    nm = os.environ.get('NM') or str(Path(os.environ.get('DEVKITARM', 'C:/msys64/opt/devkitpro/devkitARM')) / 'bin' / 'arm-none-eabi-nm')
    out = subprocess.run([nm, '-S', '--size-sort', str(elf)], capture_output=True, text=True, check=True).stdout
    per = {k: 0 for k in keys}
    for line in out.splitlines():
        parts = line.split()
        if len(parts) != 4:
            continue
        size, name = int(parts[1], 16), parts[3]
        for k in keys:
            if name.startswith(k + '_') or name == 'map_' + k:
                per[k] += size
                break
    rom = elf.with_suffix('.gba')
    rom_size = rom.stat().st_size if rom.is_file() else 0
    bad = []
    for k in keys:
        cap = XLARGE if k in XL_MAPS else LARGE if k in PROFILES else SMALL
        flag = 'OK' if per[k] <= cap else 'OVER'
        print('map_budget: %-15s %8d KB of %4d KB  %s' % (k, per[k] // 1024, cap // 1024, flag))
        if per[k] > cap:
            bad.append(k)
    print('map_budget: maps total %d KB; ROM %d KB of %d KB' % (sum(per.values()) // 1024, rom_size // 1024, ROM_MAX // 1024))
    if rom_size > ROM_MAX:
        raise SystemExit('map_budget: ROM exceeds the 32 MiB hardware address window')
    if bad and os.environ.get('MAP_BUDGET') != 'warn':
        raise SystemExit('map_budget: over budget: %s (MAP_BUDGET=warn to report only)' % ', '.join(bad))


if __name__ == '__main__':
    main(sys.argv[1:])
