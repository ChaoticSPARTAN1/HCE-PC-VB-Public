"""Bind world pistol display pixels to original world-camera emitter layers."""
import hashlib
import json
import sys
from pathlib import Path

from PIL import Image

KEYS = {(255,0,255),(192,0,192),(128,0,128)}
_FIRE = None


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def mapped(raw, colors):
    colors = [tuple(c) for c in colors if tuple(c) not in KEYS]
    if not colors or len(colors)>93:
        raise ValueError('Invalid declared source player palette')
    carrier = Image.new('P',(1,1))
    carrier.putpalette([v for rgb in colors+[colors[-1]]*(256-len(colors)) for v in rgb])
    quant = raw.convert('RGB').quantize(palette=carrier,dither=Image.Dither.NONE).convert('RGB')
    result = Image.new('RGBA',raw.size)
    result.putdata([p if not p[3] or p[:3] in KEYS else q+(p[3],) for p,q in zip(raw.getdata(),quant.getdata())])
    return result


def bind_output(baked, policy):
    folder = Path(baked)
    path = folder/'sprites/soldier_pistol_flash_source.json'
    meta = json.loads(path.read_text())
    if sha(folder/'preview/source_soldier_pistol.png') != meta.get('raw_png_sha256'):
        raise ValueError('World pistol needs its current source bake receipt before quantization')
    meta['palette_policy'] = policy
    meta['output_png_sha256'] = sha(folder/'sprites/soldier_pistol.png')
    path.write_text(json.dumps(meta,indent=2)+'\n')


def validate(baked):
    global _FIRE
    folder = Path(baked)
    metadata = folder/'sprites/soldier_pistol_flash_source.json'
    meta = json.loads(metadata.read_text())
    if (meta.get('renderer_revision')!='owned-world-pistol-layers-v1' or meta.get('camera')!='world' or
            meta.get('firing_rows')!=[10,11,12,13] or meta.get('facings')!=8 or meta.get('cell')!=[96,96]):
        raise ValueError('World pistol needs the original world-camera source-layer bake')
    display_meta=json.loads((folder/'sprites/soldier_pistol.json').read_text())
    if display_meta.get('world_flash')!={'revision':'owned-world-pistol-layers-v1','receipt':'sprites/soldier_pistol_flash_source.json'}:
        raise ValueError('World pistol display metadata lacks current source effect provenance')
    bake_tools = str(Path(__file__).resolve().parent/'bake')
    if bake_tools not in sys.path:sys.path.insert(0,bake_tools)
    import world_pistol_flash
    import common
    if meta.get('layers')!=world_pistol_flash.source_layers(common.weapon_cache('pistol')):
        raise ValueError('World pistol emitters differ from original camera-specific tags')
    source_path = folder/'preview/source_soldier_pistol.png'
    output_path = folder/'sprites/soldier_pistol.png'
    if sha(source_path)!=meta.get('raw_png_sha256') or sha(output_path)!=meta.get('output_png_sha256'):
        raise ValueError('World pistol source/display receipt is stale')
    with Image.open(source_path) as image:raw=image.convert('RGBA')
    with Image.open(output_path) as image:output=image.convert('RGBA')
    if raw.size!=(768,3072) or output.size!=raw.size:
        raise ValueError('World pistol source/display geometry changed')
    if (raw.getchannel('A').tobytes()!=output.getchannel('A').tobytes() or
            world_pistol_flash.armor_mask(raw)!=world_pistol_flash.armor_mask(output)):
        raise ValueError('World pistol source alpha or armor keys changed')
    fire = raw.crop((0,960,768,1344))
    if (hashlib.sha256(fire.tobytes()).hexdigest()!=meta.get('raw_fire_rgba_sha256') or
            hashlib.sha256(raw.getchannel('A').tobytes()).hexdigest()!=meta.get('raw_alpha_sha256') or
            hashlib.sha256(world_pistol_flash.armor_mask(raw)).hexdigest()!=meta.get('raw_armor_mask_sha256')):
        raise ValueError('World pistol source pixel proof changed')
    if _FIRE is None:_FIRE=world_pistol_flash.capture_fire().tobytes()
    if fire.tobytes()!=_FIRE:
        raise ValueError('World pistol firing pixels do not match the current original source renderer')
    palette_path = folder/'sprites/player_palette.json'
    palette = json.loads(palette_path.read_text())
    policy = meta.get('palette_policy',{})
    if (policy!=palette.get('palette_policy') or policy.get('revision')!='declared-source-player-bank-v1' or
            policy.get('selection') not in ('fresh-source-histogram','preserved-declared-bank') or
            policy.get('colors_sha256')!=hashlib.sha256(json.dumps(palette['colors']).encode()).hexdigest()):
        raise ValueError('World pistol shared-bank policy is missing or stale')
    mask=palette.get('mask_receipts',{}).get('soldier_pistol',{})
    if mask!={'source_sha256':meta['raw_png_sha256'],'output_sha256':meta['output_png_sha256']}:
        raise ValueError('World pistol shared-palette source/output audit is stale')
    if mapped(raw,palette['colors']).tobytes()!=output.tobytes():
        raise ValueError('World pistol pixels were substituted after declared-palette conversion')
    return dict(files={relative:{'sha256':sha(folder/relative)} for relative in (
        'sprites/soldier_pistol_flash_source.json','sprites/soldier_pistol.json',
        'sprites/soldier_pistol.png','preview/source_soldier_pistol.png','sprites/player_palette.json')})
