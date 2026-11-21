"""World soldier sheet (sprites/spartan.png): 8 facings x 5 rows of 24x32 cells,
<= 32 colours including the three exact team keys, rendered from the original
soldier model in soldier.py with the shared normal-lit rasterizer.
"""
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from PIL import Image  # noqa: E402

import raster, pixel, soldier  # noqa: E402
from common import out_path, Timer  # noqa: E402

CELL = (24, 32)
SS = 4
ROWS = ['idle', 'walk_a', 'walk_b', 'fire', 'dead']
KEYS = [(255, 0, 255), (192, 0, 192), (128, 0, 128)]
FOV = math.radians(30)
PITCH = math.radians(12)


def camera(distance, look_z, pitch=PITCH):
    eye = (distance * math.cos(pitch), 0.0, look_z + distance * math.sin(pitch))
    basis = raster.look_at(eye, (0.0, 0.0, look_z))
    return raster.Camera(eye, basis, FOV, (CELL[0] * SS, CELL[1] * SS))


def render_cell(parts, facing, pose):
    # facing increases clockwise seen from above: rotate the model by -45 deg steps about z
    rot = soldier.rot_z(-facing * math.pi / 4)
    parts = [soldier.transform_part(p, rot, (0, 0, 0)) for p in parts]
    if pose == 'dead':
        cam = camera(1.55, 0.05, math.radians(48))
    else:
        cam = camera(1.22, soldier.H * 0.5 - 0.005)
    rig = raster.default_rig()
    frame, _ = raster.render(parts, cam, rig, key_lookup=lambda m: m.get('key') or 0)
    return pixel.downsample(frame, SS, threshold=0.5, edge_darken=0.3)


def main():
    cells = []
    keys = []
    with Timer('soldier sheet (40 cells)'):
        for pose in ROWS:
            parts = soldier.build(pose)
            for facing in range(8):
                im, km = render_cell(parts, facing, pose)
                cells.append(im)
                keys.append(km)
        # keep the small gold visor in the palette: boost warm/yellow colours' weight
        def boost(c):
            return 40.0 if (c[0] > 150 and c[1] > 100 and c[2] < 110 and c[0] - c[2] > 80) else 1.0
        pal = pixel.build_palette(cells, 32, KEYS, keys, weight_boost=boost)
        quant = [pixel.apply_palette(im, pal, km) for im, km in zip(cells, keys)]
        sheet = Image.new('RGBA', (CELL[0] * 8, CELL[1] * 5), (0, 0, 0, 0))
        for i, im in enumerate(quant):
            sheet.paste(im, ((i % 8) * CELL[0], (i // 8) * CELL[1]))
        pixel.save(sheet, out_path('sprites/spartan.png'))
    return dict(colours=len(pixel.opaque_colours(sheet)), keys_present=all(k in pixel.opaque_colours(sheet) for k in KEYS))


if __name__ == '__main__':
    print(main())
