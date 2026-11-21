"""Protect actual mounted-flash source colours inside the existing unlit FX block."""
from collections import Counter
import hashlib,json
from pathlib import Path
from PIL import Image

SCHEMA='hce-gba-protected-mounted-palette-v1'

def native(rgb):return tuple((int(channel)>>3)<<3 for channel in rgb)
def distance(a,b):return sum(weight*(x-y)**2 for weight,x,y in zip((2,4,3),a,b))

def source(baked):
    folder=Path(baked)/'sprites';path=folder/'vehicle_fx.png';meta_path=folder/'vehicle_fx.json';meta=json.loads(meta_path.read_text())
    if meta.get('schema')!='hce-gba-mounted-particles-v1' or meta.get('names',[None])[0]!='ghost_flash':raise ValueError('Mounted flash source contract missing')
    first,frames=meta['params'][0][:2];cw,ch=meta['cell'];columns=meta['columns'];counts=Counter()
    with Image.open(path) as image:
        image=image.convert('RGBA')
        for cell in range(first,first+frames):
            crop=image.crop(((cell%columns)*cw,(cell//columns)*ch,(cell%columns+1)*cw,(cell//columns+1)*ch))
            counts.update(pixel[:3] for pixel in crop.getdata() if pixel[3])
    if len(counts)<5:raise ValueError('Mounted source flash has fewer than five source colours')
    keys=[dict(rgb=list(rgb),native=list(native(rgb)),source_pixels=count) for rgb,count in counts.most_common(5)]
    if not any(k['native'][2]>k['native'][1] and k['native'][2]>k['native'][0] for k in keys):raise ValueError('Mounted flash source blue chroma is missing')
    return dict(schema=SCHEMA,source_png_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),source_meta_sha256=hashlib.sha256(meta_path.read_bytes()).hexdigest(),
                cells=list(range(first,first+frames)),cell=[cw,ch],columns=columns,keys=keys,source_opaque_pixels=sum(counts.values()),
                exact_source_pixels=sum(k['source_pixels'] for k in keys),rule='Five most frequent actual source flash RGBs; native BGR555, no tint or brightness replacement')

def protect(colors,profile,keep=()):
    """Replace only redundant general FX entries; protected streak keys stay put."""
    result=[tuple(color) for color in colors];keep=set(keep);assigned=set();bindings=[]
    if len(result)-len(keep)<len(profile['keys']):raise ValueError('Insufficient general FX slots for source flash colours')
    for key in profile['keys']:
        rgb=tuple(key['rgb']);target=native(rgb)
        same=[i for i,color in enumerate(result) if native(color)==target and i not in assigned]
        if same:index=same[0]
        else:
            candidates=[i for i in range(len(result)) if i not in keep and i not in assigned]
            if not candidates:raise ValueError('No reusable unlit FX palette slot')
            def loss(i):
                others=[native(color) for j,color in enumerate(result) if j!=i]
                return min(distance(native(result[i]),other) for other in others),i
            index=min(candidates,key=loss);result[index]=rgb
        assigned.add(index);bindings.append(index)
    return result,bindings

def certificate(profile,slots,bindings):
    return dict(profile,keys=[dict(key,slot=slots[index]) for key,index in zip(profile['keys'],bindings)])

def refresh_source_proof(metadata,profile):
    """Refresh whole-atlas provenance only when the protected source is identical."""
    before=metadata['protected_fx']
    expected=dict(before,keys=[{k:v for k,v in key.items() if k!='slot'} for key in before['keys']])
    hashes=('source_png_sha256','source_meta_sha256')
    if {k:v for k,v in expected.items() if k not in hashes}!={k:v for k,v in profile.items() if k not in hashes}:
        raise ValueError('Protected source cells changed; a palette recook is required')
    return dict(metadata,protected_fx=dict(before,**{key:profile[key] for key in hashes}))

def validate(palette,metadata,profile=None):
    proof=metadata.get('protected_fx')
    if not proof or proof.get('schema')!=SCHEMA:raise ValueError('Protected mounted flash palette missing')
    if profile and (proof['source_png_sha256']!=profile['source_png_sha256'] or proof['source_meta_sha256']!=profile['source_meta_sha256']):raise ValueError('Protected mounted palette source changed')
    sat=set(metadata['saturated']);slots=[]
    for key in proof['keys']:
        slot=key['slot'];slots.append(slot)
        if slot not in sat or native(palette[slot])!=tuple(key['native']):raise ValueError('Mounted source colour lost in map palette')
    if len(set(slots))!=5:raise ValueError('Mounted protected palette entries overlap')
    return proof

def nearest(rgb,palette,metadata):
    proof=metadata['protected_fx']
    for key in proof['keys']:
        if tuple(key['rgb'])==tuple(rgb):return key['slot']
    # Rare source colours quantise within the same unlit effect block, so they
    # cannot be relit to a terrain colour by the brightest colour-map row.
    return min(metadata['saturated'],key=lambda index:distance(native(palette[index]),rgb))
