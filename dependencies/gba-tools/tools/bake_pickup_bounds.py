"""Recover each pickup sprite's world scale and pivot from its source camera."""
import hashlib,json,sys
from pathlib import Path
from PIL import Image
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'tools/bake'))
import bake_pickups as pickups
import halo,sources
from common import weapon_cache

def main():
    folder=sources.OUT/'sprites';meta=json.loads((folder/'pickups.json').read_text())
    sheet=Image.open(folder/'pickups.png').convert('RGBA');rows=[]
    if meta['cell']!=[32,24] or len(meta['items'])!=12:raise ValueError('Invalid source pickup sheet')
    for stem,receipt in zip(pickups.PICKUPS,meta['items']):
        cache=weapon_cache('assault rifle') if 'grenade' in stem else weapon_cache(stem)
        model='weapons'+chr(92)+stem+chr(92)+stem
        if model!=receipt['model']:raise ValueError('Pickup source order changed: '+stem)
        parts=pickups.orient_world(stem,pickups.load_world(cache,model))
        grenade='grenade' in stem;pistol=stem in ('pistol','plasma pistol')
        direction=(.8,1,.7) if grenade else (.25,1,.4) if pistol else (.2,1,.45)
        fill=.58 if grenade else .88 if pistol else .92
        size=(32*pickups.SS,24*pickups.SS)
        cam=pickups.fit_camera(parts,direction,size,fill=fill,roll=0 if grenade or pistol else -.22)
        origin=cam.to_camera((0,0,0));u,v=cam.project(origin)
        scale=origin[2]/cam.focal
        bounds=[round(size[0]*scale*256),round(size[1]*scale*256),round((size[0]/2-u)*scale*256),round((v-size[1])*scale*256)]
        if not all(-32768<=n<=32767 for n in bounds) or min(bounds[:2])<=0:raise ValueError('Invalid physical pickup bounds: '+stem)
        cell=receipt['cell'];image=sheet.crop((cell*32,0,(cell+1)*32,24))
        if hashlib.sha256(image.tobytes()).hexdigest()!=receipt['pixels_sha256']:raise ValueError('Pickup sprite changed since its source bake: '+stem)
        rows.append(dict(cell=cell,model=model,source_cache=cache.name,bounds8=bounds,source_bounds=halo.bounds(parts),
                         pixels_sha256=receipt['pixels_sha256']))
    result=dict(schema='hce-gba-pickup-bounds-v1',rule='Source bake camera; native model world units and projected object pivot',
                layout=['width8','height8','right_offset8','bottom_offset8'],items=rows)
    (folder/'pickups_physical.json').write_text(json.dumps(result,indent=2)+'\n')
    for row in rows:print(row['model'],row['bounds8'],flush=True)

if __name__=='__main__':main()
