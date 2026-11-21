"""Regenerate every baked asset into assets-local/baked/ and check it.

    python -B tools/bake/bake_all.py            # everything
    python -B tools/bake/bake_all.py hud menu   # a subset: viewmodels soldier_weapons pickups hud menu sky world preview

Sources: the user's own Xbox caches (ui.map, beavercreek.map) read in place and
Invader's tag layouts; see sources.py. Nothing retail-derived leaves
assets-local/ (git-ignored). Player sheets use the owned multiplayer model and
weapon-class animation graph; the profile changes only source armor-mask pixels.
"""
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.dont_write_bytecode = True

import sources  # noqa: E402

STAGES = ['viewmodels', 'melee', 'soldier_weapons', 'soldier_seated', 'player_palette', 'pickups', 'effects2', 'vehicle_fx', 'streaks', 'flame', 'powerfx', 'impacts', 'supercombine', 'decals', 'tuning', 'hud', 'vehicle_hud', 'font_small', 'menu', 'map_cards', 'sky', 'world', 'scenery']


def main(argv):
    if 'water' in argv:
        print('The authored water tint is not a source bake. Use water_preview explicitly for developer inspection.')
        return 2
    wanted = [a for a in argv if a in STAGES + ['preview', 'check', 'water_preview']] or STAGES + ['preview', 'check']
    if 'water_preview' in wanted and os.environ.get('HCE_GBA_REQUIRE_BAKED') == '1':
        print('Installer builds keep the owned water material; authored water previews are disabled.')
        return 2
    missing = sources.check()
    if missing and any(s in wanted for s in STAGES):
        print('Owned source data not found:')
        for m in missing:
            print('  ', m)
        print('Set HCE_GBA_XBOX_MAPS / HCE_GBA_INVADER_DEFS (see tools/bake/sources.py).')
        return 2
    t0 = time.time()
    sources.OUT.mkdir(parents=True, exist_ok=True)
    if 'viewmodels' in wanted:
        print('== viewmodels (fp models + hands + fp animations, beavercreek.map)')
        import bake_viewmodels
        bake_viewmodels.main()
    if 'melee' in wanted:
        print('== melee (first-person melee frames from the fp melee clips)')
        import bake_melee
        bake_melee.main()
    if 'soldier_weapons' in wanted:
        print('== player sheets per weapon (owned MP model and animation clips)')
        import bake_soldier_weapons
        bake_soldier_weapons.main([])
    if 'soldier_seated' in wanted:
        import bake_soldier_seated
        bake_soldier_seated.main()
    if 'player_palette' in wanted:
        import player_palette
        player_palette.main()
    if 'pickups' in wanted:
        print('== pickups / powerups / effects (world models + particle plates)')
        import bake_pickups
        bake_pickups.main()
    if 'effects2' in wanted:
        print('== effects2 (plasma pistol / fuel rod / flame / pellet effects)')
        import bake_effects2
        bake_effects2.main()
    if 'vehicle_fx' in wanted:
        print('== mounted particles (source Ghost flash and Wraith mortar plates)')
        import bake_vehicle_fx
        bake_vehicle_fx.main()
    if 'streaks' in wanted:
        print('== streaks (projectile / tracer streak art from the projectile tags)')
        import bake_streaks
        bake_streaks.main()
    if 'flame' in wanted:
        print('== flame (flamethrower stream / nozzle / third-person flipbooks, scorch)')
        import bake_flame
        bake_flame.main()
    if 'powerfx' in wanted:
        print('== powerfx (overshield overlay, shield flares, charge sparkle)')
        import bake_powerfx
        bake_powerfx.main()
    if 'impacts' in wanted:
        print('== impacts (impact / detonation / debris particle sequences)')
        import bake_impacts
        bake_impacts.main()
    if 'supercombine' in wanted:
        print('== supercombine (needler super-detonation, pop, shard)')
        import bake_supercombine
        bake_supercombine.main()
    if 'decals' in wanted:
        print('== decals (bullet holes, burns, scorch marks with dither fades)')
        import bake_decals
        bake_decals.main()
    if 'tuning' in wanted:
        print('== tuning (weapon / projectile / damage numbers from the tags)')
        import bake_tuning
        bake_tuning.main()
    if 'hud' in wanted:
        print('== hud (unit/weapon/grenade HUD bitmaps)')
        import bake_hud
        bake_hud.main()
    if 'vehicle_hud' in wanted:
        print('== vehicle HUD (owned mounted-weapon reticles)')
        import bake_vehicle_hud
        bake_vehicle_hud.main()
    if 'font_small' in wanted:
        print('== font_small (original 5 px proportional HUD font)')
        import bake_font_small
        bake_font_small.main()
    if 'menu' in wanted:
        print('== menu (ui.map ring scene, logo, fonts, map card, layout)')
        import bake_menu
        bake_menu.main()
    if 'map_cards' in wanted:
        print('== map cards (ui.map plates + the PC retail ui.map/bitmaps.map plates, or HEK tag, for the six PC maps)')
        import bake_map_cards
        bake_map_cards.main()
    if 'sky' in wanted:
        print('== sky (beavercreek.map sky model: dome, clouds, ring, planets)')
        import bake_sky
        bake_sky.main()
    if 'world' in wanted:
        print('== world (Battle Creek BSP materials, vertex lightmap colours, glowing powerups)')
        import bake_world
        bake_world.main()
    if 'water_preview' in wanted:
        print('== developer water preview (authored tint and animation; replaces source water only by explicit request)')
        import bake_water
        bake_water.main(allow_preview=True)
    if 'scenery' in wanted:
        print('== scenery (placed scenario objects -> HFXMESH1)')
        import bake_scenery
        bake_scenery.main()
    if 'preview' in wanted:
        print('== preview')
        import preview
        preview.main()
    rc = 0
    if 'check' in wanted:
        print('== check')
        import check_baked
        rc = check_baked.main()
    print('done in %.0fs -> %s' % (time.time() - t0, sources.OUT))
    return rc


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
