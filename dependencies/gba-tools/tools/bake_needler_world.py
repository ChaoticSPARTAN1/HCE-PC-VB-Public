"""Source-visible Needler blade masks for the existing world sprite bank.

Depth/ownership only: no colored player rebake, geometry changes or source raw
replacement. Existing accepted front-face policy is preserved explicitly.
"""
import argparse,hashlib,json,math,sys
from pathlib import Path
from PIL import Image
ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT/'tools/bake'),str(ROOT/'tools')]
import bake_soldier_weapons as body
import bake_player_directions as directions
import materials,pixel,raster,halo,sources
from common import weapon_cache

def digest(path):return hashlib.sha256(path.read_bytes()).hexdigest()

def attributes():
 c=weapon_cache('needler');t=c.tag('schi',r'weapons\needler\shaders\needler luminous 3p');f=c.fields('ShaderTransparentChicago')
 flags=c.read(t.address+f['shader transparent chicago flags'],1)[0]
 return dict(cache=c.name,shader=t.name,original_two_sided=bool(flags&4),two_sided_correction_applied=False,
             original_blend=int.from_bytes(c.read(t.address+f['framebuffer blend function'],2),'little'))

def replay(baked):
 """Pure original-source visibility replay; never reads a supplied mask."""
 baked=Path(baked)
 cache=weapon_cache('needler');driver=body.soldier.Driver(cache);character=body.player_body.Body(weapon_cache('assault rifle'))
 weapon,_=body.weapon_parts(cache,'needler');target=attributes()['shader'];original=raster.render;last=[]
 def visible(parts,camera,rig,**kwargs):
  scene=[]
  for part in parts:
   part=dict(part);mat=dict(part['material']);is_needle=part.get('shader') is not None and part['shader'].name==target
   if is_needle:mat.update(palette_anchor_emission=True)
   else:
    mat.update(texture=materials.Texture.solid((0,0,0,255)),blend=None,alpha_test=0,palette_anchor_surface=False,palette_anchor_emission=False)
    for key in ('reflect','reflect_cube','multi','illum','meter','glass'):mat.pop(key,None)
   mat.update(lit=False,emissive=(0,0,0),spec=0)
   part['material']=mat;scene.append(part)
  kwargs['source_surface']=True
  frame,count=original(scene,camera,rig,**kwargs);last[:]=[frame];return frame,count
 datasets=[]
 try:
  raster.render=visible
  for name,rows_class,raw_name,offset in (
    ('base',body.Rows,'preview/source_soldier_needler.png',0),
    ('directions',directions.DirectionRows,'players/source_directional_needler.png',32)):
   raw_path=baked/raw_name;raw=Image.open(raw_path).convert('RGBA');mask=Image.new('L',raw.size);mp=mask.load()
   poses=rows_class(driver,body.CLASS['needler'],'needler').poses();selected=0
   for row_index,(state,world) in enumerate(poses):
    world=character.grounded(world);hand=character.hand_matrix(world);parts=character.posed(world)
    if state!='dead':parts += [body.soldier.transform_part4(p,hand) for p in weapon]
    for facing in range(8):
     body.render_cell(parts,facing,state,stem='needler')
     frame=last[0];owner=frame.source_surface;at=owner.find(2);points=set()
     while at>=0:
      y,x=divmod(at,frame.w);points.add((facing*96+x//body.SS,row_index*96+y//body.SS));at=owner.find(2,at+1)
     for x,y in points:
      r,g,b,a=raw.getpixel((x,y))
      if a and (r,g,b) not in ((255,0,255),(192,0,192),(128,0,128)) and min(r,b)>g*1.5:
       mp[x,y]=255;selected+=1
   file='players/needler_world_'+name+'_mask.png'
   datasets.append(dict(name=name,raw=raw_name,raw_sha256=digest(raw_path),mask=file,image=mask,
                        size=list(raw.size),first_row=offset,selected_pixels=selected))
 finally:raster.render=original
 if not all(row['selected_pixels'] for row in datasets):raise ValueError('No source-visible pink needles')
 return datasets

def generate(baked,out):
 out=Path(out).resolve()
 if not sources.is_output_path(out):raise ValueError('Needler mask output must stay inside ignored project output folders')
 (out/'players').mkdir(parents=True,exist_ok=True)
 datasets=replay(baked)
 for row in datasets:
  image=row.pop('image');image.save(out/row['mask']);row['mask_sha256']=digest(out/row['mask'])
 meta=dict(revision='source-visible-world-needler-v1',source=attributes(),datasets=datasets,
           rule='Visible original luminous3p shader ownership AND actual nonarmor magenta source pixels; map into existing unlit pink FX bank',
           geometry_alpha_unchanged=True,other_player_palettes_unchanged=True)
 (out/'players/needler_world_emission.json').write_text(json.dumps(meta,indent=2)+'\n')
 print(json.dumps(meta,indent=2),flush=True)

if __name__=='__main__':
 p=argparse.ArgumentParser();p.add_argument('--baked',type=Path,required=True);p.add_argument('--out',type=Path,required=True);a=p.parse_args();generate(a.baked,a.out)
