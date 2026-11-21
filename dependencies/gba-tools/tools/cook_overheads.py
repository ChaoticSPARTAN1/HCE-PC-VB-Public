"""Cook source-derived loading maps into lossless BIOS LZ10 plates."""
import json
import sys
from pathlib import Path

from PIL import Image

from cook_art import CWriter, MENU_TEXT, bgr555
from gba_lz import compress, decompress

ROOT = Path(__file__).resolve().parents[1]


def main(names):
    if not names: raise ValueError('Loading map order is required')
    writer = CWriter()
    sys.path.insert(0,str(ROOT/'tools/bake'))
    from bake_overheads_gba import bake
    data, offsets, palettes, reports = bytearray(), [], [], []
    for name in names:
        bake(name)
        source = ROOT / 'assets-local/baked/overheads' / (name + '.png')
        image = Image.open(source).convert('RGB')
        if image.size != (240,160): raise ValueError('Bad overhead dimensions: '+name)
        quant = image.quantize(colors=249,method=Image.Quantize.MEDIANCUT)
        colors=quant.getpalette();colors += [0]*(249*3-len(colors))
        pal = [(0,0,0)] + [tuple(colors[i:i+3]) for i in range(0,249*3,3)]
        carrier = Image.new('P',(1,1))
        carrier.putpalette([c for rgb in pal + [(0,0,0)] * 6 for c in rgb])
        native = image.quantize(palette=carrier,dither=Image.Dither.NONE)
        raw = native.tobytes()
        if max(raw) >= 250: raise ValueError('Map pixels use reserved UI palette')
        packed = compress(raw)
        if decompress(packed) != raw: raise ValueError('Loading plate round-trip mismatch: '+name)
        while len(data) & 3: data.append(0)
        offsets.append(len(data)); data.extend(packed)
        palettes.extend(bgr555(rgb) for rgb in pal + list(MENU_TEXT))
        reports.append(dict(map=name, raw_bytes=len(raw), packed_bytes=len(packed), roundtrip=True))
    writer.array('unsigned char','loading_maps_lz',list(data),32)
    writer.array('unsigned int','loading_map_offsets',offsets,16)
    writer.array('unsigned short','loading_map_palettes',palettes,16)
    writer.define('LOADING_MAP_COUNT',len(names))
    out=ROOT/'build/gen'
    (out/'overhead_data.c').write_text('#include "overhead_data.h"\n'+'\n'.join(writer.parts)+'\n')
    (out/'overhead_data.h').write_text('#pragma once\n'+'\n'.join(writer.header)+'\n')
    (out/'overhead_report.json').write_text(json.dumps(dict(maps=reports,total_packed=len(data),palette_bytes=len(palettes)*2),indent=2)+'\n')
    print('Loading maps:',len(names),'plates;',len(data),'pixel bytes;',len(palettes)*2,'palette bytes')


if __name__=='__main__': main(sys.argv[1:])
