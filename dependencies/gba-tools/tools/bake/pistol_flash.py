"""First-person pistol particles as registered source billboard quads.

The source sprite crop, registration and particle reciprocal width determine
each quad. Parallel particles occupy their actual 3D plane; they are not
screen-space streaks with an invented origin shift. Additive RGB is accumulated
before the final native-pixel reduction.
"""
import struct

from PIL import Image

import ar_flash
import halo
import materials
import pixel
import raster


def layers(cache, variant=0):
    result=[]
    for source in ar_flash.source_layers(cache,True,stem='pistol'):
        row=dict(source);particle=cache.tag('part',row['particle']);fields=cache.fields('Particle')
        first,count=struct.unpack('<2h',cache.read(particle.address+fields['first sequence index'],4))
        row['seq']=first+variant%max(1,count)
        row['reciprocal_width']=struct.unpack('<f',cache.read(particle.address+fields['sprite size'],4))[0]
        row['lifespan']=list(struct.unpack('<2f',cache.read(particle.address+fields['lifespan'],8)))
        result.append(row)
    return result


def quads(cache, marker, camera, variant=0):
    parts=[];receipts=[]
    for row in layers(cache,variant):
        particle=cache.tag('part',row['particle']);bitmap=cache.dependency(particle.address+cache.fields('Particle')['bitmap'],'bitm')
        image,meta=cache.sprites(bitmap,row['seq'])[0];image=image.convert('RGBA')
        if 'registration' not in meta:raise ValueError('Pistol particle has no source sprite registration')
        full=cache.image(bitmap,meta['bitmap']);rx,ry=meta['registration']
        registration=(rx*full.width,ry*full.height)
        origin=halo.transform_point(marker,row['offset'])
        direction=raster.normalize(halo.transform_vector(marker,row['direction']))
        if row['orient']=='screen':
            axis_u=tuple(-v for v in camera.left);axis_v=camera.up
        elif row['orient']=='parallel':
            axis_u=direction
            ray=tuple(origin[i]-camera.eye[i] for i in range(3))
            axis_v=raster.normalize(raster.cross(ray,axis_u))
            if sum(v*v for v in axis_v)<.99:raise ValueError('Degenerate parallel pistol particle')
        else:
            reference=(0,0,1)
            if abs(raster.dot(direction,reference))>.99:reference=(1,0,0)
            axis_u=raster.normalize(raster.cross(direction,reference))
            axis_v=raster.normalize(raster.cross(axis_u,direction))
        unit=2*row['r']*row['reciprocal_width']
        vertices=[]
        for x,y,u,v in ((0,0,0,0),(image.width,0,1,0),(image.width,image.height,1,1),(0,image.height,0,1)):
            dx=(x-registration[0])*unit;dy=(registration[1]-y)*unit
            position=tuple(origin[i]+axis_u[i]*dx+axis_v[i]*dy for i in range(3))
            vertices.append(position+(0,0,1,u,v))
        # The source particles use additive blending. Preserve their sampled
        # color/alpha; do not multiply by a second luminance-derived mask.
        pixels=[]
        for r,g,b,a in image.getdata():
            pixels.append((round(r*row['tint'][0]),round(g*row['tint'][1]),round(b*row['tint'][2]),round(a*row['gain'])))
        image.putdata(pixels)
        material=dict(texture=materials.Texture(image),scale=(1,1),offset=(0,0),blend='add',alpha_test=0,
                      lit=False,emissive=(0,0,0),two_sided=True,tint=None)
        parts.append(dict(vertices=vertices,triangles=[(0,1,2),(0,2,3)],material=material))
        receipts.append(dict(row,sprite_size=list(image.size),source_registration_pixels=list(registration),
                             source_bitmap_size=list(full.size),source_bitmap=meta['bitmap'],quad=[list(v[:3]) for v in vertices]))
    return parts,receipts


def composite(image,cache,marker,camera,ss,variant=0):
    if image.size!=(camera.w//ss,camera.h//ss):raise ValueError('Pistol flash viewport mismatch')
    parts,_=quads(cache,marker,camera,variant)
    frame,_=raster.render(parts,camera,None,cull=None,lit=False)
    # Match the established viewmodel coverage reduction. Keeping every dim
    # additive texel as an opaque OBJ pixel would turn the soft halo into a dark
    # outline. Coverage is decided once after all source quads were accumulated.
    layer,_=pixel.downsample(frame,ss,threshold=.45,edge_darken=0)
    result=image.copy();pixels=result.load()
    for y in range(result.height):
        for x in range(result.width):
            color=layer.getpixel((x,y))
            if not color[3]:continue
            previous=pixels[x,y]
            pixels[x,y]=tuple(min(255,previous[i]+color[i]) for i in range(3))+(255,)
    return result


def receipt(cache,marker,camera,ss):
    _,rows=quads(cache,marker,camera)
    return dict(renderer_revision='source-registered-quads-v1',effect=r'weapons\pistol\effects\fire bullet',camera='first person',layers=rows,
                placement='Source sprite registration and reciprocal width; full 3D source-oriented billboard quads',
                shaping='Accumulate source RGB/alpha at supersampled resolution, then use the existing 0.45 native viewmodel coverage reduction; no per-layer luminance cut',
                sequence_policy='First authored source sequence per emitter; variants recorded in QA',
                sprite_registration_exact=True,additive_before_reduction=True,native_coverage=.45,
                supersampling=ss,screen=[camera.w//ss,camera.h//ss])
