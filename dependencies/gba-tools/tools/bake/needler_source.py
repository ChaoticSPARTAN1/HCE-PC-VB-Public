"""Original Needler effect colors; ColorARGB alpha is never a color channel."""
import hashlib
import struct

from PIL import Image

from materials import Texture


def glow_source(cache):
    """Original additive needle contrail hue, from its actual source texels."""
    tag=cache.tag('cont',r'weapons\needler\needler')
    bitmap=cache.dependency(tag.address+cache.fields('Contrail')['bitmap'],'bitm')
    image=cache.image(bitmap,target=32).convert('RGBA')
    pixels=[p for p in image.getdata() if p[3]>8]
    mean=[sum(p[i] for p in pixels)/len(pixels) for i in range(3)]
    maximum=max(mean)
    if maximum<=0:raise ValueError('Original Needler glow bitmap is black')
    glass=cache.tag('sgla',r'weapons\needler\shaders\needler luminous');gf=cache.fields('ShaderTransparentGlass')
    tint=list(struct.unpack('<3f',cache.read(glass.address+gf['perpendicular tint color'],12)))
    core=cache.tag('sotr',r'weapons\needler\shaders\needler core');cf=cache.fields('ShaderTransparentGeneric')
    flags=cache.read(core.address+cf['shader transparent generic flags'],1)[0]
    return dict(revision='owned-needle-glow-hue-v1',shader=core.name,
        bitmap=bitmap.name,cache=cache.name,source_rgba_sha256=hashlib.sha256(image.tobytes()).hexdigest(),
        emission_hue=[value/maximum for value in mean],
        glass_perpendicular_tint=tint,core_two_sided=bool(flags&4),
        approximation='GBA glass/core proxy: original glass perpendicular tint without gray bias, no glass depth write, original two-sided core and original needle contrail hue on its noise; not full seven-stage Xbox combiner parity',
        geometry_coverage_unchanged=True,authored_rgb=False)


def apply_fp(cache,tag,material):
    if tag.name==r'weapons\needler\shaders\needler luminous' and tag.group_name=='sgla':
        source=glow_source(cache)
        material.update(texture=Texture.solid(tuple(round(c*255) for c in source['glass_perpendicular_tint'])+(255,)),
            lit=False,emissive=(0,0,0),spec=0,blend='alpha',alpha_test=0)
        return material
    if tag.name!=r'weapons\needler\shaders\needler core':return material
    source=glow_source(cache)
    texture=material['texture']
    # Keep original noise detail/alpha and original geometry. Only its additive
    # emission hue changes from the incorrect grayscale-only approximation.
    image=Image.new('RGBA',(texture.w,texture.h))
    image.putdata([tuple(round(p[i]*source['emission_hue'][i]) for i in range(3))+(p[3],) for p in texture.px])
    material.update(texture=Texture(image),palette_anchor_emission=True,emissive_source=source,two_sided=source['core_two_sided'])
    return material


def effect_colors(cache):
    system=cache.tag('pctl',r'weapons\needler\effects\explosion')
    sf,tf,pf=cache.fields('ParticleSystem'),cache.fields('ParticleSystemType'),cache.fields('ParticleSystemTypeParticleState')
    states=[]
    for kind in cache.block(system.address+sf['particle types'],'ParticleSystemType',16):
        if cache.string(kind)!='c fire':continue
        for state in cache.block(kind+tf['particle states'],'ParticleSystemTypeParticleState',32):
            colors=[list(struct.unpack('<4f',cache.read(state+pf[field],16))) for field in ('color 1','color 2')]
            states.append(dict(name=cache.string(state),argb=colors,rgb=[color[1:4] for color in colors]))
    if [s['name'] for s in states]!=['needler burst','needle smoke','death']:
        raise ValueError('Original Needler particle states changed')
    effect=cache.tag('effe',r'weapons\needler\effects\explosion')
    ef,evf,epf=cache.fields('Effect'),cache.fields('EffectEvent'),cache.fields('EffectParticle')
    bolts=[]
    for event in cache.block(effect.address+ef['events'],'EffectEvent',32):
        for particle in cache.block(event+evf['particles'],'EffectParticle',128):
            tag=cache.dependency(particle+epf['particle type'])
            if tag is None or tag.name!=r'effects\particles\energy\plasma electric bolts':continue
            color=list(struct.unpack('<4f',cache.read(particle+epf['tint lower bound'],16)))
            bolts.append(dict(particle=tag.name,argb=color,rgb=color[1:4]))
    if len(bolts)!=1:raise ValueError('Original Needler electrical burst missing')
    return dict(revision='owned-needler-argb-colors-v1',cache=cache.name,states=states,bolts=bolts[0],
                rule='Original ColorARGB: opacity=channel0, RGB=channels1..3; no authored tint')
