"""Pack owned-model far vehicle renders once, with a small remap per map.

Transparent margins are removed losslessly. Pose tables preserve every baked
yaw/pitch/roll and turret lookup, including horizontal reflection anchors.
"""
from pathlib import Path
from collections import Counter
import hashlib
import json
import os
import sys
from PIL import Image
import numpy as np
import gba_lz
from cook_vehicles import TYPES, MESH_OF, GEN, _lab

ROOT = Path(__file__).resolve().parents[1]
SPRITES = ROOT / 'assets-local/baked/vehicles/sprites'

def load_source_cells(key):
    """Bind detailed original near cells and retain the true far-angle captures."""
    path=SPRITES/(key+'_far.json');meta=json.loads(path.read_text());near_path=SPRITES/(key+'_near.json')
    near=None
    if near_path.is_file():
        near=json.loads(near_path.read_text())
        if near.get('schema')!='hce-gba-original-near-sprites-v1' or near.get('source_lod')!='super high' or near.get('native_cell')!=96:
            raise ValueError('Invalid original highest near sprites: '+key)
        for filename,receipt in near['sheets'].items():
            if Path(filename).name!=filename or hashlib.sha256((SPRITES/filename).read_bytes()).hexdigest()!=receipt['sha256']:
                raise ValueError('Stale original near sprite sheet: '+key)
        if os.environ.get('HCE_GBA_REQUIRE_BAKED')=='1' and near.get('near_pitch_max')!=45:
            raise ValueError('Missing highest-source30/45 degree vehicle coverage: '+key)
        if near.get('near_pitch_max')==45:
            parts={cell['part'] for cell in near['cells']}
            for part in parts:
                for pitch in (30,45):
                    cells=[cell for cell in near['cells'] if cell['part']==part and cell['pitch']==pitch and cell['roll']==0]
                    if {cell['yaw'] for cell in cells}!={yaw*22.5 for yaw in range(16)} or any(cell.get('scale_size',cell['w'])!=96 for cell in cells):
                        raise ValueError('Incomplete source96 extended pose coverage: '+key)
            checkpoint=Path(near['extension_checkpoint'])
            if hashlib.sha256(checkpoint.read_bytes()).hexdigest()!=near['extension_checkpoint_sha256']:
                raise ValueError('Stale packed extended vehicle scene: '+key)
        referenced={code>>1 for yaw in meta['lookup']['24']['table'] for row in yaw for code in row}
        referenced.update(code>>1 for code in meta.get('turret_lookup',{}).get('24',{}).values())
        base=max(cell['index'] for cell in meta['cells'])+1
        def relocate(code):return ((code>>1)+base)*2+(code&1)
        meta['cells']=[cell for cell in meta['cells'] if cell['index'] in referenced]+[dict(cell,index=cell['index']+base) for cell in near['cells']]
        meta['sheets']={**meta['sheets'],**near['sheets']}
        body=near['lookup']['96']
        meta['lookup']['48']=dict(body,table=[[[relocate(code) for code in row] for row in yaw] for yaw in body['table']])
        turret=meta.setdefault('turret_lookup',{})
        if near.get('turret_lookup',{}).get('96'):
            turret['48']={pose:relocate(code) for pose,code in near['turret_lookup']['96'].items()}
        else:turret.pop('48',None)
        meta['cells'].sort(key=lambda cell:cell['index'])
    sheets={name:Image.open(SPRITES/name).convert('RGBA') for name in meta['sheets']}
    return path,meta,sheets,near_path if near else None,near


def make_source_palette(meta, sheets):
    """Fifteen perceptual source-pixel medoids, without a brightness/tint change.

    Upright views and banked/inverted views each receive equal total sampling
    weight; every cell is normalised by its opaque area. A large set of dark
    underside views therefore cannot consume the normal body-panel palette.
    """
    histogram = {}
    views = [0, 0]
    for cell in meta['cells']:
        # New camera coverage cannot recolour any existing source cell.
        if cell.get('set')=='original-highest-near-extension':continue
        crop = sheets[cell['sheet']].crop((cell['x'], cell['y'], cell['x'] + cell['w'], cell['y'] + cell['h']))
        counts = Counter(pixel[:3] for pixel in crop.getdata() if pixel[3])
        count = sum(counts.values())
        if not count:
            continue
        upright = int(abs(cell['pitch']) <= 15 and abs(cell['roll']) <= 15)
        views[upright] += 1
        for rgb, frequency in counts.items():
            histogram.setdefault(rgb, [0., 0.])[upright] += frequency / count
    if not histogram:
        raise ValueError('Vehicle source render has no opaque pixels')
    colours = list(histogram)
    rgb = np.asarray(colours, dtype=np.float64)
    weight = np.asarray([sum(value[i] / max(1, views[i]) for i in range(2)) for value in histogram.values()])
    weight /= weight.sum()
    lab = _lab(rgb)
    count = min(15, len(colours))
    centers = []
    distance = np.full(len(rgb), np.inf)
    for index in range(count):
        at = int(np.argmax(weight)) if not index else int(np.argmax(distance * weight))
        centers.append(lab[at])
        distance = np.minimum(distance, ((lab - centers[-1]) ** 2).sum(axis=1))
    centers = np.asarray(centers)
    for _ in range(30):
        assignment = ((lab[:, None, :] - centers[None, :, :]) ** 2).sum(axis=2).argmin(axis=1)
        updated = np.asarray([np.average(lab[assignment == i], axis=0, weights=weight[assignment == i])
                              if np.any(assignment == i) else centers[i] for i in range(count)])
        difference = float(np.max(np.abs(updated - centers)))
        centers = updated
        if difference < .0001:
            break
    # Representatives are actual source pixels. No gamma adjustment, saturation
    # multiplier, synthetic tint or brightness lift is introduced.
    medoids = [int(np.argmin(((lab - center) ** 2).sum(axis=1))) for center in centers]
    palette = [colours[index] for index in medoids]
    while len(palette) < 15:
        palette.append(palette[-1])
    representatives = _lab(np.asarray(palette))
    error = ((lab[:, None, :] - representatives[None, :, :]) ** 2).sum(axis=2)
    assignment = error.argmin(axis=1)
    match = {colour: int(index) + 1 for colour, index in zip(colours, assignment)}
    for cell in meta['cells']:
        if cell.get('set')!='original-highest-near-extension':continue
        crop=sheets[cell['sheet']].crop((cell['x'],cell['y'],cell['x']+cell['w'],cell['y']+cell['h']))
        extra=list({pixel[:3] for pixel in crop.getdata() if pixel[3]}-match.keys())
        if extra:
            indices=((_lab(np.asarray(extra))[:,None,:]-representatives[None,:,:])**2).sum(axis=2).argmin(axis=1)
            match.update({colour:int(index)+1 for colour,index in zip(extra,indices)})
    audit = dict(rule='CIELAB source-pixel medoids; upright and extreme view groups equally weighted',
                 colors_are_source_pixels=all(colour in histogram for colour in palette),
                 source_colors=len(colours), upright_views=views[1], extreme_views=views[0],
                 weighted_mean_delta_e=float(np.sum(np.sqrt(error.min(axis=1)) * weight)))
    return palette, match, audit


def map_prelit_palette(source, palette):
    """Match actual hardware colours, excluding transparent/player-owned slots.

    Packed vehicle cells already contain source face lighting and are written
    directly to the world framebuffer. Static sky/effect colours are therefore
    valid candidates too; they need not pass through a lit texture colour-map.
    Armour entries are changed at runtime and can never represent vehicle art.
    """
    stable = [index for index in range(1, 256) if not 16 <= index < 32]
    native = (np.asarray(palette, dtype=np.int32) >> 3) << 3
    source_lab = _lab(np.asarray(source))
    distance = ((source_lab[:, None, :] - _lab(native[stable])[None, :, :]) ** 2).sum(axis=2)
    selected = distance.argmin(axis=1)
    indices = [stable[int(index)] for index in selected]
    errors = np.sqrt(distance[np.arange(len(source)), selected])
    return indices, dict(native_colors=[list(map(int, native[index])) for index in indices],
                         excluded_dynamic_slots=list(range(16, 32)), transparent_slot=0,
                         source_delta_e=[float(value) for value in errors], mean_source_delta_e=float(errors.mean()),
                         rule='Nearest CIELAB actual BGR555 colour among stable map palette slots')


def main(maps):
    out = ['#include "vehicle.h"', '#include "map_table.h"', '#include <stddef.h>',
           '_Static_assert(sizeof(VehSpriteCell)==16 && offsetof(VehSpriteCell,encoding)==14,"vehicle cell codec ABI");',
           '_Static_assert(sizeof(VehSprite)==28 && offsetof(VehSprite,near_pitch_max)==25,"vehicle near coverage ABI");']
    palettes, descriptors, report = {}, {}, {}
    array_sources={};shared_arrays={}
    def array(typ, name, vals):
        token=(typ,tuple(vals))
        if token in array_sources:
            out.append('#define %s %s'%(name,array_sources[token]));shared_arrays[name]=array_sources[token]
            return
        array_sources[token]=name
        out.append('static const %s %s[%d] ALIGN4 = {%s};' % (typ, name, len(vals), ','.join(map(str, vals))))
    for key in dict.fromkeys(MESH_OF.get(t, t) for t in TYPES):
        path,meta,sheets,near_path,near=load_source_cells(key)
        dense_ids={cell['index']:index for index,cell in enumerate(meta['cells'])}
        if len(dense_ids)!=len(meta['cells']):raise ValueError('Duplicate source vehicle cell ID: '+key)
        source_bindings=[]
        def bound_code(code):
            if code>>1 not in dense_ids:raise ValueError('Pose references an absent source vehicle cell: '+key+' '+str(code>>1))
            dense=dense_ids[code>>1]
            if meta['cells'][dense]['index']!=code>>1:raise ValueError('Vehicle source pose binding did not round-trip')
            source_bindings.append((code>>1,dense))
            return dense*2+(code&1)
        pal, match, palette_audit = make_source_palette(meta, sheets)
        palettes[key] = pal
        blob, rows = bytearray(), []
        payloads={};raw_bytes=0;compressed_cells=0;deduplicated_cells=0;maximum_decoded=0
        for cell in meta['cells']:
            crop = sheets[cell['sheet']].crop((cell['x'], cell['y'], cell['x'] + cell['w'], cell['y'] + cell['h']))
            box = crop.getchannel('A').getbbox()
            if box is None:
                rows.append('{0,0,0,0,0,0,0,0}'); continue
            crop = crop.crop(box)
            values = []
            for pixel in crop.getdata():
                if not pixel[3]: values.append(0); continue
                rgb = pixel[:3]
                values.append(match[rgb])
            raw=bytearray()
            for i in range(0, len(values), 2):
                raw.append(values[i] | ((values[i + 1] if i + 1 < len(values) else 0) << 4))
            raw_bytes+=len(raw)
            # BIOS VRAM writes complete halfwords; retain the exact source
            # nibbles and append only an unused zero byte for odd payloads.
            padded=bytes(raw)+bytes(len(raw)&1)
            if len(padded)>2560:raise ValueError('Vehicle cell exceeds bounded VRAM decode scratch: '+key)
            packed=gba_lz.compress(padded)
            if gba_lz.decompress(packed)!=padded:raise ValueError('Vehicle sprite LZ77 round-trip failed')
            encoding=int(len(packed)+5<len(raw))
            if len(packed)>65535:raise ValueError('Vehicle LZ77 stream exceeds bounded envelope')
            data=len(packed).to_bytes(2,'little')+packed if encoding else bytes(raw)
            token=(encoding,data)
            if token in payloads:offset=payloads[token];deduplicated_cells+=1
            else:
                if encoding:blob.extend(bytes(-len(blob)%4))
                offset=len(blob);blob.extend(data);payloads[token]=offset
            compressed_cells+=encoding
            maximum_decoded=max(maximum_decoded,len(padded))
            scale = 256 / cell['px_per_wu']
            w, h = crop.size
            # Offset from the projected origin to the bottom-centre of the crop.
            dx = round((box[0] + w / 2 - cell['anchor'][0]) * scale)
            dy = round((cell['anchor'][1] - box[1] - h) * scale)
            rows.append('{vs_%s_pixels+%d,%d,%d,%d,%d,%d,%d,%d}' % (key, offset, w, h, round(w * scale), round(h * scale), dx, dy,encoding))
        array('u8', 'vs_' + key + '_pixels', blob)
        out.append('static const VehSpriteCell vs_%s_cells[%d] = {%s};' % (key, len(rows), ','.join(rows)))
        # Lossless dictionary of roll rows; 416 indices per size and part.
        roll_rows, row_ids = [], {}
        tables = []
        for field in ('lookup', 'turret_lookup'):
            for size in ('48', '24'):
                ids = []
                if field=='turret_lookup' and size not in meta.get(field,{}):
                    tables.append('0');continue
                if field == 'turret_lookup' and field in meta:
                    table = meta[field][size]
                    vals = []
                    for pitch in ((-12,0,12,30,45) if size=='48' and near and near.get('near_pitch_max')==45 else (-12,0,12)):
                        for yaw in range(16):
                            vals.append(bound_code(table['%g/%g' % (yaw * 22.5, pitch)]))
                    name = 'vs_%s_%s_%s' % (key, field, size)
                    array('u16', name, vals); tables.append(name)
                elif field in meta:
                    for yaw in meta[field][size]['table']:
                        for row in yaw:
                            row = tuple(bound_code(code) for code in row)
                            if row not in row_ids:
                                row_ids[row] = len(roll_rows); roll_rows.append(row)
                            ids.append(row_ids[row])
                    name = 'vs_%s_%s_%s' % (key, field, size)
                    array('u16', name, ids); tables.append(name)
                else: tables.append('0')
        values = [v for row in roll_rows for v in row]
        if any(code>>1>=len(rows) for code in values):raise ValueError('Vehicle pose escaped dense cell table: '+key)
        bits = max(values).bit_length()
        encoded = bytearray((len(values) * bits + 7) // 8 + 2)
        for i, value in enumerate(values):
            at = i * bits; block = value << (at & 7); byte = at >> 3
            for k in range(3): encoded[byte + k] |= (block >> (k * 8)) & 255
        for i, value in enumerate(values):
            at = i * bits; byte = at >> 3
            if ((int.from_bytes(encoded[byte:byte + 3], 'little') >> (at & 7)) & ((1 << bits) - 1)) != value:
                raise ValueError('Lossless pose packing failed')
        array('u8', 'vs_' + key + '_rolls', encoded)
        descriptors[key] = '{vs_%s_cells,vs_%s_rolls,{%s},{%s},%d,%d}' % (key, key, ','.join(tables[:2]), ','.join(tables[2:]), bits,near.get('near_pitch_max',15) if near else 0)
        report[key] = {'cells': len(rows), 'packed_bytes': len(blob), 'pose_roll_rows': len(roll_rows), 'pose_bytes': len(encoded), 'pose_bits': bits,
                       'source_sha256': hashlib.sha256(path.read_bytes()).hexdigest(), 'palette': pal, 'palette_audit': palette_audit,
                       'source_cell_ids':[cell['index'] for cell in meta['cells']], 'source_indices_bound':True,
                       'cell_parts':[cell['part'] for cell in meta['cells']],
                       'cell_source_sizes':[[cell['w'],cell['h']] for cell in meta['cells']],
                       'cell_orientations':[[cell['yaw'],cell['pitch'],cell['roll']] for cell in meta['cells']],
                       'pose_source_bindings_checked':len(source_bindings),'pose_source_round_trip':True,
                       'sheet_sha256':{name:hashlib.sha256((SPRITES/name).read_bytes()).hexdigest() for name in sheets},
                       'near_source_sha256':hashlib.sha256(near_path.read_bytes()).hexdigest() if near_path else None,
                       'near_native_cell':near['native_cell'] if near else None,'near_original_geometry':bool(near),
                       'near_pitch_max':near.get('near_pitch_max',15) if near else 0,
                       'extension_checkpoint_sha256':near.get('extension_checkpoint_sha256') if near else None,
                       'uncompressed_pixel_bytes':raw_bytes,'lz77_cells':compressed_cells,'deduplicated_cells':deduplicated_cells,
                       'maximum_decoded_cell_bytes':maximum_decoded,'lossless_pixel_round_trip':True,
                       'shared_array_aliases':{name:target for name,target in shared_arrays.items() if name.startswith('vs_'+key+'_')},
                       'rule': '1-bit source alpha; 15 perceptual source-pixel medoids; lossless crop/pose dictionary'}
    out.append('const VehSprite veh_sprite[VEH_TYPES] = {%s};' % ','.join(descriptors[MESH_OF.get(t, t)] for t in TYPES))
    remaps = []
    map_colours = {}
    for map_name in maps:
        pal = json.loads((GEN / 'maps' / map_name / 'world_palette.json').read_text())
        map_colours[map_name] = {}
        for key in TYPES:
            source_palette = palettes[MESH_OF.get(key, key)]
            mapped, native_audit = map_prelit_palette(source_palette, pal)
            if len(mapped)!=15 or any(index<=0 or index>=256 for index in mapped):
                raise ValueError('Invalid opaque vehicle sprite palette: '+map_name+' '+key)
            remaps += [0] + mapped
            map_colours[map_name][key] = dict(indices=mapped,colors=[pal[index] for index in mapped],native_palette=native_audit,
                opaque_source_pixels_never_transparent=True,lighting='source per-face lighting already baked; runtime palette direct')
    out.append('const u8 veh_sprite_remap[MAP_COUNT][VEH_TYPES][16] = {%s};' % ','.join(
        '{%s}' % ','.join('{%s}' % ','.join(map(str, remaps[m * 128 + t * 16:m * 128 + t * 16 + 16])) for t in range(8)) for m in range(len(maps))))
    GEN.mkdir(parents=True, exist_ok=True)
    (GEN / 'vehicle_sprite_data.c').write_text('\n'.join(out) + '\n')
    (GEN / 'vehicle_sprite_report.json').write_text(json.dumps(report, indent=2) + '\n')
    (GEN / 'vehicle_sprite_palette_report.json').write_text(json.dumps(dict(schema='hce-gba-vehicle-sprite-palette-v1',
        maps=map_colours,lighting='prelit source mesh; no second distance darkening'),indent=2)+'\n')
    print('vehicle sprites: %d packed pixel bytes, %d unique roll rows' % (sum(r['packed_bytes'] for r in report.values()), sum(r['pose_roll_rows'] for r in report.values())))


if __name__ == '__main__':
    import argparse
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--sprites',type=Path);parser.add_argument('--gen',type=Path)
    parser.add_argument('maps',nargs='+');args=parser.parse_args()
    if args.sprites:SPRITES=args.sprites.resolve()
    if args.gen:
        sys.path.insert(0,str(ROOT/'tools/bake'));import sources
        if not sources.is_output_path(args.gen.resolve()):raise ValueError('Vehicle cook output must stay in ignored project folders')
        GEN=args.gen.resolve()
    main(args.maps)
