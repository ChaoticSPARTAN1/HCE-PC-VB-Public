"""Assemble and independently silhouette-check original highest near sprites."""
import hashlib,json,sys
from pathlib import Path
import numpy as np
from PIL import Image
from pipeline_config import WORK
import sprite_sheet as S

def main(key,extension=False):
    work=WORK/'work'/('detail_extension_sprites' if extension else 'detail_sprites')/key;meta=json.loads((work/'cells.json').read_text())
    output=WORK/'sprites';output.mkdir(parents=True,exist_ok=True)
    vertices=np.asarray(meta['vertices'],dtype=np.float64);triangles=meta['triangles'];center=np.asarray(meta['centre']);pivot=np.asarray(meta['pivot']);cells=meta['cells']
    groups={part:[t['v'] for t in triangles if part=='full' or t['group']==(1 if part=='turret' else 0)] for part in ('full','hull','turret')}
    pixels={};scores={}
    for cell in cells:
        rgba,opaque=S.downsample(Image.open(work/cell['frame_file']),cell['size'],meta['super'])
        reference=S.project_mask(vertices,groups[cell['part']],cell,meta['radius']*cell['size']/cell.get('scale_size',cell['size']),cell['size'],meta['super'],pivot if cell['part']=='turret' else center)
        union=int((reference|opaque).sum());iou=1. if not union else float((reference&opaque).sum())/union
        if iou<.95:raise ValueError('Original highest near sprite silhouette mismatch: %s %s %.5f'%(key,cell['index'],iou))
        pixels[cell['index']]=rgba;scores[cell['index']]=iou
    sheets={};rows=[]
    for size in sorted({cell['size'] for cell in cells},reverse=True):
        group=[cell for cell in cells if cell['size']==size];columns=8;image=np.zeros((((len(group)+columns-1)//columns)*size,columns*size,4),dtype=np.uint8)
        filename=key+('_near_extension%d.png' if extension else '_near%d.png')%size
        for index,cell in enumerate(group):
            x=index%columns*size;y=index//columns*size;image[y:y+size,x:x+size]=pixels[cell['index']]
            ppu=cell.get('scale_size',size)/(2*meta['radius']);right,up,_=S.basis(cell['yaw'],cell['pitch'],cell['roll']);origin=pivot if cell['part']=='turret' else center
            anchor=[float(-origin@right*ppu+size/2),float(size/2+origin@up*ppu)]
            rows.append(dict(index=cell['index'],sheet=filename,x=x,y=y,w=size,h=size,part=cell['part'],yaw=cell['yaw'],pitch=cell['pitch'],roll=cell['roll'],
                             set='original-highest-near-extension' if extension else 'original-highest-near',anchor=anchor,px_per_wu=ppu,iou=scores[cell['index']],scale_size=cell.get('scale_size',size)))
        path=output/filename;Image.fromarray(image).save(path)
        sheets[filename]=dict(width=image.shape[1],height=image.shape[0],sha256=hashlib.sha256(path.read_bytes()).hexdigest())
    rows.sort(key=lambda row:row['index'])
    body=[(c['index'],0,c['yaw'],c['pitch'],0) for c in cells if c['part']!='turret']
    lookup={'96':S.lookup(body)};turret={}
    if any(c['part']=='turret' for c in cells):
        # The runtime's historical three turret keys select the new higher
        # source sampling at -15/0/+15 degrees, explicitly retained here.
        table={}
        for pitch,capture in (((30,30),(45,45)) if extension else ((-12,-15),(0,0),(12,15))):
            for yaw in range(16):
                cell=next(c for c in cells if c['part']=='turret' and c['yaw']==yaw*22.5 and c['pitch']==capture)
                table['%g/%g'%(yaw*22.5,pitch)]=cell['index']*2
        turret={'96':table}
    result=dict(schema='hce-gba-original-near-sprites-v1',key=key,native_cell=96,source=meta['source'],source_geometry_sha256=meta['source_geometry_sha256'],
                source_geometry='original highest source solid geometry and original full-resolution texture UVs',source_lod='super high',
                radius=meta['radius'],centre=meta['centre'],pivot=meta['pivot'],cells=rows,sheets=sheets,lookup=lookup,turret_lookup=turret,
                fidelity=dict(reference='original highest geometry, independent pixel-center supersample mask',goal=.95,min=min(scores.values()),checked=len(scores)),
                lighting='source model face normals; original static mesh light formula, sRGB albedo; no display brightness boost',
                checkpoint=meta['checkpoint'],checkpoint_sha256=hashlib.sha256(Path(meta['checkpoint']).read_bytes()).hexdigest())
    (output/(key+('_near_extension.json' if extension else '_near.json'))).write_text(json.dumps(result,indent=1)+'\n')
    print(key,'near96',len(rows),'original-source cells; minimum silhouette IoU',min(scores.values()),flush=True)

if __name__=='__main__':
    for key in sys.argv[1:]:main(key)
