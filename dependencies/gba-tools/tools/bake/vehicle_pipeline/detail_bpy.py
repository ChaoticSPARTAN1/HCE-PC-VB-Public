"""Detailed near sprites from original highest geometry and full source UV maps."""
import hashlib,json,math
import bpy
import numpy as np
import sprites_bpy as S
import vehremesh as V

def cells(key,composite,pitches=(-15,0,15)):
    result=[]
    for part in (('hull','turret') if composite else ('full',)):
        for pitch in pitches:
            for yaw in range(16):
                result.append(dict(index=len(result),size=96,yaw=yaw*22.5,pitch=pitch,roll=0,turret_yaw=0,part=part,set='original-highest-near'))
    return result

def build(key):
    folder=V.ROOT/'work/detail_source';path=folder/(key+'.json');source=json.loads(path.read_text())
    if source['lod']!='super high':raise ValueError('Near vehicle sprites require original highest source geometry')
    groups=[source['parts'][part][0] for part in source['part']]
    objects=[];ordered=sorted(range(len(source['pos'])),key=lambda i:groups[i]);dense={old:new for new,old in enumerate(ordered)}
    rec=dict(verts=[source['pos'][i] for i in ordered],pivot=source['pivot'],turret_vertices=sum(bool(g) for g in groups),
             tris=[dict(v=[dense[i] for i in t['v']],group=groups[t['v'][0]]) for t in source['tris']],source=source,
             geometry_sha256=hashlib.sha256(path.read_bytes()).hexdigest())
    mats=[]
    for index,base in enumerate(source['bases']):
        image=bpy.data.images.load(str(folder/(base.get('file_refl') or base['file'])),check_existing=True)
        image.colorspace_settings.name='sRGB'
        mats.append(S.page_material('DETAIL_%s_%d'%(key,index),image))
    sun=np.asarray((-V.SUN[1],V.SUN[2],V.SUN[0]),dtype=np.float64);sun/=np.linalg.norm(sun)
    for group in (0,1):
        triangles=[t for t in source['tris'] if groups[t['v'][0]]==group]
        if not triangles:objects.append(None);continue
        used=sorted({i for t in triangles for i in t['v']});indices={old:new for new,old in enumerate(used)}
        mesh=bpy.data.meshes.new('OriginalHighest_%s_%d'%(key,group))
        mesh.from_pydata([V.e2b(source['pos'][i]) for i in used],[],[[indices[i] for i in t['v']] for t in triangles])
        uv=mesh.uv_layers.new(name='source_full_resolution');light=mesh.color_attributes.new('light','FLOAT_COLOR','CORNER')
        for mat in mats:mesh.materials.append(mat)
        for polygon,triangle in zip(mesh.polygons,triangles):
            polygon.material_index=triangle['base'];points=np.asarray([source['pos'][i] for i in triangle['v']],dtype=np.float64)
            normal=np.cross(points[1]-points[0],points[2]-points[0]);length=np.linalg.norm(normal)
            if length:normal/=length
            brightness=min(1.,.42+.58*max(0.,float(normal@sun))+.1*max(0.,normal[1]))
            # Same source-geometry lighting as the mesh path, with no extra
            # display-space multiplier or arbitrary brightness correction.
            brightness=max(1,min(15,round(brightness*15)))/15
            for loop,(u,v) in zip(polygon.loop_indices,triangle['uv']):
                uv.data[loop].uv=(u,1-v);light.data[loop].color=(brightness,brightness,brightness,1.)
        mesh.update();ob=bpy.data.objects.new('OriginalHighest_%s_%d'%(key,group),mesh);bpy.context.scene.collection.objects.link(ob);objects.append(ob)
    if objects[0] is None:raise ValueError('Original source body is empty: '+key)
    return rec,objects[0],objects[1]

def render(key):return S.render(key,detail=True)
