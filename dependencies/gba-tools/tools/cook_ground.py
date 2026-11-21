"""Cook owned shader detail maps with source UV scales and filtered mip levels.

All data stays in ROM. Palette conversion retains base-map color, while a
4-bit luminance detail layer restores small surface features near the camera.
"""
import hashlib,json,sys
from pathlib import Path
import numpy as np
from PIL import Image,ImageStat
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'tools/bake'),str(ROOT/'tools/extract')]
from halo import Cache
from pack_maps import read_cook,numbers
from bake_map_world import world_dir

def cook(names):
    parts=['#include "ground.h"'];tables={};receipts=[];descriptors=[]
    def emit(ctype,values):
        values=list(map(int,values));data=','.join(map(str,values))
        key=(ctype,hashlib.sha256(data.encode()).hexdigest())
        if key not in tables:
            name='ground_data_'+str(len(tables));tables[key]=name
            parts.append('static const '+ctype+' '+name+'['+str(len(values))+']={'+data+'};')
        return tables[key]
    for name in names:
        cache=Cache(name);c=read_cook(name);mats=np.array(numbers(c,'world_materials')).reshape(-1,4)
        rows=json.loads((world_dir(name)/'materials.json').read_text())['materials']
        layout=json.loads((c['dir']/'texture_layout.json').read_text())
        bindings=[0]*len(mats);materials=[];source=[]
        def image(path):return cache.image(cache.by_name[('bitm',path)],0).convert('RGB')
        def detail(path,normalized=False):
            if not path:return '0',7.5
            im=image(path);mean=ImageStat.Stat(im.convert('L')).mean[0]/17
            data=[]
            for width in (64,32,16,8):
                gray=np.asarray(im.convert('L').resize((width,width),Image.Resampling.BOX),dtype=np.uint16)
                if normalized:pix=np.clip(np.rint(gray.astype(float)*8/max(.01,mean*17)),0,15).ravel().astype(np.uint8)
                else:pix=np.minimum(15,(gray+8)//17).ravel().astype(np.uint8)
                data.extend((pix[::2]|(pix[1::2]<<4)).tolist())
            return emit('u8',data),mean
        for row in rows:
            index=row['index'];d=row.get('near_detail')
            if not d or mats[index,0]==255 or mats[index,1]&13:continue
            single=not (d['primary'] and d['secondary'])
            primary,mp=detail(d['primary'],single);secondary,ms=detail(d['secondary'],single)
            ws,hs=layout[index];pu=d['primary_scale']*(64>>ws);pv=d['primary_scale']*(64>>hs)
            su=d['secondary_scale']*(64>>ws);sv=d['secondary_scale']*(64>>hs)
            alpha='0'
            if primary!='0' and secondary!='0' and d['kind'] in (1,2):
                im=cache.image(cache.by_name[('bitm',d['base'])],0).convert('RGBA').getchannel('A').resize((1<<ws,1<<hs),Image.Resampling.BOX)
                a=np.asarray(im,dtype=np.uint16);a=np.minimum(15,(a+8)//17)
                a=np.tile(a,(64//a.shape[0],64//a.shape[1])).ravel().astype(np.uint8)
                alpha=emit('u8',a[::2]|(a[1::2]<<4))
                # All source-alpha weights are retained. Precompute normalized
                # pairs instead of multiplying/dividing per GBA pixel.
                ratio=[]
                for weight in range(16):
                    denominator=max(.01,mp*weight+ms*(15-weight))
                    for p in range(17):
                        for s in range(17):
                            value=((p if p<16 else mp)*weight+(s if s<16 else ms)*(15-weight))*8/denominator
                            ratio.append(max(0,min(15,round(value))))
            else:
                ratio=[]
                for p in range(17):
                    for s in range(17):
                        r=1
                        if primary!='0':r*= (p if p<16 else mp)/max(.01,mp)
                        if secondary!='0':r*= (s if s<16 else ms)/max(.01,ms)
                        ratio.append(max(0,min(15,round(r*8))))
            ratios='0' if single else emit('u8',ratio)
            text='{'+','.join((primary,secondary,alpha,str(pu),str(pv),str(su),str(sv),ratios))+'}'
            if text not in materials:materials.append(text)
            bindings[index]=materials.index(text)+1
            source.append(dict(material=index,shader=row['shader'],**d))
        if len(materials)>255:raise ValueError('Detail material bindings exceed one byte')
        matname='ground_materials_'+name
        parts.append('static const GroundMaterial '+matname+'[]={'+','.join(materials or ['{0}'])+'};')
        pal=np.asarray(c['pal'],dtype=np.int32);start=c['meta'].get('texl',32);target=pal[start:]
        lut=[]
        for level in range(16):
            if level==8:lut.extend(range(256));continue
            rgb=np.clip(pal*level/8,0,255)
            dist=((rgb[:,None,:]-target[None,:,:])**2*np.array([2,4,3])).sum(axis=2)
            result=np.argmin(dist,axis=1)+start;result[0]=0;lut.extend(result.tolist())
        colors=emit('u8',lut);bind=emit('u8',bindings)
        descriptors.append('{'+','.join((matname,bind,colors))+'}')
        receipts.append(dict(map=name,materials=len(materials),bindings=len(source),sources=source))
    parts.append('const GroundMap ground_maps[]={'+','.join(descriptors)+'};')
    out=ROOT/'build/gen';(out/'ground_data.c').write_text('\n'.join(parts)+'\n')
    (out/'ground_detail.json').write_text(json.dumps(dict(maps=receipts,encoding='4-bit source luminance; 64/32/16/8 box-filtered mips; palette ratio LUT',rom_bytes=sum(int(x.split('[')[1].split(']')[0])*(2 if 'const u16 ' in x else 1) for x in parts if x.startswith('static const u'))),indent=2)+'\n')
    print('Ground detail:',sum(r['bindings'] for r in receipts),'bindings;',len(tables),'shared ROM tables')

if __name__=='__main__':cook(sys.argv[1:])
