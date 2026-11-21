"""Stable source sampling for the world palette, independent of render-only FX.

The player render dictionary adds directional clips after the original 32 rows.
Mounted particles and the mortar ribbon have their own protected/additive paths.
Adding those render inputs must not silently change terrain quantization.
"""
import hashlib
import json
from pathlib import Path
from PIL import Image

SCHEMA = 'hce-gba-world-palette-basis-v1'
PLAYER_ROWS = 32
PLAYER_CELL = 96
SKY_BUDGETS = {'damnation': 15}  # Authored world-palette allocation, not a game colour table.
SOURCE_TOOLS = ('tools/bake_palette_basis.py', 'tools/bake/bake_soldier_weapons.py',
                'tools/bake/player_body.py', 'tools/bake/soldier.py', 'tools/bake/muzzle.py',
                'tools/bake/pixel.py', 'tools/bake/raster.py', 'tools/bake/halo.py',
                'tools/bake/common.py', 'tools/palette_basis.py')


def images(art):
    folder = art.BAKED / 'palette_basis'
    manifest = json.loads((folder / 'manifest.json').read_text())
    if manifest.get('schema') != 'hce-gba-source-world-palette-inputs-v1' or not manifest.get('display_outputs_unchanged'):
        raise ValueError('World palette source sampling recipe is missing or stale')
    names = {'soldier_' + name for name in art.WEAPONS} | {'soldier_seated'}
    if set(manifest['source_raw_sha256']) != names or set(manifest['images']) != names:
        raise ValueError('World palette source inventory changed')
    if set(manifest['tool_sha256']) != set(SOURCE_TOOLS):
        raise ValueError('World palette tool inventory changed')
    for name, digest in manifest['source_raw_sha256'].items():
        source = art.BAKED / 'preview' / ('source_' + name + '.png')
        if hashlib.sha256(source.read_bytes()).hexdigest() != digest:
            raise ValueError('World palette raw source changed; rebake palette inputs: ' + name)
    for name, digest in manifest['tool_sha256'].items():
        if hashlib.sha256((art.ROOT / name).read_bytes()).hexdigest() != digest:
            raise ValueError('World palette sampling code changed; rebake palette inputs: ' + name)
    result = []
    for name, image in art.world_sprite_images():
        if name == 'vehicle_fx':
            continue
        if name.startswith('soldier_'):
            record = manifest['images'][name]
            path = folder / record['file']
            if path.name != name + '.png' or path.parent != folder:
                raise ValueError('Invalid world palette source image path')
            if hashlib.sha256(path.read_bytes()).hexdigest() != record['png_sha256']:
                raise ValueError('World palette source image changed: ' + name)
            image = Image.open(path).convert('RGBA')
            if image.size != (8 * PLAYER_CELL, PLAYER_ROWS * PLAYER_CELL):
                raise ValueError('World palette requires the complete source player base: ' + name)
            image = image.crop((0, 0, image.width, PLAYER_ROWS * PLAYER_CELL))
        result.append((name, image))
    return result


def streak_specs(art):
    specs, _ = art.streak_specs()
    return {name: spec for name, spec in specs.items() if name != 'wraith_mortar'}


def streak_swatches(art):
    colors = []
    for spec in streak_specs(art).values():
        colors += [spec['head']] * 24 + [color for color in spec['tail'][:2] for _ in range(12)]
    image = Image.new('RGBA', (len(colors), 1))
    image.putdata([tuple(color) + (255,) for color in colors])
    return image


def sky(path):
    """Quantize the owned panorama into its declared GBA palette allocation."""
    path = Path(path)
    if not path.is_file():
        return None, dict(present=False)
    meta_path = path.with_suffix('.json')
    metadata = json.loads(meta_path.read_text())
    image = Image.open(path).convert('RGB')
    if list(image.size) != [metadata['width'], metadata['height']]:
        raise ValueError('Sky source dimensions changed: ' + str(path))
    name = path.stem.removesuffix('_sky')
    capacity = 15 if metadata.get('fallback') else SKY_BUDGETS.get(name, 47)
    if len(set(image.getdata())) > capacity:
        image = image.quantize(colors=capacity, method=Image.Quantize.MEDIANCUT,
                               dither=Image.Dither.NONE).convert('RGB')
    proof = dict(present=True, map=name, capacity=capacity,
                 source_fallback=bool(metadata.get('fallback')),
                 source_png_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                 source_metadata_sha256=hashlib.sha256(meta_path.read_bytes()).hexdigest(),
                 sampled_rgb_sha256=hashlib.sha256(image.tobytes()).hexdigest(),
                 rule='Owned panorama median cut in its authored GBA allocation; source fog and ring retained')
    return image, proof


def certificate(art, sprites):
    records = [dict(name=name, size=list(image.size),
                    rgba_sha256=hashlib.sha256(image.convert('RGBA').tobytes()).hexdigest())
               for name, image in sprites]
    swatches = streak_swatches(art)
    record = dict(schema=SCHEMA, player_rows=PLAYER_ROWS, player_cell=PLAYER_CELL,
                  source_images=records,
                  source_streak_rgba_sha256=hashlib.sha256(swatches.tobytes()).hexdigest(),
                  excluded_render_inputs=['vehicle_fx', 'wraith_mortar'],
                  source_capture_manifest_sha256=hashlib.sha256((art.BAKED / 'palette_basis/manifest.json').read_bytes()).hexdigest(),
                  rule='Source base player clips and standard sprites supply the median cut; mounted source colours are protected after world references are known; render assets are unchanged')
    record['identity'] = hashlib.sha256(json.dumps(record, sort_keys=True).encode()).hexdigest()
    return record
