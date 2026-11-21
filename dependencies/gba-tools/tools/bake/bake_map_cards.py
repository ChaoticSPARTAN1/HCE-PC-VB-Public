"""Bake the multiplayer map cards (96x64) from the owned ui.map for the setup screens.

    python -B tools/bake/bake_map_cards.py            -> assets-local/baked/menu/map_<cook name>.png

ui\\shell\\bitmaps\\mp_map_grafix holds 14 plates: the 13 Xbox maps in the
original menu order, then a "?" plate. tools/cook_art.py picks up every
menu/map_<cook name>.png. Battle Creek keeps bake_menu.py's map_battle_creek.png.
The six PC-only maps have no plate in the Xbox ui.map (nor in its normalized PC
copy). Their cards come from the 21-plate PC mp_map_grafix, with the frame index
the PC menu uses per map (multiplayer_game_set_bitmap_for_map), read from:
  1. the user's retail PC maps folder (sources.PC_MAPS, the installer's "PC
     retail maps" folder): ui.map (cache v7) + bitmaps.map, via pc_bitmap.py;
  2. otherwise an extracted HEK tag ui\\shell\\bitmaps\\mp_map_grafix.bitmap
     under sources.PC_HEK_TAGS (optional fallback), via hek_bitmap.py.
Both are opened read-only. With neither, the six cards are skipped with a note.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import halo  # noqa: E402
import pixel  # noqa: E402
from common import out_path  # noqa: E402
from bake_menu import bake_map_card  # noqa: E402

PLATES = ['beavercreek', 'sidewinder', 'damnation', 'ratrace', 'prisoner', 'hangemhigh', 'chillout',
          'carousel', 'boardingaction', 'bloodgulch', 'wizard', 'putput', 'longest']
# PC-only maps -> frame index in the PC 21-plate mp_map_grafix (the PC menu's
# multiplayer_game_set_bitmap_for_map table, as traced by the SNES lane's ui_map_art.py).
PC_PLATES = {'icefields': 13, 'deathisland': 14, 'dangercanyon': 15, 'infinity': 16, 'timberland': 17, 'gephyrophobia': 18}
PC_TAG = 'ui/shell/bitmaps/mp_map_grafix.bitmap'      # HEK tag file, relative to sources.PC_HEK_TAGS
PC_TAG_NAME = 'ui\\shell\\bitmaps\\mp_map_grafix'      # bitm tag path in the retail PC ui.map


def pc_plates():
    """(plates, source description) for the six PC maps, or (None, [reasons])."""
    import sources
    tried = []
    try:
        import pc_bitmap
        plates = pc_bitmap.read_plates(sources.PC_MAPS, PC_TAG_NAME)
        return plates, 'PC retail ui.map + bitmaps.map in %s' % sources.PC_MAPS
    except (OSError, ValueError, KeyError) as e:
        tried.append('PC retail maps folder %s: %s' % (sources.PC_MAPS, e))
    tag = sources.PC_HEK_TAGS / PC_TAG
    if tag.is_file():
        try:
            import hek_bitmap
            return hek_bitmap.read_bitmap_tag(tag), 'PC HEK tag %s' % tag
        except (OSError, ValueError, KeyError) as e:
            tried.append('PC HEK tag %s: %s' % (tag, e))
    else:
        tried.append('PC HEK tag %s: not found' % tag)
    return None, tried


def main():
    cache = halo.Cache('ui')
    for i, key in enumerate(PLATES):
        if key == 'beavercreek':
            continue
        card, n = bake_map_card(cache, i)
        pixel.save(card, out_path('menu/map_%s.png' % key))
        print('%s: plate %d, %d colours' % (key, i, n))
    plates, source = pc_plates()
    if plates is None:
        print('PC map cards skipped (%s): no 21-plate mp_map_grafix found.' % ', '.join(PC_PLATES))
        for reason in source:
            print('  ', reason)
        print('  Set the installer\'s "PC retail maps" folder (ui.map + bitmaps.map; HCE_GBA_PC_MAPS),'
              ' or optionally a PC HEK tags folder (HCE_GBA_PC_HEK_TAGS).')
        return 0
    print('PC mp_map_grafix: %d plates from %s' % (len(plates), source))
    for key, index in PC_PLATES.items():
        if index >= len(plates):
            print('%s: plate %d missing in the PC bitmap' % (key, index))
            continue
        card, n = bake_map_card(cache, image=plates[index])
        pixel.save(card, out_path('menu/map_%s.png' % key))
        print('%s: PC plate %d, %d colours' % (key, index, n))
    return 0


if __name__ == '__main__':
    sys.exit(main())
