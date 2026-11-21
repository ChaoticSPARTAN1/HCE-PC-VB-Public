"""Bake mounted reticles from each mounted weapon's own HUD interface."""
import json
import struct
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from PIL import Image
import halo
import bake_hud
from common import out_path
sys.path.insert(0,str(Path(__file__).resolve().parent/'audio'))
import xbox_sound

VEHICLES = [
    ('warthog', 'bloodgulch', r'vehicles\warthog\warthog gun'),
    ('ghost', 'bloodgulch', r'vehicles\ghost\ghost gun'),
    ('scorpion', 'bloodgulch', r'vehicles\scorpion\scorpion cannon'),
    ('banshee', 'deathisland', r'vehicles\banshee\mp_banshee gun'),
    ('rwarthog', 'deathisland', r'vehicles\rwarthog\rwarthog_gun'),
    ('turret', 'deathisland', r'vehicles\c gun turret\mp gun turret gun'),
    ('wraith', 'pc:a50', r'vehicles\wraith\wraith mortar'),
]


def main():
    out = out_path('vehicles/hud')
    out.mkdir(parents=True, exist_ok=True)
    report = {'schema': 'mounted-hud-v1', 'vehicles': {}}
    for key, cache_name, weapon_name in VEHICLES:
        cache = xbox_sound.cache(cache_name)
        weapon = cache.tag('weap', weapon_name)
        hud = cache.dependency(weapon.address + cache.fields('Weapon')['hud interface'], 'wphi')
        if not hud:
            report['vehicles'][key] = {'weapon': weapon_name, 'hud': None, 'reason': 'Source weapon has no HUD interface; no reticle invented'}
            continue
        bake_hud.WPHI[key] = hud.name
        image, colour, bitmap = bake_hud.reticle_source(cache, key)
        reduced = bake_hud.maxpool_fit(image, 16, 16, threshold=0.45, colour=colour, use_lum=True)
        reduced.save(out / (key + '.png'))
        overlay_info = []
        for crosshair in cache.block(hud.address + cache.fields('WeaponHUDInterface')['crosshairs'], 'WeaponHUDInterfaceCrosshair', 64):
            cf = cache.fields('WeaponHUDInterfaceCrosshair')
            for overlay in cache.block(crosshair + cf['crosshair overlays'], 'WeaponHUDInterfaceCrosshairOverlay', 64):
                fields = cache.fields('WeaponHUDInterfaceCrosshairOverlay')
                row = {'sequence': struct.unpack('<h', cache.read(overlay + fields['sequence index'], 2))[0]}
                if 'anchor offset' in fields:
                    row['source_anchor_offset'] = list(struct.unpack('<2h', cache.read(overlay + fields['anchor offset'], 4)))
                overlay_info.append(row)
        report['vehicles'][key] = {'cache': cache_name, 'weapon': weapon_name, 'hud': hud.name,
                                    'bitmap': bitmap, 'default_rgb': colour, 'file': key + '.png',
                                    'source_size': list(image.size), 'target_size': [16, 16], 'overlays': overlay_info,
                                    'rule': 'Source aim-reticle silhouette; max coverage to 16x16; no added centre dot or hand-drawn substitute'}
        print(key, hud.name, bitmap)
    report['vehicles']['warthog_mp'] = dict(report['vehicles']['warthog'], alias='warthog')
    (out / 'manifest.json').write_text(json.dumps(report, indent=2) + '\n')


if __name__ == '__main__':
    main()
