"""Owned-source mortar emitted-light classes and native additive palette tables.

These RGBs are emitted contributions, not opaque sprite colours. No exposure,
normalisation, tint replacement or hand-painted light is applied.
"""
from collections import Counter
import hashlib,json
from pathlib import Path
from PIL import Image

CLASSES=32
SCHEMA='hce-gba-source-mortar-additive-v1'

def native(rgb):return tuple((int(c)>>3)<<3 for c in rgb)
def distance(a,b):return sum(w*(x-y)**2 for w,x,y in zip((2,4,3),a,b))
def blue(rgb):return rgb[2]>rgb[0] and rgb[2]>=rgb[1]

def load(baked):
    folder=Path(baked)/'sprites';png=folder/'mortar_core.png';meta_path=folder/'mortar_core.json'
    meta=json.loads(meta_path.read_text())
    if meta.get('schema')!=SCHEMA or meta.get('framebuffer_blend')!=3 or meta.get('gamma_exposure_or_recolour') is not False:
        raise ValueError('Authentic additive mortar source contract missing')
    if hashlib.sha256(png.read_bytes()).hexdigest()!=meta['png_sha256']:raise ValueError('Mortar contribution image hash differs')
    image=Image.open(png).convert('RGB')
    if image.size!=(64,16) or meta['cell']!=[16,16] or meta['columns']!=4:raise ValueError('Mortar contribution frame layout differs')
    for frame,proof in enumerate(meta['frames']):
        crop=image.crop((frame*16,0,(frame+1)*16,16))
        if hashlib.sha256(crop.tobytes()).hexdigest()!=proof['reduced_rgb_sha256']:raise ValueError('Mortar source contribution frame hash differs')
    values=[native(rgb) for rgb in image.getdata()];counts=Counter(v for v in values if any(v));points=sorted(counts)
    # Weighted source medoids: every retained emission colour is an actual
    # native source sample, including the dark blue halo and hot white centre.
    centres=[max(points,key=lambda p:counts[p]*sum(p))]
    while len(centres)<min(CLASSES-1,len(points)):
        centres.append(max((p for p in points if p not in centres),key=lambda p:min(distance(p,c) for c in centres)*counts[p]**.5))
    for _ in range(20):
        groups=[[] for _ in centres]
        for p in points:
            candidates=[i for i,c in enumerate(centres) if blue(c)==blue(p)] or list(range(len(centres)))
            groups[min(candidates,key=lambda i:distance(p,centres[i]))].append(p)
        updated=[]
        for centre,group in zip(centres,groups):
            if not group:updated.append(centre);continue
            n=sum(counts[p] for p in group);mean=tuple(sum(p[c]*counts[p] for p in group)/n for c in range(3))
            updated.append(min(group,key=lambda p:distance(p,mean)))
        if updated==centres:break
        centres=updated
    colours=[(0,0,0),*centres];colours+= [(0,0,0)]*(CLASSES-len(colours))
    indices=[]
    for p in values:
        if not any(p):indices.append(0);continue
        candidates=[i for i,c in enumerate(colours[1:],1) if any(c) and blue(c)==blue(p)]
        indices.append(min(candidates,key=lambda i:distance(p,colours[i])))
    proof=dict(schema='hce-gba-mortar-additive-classes-v1',source=meta,source_meta_sha256=hashlib.sha256(meta_path.read_bytes()).hexdigest(),
               classes=CLASSES,colours=[list(c) for c in colours],indices_sha256=hashlib.sha256(bytes(indices)).hexdigest(),
               exact_source_native_medoids=True,no_exposure_recolour_or_gamma=True,
               source_native_blue_pixels=sum(blue(p) for p in values),class_blue_pixels=sum(blue(colours[i]) for i in indices))
    if proof['source_native_blue_pixels']!=proof['class_blue_pixels']:raise ValueError('Mortar emission classes changed source blue family')
    return dict(indices=indices,colours=colours,proof=proof)

def lut(palette,colours):
    """32x256: saturating native source emission added to native background.

    Only candidates that cannot darken any background channel are eligible.
    Mutable player armour indices are never selected as an output colour.
    """
    pal=[native(c) for c in palette];out=[]
    allowed=[i for i in range(256) if not 16<=i<32]
    candidates={bg:[i for i in allowed if all(a>=b for a,b in zip(pal[i],rgb))] for bg,rgb in enumerate(pal)}
    for colour in colours:
        for bg,rgb in enumerate(pal):
            if not any(colour):out.append(bg);continue
            want=tuple(min(248,a+b) for a,b in zip(rgb,colour))
            eligible=candidates[bg]
            out.append(min(eligible,key=lambda i:distance(pal[i],want)) if eligible else bg)
    return out
