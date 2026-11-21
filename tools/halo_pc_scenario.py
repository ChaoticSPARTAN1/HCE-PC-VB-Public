"""Read the selected retail PC cache's native multiplayer scenario in place."""

import hashlib
from pathlib import Path
import sys


def retail_scenario(gba, retail_maps, key):
    paths = (gba / "tools/extract", gba / "tools/bake/audio")
    original_path = sys.path.copy()
    sys.path[:0] = [str(path) for path in paths]
    try:
        from extract_map import Extractor
        from mapcache import validate
        from pcmap import PCCache
    finally:
        sys.path[:] = original_path

    path = Path(retail_maps) / f"{key}.map"
    header = validate(path, key, versions=(7,))
    cache = PCCache(key, retail_maps)
    if len(cache.map.data) != header["size"] or cache.map.name != key:
        raise ValueError(f"{key}: the selected retail PC source changed during import")
    scenarios = [tag for tag in cache.map.tags if tag.group_name == "scnr"]
    if len(scenarios) != 1:
        raise ValueError(f"{key}: expected one retail PC scenario")

    # The BSP/collision stay Xbox on common maps. These readers only use the
    # selected PC scenario and its item-collection and placement dependencies.
    source = Extractor.__new__(Extractor)
    source.c = cache
    source.scen = scenarios[0].address
    digest = hashlib.sha256(cache.map.data).hexdigest()
    return (source.spawns(), source.netgame_flags(), source.items(), source.objects()["vehicles"]["instances"],
            dict(cache_sha256=digest, cache_build=header["build"], cache_version=header["version"]))
