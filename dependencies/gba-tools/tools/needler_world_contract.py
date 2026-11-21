"""Keep original TP needle emission out of the desaturating body quantizer."""
import hashlib,json
from functools import lru_cache
from pathlib import Path
from PIL import Image

KEYS={(255,0,255),(192,0,192),(128,0,128)}
def sha(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def source_key(base):
 """Every external source/layout and relevant producer keys the memory cache."""
 import bake_needler_world
 from common import weapon_cache
 import sources
 root=Path(__file__).resolve().parent.parent
 files=[root/name for name in ('tools/bake_needler_world.py','tools/needler_world_contract.py',
  'tools/bake/bake_soldier_weapons.py','tools/bake_player_directions.py','tools/bake/player_body.py',
  'tools/bake/soldier.py','tools/bake/bake_viewmodels.py','tools/bake/raster.py','tools/bake/halo.py',
  'tools/bake/materials.py','tools/bake/pixel.py','tools/bake/common.py','tools/bake/sources.py',
  'tools/bake/cc0/bitmaps.py','tools/bake/cc0/tagdefs.py','tools/bake/cc0/xboxmap.py')]
 files += [base/'preview/source_soldier_needler.png',base/'players/source_directional_needler.png',weapon_cache('needler').path]
 files += sorted(Path(sources.DEFINITIONS).glob('*.json'))
 return tuple((str(path.resolve()),sha(path)) for path in files)

@lru_cache(maxsize=2)
def original_masks(base,key):
 """No persistent/self-rehashed receipt is authority for shader ownership."""
 import bake_needler_world
 return {row['name']:row['image'].tobytes() for row in bake_needler_world.replay(Path(base))}

def load(baked,mask_base=None):
 base=Path(baked);mask_base=Path(mask_base or baked);meta_path=mask_base/'players/needler_world_emission.json';meta=json.loads(meta_path.read_text())
 if meta.get('revision')!='source-visible-world-needler-v1' or meta.get('geometry_alpha_unchanged') is not True:
  raise ValueError('Needler TP source-emission mask needs regeneration')
 import bake_needler_world
 if meta.get('source')!=bake_needler_world.attributes():raise ValueError('Needler TP source shader contract changed')
 if [r.get('name') for r in meta.get('datasets',[])]!=['base','directions']:raise ValueError('Needler source frame inventory incomplete')
 expected=original_masks(str(base.resolve()),source_key(base))
 sources=bytearray(768*5760*3);mask=bytearray(768*5760);files={};total=0
 for row in meta['datasets']:
  if row['name']=='base' and (row['raw']!='preview/source_soldier_needler.png' or row['mask']!='players/needler_world_base_mask.png' or row['size']!=[768,3072] or row['first_row']!=0):raise ValueError('Unexpected Needler base mask inventory')
  if row['name']=='directions' and (row['raw']!='players/source_directional_needler.png' or row['mask']!='players/needler_world_directions_mask.png' or row['size']!=[768,2688] or row['first_row']!=32):raise ValueError('Unexpected Needler direction mask inventory')
  raw_path=base/row['raw'];mask_path=mask_base/row['mask']
  if sha(raw_path)!=row['raw_sha256'] or sha(mask_path)!=row['mask_sha256']:raise ValueError('Needler TP source pixels/mask changed')
  with Image.open(raw_path) as im:raw=im.convert('RGBA')
  with Image.open(mask_path) as im:selection=im.convert('L')
  if list(raw.size)!=row['size'] or selection.size!=raw.size:raise ValueError('Needler TP emission geometry changed')
  if selection.tobytes()!=expected[row['name']]:
   raise ValueError('Needler TP mask differs from original visible luminous3p ownership')
  count=0;start=row['first_row']*96*768
  for i,(color,selected) in enumerate(zip(raw.getdata(),selection.getdata())):
   if not selected:continue
   r,g,b,a=color
   if selected!=255 or not a or (r,g,b) in KEYS or min(r,b)<=g*1.5:raise ValueError('Needler TP mask includes armor/body/nonpink pixel')
   mask[start+i]=255;sources[(start+i)*3:(start+i)*3+3]=bytes((r,g,b));count+=1
  if count!=row['selected_pixels'] or count<=0:raise ValueError('Needler TP source emission disappeared')
  total+=count
  for p in (raw_path,mask_path):files[p.relative_to(base if p.is_relative_to(base) else mask_base).as_posix()]={'sha256':sha(p)}
 files['players/needler_world_emission.json']={'sha256':sha(meta_path)}
 return dict(mask=mask,rgb=sources,metadata=meta,files=files,total=total)

def palette_slots(palette,metadata):
 slots=[i for i in metadata['saturated'] if min(palette[i][0],palette[i][2])>palette[i][1]*1.5 and
        min(palette[i][0],palette[i][2])>=max(palette[i][0],palette[i][2])*.75]
 if not slots:raise ValueError('Existing map bank lacks unlit source-pink capacity')
 return slots

def index(rgb,palette,slots):
 return min(slots,key=lambda i:sum(w*(a-b)**2 for w,a,b in zip((2,4,3),rgb,palette[i])))
