"""Bake stable world-palette sampling inputs from owned actor source data.

These images are sampled by the terrain quantizer only. Actual player and
first-person display sheets are never overwritten. The fixed authored particle
layer profiles keep later display-flash improvements from requantizing terrain.
"""
import argparse
import hashlib
import json
import sys
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
HERE = ROOT / 'tools/bake'
sys.path[:0] = [str(HERE), str(ROOT / 'tools')]
import bake_soldier_weapons as player
import halo
import muzzle
import pixel
import sources
from common import WEAPONS
from palette_basis import SOURCE_TOOLS

SCHEMA = 'hce-gba-source-world-palette-inputs-v1'
KEYS = ((255, 0, 255), (192, 0, 192), (128, 0, 128))


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def capture_fire(stem):
    """Use the existing authored source-layer profile, with original source poses."""
    if (player.CELL, player.COLS, player.ROWS) != ((96, 96), 8, 32):
        raise ValueError('The base actor layout changed; revise the world-palette recipe')
    cache = player.weapon_cache(stem)
    driver = player.soldier.Driver(cache)
    body = player.player_body.Body(player.weapon_cache('assault rifle'))
    weapon, trigger = player.weapon_parts(cache, stem)
    poses = player.Rows(driver, player.CLASS[stem], stem).poses()
    original = muzzle.composite
    alias = '_world_palette_capture'
    previous = muzzle.MUZZLE.get(alias)
    muzzle.MUZZLE[alias] = muzzle.MUZZLE[stem]

    def palette_flash(image, source, weapon_name, *args, **kwargs):
        return original(image, source, alias if weapon_name == stem else weapon_name, *args, **kwargs)

    image = Image.new('RGBA', (768, 384))
    muzzle.composite = palette_flash
    try:
        for row in range(10, 14):
            state, world = poses[row]
            if state != 'fire':
                raise ValueError('Source actor firing rows changed')
            world = body.grounded(world)
            hand = body.hand_matrix(world)
            parts = body.posed(world) + [player.soldier.transform_part4(part, hand) for part in weapon]
            marker = halo.transform_point(hand, trigger)
            aim = halo.transform_vector(hand, player.weapon_parts.aim)
            for facing in range(8):
                cell, mask = player.render_cell(parts, facing, 'fire', marker,
                    player.MUZZLE_FLASH[stem], cache, None, aim, stem)
                cell.putdata([pixel.TEAM_KEYS[key] + (sample[3],) if key and sample[3] else sample
                              for sample, key in zip(cell.getdata(), mask)])
                image.paste(cell, (facing * 96, (row - 10) * 96))
    finally:
        muzzle.composite = original
        if previous is None:
            del muzzle.MUZZLE[alias]
        else:
            muzzle.MUZZLE[alias] = previous
    return image, dict(source_cache=cache.name, animation_class=player.CLASS[stem],
                       profile=muzzle.MUZZLE[stem], source_body=body.receipt(),
                       rows=[10, 11, 12, 13], facings=8,
                       rgba_sha256=hashlib.sha256(image.tobytes()).hexdigest())


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, default=sources.OUT / 'palette_basis')
    args = parser.parse_args(argv)
    output = args.out.resolve()
    if not sources.is_output_path(output):
        raise ValueError('Palette samples must stay in ignored project output folders')
    protected = [sources.OUT.resolve()] + [(sources.OUT / name).resolve()
                for name in ('sprites', 'weapons', 'preview', 'players')]
    if any(output == path or (path != sources.OUT.resolve() and output.is_relative_to(path))
           for path in protected):
        raise ValueError('Palette sampling cannot overwrite display or raw-render folders')
    names = ['soldier_' + name for name, _ in WEAPONS] + ['soldier_seated']
    raw_paths = {name: sources.OUT / 'preview' / ('source_' + name + '.png') for name in names}
    inputs = {name: digest(path) for name, path in raw_paths.items()}
    display_paths = [sources.OUT / 'sprites' / (name + '.png') for name in names]
    display_before = {path.name: digest(path) for path in display_paths if path.is_file()}
    images = {name: Image.open(raw_paths[name]).convert('RGBA') for name in names}
    captures = {}
    output.mkdir(parents=True, exist_ok=True)
    for asset, stem in (('assault_rifle', 'assault rifle'), ('pistol', 'pistol')):
        fire, captures[asset] = capture_fire(stem)
        image = images['soldier_' + asset]
        if image.size != (768, 3072):
            raise ValueError('Source actor base sheet changed: ' + asset)
        image.paste(fire, (0, 960))
        fire.save(output / (asset + '_palette_fire.png'))
    master = Image.new('RGB', (768, sum(images[name].height for name in names)))
    y = 0
    for name in names:
        image = images[name]
        sample = Image.new('RGB', image.size)
        sample.putdata([color[:3] if color[3] and color[:3] not in KEYS else (0, 0, 0)
                        for color in image.getdata()])
        master.paste(sample, (0, y))
        y += image.height
    table = master.quantize(colors=93, method=Image.Quantize.MEDIANCUT).getpalette()[:93 * 3]
    colors = [tuple(table[index:index + 3]) for index in range(0, len(table), 3)]
    colors = list(KEYS) + [color for color in colors if color not in KEYS]
    carrier = Image.new('P', (1, 1))
    flat = [channel for color in colors for channel in color]
    carrier.putpalette(flat + [0] * (768 - len(flat)))
    records = {}
    for name in names:
        image = images[name]
        quant = image.convert('RGB').quantize(palette=carrier, dither=Image.Dither.NONE).convert('RGB')
        pixels = [color if color[:3] in KEYS or not color[3] else mapped + (color[3],)
                  for color, mapped in zip(image.getdata(), quant.getdata())]
        result = Image.new('RGBA', image.size)
        result.putdata(pixels)
        path = output / (name + '.png')
        result.save(path)
        records[name] = dict(file=path.name, size=list(result.size), png_sha256=digest(path),
                             rgba_sha256=hashlib.sha256(result.tobytes()).hexdigest())
    if inputs != {name: digest(path) for name, path in raw_paths.items()}:
        raise ValueError('An input raw source render changed during palette sampling')
    if display_before != {path.name: digest(path) for path in display_paths if path.is_file()}:
        raise ValueError('A display sheet changed during palette sampling')
    manifest = dict(schema=SCHEMA, source_raw_sha256=inputs, captures=captures,
                    colors=colors, images=records, tool_sha256={name: digest(ROOT / name) for name in SOURCE_TOOLS},
                    display_outputs_unchanged=True,
                    rule='Palette-only authored source-layer captures and the original shared93 median cut; actual actor and first-person render assets are unchanged')
    (output / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')
    print('World palette source inputs:', len(records), 'sheets;', output, flush=True)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
