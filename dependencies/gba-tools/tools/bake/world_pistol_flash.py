"""Original world-camera pistol emitter provenance and keyed source-fire capture."""
import hashlib
import json

from PIL import Image

import ar_flash

REVISION = 'owned-world-pistol-layers-v1'
ROWS = [10, 11, 12, 13]
KEYS = {(255,0,255),(192,0,192),(128,0,128)}


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def source_layers(cache):
    return json.loads(json.dumps(ar_flash.source_layers(cache,False,stem='pistol')))


def armor_mask(image):
    return bytes(bool(p[3] and p[:3] in KEYS) for p in image.getdata())


def write_receipt(cache, raw, path, out_path):
    fire = raw.crop((0,960,768,1344))
    receipt = dict(renderer_revision=REVISION,camera='world',cache=cache.name,
        layers=source_layers(cache),firing_rows=ROWS,facings=8,cell=[96,96],
        raw_png_sha256=digest(path),raw_fire_rgba_sha256=hashlib.sha256(fire.tobytes()).hexdigest(),
        raw_alpha_sha256=hashlib.sha256(raw.getchannel('A').tobytes()).hexdigest(),
        raw_armor_mask_sha256=hashlib.sha256(armor_mask(raw)).hexdigest())
    out_path('sprites/soldier_pistol_flash_source.json').write_text(json.dumps(receipt,indent=2)+'\n')
    return {'revision':REVISION,'receipt':'sprites/soldier_pistol_flash_source.json'}


def capture_fire():
    """Render the actual four source fire samples; no old recipe or asset input."""
    import bake_soldier_weapons as player
    import halo
    import pixel
    cache = player.weapon_cache('pistol')
    driver = player.soldier.Driver(cache)
    body = player.player_body.Body(player.weapon_cache('assault rifle'))
    weapon, trigger = player.weapon_parts(cache,'pistol')
    aim = player.weapon_parts.aim
    poses = player.Rows(driver,player.CLASS['pistol'],'pistol').poses()
    output = Image.new('RGBA',(768,384))
    for row in ROWS:
        state, world = poses[row]
        if state != 'fire':
            raise ValueError('Original world pistol fire rows changed')
        world = body.grounded(world)
        hand = body.hand_matrix(world)
        parts = body.posed(world)+[player.soldier.transform_part4(part,hand) for part in weapon]
        marker = halo.transform_point(hand,trigger)
        direction = halo.transform_vector(hand,aim)
        for facing in range(8):
            cell,mask = player.render_cell(parts,facing,'fire',marker,player.MUZZLE_FLASH['pistol'],cache,None,direction,'pistol')
            cell.putdata([pixel.TEAM_KEYS[key]+(p[3],) if key and p[3] else p for p,key in zip(cell.getdata(),mask)])
            output.paste(cell,(facing*96,(row-10)*96))
    return output
