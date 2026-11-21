"""Validate source magazine reload outputs used by both cooker and installer."""
import hashlib,json
from pathlib import Path
from PIL import Image

WEAPONS=('pistol','assault_rifle','sniper_rifle','rocket_launcher','needler','plasma_rifle',
         'shotgun','plasma_pistol','fuel_rod','flamethrower')
MAGAZINE_WEAPONS={'pistol','assault_rifle','sniper_rifle','rocket_launcher','needler','flamethrower'}
KEYS={(255,0,255):1,(192,0,192):2,(128,0,128):3}
_SOURCE_CHECKED=set()

def samples(name,phase):
    canonical=[round(i*(phase['ticks']-1)/7) for i in range(8)]
    if phase.get('canonical_frames')!=canonical:raise ValueError('Canonical source reload sample grid changed: '+name)
    adjustments=phase.get('sampling_adjustments',[])
    if adjustments:
        if name!='rocket_launcher' or phase['phase']!='full' or len(adjustments)!=1:
            raise ValueError('Unapproved reload temporal sampling change')
        proof=adjustments[0]
        selected=proof.get('selected_frame',-100)
        expected_order=[canonical[5],canonical[5]-1,canonical[5]+1,canonical[5]-2,canonical[5]+2]
        if (proof.get('sample')!=5 or proof.get('canonical_frame')!=canonical[5] or
            proof.get('maximum_shift_ticks')!=2 or proof.get('tile_limit')!=361 or
            abs(selected-canonical[5])>2 or selected==canonical[5] or
            not isinstance(proof.get('candidates'),list) or not proof['candidates'] or
            [c.get('frame') for c in proof['candidates']]!=expected_order[:len(proof['candidates'])] or
            proof['candidates'][-1].get('frame')!=selected or proof['candidates'][-1].get('packed_tiles',999)>361):
            raise ValueError('Invalid bounded source reload sampling proof')
        canonical[5]=selected
    if phase.get('frames')!=canonical or len(set(canonical))!=8 or canonical!=sorted(canonical):
        raise ValueError('Source reload sample ordering changed: '+name)

def source_budget_guard(row,folder):
    """Re-derive the exceptional bounded key pose from owned source, not receipts."""
    phase=row['phases'][1]
    proof=phase.get('sampling_adjustments',[])
    identity=hashlib.sha256(json.dumps(row,sort_keys=True).encode()).hexdigest()
    import bake_reload as baker
    cache=baker.weapon_cache('rocket launcher')
    fingerprint=(identity,str(cache.path),cache.path.stat().st_size,cache.path.stat().st_mtime_ns)
    if fingerprint in _SOURCE_CHECKED:return
    weapon,model,graph=baker.weapon_fp(cache,'rocket launcher')
    bindings=baker.reload_types(cache,graph)
    if bindings!=row['source_animation_type_bindings'] or model.name!=row['model'] or graph.name!=row['graph']:
        raise ValueError('Owned source reload bindings differ')
    if hashlib.sha256(cache.path.read_bytes()).hexdigest()!=row['cache_sha256']:
        raise ValueError('Owned source reload cache differs')
    clip=cache.clip(graph,phase['clip'])
    if clip.count!=phase['ticks']:raise ValueError('Owned source reload duration differs')
    parts=cache.model(model.name,material_reader=baker.bv.fp_material_reader)
    baker.bv.set_view_stem('rocket launcher')
    canonical=phase['canonical_frames'][5]
    _,frame=baker.bv.render_screen(baker.bv.posed_frame(cache,model,graph,parts,clip,canonical))
    image,keys=baker.bv.downsample_keys(frame)
    palette=[tuple(c) for c in row['palette']]
    selected_image,selected_keys,selected,actual=baker.bounded_rocket_sample(cache,model,graph,parts,clip,canonical,image,keys,palette)
    expected_proof=[dict(sample=5,**actual)] if selected!=canonical else []
    if expected_proof!=proof or selected!=phase['frames'][5]:
        raise ValueError('Reload budget sample does not reproduce from owned source')
    rendered=baker.pixel.apply_palette(selected_image,palette,selected_keys)
    with Image.open(folder/phase['files'][5]) as baked:
        if baked.convert('RGBA').tobytes()!=rendered.tobytes():
            raise ValueError('Reload budget key pose pixels do not match selected owned source frame')
    _SOURCE_CHECKED.add(fingerprint)

def load(baked):
    folder=Path(baked)/'weapons'
    data=json.loads((folder/'reload_magazines.json').read_text())
    if (data.get('schema')!='hce-gba-fp-magazine-reload-v1' or data.get('tick_hz')!=30 or
        data.get('samples_per_phase')!=8 or set(data.get('weapons',{}))!=set(WEAPONS)):
        raise ValueError('Missing complete source magazine reload contract; run tools/bake_reload.py')
    for name,row in data['weapons'].items():
        if row.get('supported')!=(name in MAGAZINE_WEAPONS):raise ValueError('Reload support mismatch: '+name)
        bindings=row.get('source_animation_type_bindings',[])
        if [(x.get('phase'),x.get('type_slot')) for x in bindings]!=[('empty',7),('full',8)]:
            raise ValueError('Source reload type slots changed: '+name)
        if not row.get('supported'):
            if not row.get('reason'):raise ValueError('Missing source reload N/A reason: '+name)
            continue
        if name=='needler':
            import bake_reload as baker
            import needler_source
            if (row.get('material_recipe')!='owned-needle-glass-core-source-hue-v1' or
                row.get('source_emissive')!=needler_source.glow_source(baker.weapon_cache('needler'))):
                raise ValueError('Needler reload material uses stale source emission; run tools/bake_reload.py')
        phases=row.get('phases',[])
        hashes=row.get('files_sha256',{})
        masks=row.get('mask_receipts',{})
        hands=row.get('hands',{})
        if (len(phases)!=2 or not row.get('armor_mask_exact') or hands.get('procedural_fallback') is not False or
            hands.get('geometry')!='owned first-person hands, full source geometry' or not hands.get('model') or
            len(hands.get('geometry_sha256',''))!=64 or min(hands.get('vertices',0),hands.get('triangles',0),hands.get('nodes',0))<=0 or
            set(hashes)!=set(masks)):
            raise ValueError('Invalid source reload outputs: '+name)
        seen_clips={}
        expected_files=set()
        for phase,binding in zip(phases,bindings):
            if (phase.get('phase')!=binding['phase'] or phase.get('animation_index')!=binding['animation_index'] or
                phase.get('clip')!=binding['clip'] or not str(phase.get('clip','')).startswith('first-person reload-') or
                not 8<=phase.get('ticks',0)<=255 or
                len(phase.get('files',[]))!=8 or any(file not in hashes for file in phase['files'])):
                raise ValueError('Stale source reload phase: '+name)
            samples(name,phase)
            index=phase['animation_index']
            if not isinstance(index,int) or index<0:raise ValueError('Invalid reload source animation index: '+name)
            if index not in seen_clips:
                files=['%s_reload_%s_%d.png'%(name,phase['phase'],sample) for sample in range(8)]
                seen_clips[index]=(phase['clip'],phase['ticks'],phase['frames'],files)
                if expected_files.intersection(files):raise ValueError('Distinct source reload clips overlap: '+name)
                expected_files.update(files)
            clip,ticks,sample_frames,files=seen_clips[index]
            if (phase['clip'],phase['ticks'],phase['frames'],phase['files'])!=(clip,ticks,sample_frames,files):
                raise ValueError('Incomplete, reordered or falsely aliased source reload poses: '+name)
        if set(hashes)!=expected_files:raise ValueError('Source reload output inventory differs: '+name)
        for file,digest in hashes.items():
            if Path(file).name!=file or not file.startswith(name+'_reload_'):
                raise ValueError('Unsafe source reload filename')
            path=folder/file
            if hashlib.sha256(path.read_bytes()).hexdigest()!=digest:
                raise ValueError('Stale reload frame: '+file)
            with Image.open(path) as image:
                if image.size!=(240,160):raise ValueError('Incorrect reload framing: '+file)
                mask=bytes(KEYS.get(px[:3],0) if px[3] else 0 for px in image.convert('RGBA').getdata())
            if hashlib.sha256(mask).hexdigest()!=masks[file]['mask_sha256']:
                raise ValueError('Reload armor mask changed: '+file)
        if name=='rocket_launcher':source_budget_guard(row,folder)
    return data
