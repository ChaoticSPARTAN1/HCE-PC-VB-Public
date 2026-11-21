"""Replace palette/material/texture tables without rebuilding world structure."""
import hashlib,json,re
from pathlib import Path


def write_refresh(out, state):
    import cook_battle_creek as c
    out=Path(out);source=out/'world_data.c';header=out/'world_data.h'
    old_source=source.read_text();old_header=header.read_text()
    pattern=re.compile(r'^const (unsigned short|unsigned char|short|unsigned int) (\w+)\[(\d+)\] = \{(.*?)\};',re.S|re.M)
    old={m.group(2):m for m in pattern.finditer(old_source)}
    def values(name):return [int(x) for x in re.sub(r'/\*.*?\*/','',old[name].group(4),flags=re.S).replace('\n',' ').split(',') if x.strip()]
    old_materials=values('world_materials');old_info=values('world_tex_info')
    old_palette=json.loads((out/'world_palette.json').read_text())
    layout_path=out/'texture_layout.json'
    previous_layout=json.loads(layout_path.read_text()) if layout_path.is_file() else None
    if len(old_materials)!=len(state['mat_rec']):raise ValueError('Material count changed; a full world cook is required')
    for index in range(len(old_materials)//4):
        before,after=old_materials[index*4],state['mat_rec'][index*4]
        if before==255:
            # Earlier cooks may have deliberately flattened a light/field.
            # Preserve its mode and flags: its stored UVs cannot address a texture.
            rgb=old_palette[old_materials[index*4+2]];palette=state['palette']
            nearest=min(range(32,256),key=lambda i:sum(w*(palette[i][k]-rgb[k])**2 for k,w in enumerate((2,4,3))))
            state['mat_rec'][index*4:index*4+4]=[255,old_materials[index*4+1],nearest,0]
            continue
        if after==255:raise ValueError('Material texture mode changed; full cook required: '+str(index))
        if previous_layout and previous_layout[index] != list(state['tex_images'][after][1:]):
            raise ValueError('Material UV dimensions changed; full cook required: '+str(index))
        if before!=255 and before*4<len(old_info) and after*4<len(state['tex_info']) and old_info[before*4+1:before*4+3]!=state['tex_info'][after*4+1:after*4+3]:
            raise ValueError('Material UV scale changed; full cook required: '+str(index))
    writer=c.CWriter();writer.define('WORLD_LIGHT_LEVELS',c.LIGHT_LEVELS)
    palette=state['palette'];writer.array('unsigned short','world_palette',[((b>>3)<<10)|((g>>3)<<5)|(r>>3) for r,g,b in palette])
    writer.array('unsigned short','world_colormap',[x for row in state['colormap'] for x in row])
    sky=state['sky_img']
    if sky is not None:
        slots=dict(zip(state['sky_cols'],state['sky_slots']))
        writer.array('unsigned short','world_sky',[slots[p]|(slots[p]<<8) for p in sky.getdata()],24)
    writer.array('unsigned char','world_texels',state['tex_data'],32)
    writer.define('WORLD_TEXTURES',len(state['tex_images']));writer.define('WORLD_TEX_EWRAM',state['n_tex_ewram'])
    writer.array('unsigned char','world_tex_rom',state['tex_rom'] or [0]*4096,32)
    water=state['water_mat']
    if water is not None:
        _,ws,hs=state['tex_images'][state['water_tex']];tw,th=1<<ws,1<<hs;frames=[]
        for image in state['water_frames']:
            idx=state['water_idx'](image);frames.extend(idx[(y%th)*tw+(x%tw)] for y in range(64) for x in range(64))
        writer.define('WORLD_WATER_FRAMES',len(state['water_frames']));writer.define('WORLD_WATER_MAT',water)
        writer.define('WORLD_WATER_RATE',state['water_rate']);writer.define('WORLD_WATER_SOLID',state['water_solid'])
        if len(state['water_frames'])>1:writer.array('unsigned char','world_water_frames',frames,32)
    else:writer.define('WORLD_WATER_FRAMES',0)
    writer.array('unsigned short','world_tex_info',state['tex_info'])
    writer.define('WORLD_MATERIALS',len(state['mats']));writer.array('unsigned char','world_materials',state['mat_rec'])
    replacement={m.group(2):m.group(0) for m in pattern.finditer('\n'.join(writer.parts))}
    current=old_source
    for name,text in replacement.items():
        if name in old:
            current=re.sub(r'^const (?:unsigned short|unsigned char|short|unsigned int) '+name+r'\[\d+\] = \{.*?\};',lambda m:text,current,flags=re.S|re.M)
        else:current+='\n'+text+'\n'
    unchanged={name:hashlib.sha256(m.group(0).encode()).hexdigest() for name,m in old.items() if name not in replacement}
    updated={m.group(2):m for m in pattern.finditer(current)}
    if any(hashlib.sha256(updated[name].group(0).encode()).hexdigest()!=digest for name,digest in unchanged.items()):
        raise ValueError('Texture refresh changed a world-structure table')
    for line in writer.header:
        key=line.split()[1] if line.startswith('#define ') else None
        if key:
            expression=r'^#define '+key+r' .*?$'
        else:
            name=re.search(r'\b(\w+)\[',line).group(1);expression=r'^extern const .*?\b'+name+r'\[\d+\];$'
        old_header,count=re.subn(expression,lambda m:line,old_header,flags=re.M)
        if not count:old_header+='\n'+line
    metadata=dict(sky=state['sky_slots'],tex0=state['TEX0'],saturated=state['sat_slots'],water=state['water_slots'],
                  water_solid=state['water_solid'],texl=state['TEXL'],veh_keys=state['veh_key_slots'],protected_fx=state['protected_fx'],
                  palette_basis=state['palette_basis_proof'])
    source.write_text(current);header.write_text(old_header)
    (out/'texture_layout.json').write_text(json.dumps([None if t<0 else list(state['tex_images'][t][1:]) for t in state['mat_tex']]))
    (out/'world_palette.json').write_text(json.dumps(palette))
    (out/'world_palette_meta.json').write_text(json.dumps(metadata))
    (out/'texture_refresh.json').write_text(json.dumps(dict(unchanged_structure=unchanged,updated_arrays=list(replacement),
        source_sha256=hashlib.sha256(current.encode()).hexdigest()),indent=2)+'\n')
    print('Texture refresh:',out,';',len(unchanged),'world-structure tables preserved',flush=True)
