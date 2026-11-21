"""Protect mounted source FX colours without recooking validated world tables.

Only existing unlit saturated palette slots may change. The tool proves that
frozen world texels, flat colours, skies, water and lighting never reference
those changed entries; every non-palette array and palette offset stays exact.
Art and vehicle remaps must be recooked after integrating these staged outputs.
"""
import argparse,hashlib,json,re,shutil
from pathlib import Path
import fx_palette,pack_maps

ROOT=Path(__file__).resolve().parents[1]
def sha(text):return hashlib.sha256(text.encode()).hexdigest()

def refresh_proof(name,baked,source,out):
    """Stage metadata only: keep every palette RGB and world byte untouched."""
    folder=source/name;target=out/name;target.mkdir(parents=True,exist_ok=True)
    path=folder/'world_palette_meta.json';metadata=json.loads(path.read_text())
    palette=json.loads((folder/'world_palette.json').read_text());profile=fx_palette.source(baked)
    updated=fx_palette.refresh_source_proof(metadata,profile)
    fx_palette.validate(palette,updated,profile)
    (target/path.name).write_text(json.dumps(updated))
    receipt=dict(schema='hce-gba-fx-source-proof-refresh-v1',map=name,
                 before_source=metadata['protected_fx'],after_source=updated['protected_fx'],
                 world_data_sha256=hashlib.sha256((folder/'world_data.c').read_bytes()).hexdigest(),
                 palette_sha256=hashlib.sha256((folder/'world_palette.json').read_bytes()).hexdigest(),
                 only_metadata_source_hashes_changed=True)
    (target/'fx_source_refresh.json').write_text(json.dumps(receipt,indent=2)+'\n')
    print(name,'source hashes refreshed; palette/world files untouched',flush=True)

def refresh(name,baked,source,out):
    source=source/name;target=out/name
    if source.resolve()!=target.resolve():shutil.copytree(source,target,dirs_exist_ok=True)
    original=pack_maps.GEN;pack_maps.GEN=source.parent.parent
    try:c=pack_maps.read_cook(name)
    finally:pack_maps.GEN=original
    # read_cook's conventional gen/maps layout is intentional; refuse an
    # accidental source selection rather than patching a different package.
    if c['dir'].resolve()!=source.resolve():raise ValueError('Source must use a gen/maps/<key> layout')
    profile=fx_palette.source(baked);palette=c['pal'];meta=c['meta'];slots=meta['saturated']
    keep_count=min(10,len(slots)-len(profile['keys']))
    # Older cooks occasionally assigned a flat emissive world material to an
    # FX entry. Preserve those colours too; select other redundant FX slots.
    world_used=set(pack_maps.numbers(c,'world_materials')[2::4])
    for key in ('world_texels','world_tex_rom','world_imp_sheet','world_water_frames'):
        if key in c['arrays']:world_used.update(pack_maps.numbers(c,key))
    keep=set(range(len(slots)-keep_count,len(slots)))|{index for index,slot in enumerate(slots) if slot in world_used}
    colors,bindings=fx_palette.protect([palette[index] for index in slots],profile,keep=keep)
    updated=list(palette)
    for index,color in zip(slots,colors):updated[index]=tuple(color)
    changed={index for index,(a,b) in enumerate(zip(palette,updated)) if tuple(a)!=tuple(b)}
    if not changed<=set(slots):raise ValueError('FX update escaped existing saturated slots')
    if set(slots)&(set(meta['sky'])|set(meta.get('water',[]))|set(range(16,32))):raise ValueError('FX palette overlaps protected world slots')
    uses={}
    for key in ('world_texels','world_tex_rom','world_imp_sheet','world_water_frames'):
        if key in c['arrays']:
            values=pack_maps.numbers(c,key);uses[key]=sum(value in changed for value in values)
    if 'world_sky' in c['arrays']:uses['world_sky']=sum((value&255) in changed for value in pack_maps.numbers(c,'world_sky'))
    materials=pack_maps.numbers(c,'world_materials');uses['world_flat_colors']=sum(value in changed for value in materials[2::4])
    cmap=pack_maps.numbers(c,'world_colormap')
    uses['world_shading_cross_references']=sum((value&255) in changed and index%256 not in changed for index,value in enumerate(cmap))
    if any(uses.values()):raise ValueError('Frozen world references changed FX colours: '+name+' '+str(uses))
    if any(cmap[level*256+slot]!=slot*257 for level in range(16) for slot in slots):raise ValueError('FX palette block is not unlit: '+name)
    before=c['src'];match=next(m for m in pack_maps.ARRAY.finditer(before) if m.group(2)=='world_palette')
    words=[((b>>3)<<10)|((g>>3)<<5)|(r>>3) for r,g,b in updated]
    replacement='const unsigned short world_palette[256] = {\n'+',\n'.join('  '+','.join(map(str,words[i:i+16])) for i in range(0,256,16))+'\n};'
    after=before[:match.start()]+replacement+before[match.end():]
    unchanged={m.group(2):sha(m.group(0)) for m in pack_maps.ARRAY.finditer(before) if m.group(2)!='world_palette'}
    current={m.group(2):m for m in pack_maps.ARRAY.finditer(after)}
    if any(sha(current[key].group(0))!=digest for key,digest in unchanged.items()):raise ValueError('FX refresh changed a frozen world array')
    metadata=dict(meta,protected_fx=fx_palette.certificate(profile,slots,bindings));fx_palette.validate(updated,metadata,profile)
    (target/'world_data.c').write_text(after);(target/'world_palette.json').write_text(json.dumps(updated));(target/'world_palette_meta.json').write_text(json.dumps(metadata))
    receipt=dict(schema='hce-gba-fx-palette-refresh-v1',map=name,changed_slots=sorted(changed),
                 changes=[dict(slot=index,before=list(palette[index]),after=list(updated[index])) for index in sorted(changed)],
                 protected_fx=metadata['protected_fx'],non_fx_palette_exact=True,world_reference_counts=uses,retained_world_fx_slots=sorted(set(slots)&world_used),
                 unchanged_arrays=unchanged,world_header_sha256=hashlib.sha256((source/'world_data.h').read_bytes()).hexdigest(),
                 before_source_sha256=sha(before),after_source_sha256=sha(after),art_remaps_must_be_recooked=True)
    (target/'fx_palette_refresh.json').write_text(json.dumps(receipt,indent=2)+'\n')
    print(name,len(changed),'existing FX slots changed; all frozen world data/non-FX palette exact',flush=True)

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--baked',type=Path,default=ROOT/'assets-local/baked');p.add_argument('--source',type=Path,default=ROOT/'build/gen/maps');p.add_argument('--out',type=Path,required=True);p.add_argument('--proof-only',action='store_true',help='Refresh source hashes only, refusing any protected colour contract change');p.add_argument('maps',nargs='+');a=p.parse_args()
    relative=a.out.resolve().relative_to(ROOT.resolve())
    if not relative.parts or relative.parts[0] not in ('assets-local','build','private'):raise ValueError('FX outputs must stay in project ignored folders')
    for name in a.maps:
        if not re.fullmatch('[a-z0-9_]+',name):raise ValueError('Invalid map key')
        (refresh_proof if a.proof_only else refresh)(name,a.baked,a.source,a.out)

if __name__=='__main__':main()
