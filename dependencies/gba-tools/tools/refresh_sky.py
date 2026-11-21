"""Refresh only reserved sky colours and panorama tables; preserve world geometry.

This narrow path is for already cooked maps. A clean installer uses cook_map.py.
Run with --baked <staged bake root> --out <staged cooked maps root> <maps...>.
Input cooked tables default to build/gen/maps and remain read-only unless --out
explicitly names that directory. Non-sky arrays must remain byte-for-byte exact.
"""
import argparse,hashlib,json,re,shutil,sys
from pathlib import Path
from PIL import Image

ROOT=Path(__file__).resolve().parents[1]
ARRAY=re.compile(r'^const (unsigned short|unsigned char|short|unsigned int) (\w+)\[(\d+)\] = \{(.*?)\};',re.S|re.M)

def digest(text):return hashlib.sha256(text.encode()).hexdigest()

def refresh(name,baked,source,out):
    source=source/name;out=out/name
    if source.resolve()!=out.resolve():shutil.copytree(source,out,dirs_exist_ok=True)
    c=out/'world_data.c';h=out/'world_data.h';before=c.read_text();header=h.read_text()
    arrays={m.group(2):m for m in ARRAY.finditer(before)}
    palette=json.loads((out/'world_palette.json').read_text());meta=json.loads((out/'world_palette_meta.json').read_text())
    slots=meta['sky'];image_path=baked/'sky'/(name+'_sky.png');receipt=json.loads(image_path.with_suffix('.json').read_text())
    with Image.open(image_path) as im:image=im.convert('RGB')
    if list(image.size)!=[receipt['width'],receipt['height']]:raise ValueError('Sky dimensions changed: '+name)
    if not slots or set(slots)&set(range(16,32)) or any(not 0<slot<256 for slot in slots):raise ValueError('Invalid reserved sky palette: '+name)
    quant=image.quantize(colors=len(slots),method=Image.Quantize.MEDIANCUT,dither=Image.Dither.NONE)
    rgb=quant.convert('RGB');colors=sorted(set(rgb.getdata()));mapping=dict(zip(colors,slots))
    for color,slot in mapping.items():palette[slot]=list(color)
    for slot in slots[len(colors):]:palette[slot]=list(colors[-1])
    words=[mapping[p]*257 for p in rgb.getdata()]
    values={'world_palette':[((b>>3)<<10)|((g>>3)<<5)|(r>>3) for r,g,b in palette],'world_sky':words}
    # Sky indices remain unlit in every colour-map row; do not alter material,
    # sprite, ground-detail, water or any other palette index.
    cm=arrays['world_colormap'];raw=cm.group(4)
    cmap=[int(v) for v in re.sub(r'/\*.*?\*/','',raw,flags=re.S).replace('\n',' ').split(',') if v.strip()]
    for level in range(16):
        for slot in slots:cmap[level*256+slot]=slot*257
    values['world_colormap']=cmap
    replaced={}
    current=before
    for key,data in values.items():
        text='const unsigned short %s[%d] = {\n%s\n};'%(key,len(data),'\n'.join('    '+','.join(map(str,data[i:i+24]))+',' for i in range(0,len(data),24)))
        if key in arrays:
            old=arrays[key].group(0);current=current.replace(old,text,1)
        else:current+='\n'+text+'\n'
        replaced[key]=digest(text)
    for key,value in dict(WORLD_SKY=1,WORLD_SKY_W=image.width,WORLD_SKY_H=image.height,WORLD_SKY_HORIZON=receipt['horizon_row']).items():
        line='#define %s %d'%(key,value);header,count=re.subn(r'^#define '+key+r' -?\d+\s*$',line,header,flags=re.M)
        if not count:header+='\n'+line+'\n'
    declaration='extern const unsigned short world_sky[%d];'%len(words)
    header,count=re.subn(r'^extern const unsigned short world_sky\[\d+\];$',declaration,header,flags=re.M)
    if not count:header+='\n'+declaration+'\n'
    unchanged={key:digest(m.group(0)) for key,m in arrays.items() if key not in values}
    after={m.group(2):m for m in ARRAY.finditer(current)}
    if any(digest(after[key].group(0))!=sha for key,sha in unchanged.items()):raise ValueError('Sky refresh modified world structure: '+name)
    old_palette=json.loads((out/'world_palette.json').read_text())
    if any(palette[i]!=old_palette[i] for i in range(256) if i not in slots):raise ValueError('Sky refresh modified a non-sky palette entry')
    c.write_text(current);h.write_text(header);(out/'world_palette.json').write_text(json.dumps(palette))
    result=dict(schema='hce-gba-sky-refresh-v1',map=name,source_png_sha256=hashlib.sha256(image_path.read_bytes()).hexdigest(),
                source=receipt['source'],fallback=receipt['fallback'],source_layers=receipt['source_layers'],fog_color=receipt['fog_color'],
                width=image.width,height=image.height,horizon_row=receipt['horizon_row'],sky_slots=slots,
                unchanged_structure=unchanged,updated_arrays=replaced,world_source_sha256=digest(current))
    (out/'sky_refresh.json').write_text(json.dumps(result,indent=2)+'\n')
    print(name,image.size,'source-layer sky refreshed;',len(unchanged),'world arrays unchanged',flush=True)

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--baked',type=Path,default=ROOT/'assets-local/baked');p.add_argument('--source',type=Path,default=ROOT/'build/gen/maps');p.add_argument('--out',type=Path,required=True);p.add_argument('maps',nargs='+');a=p.parse_args()
    try:relative=a.out.resolve().relative_to(ROOT.resolve())
    except ValueError:raise ValueError('Sky outputs must stay in this project ignored folders')
    if not relative.parts or relative.parts[0] not in ('assets-local','build','private'):
        raise ValueError('Sky outputs must stay in this project ignored folders')
    for name in a.maps:
        if not re.fullmatch('[a-z0-9_]+',name):raise ValueError('Invalid map key')
        refresh(name,a.baked,a.source,a.out)

if __name__=='__main__':main()
