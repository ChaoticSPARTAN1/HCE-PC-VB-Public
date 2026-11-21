"""Preserve the exact source armor mask when quantizing player sheets."""
import argparse,hashlib,json,sys
from pathlib import Path
from PIL import Image
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'tools/bake'))
import sources
KEYS={(255,0,255),(192,0,192),(128,0,128)}

def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--only',nargs='+',help='Update selected weapon sheets and preserve audited others')
    parser.add_argument('--preserve-declared-bank',action='store_true',help='Explicit incremental policy: retain the current source-derived palette colors')
    args=parser.parse_args(argv)
    base=sources.OUT;path=base/'sprites/player_palette.json';meta=json.loads(path.read_text())
    colors=[tuple(c) for c in meta['colors'] if tuple(c) not in KEYS]
    if not colors or len(colors)>93:raise ValueError('Invalid shared non-armor palette')
    carrier=Image.new('P',(1,1));table=colors+[colors[-1]]*(256-len(colors));carrier.putpalette([channel for rgb in table for channel in rgb])
    selected={'soldier_'+name for name in args.only} if args.only else set(meta['shared_by'])
    if not selected<=set(meta['shared_by']):raise ValueError('Unknown selected player sheet')
    receipts=dict(meta.get('mask_receipts',{})) if args.only else {}
    for name in set(meta['shared_by'])-selected:
        prior=receipts.get(name,{})
        if (hashlib.sha256((base/'preview'/('source_'+name+'.png')).read_bytes()).hexdigest()!=prior.get('source_sha256') or
                hashlib.sha256((base/'sprites'/(name+'.png')).read_bytes()).hexdigest()!=prior.get('output_sha256')):
            raise ValueError('Cannot preserve unaudited unchanged player sheet: '+name)
    previous=meta.get('palette_policy',{})
    if not args.preserve_declared_bank and previous.get('selection')!='fresh-source-histogram':
        raise ValueError('Existing bank needs explicit --preserve-declared-bank, or regenerate player_palette first')
    policy=dict(revision='declared-source-player-bank-v1',
        selection='preserved-declared-bank' if args.preserve_declared_bank else 'fresh-source-histogram',
        colors_sha256=hashlib.sha256(json.dumps(meta['colors']).encode()).hexdigest())
    for name in meta['shared_by']:
        if name not in selected:continue
        raw_path=base/'preview'/('source_'+name+'.png');dest=base/'sprites'/(name+'.png')
        raw=Image.open(raw_path).convert('RGBA')
        quant=raw.convert('RGB').quantize(palette=carrier,dither=Image.Dither.NONE).convert('RGB')
        pixels=[p if not p[3] or p[:3] in KEYS else q+(p[3],) for p,q in zip(raw.getdata(),quant.getdata())]
        for original,final in zip(raw.getdata(),pixels):
            if bool(original[3] and original[:3] in KEYS)!=bool(final[3] and final[:3] in KEYS):
                raise ValueError('Armor mask changed during palette conversion: '+name)
        result=Image.new('RGBA',raw.size);result.putdata(pixels);result.save(dest)
        receipts[name]=dict(source_sha256=hashlib.sha256(raw_path.read_bytes()).hexdigest(),output_sha256=hashlib.sha256(dest.read_bytes()).hexdigest())
    meta.update(armor_keys_exact=True,nonarmor_palette_excludes_keys=True,mask_receipts=receipts,palette_policy=policy)
    path.write_text(json.dumps(meta,indent=2)+'\n')
    if 'soldier_pistol' in selected:
        sys.path.insert(0,str(ROOT/'tools'))
        import world_pistol_flash_contract
        world_pistol_flash_contract.bind_output(base,policy)
    print('Exact source armor masks preserved across',len(receipts),'player sheets',flush=True)

if __name__=='__main__':main()
