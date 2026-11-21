"""Native pixel overviews from the GBA world's geometry, textures and palette."""
import hashlib,json,math,sys
from collections import Counter
from pathlib import Path
import numpy as np
from PIL import Image

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'tools'))
sys.path.insert(0,str(ROOT/'tools/extract'))
from pack_maps import read_cook,numbers


def bake(name):
    cook=read_cook(name);defs=cook['defs']
    verts=np.asarray(numbers(cook,'world_verts'),dtype=float).reshape(-1,3)/256
    tris=np.asarray(numbers(cook,'world_tris'),dtype=np.int64).reshape(-1,10)
    mats=np.asarray(numbers(cook,'world_materials'),dtype=np.int64).reshape(-1,4)
    info=np.asarray(numbers(cook,'world_tex_info'),dtype=np.int64).reshape(-1,4)
    texels=np.asarray(numbers(cook,'world_texels'),dtype=np.uint8)
    rom=np.asarray(numbers(cook,'world_tex_rom'),dtype=np.uint8)
    cmap=np.asarray(numbers(cook,'world_colormap'),dtype=np.uint16).reshape(16,256)&255
    palette=np.asarray(cook['pal'],dtype=np.uint8)
    material_source=json.loads((ROOT/'assets-local/maps'/name/'materials.json').read_text())['materials']
    omit={i for i,row in enumerate(material_source) if 'underwater' in (row.get('shader') or '').lower() or 'distant water' in (row.get('shader') or '').lower()}
    bits=defs.get('WORLD_MATERIAL_BITS',8);material_mask=(1<<bits)-1
    eligible=[];land=[]
    for index,t in enumerate(tris):
        material=int(t[3]&material_mask)
        if material in omit:continue
        a,b,c=verts[t[:3]]
        normal=np.cross(b-a,c-a)
        if normal[1]<=1e-10:continue   # same upward-facing surfaces seen by the renderer
        eligible.append(index)
        if not (mats[material,1]&8):land.extend(t[:3])
    if not land:raise ValueError('No visible GBA map ground: '+name)
    points=verts[:,[0,2]];outline=points[np.unique(land)]
    center=(outline.min(axis=0)+outline.max(axis=0))/2
    options=[]
    for step in range(64):
        angle=step*math.pi/64;r=np.array([math.cos(angle),math.sin(angle)]);u=np.array([-r[1],r[0]])
        size=np.ptp(np.column_stack(((outline-center)@r,(outline-center)@u)),axis=0)
        options.append((min(200/max(size[0],.001),100/max(size[1],.001)),-step,r))
    right=max(options,key=lambda item:item[:2])[2];up=np.array([-right[1],right[0]])
    xy=np.column_stack(((points-center)@right,(points-center)@up))
    bounds=np.column_stack(((outline-center)@right,(outline-center)@up));lo,hi=bounds.min(axis=0),bounds.max(axis=0)
    width,height=216,116;scale=min(200/(hi[0]-lo[0]),100/(hi[1]-lo[1]))
    xy[:,0]=(xy[:,0]-(lo[0]+hi[0])/2)*scale+width/2
    xy[:,1]=height/2-(xy[:,1]-(lo[1]+hi[1])/2)*scale
    depth=np.full((height,width),-np.inf);pixels=np.zeros((height,width),dtype=np.uint8)
    textures=[]
    for texture in range(defs['WORLD_TEXTURES']):
        if texture<defs['WORLD_TEX_EWRAM']:
            offset,ws,hs,_=info[texture]
            textures.append(texels[offset:offset+(1<<ws)*(1<<hs)].reshape(1<<hs,1<<ws))
        else:
            offset=(texture-defs['WORLD_TEX_EWRAM'])*4096
            textures.append(rom[offset:offset+4096].reshape(64,64))
    drawn=0
    for index in eligible:
        t=tris[index];a,b,c=map(int,t[:3]);material=int(t[3]&material_mask);texture,flags,flat,_=mats[material]
        p=xy[[a,b,c]]
        x0,y0=np.maximum(np.floor(p.min(axis=0)).astype(int),0);x1,y1=np.minimum(np.ceil(p.max(axis=0)).astype(int),[width-1,height-1])
        if x0>x1 or y0>y1:continue
        den=(p[1,1]-p[2,1])*(p[0,0]-p[2,0])+(p[2,0]-p[1,0])*(p[0,1]-p[2,1])
        if abs(den)<1e-10:continue
        gx,gy=np.meshgrid(np.arange(x0,x1+1)+.5,np.arange(y0,y1+1)+.5)
        wa=((p[1,1]-p[2,1])*(gx-p[2,0])+(p[2,0]-p[1,0])*(gy-p[2,1]))/den
        wb=((p[2,1]-p[0,1])*(gx-p[2,0])+(p[0,0]-p[2,0])*(gy-p[2,1]))/den;wc=1-wa-wb
        z=wa*verts[a,1]+wb*verts[b,1]+wc*verts[c,1]
        mask=(wa>=-1e-7)&(wb>=-1e-7)&(wc>=-1e-7)&(z>depth[y0:y1+1,x0:x1+1])
        if not mask.any():continue
        if texture==255:
            samples=np.full(mask.shape,flat,dtype=np.uint8)
        else:
            uv=t[4:10].reshape(3,2)/16
            coords=wa[...,None]*uv[0]+wb[...,None]*uv[1]+wc[...,None]*uv[2]
            image=textures[texture];th,tw=image.shape
            samples=image[np.floor(coords[...,1]).astype(int)%th,np.floor(coords[...,0]).astype(int)%tw]
            if flags&4:mask&=samples!=0
        light=15 if flags&2 else int((t[3]>>bits)&15)
        samples=cmap[light,samples]
        pixels[y0:y1+1,x0:x1+1][mask]=samples[mask];depth[y0:y1+1,x0:x1+1][mask]=z[mask];drawn+=1
    # A deliberate 64-color GBA palette, selected from colors the runtime
    # actually uses. No photographic lightmap filtering or smooth resize.
    histogram=Counter(pixels[np.isfinite(depth)].tolist())
    chosen=[0]+[color for color,_ in histogram.most_common(63) if color!=0]
    rgb=palette.astype(np.int32);lookup=[]
    for color in rgb:
        distances=((rgb[chosen]-color)**2*np.array([2,4,3])).sum(axis=1)
        lookup.append(chosen[int(distances.argmin())])
    mapped=np.asarray(lookup,dtype=np.uint8)[pixels]
    picture=np.zeros((160,240,3),dtype=np.uint8)
    view=palette[mapped];view[~np.isfinite(depth)]=0;picture[24:140,12:228]=view
    dest=ROOT/'assets-local/baked/overheads';dest.mkdir(exist_ok=True)
    rendered=Image.fromarray(picture);rendered.save(dest/(name+'.png'))
    # Same font, label positions and colors as menu.c; useful for reviewing
    # an asset before the next immutable ROM candidate is built.
    import preview
    from mapcache import DISPLAY
    from cook_art import MENU_TEXT
    composed=rendered.convert('RGBA');font=preview.font()
    title=DISPLAY[name].upper();label='SLAYER  -  LOADING...'
    preview.text(composed,font,(240-len(title)*8)//2,6,title,MENU_TEXT[4])
    preview.text(composed,font,(240-len(label)*8)//2,146,label,MENU_TEXT[1])
    composed.save(ROOT/'assets-local/baked/preview'/('loading_'+name+'.png'))
    composed.resize((480,320),Image.Resampling.NEAREST).save(ROOT/'assets-local/baked/preview'/('loading_'+name+'_2x.png'))
    receipt=dict(map=name,style='GBA native pixel overview',source='cooked GBA geometry, material UVs, indexed textures, shade tables and palette',
                 world_sha256=hashlib.sha256(cook['src'].encode()).hexdigest(),native=[240,160],view=[216,116],
                 colors=len(chosen),outline_padding_pixels=8,full_land_outline=True,smooth_filtering=False,
                 rotation_degrees=math.degrees(math.atan2(right[1],right[0])),triangles=drawn)
    (dest/(name+'.json')).write_text(json.dumps(receipt,indent=2)+'\n')
    print(name,'GBA overview',drawn,'triangles',len(chosen),'colors',flush=True)
    return receipt


if __name__=='__main__':
    for name in sys.argv[1:]:bake(name)
