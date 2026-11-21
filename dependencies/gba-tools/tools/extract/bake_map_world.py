"""Bake one map's world materials and vertex light from its owned cache (any MP map).

    python -B tools/extract/bake_map_world.py bloodgulch [--cache path] [--out dir]

Runs tools/bake/bake_world.py's material compositing and lightmap sampling
(bsp_materials -> bake_materials -> bake_vertex_light) against the named cache
and writes assets-local/baked/maps/<map>/world/ (mat_NN.png, materials.json,
vertex_light.bin/.json). Material and vertex order equal render_mesh.bin's
(lightmap block -> material, empty materials skipped), so the cooker can pair
them. Battle Creek's full bake (water frames, scenery, glowing powerups) stays
in tools/bake/bake_all.py -> assets-local/baked/world/.
"""
import argparse
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.dont_write_bytecode = True
import mapcache  # noqa: E402

BAKED_MAPS = mapcache.ROOT / 'assets-local' / 'baked' / 'maps'


def world_dir(name):
    """Baked world folder for a map: Battle Creek keeps bake_all's folder."""
    if name == 'beavercreek':
        return mapcache.ROOT / 'assets-local' / 'baked' / 'world'
    return BAKED_MAPS / name / 'world'


def bake(name, cache_path, out_root=None, log=print, materials_only=False):
    import common
    import bake_world
    bake_world.STRICT_EMISSIVE = True       # see bake_world.strict_emissive
    root = Path(out_root) if out_root else BAKED_MAPS / name
    saved = common.OUT
    common.OUT = root                       # out_path()/write_json() resolve under root/world/...
    try:
        cache = mapcache.open_cache(cache_path, name)
        bsp, lm_bitmap, mats = bake_world.bsp_materials(cache)
        rows = bake_world.bake_materials(cache, mats)
        summary = dict(count=len(rows), emissive=sum(1 for r in rows if r['emissive']),
                       water=sum(1 for r in rows if r['water']), alpha_test=sum(1 for r in rows if r['alpha_test']),
                       no_draw=sum(1 for r in rows if r.get('no_draw')))
        common.write_json('world/materials.json', dict(
            source='%s.map BSP %s; material order = render_mesh.bin (lightmap block -> material, empty materials skipped)' % (name, bsp.name),
            summary=summary, materials=rows))
        receipt = bake_world.bake_vertex_light(cache, lm_bitmap, mats) if not materials_only else dict(vertices='kept')
    finally:
        common.OUT = saved
    log('%s world bake: %s, %s vertex colours -> %s' % (name, summary, receipt['vertices'], root / 'world'))
    return summary


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('map')
    ap.add_argument('--cache', type=Path)
    ap.add_argument('--out', type=Path, help='output root (world/ is created inside)')
    ap.add_argument('--materials-only', action='store_true', help='re-bake materials; keep the existing vertex light')
    a = ap.parse_args(argv)
    import extract_map
    path = a.cache or extract_map.find_cache(a.map, extract_map.default_folders())
    bake(a.map, path, a.out, materials_only=a.materials_only)
    return 0


if __name__ == '__main__':
    sys.exit(main())
