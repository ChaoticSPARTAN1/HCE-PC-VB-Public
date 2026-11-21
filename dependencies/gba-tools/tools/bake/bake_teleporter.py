"""Teleporter shield field (scenery\\teleporter_shield\\teleporter) for the GBA
runtime's translucent glow pass: the field panel's triangles in model space and
two 64x64 intensity maps, from an owned cache (the Xbox Wizard map by default).

    python -B tools/bake/bake_teleporter.py [map]

Source (owned tags, read-only):
  scen scenery\\teleporter_shield\\teleporter -> mode ...\\teleporter_shield
  sotr scenery\\teleporter_shield\\shaders\\teleporter_shield: framebuffer blend
       function 3 (add); maps 0/1 levels\\a50\\devices\\prison door\\bitmaps\\energy plasma
       (alpha noise, u/v scrolled: periods 10/6 s and 11/7 s), map 2 the energy
       mask, map 3 scenery\\teleporter_shield\\bitmaps\\teleporter_shield (green).

Outputs (assets-local/traversal/, retail-derived, never published):
  shield.json   triangles (model space, Halo basis: x forward, y left, z up) + uv,
                the additive colour (the green map's bright texels), the scroll periods
  shield_static.png  64x64 L: green map luminance x energy mask
  shield_plasma.png  64x64 L: energy plasma alpha
The stage combiner is approximated as static x plasma (scrolled), added to the
framebuffer in the shield's colour.
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from PIL import Image  # noqa: E402
import halo  # noqa: E402
from common import OUT  # noqa: E402
TRAV = OUT.parent / 'traversal'     # outside assets-local/baked/*: cook_art's inputs stay unchanged

BS = chr(92)
SCEN = BS.join(['scenery', 'teleporter_shield', 'teleporter'])
SHADER = BS.join(['scenery', 'teleporter_shield', 'shaders', 'teleporter_shield'])
PLASMA = BS.join(['levels', 'a50', 'devices', 'prison door', 'bitmaps', 'energy plasma'])
MASK = BS.join(['scenery', 'teleporter_shield', 'bitmaps', 'teleporter_shield_energy mask'])
GREEN = BS.join(['scenery', 'teleporter_shield', 'bitmaps', 'teleporter_shield'])


def main(argv=None):
    argv = argv if argv is not None else sys.argv[1:]
    name = argv[0] if argv else 'wizard'
    c = halo.Cache(name)
    scen = c.tag('scen', SCEN)
    model = c.dependency(scen.address + c.fields('Scenery')['model'])
    parts = [p for p in c.model(model.name) if p['shader'] is not None and p['shader'].name == SHADER]
    if not parts:
        raise SystemExit('bake_teleporter: no %s part in %s' % (SHADER, model.name))
    tris = []
    for p in parts:
        v = p['vertices']
        for a, b, cc in p['triangles']:
            tris.append([[round(v[i][k], 5) for k in (0, 1, 2, 6, 7)] for i in (a, b, cc)])
    def img(tag):
        return c.image(c.tag('bitm', tag), 0, 256).convert('RGBA').resize((64, 64), Image.BILINEAR)
    plasma, mask, green = img(PLASMA), img(MASK), img(GREEN)
    gl = [px[1] for px in green.getdata()]
    gmax = sorted(gl)[int(len(gl) * 0.95)] or 1        # the field's bright 5 % saturate (additive: CE adds two plasma layers)
    st = Image.new('L', (64, 64))
    st.putdata([min(255, round(g * 255 / gmax * m[3] / 255)) for g, m in zip(gl, mask.getdata())])
    pl = Image.new('L', (64, 64))
    pl.putdata([px[3] for px in plasma.getdata()])
    bright = sorted(green.getdata(), key=lambda px: px[1])[-64:]
    colour = [round(sum(px[k] for px in bright) / len(bright)) for k in range(3)]
    out = TRAV
    out.mkdir(parents=True, exist_ok=True)
    st.save(out / 'shield_static.png')
    pl.save(out / 'shield_plasma.png')
    (out / 'shield.json').write_text(json.dumps(dict(
        source=dict(cache=name, scenery=SCEN, model=model.name, shader=SHADER, maps=[PLASMA, MASK, GREEN]),
        blend='add (sotr framebuffer blend function 3)', colour=colour,
        scroll_periods_s=dict(plasma0=[10.0, 6.0], plasma1=[11.0, 7.0]),
        static_scale='green / its 95th percentile x mask', triangles=tris), indent=1))
    print('bake_teleporter: %d triangles, colour %s -> %s' % (len(tris), colour, out))
    return 0


if __name__ == '__main__':
    sys.exit(main())
