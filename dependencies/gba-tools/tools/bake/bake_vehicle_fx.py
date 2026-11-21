"""Bake mounted blue flashes and Wraith particle plates from owned tag effects.

The GBA uses a bounded particle count and binary coverage; source plate/tint,
emission, lifespan, radius and velocity provenance remain beside the sheet.
No infantry flash, fuel-rod projectile model or drawn orb substitutes are used.
"""
import hashlib
import colorsys
import json
import math
import struct
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent/'audio'))
from PIL import Image
import xbox_sound as xs
import muzzle,pixel,raster
from common import out_path,write_json
from bake_pickups import plate_to_cell,sheet,composite


def read(cache,address,fields,key,fmt):
    return struct.unpack(fmt,cache.read(address+fields[key],struct.calcsize(fmt)))


def particles(cache,path):
    effect=cache.tag('effe',path);ef=cache.fields('EffectParticle');pf=cache.fields('Particle');rows=[]
    for event in cache.block(effect.address+cache.fields('Effect')['events'],'EffectEvent',32):
        for at in cache.block(event+cache.fields('EffectEvent')['particles'],'EffectParticle',128):
            tag=cache.dependency(at+ef['particle type'],'part')
            if not tag:continue
            bitmap=cache.dependency(tag.address+pf['bitmap'],'bitm')
            point=cache.dependency(tag.address+pf['physics'],'pphy')
            physics=None
            if point:
                physics=dict(tag=point.name,flags=read(cache,point.address,cache.fields('PointPhysics'),'flags','<I')[0],
                             **{field:read(cache,point.address,cache.fields('PointPhysics'),field,'<f')[0]
                             for field in ('mass scale','air gravity scale','water gravity scale','density','air friction','water friction')})
            rows.append(dict(particle=tag.name,bitmap=bitmap.name,
                emitter_flags=read(cache,at,ef,'flags','<I')[0],
                count=list(read(cache,at,ef,'count','<2h')),radius=list(read(cache,at,ef,'radius','<2f')),
                velocity=list(read(cache,at,ef,'velocity','<2f')),tint=list(read(cache,at,ef,'tint lower bound','<4f')),
                tint_high=list(read(cache,at,ef,'tint upper bound','<4f')),
                offset=list(read(cache,at,ef,'relative offset','<3f')),
                direction=list(read(cache,at,ef,'relative direction vector','<3f')),
                create=read(cache,at,ef,'create','<H')[0],
                lifespan=list(read(cache,tag.address,pf,'lifespan','<2f')),
                radius_animation=list(read(cache,tag.address,pf,'radius animation','<2f')),
                fade_in=read(cache,tag.address,pf,'fade in time','<f')[0],
                fade_out=read(cache,tag.address,pf,'fade out time','<f')[0],
                sequence=read(cache,tag.address,pf,'first sequence index','<h')[0],
                sequences=read(cache,tag.address,pf,'initial sequence count','<h')[0],
                orientation=read(cache,tag.address,pf,'orientation','<H')[0],
                blend=read(cache,tag.address,pf,'framebuffer blend function','<H')[0],point_physics=physics))
    return rows


def resolved_frames(cache,row):
    bitmap=cache.tag('bitm',row['bitmap'])
    sequences=cache.block(bitmap.address+cache.fields('Bitmap')['bitmap group sequence'],'BitmapGroupSequence',512)
    if not sequences:raise ValueError('Source particle bitmap has no sequences: '+row['bitmap'])
    resolved=max(0,min(row['sequence'],len(sequences)-1))
    row['sequence_resolution']=dict(requested=row['sequence'],resolved=resolved,count=len(sequences),
                                    policy='Source particle_next_sequence clamps a valid selected sequence to the bitmap range')
    return [im for im,_ in cache.sprites(bitmap,resolved)]


def particle_tint(row,t):
    low,high=row['tint'],row['tint_high']
    if row.get('emitter_flags',0)&8:
        a=colorsys.rgb_to_hsv(*low[1:]);b=colorsys.rgb_to_hsv(*high[1:]);delta=(b[0]-a[0]+.5)%1-.5
        if row['emitter_flags']&16:delta=delta-1 if delta>=0 else delta+1
        rgb=colorsys.hsv_to_rgb((a[0]+delta*t)%1,a[1]+(b[1]-a[1])*t,a[2]+(b[2]-a[2])*t)
        return [low[0]+(high[0]-low[0])*t,*rgb]
    return [a+(b-a)*t for a,b in zip(low,high)]


def frames(cache,row,count):
    images=resolved_frames(cache,row)
    out=[]
    for i in range(count):
        t=i/max(1,count-1);index=min(len(images)-1,round(t*(len(images)-1)))
        tint=particle_tint(row,t)
        # Source particles are additive; luminance supplies binary coverage at
        # native GBA size. Preserve the source plate's chroma under its tint.
        plate=images[index].convert('RGBA');p=[]
        for r,g,b,a in plate.getdata():
            rgb=(r*tint[1],g*tint[2],b*tint[3]);coverage=a*max(rgb)/255*tint[0]
            p.append(tuple(round(v) for v in rgb)+(255 if coverage>=28 else 0,))
        plate.putdata(p);out.append(pixel.box_resize(plate,(16,16)))
    return out


def additive_core_frames(cache,row,count,palette):
    """Reduce the actual additive RGB contribution before native coverage.

    Thresholding each source texel first discarded the charge bitmap's faint
    blue halo. Its texture alpha is coverage; RGB is emitted light. Average
    that contribution once, then keep every texel with a representable BGR555
    contribution. The existing atlas palette keeps all other plates exact.
    """
    images=resolved_frames(cache,row);out=[];proof=[];contributions=[]
    for i in range(count):
        t=i/max(1,count-1);index=min(len(images)-1,round(t*(len(images)-1)))
        original=images[index].convert('RGBA');tint=particle_tint(row,t)
        contribution=Image.new('RGB',original.size)
        contribution.putdata([tuple(round(p[c]*p[3]/255*tint[c+1]*tint[0]) for c in range(3)) for p in original.getdata()])
        reduced=contribution.resize((16,16),Image.Resampling.BOX)
        contributions.append(reduced)
        native=Image.new('RGBA',(16,16));mask=[]
        for rgb in reduced.getdata():
            visible=max(rgb)>=8  # one native five-bit intensity quantum
            mask.append(255 if visible else 0)
        native.putdata([rgb+(alpha,) for rgb,alpha in zip(reduced.getdata(),mask)])
        result=pixel.apply_palette(native,palette)
        if [p[3] for p in result.getdata()]!=mask:raise ValueError('Core palette changed source additive coverage')
        out.append(result)
        proof.append(dict(frame=i,source_frame=index,source_rgba_sha256=hashlib.sha256(original.tobytes()).hexdigest(),
                          additive_rgb_sha256=hashlib.sha256(contribution.tobytes()).hexdigest(),
                          reduced_rgb_sha256=hashlib.sha256(reduced.tobytes()).hexdigest(),
                          alpha_sha256=hashlib.sha256(bytes(mask)).hexdigest(),opaque_pixels=sum(bool(a) for a in mask),
                          blue_pixels=sum(p[3] and p[2]>p[0] and p[2]>=p[1] for p in result.getdata())))
    return out,dict(revision='source-additive-core-reduction-v1',cells=[2,3,4,5],native_threshold=8,
                    rule='BOX average source RGB times source alpha and source emitter tint before applying one BGR555-quantum coverage',
                    palette='Existing source atlas palette; no new hue, grade, exposure or hand-painted glow',frames=proof),contributions


def luminous_rgb(image):
    pixels=[p for p in image.convert('RGBA').getdata() if p[3] and max(p[:3])>=192]
    if not pixels:raise ValueError('Source mortar particle has no luminous texels')
    return [sum(p[channel]*p[3] for p in pixels)/sum(p[3] for p in pixels) for channel in range(3)]


def ribbon_style(cache,charge,trail,projectile):
    head=luminous_rgb(resolved_frames(cache,charge)[0]);base=luminous_rgb(resolved_frames(cache,trail)[0])
    tint=particle_tint(trail,.5);rgb=[base[i]*tint[i+1] for i in range(3)]
    life=sum(trail['lifespan'])/2;fade=trail['fade_out'];tail=[]
    for age in (0,life/2,life):
        alpha=min(1,max(0,(life-age)/fade)) if fade>0 else float(age<life)
        tail.append([round(value*alpha) for value in rgb])
    speed=read(cache,projectile.address,cache.fields('Projectile'),'initial velocity','<f')[0]*30
    return dict(head=[round(v) for v in rgb],tail=tail,width=sum(trail['radius']),length=speed*life,additive=True,
                core_hot_rgb=[round(v) for v in head],head_source='Source trail particle plate and HSV-interpolated tint; hot core is drawn from its own charge plate',
                source_particle=trail['particle'],source_bitmap=trail['bitmap'],source_tint=tint,
                lifespan=trail['lifespan'],fade_out=fade,radius_animation=trail['radius_animation'],
                representation='Continuous ribbon LOD for the source dense trail particles; source provides particle cards rather than a cont tag')


def main():
    ghost=xs.cache('bloodgulch');wraith=xs.cache('pc:a50')
    ghost_rows=particles(ghost,r'vehicles\ghost\ghost gun fire beam')
    flash_rows=[r for r in ghost_rows if r['particle'].rsplit('\\',1)[-1].startswith('flash c') and max(r['count'])>0]
    layers=[]
    for r in flash_rows:
        layers.append(dict(part=r['particle'].rsplit('\\',1)[-1],seq=r['sequence'],
                           orient={0:'screen',1:'parallel',2:'perpendicular'}[r['orientation']],
                           r=sum(r['radius'])/2,tint=r['tint'][1:],gain=r['tint'][0],offset=r['offset'],direction=r['direction']))
    if len(layers)<4:raise ValueError('Source Ghost firing particles missing')
    muzzle.MUZZLE['_vehicle_ghost']=dict(layers=layers)
    camera=raster.Camera((0,0,0),((1,0,0),(0,1,0),(0,0,1)),math.radians(45),(64,64));camera.focal=160
    cells=[]
    for variant in range(2):
        for layer,r in zip(layers,flash_rows):layer['seq']=r['sequence']+variant%max(1,r['sequences'])
        cells.append(muzzle.composite(Image.new('RGBA',(16,16)),ghost,'_vehicle_ghost',(1,0,0),(1,0,0),camera,4,min_px=1,max_px=16))
    attached=particles(wraith,r'vehicles\wraith\effects\wraith mortar')
    selected=[]
    for short in ('charge c energy','smoke c generic','wraith mortar trail'):
        row=next(r for r in attached if r['particle'].rsplit('\\',1)[-1]==short);selected.append(row)
        cells+=frames(wraith,row,4)
    # Explosion's particle system uses cloud-c-fire plates tinted by the owned
    # mortar-burst state. Store that complete state contract for the runtime.
    system=wraith.tag('pctl',r'vehicles\wraith\effects\wraith mortar explosion')
    tf=wraith.fields('ParticleSystemType');sf=wraith.fields('ParticleSystemTypeParticleState')
    types=wraith.block(system.address+wraith.fields('ParticleSystem')['particle types'],'ParticleSystemType',16)
    states=wraith.block(types[0]+tf['particle states'],'ParticleSystemTypeParticleState',16)
    state_meta=[]
    for state in states:
        bitmap=wraith.dependency(state+sf['bitmaps'],'bitm')
        state_meta.append(dict(name=wraith.string(state),bitmap=bitmap.name,
             sequence=read(wraith,state,sf,'sequence index','<h')[0],
             duration=list(read(wraith,state,sf,'duration bounds','<2f')),
             transition=list(read(wraith,state,sf,'transition time bounds','<2f')),
             animation_rate=list(read(wraith,state,sf,'animation rate','<2f')),
             scale=list(read(wraith,state,sf,'scale','<2f')),
             color1=list(read(wraith,state,sf,'color 1','<4f')),color2=list(read(wraith,state,sf,'color 2','<4f'))))
    burst=state_meta[0];plate_frames=[im for im,_ in wraith.sprites(wraith.tag('bitm',burst['bitmap']),burst['sequence'])]
    blast_seconds=sum(sum(state['duration'])/2+sum(state['transition'])/2 for state in state_meta)
    for i in range(8):
        age=i/7*blast_seconds;cursor=age
        rgba=[(a+b)/2 for a,b in zip(state_meta[-1]['color1'],state_meta[-1]['color2'])]
        for state_index,state in enumerate(state_meta[:-1]):
            duration=sum(state['duration'])/2;transition=sum(state['transition'])/2
            start=[(a+b)/2 for a,b in zip(state['color1'],state['color2'])]
            end=[(a+b)/2 for a,b in zip(state_meta[state_index+1]['color1'],state_meta[state_index+1]['color2'])]
            if cursor<=duration+transition:
                t=0 if cursor<=duration else min(1,(cursor-duration)/max(transition,1e-9))
                rgba=[a+(b-a)*t for a,b in zip(start,end)];break
            cursor-=duration+transition
        rgb=rgba[1:];ramp=lambda l,rgb=rgb:tuple(round(255*l*c) for c in rgb)
        frame=min(len(plate_frames)-1,round(age*sum(burst['animation_rate'])/2))
        cells.append(plate_to_cell(plate_frames[frame],16,gain=rgba[0],floor=.10,ramp=ramp))
    explosion=particles(wraith,r'vehicles\wraith\effects\wraith mortar explosion')
    flare=next(r for r in explosion if r['particle'].endswith('flare h stealth cannon'))
    ring=next(r for r in explosion if r['particle'].endswith('light ring expand'))
    cells += frames(wraith,ring,2)
    # Source particle_next_sequence clamps the flare's selected sequence 3 to
    # sequence 0 because this owned bitmap has one sequence. It is renderable.
    cells += frames(wraith,flare,2)
    if len(cells)!=26:raise ValueError('Invalid mounted particle sheet layout')
    cells += [Image.new('RGBA',(16,16)) for _ in range(6)]
    image=sheet(cells,8);(quantized,),palette=pixel.quantise([image],32)
    legacy=quantized.copy()
    core_frames,core_reduction,core_contributions=additive_core_frames(wraith,selected[0],4,palette)
    contribution_sheet=Image.new('RGB',(64,16))
    for frame,image in enumerate(core_contributions):contribution_sheet.paste(image,(frame*16,0))
    contribution_path=out_path('sprites/mortar_core.png');contribution_sheet.save(contribution_path)
    write_json('sprites/mortar_core.json',dict(schema='hce-gba-source-mortar-additive-v1',cell=[16,16],columns=4,rows=1,
        source_cache=wraith.name,source_particle=selected[0]['particle'],source_bitmap=selected[0]['bitmap'],
        framebuffer_blend=selected[0]['blend'],source_emitter_tint=[selected[0]['tint'],selected[0]['tint_high']],
        pixel_rule='BOX average source RGB times source alpha and source emitter tint; black means no emitted contribution',
        gamma_exposure_or_recolour=False,frames=core_reduction['frames'],
        png_sha256=hashlib.sha256(contribution_path.read_bytes()).hexdigest()))
    for first,frame in enumerate(core_frames,2):quantized.paste(frame,((first%8)*16,(first//8)*16))
    unchanged=[]
    for cell in list(range(2))+list(range(6,32)):
        bounds=((cell%8)*16,(cell//8)*16,(cell%8+1)*16,(cell//8+1)*16)
        before=legacy.crop(bounds).tobytes();after=quantized.crop(bounds).tobytes()
        if before!=after:raise ValueError('Core reduction changed another mounted particle cell')
        unchanged.append(dict(cell=cell,rgba_sha256=hashlib.sha256(after).hexdigest()))
    core_reduction['unchanged_cells']=unchanged
    path=out_path('sprites/vehicle_fx.png');pixel.save(quantized,path)
    # first cell, frames, mean lifespan ticks, mean source radius Q8,
    # mean source axial velocity Q8 per tick, source blend enum.
    params=[[0,2,max(1,round(sum(flash_rows[0]['lifespan'])*15)),round(max(sum(r['radius'])/2 for r in flash_rows)*256),0,3]]
    for first,row in zip((2,6,10),selected):
        params.append([first,4,max(1,round(sum(row['lifespan'])*15)),round(sum(row['radius'])*128),round(sum(row['velocity'])*128/30),row['blend']])
    blast_ticks=max(1,round(blast_seconds*30))
    distribution_radius=read(wraith,types[0],tf,'radius','<f')[0]
    params += [[14,8,blast_ticks,round(distribution_radius*256),0,3],[22,2,max(1,round(sum(ring['lifespan'])*15)),round(sum(ring['radius'])*128),0,3]]
    projectile=wraith.tag('proj',r'vehicles\wraith\wraith mortar')
    charge_tag=wraith.tag('part',selected[0]['particle']);particle_fields=wraith.fields('Particle')
    secondary=wraith.dependency(charge_tag.address+particle_fields['secondary bitmap'])
    core_reduction['source_shader']=dict(
        shader_type=read(wraith,charge_tag.address,particle_fields,'shader type','<H')[0],
        shader_flags=read(wraith,charge_tag.address,particle_fields,'shader flags','<H')[0],
        framebuffer_blend=selected[0]['blend'],
        secondary_bitmap=secondary.name if secondary else None,
        secondary_anchor=read(wraith,charge_tag.address,particle_fields,'anchor','<H')[0],
        secondary_usage='Source anchor 2 is z-sprite depth; its blue-looking normal/depth data is not an emitted-colour multiplier',
        projectile_model=None if not wraith.dependency(projectile.address+wraith.fields('Object')['model']) else 'present')
    flare_params=[24,2,max(1,round(sum(flare['lifespan'])*15)),round(sum(flare['radius'])*128)]
    result=dict(schema='hce-gba-mounted-particles-v1',cell=[16,16],columns=8,rows=4,
        names=['ghost_flash','mortar_charge','mortar_smoke','mortar_trail','mortar_blast','mortar_ring'],
        params_layout=['first','frames','life_ticks','radius8','axial_velocity8','source_blend'],params=params,
        flare_params_layout=['first','frames','life_ticks','radius8'],flare_params=flare_params,
        ribbon_style=ribbon_style(wraith,selected[0],selected[2],projectile),
        core=dict(params_index=1,peak_cell=2,radius8=params[1][3],source_particle=selected[0]['particle'],
                  source_bitmap=selected[0]['bitmap'],representation='Blue-white source charge particle core; a projectile need not have a model to render a ball'),
        core_reduction=core_reduction,
        particle_velocity='Detached source effect particles inherit the projectile/emitter velocity in addition to their local axial velocity',
        source=dict(ghost_effect=r'vehicles\ghost\ghost gun fire beam',ghost_particles=flash_rows,
                    mortar_effect=r'vehicles\wraith\effects\wraith mortar',mortar_particles=selected,
                    explosion_system=system.name,explosion_states=state_meta,explosion_particles=explosion),
        approximation='Native 16px plate sampling, source-bounds midpoint, bounded particle count, binary luminance coverage; bounded blast uses the source system distribution radius; runtime blend reduction recorded separately',
        unrendered=[],
        png_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),palette_colors=len(palette))
    write_json('sprites/vehicle_fx.json',result)
    print(json.dumps(dict(params=params,colors=len(palette),file=str(path)),indent=2))


if __name__=='__main__':main()
