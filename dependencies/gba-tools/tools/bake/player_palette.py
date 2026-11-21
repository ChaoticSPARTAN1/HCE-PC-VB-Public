"""A shared source-derived player palette for stable color and row sharing."""
import hashlib,json

from PIL import Image

from common import WEAPONS, out_path

KEYS = [(255, 0, 255), (192, 0, 192), (128, 0, 128)]


def main():
    names = ['soldier_' + asset for asset, _ in WEAPONS] + ['soldier_seated']
    images = [Image.open(out_path('preview/source_' + name + '.png')).convert('RGBA') for name in names]
    master = Image.new('RGB', (768, sum(im.height for im in images)), (0, 0, 0))
    y = 0
    for im in images:
        colors = Image.new('RGB', im.size)
        colors.putdata([p[:3] if p[3] and p[:3] not in KEYS else (0, 0, 0) for p in im.getdata()])
        master.paste(colors, (0, y)); y += im.height
    pal = master.quantize(colors=93, method=Image.Quantize.MEDIANCUT).getpalette()[:93 * 3]
    palette = [tuple(pal[i:i+3]) for i in range(0, len(pal), 3)]
    palette = KEYS + [c for c in palette if c not in KEYS]
    carrier = Image.new('P', (1, 1))
    flat = [c for rgb in palette for c in rgb]
    carrier.putpalette(flat + [0] * (768 - len(flat)))
    for name, im in zip(names, images):
        quant = im.convert('RGB').quantize(palette=carrier, dither=Image.Dither.NONE).convert('RGB')
        pixels = [p if p[:3] in KEYS or not p[3] else q + (p[3],) for p, q in zip(im.getdata(), quant.getdata())]
        quant = Image.new('RGBA', im.size)
        quant.putdata(pixels)
        quant.save(out_path('sprites/' + name + '.png'))
    policy=dict(revision='declared-source-player-bank-v1',selection='fresh-source-histogram',
                colors_sha256=hashlib.sha256(json.dumps(palette).encode()).hexdigest())
    out_path('sprites/player_palette.json').write_text(json.dumps(dict(colors=palette, shared_by=names,palette_policy=policy), indent=2) + '\n')
    print('Shared player palette:', len(palette), 'colors across', len(names), 'sheets', flush=True)


if __name__ == '__main__': main()
