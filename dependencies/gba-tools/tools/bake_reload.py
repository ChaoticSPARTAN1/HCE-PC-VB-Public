"""Bake owned first-person reload clips with their weapon and skinned hands.

Writes shotgun phase poses/reload.json plus source magazine reload poses and
weapons/reload_magazines.json for all ten weapon support classifications.
The installer calls this after its ordinary viewmodel bake. HCE_GBA_BAKED_OUT
can stage the output under an ignored project directory without source writes.
"""
import argparse,hashlib,json,struct,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'tools/bake'))
import bake_viewmodels as bv
import fp_hands,halo,pixel
from common import WEAPONS,weapon_cache,weapon_fp,out_path

PHASES=(('enter','first-person enter'),('loop','first-person reload-empty'),
        ('exit_empty','first-person exit-empty'),('exit_full','first-person exit-full'))

def source_bindings(cache,weapon,graph):
    names=cache.clip_names(graph)
    rows=cache.block(graph.address+cache.fields('ModelAnimations')['first person weapons'],
        'ModelAnimationsAnimationGraphFirstPersonWeaponAnimations',8)
    if not rows:raise ValueError('Missing source first-person animation type table')
    entries=cache.block(rows[0]+cache.fields('ModelAnimationsAnimationGraphFirstPersonWeaponAnimations')['animations'],
        'ModelAnimationsFirstPersonWeapon',32)
    bindings={}
    for (phase,expected),slot in zip(PHASES,(23,7,24,25)):
        index=struct.unpack('<h',cache.read(entries[slot],2))[0]
        if not 0<=index<len(names) or names[index]!=expected:
            raise ValueError('Shotgun source animation type binding changed: '+phase)
        bindings[phase]=dict(type_slot=slot,animation_index=index,clip=names[index])
    mags=cache.block(weapon.address+cache.fields('Weapon')['magazines'],'WeaponMagazine',2)
    if len(mags)!=1:raise ValueError('Expected one source shotgun magazine')
    fields=cache.fields('WeaponMagazine');at=mags[0]
    magazine=dict(reload_seconds=struct.unpack('<f',cache.read(at+fields['reload time'],4))[0],
        rounds_reloaded=struct.unpack('<h',cache.read(at+fields['rounds reloaded'],2))[0],
        rounds_loaded_maximum=struct.unpack('<h',cache.read(at+fields['rounds loaded maximum'],2))[0])
    if magazine['rounds_reloaded']!=1:raise ValueError('Shotgun source no longer reloads one shell')
    return bindings,magazine

def bake_shotgun():
    cache=weapon_cache('shotgun');weapon,model,graph=weapon_fp(cache,'shotgun')
    bindings,magazine=source_bindings(cache,weapon,graph)
    parts=cache.model(model.name,material_reader=bv.material_reader)
    bv.set_view_stem('shotgun');images=[];keys=[];rows=[]
    for phase,name in PHASES:
        clip=cache.clip(graph,name)
        if isinstance(clip,halo.Overlay):raise ValueError('Expected source base reload clip: '+name)
        samples=[round(i*(clip.count-1)/3) for i in range(4)]
        files=[]
        for sample,index in enumerate(samples):
            scene=bv.posed_frame(cache,model,graph,parts,clip,index)
            _,frame=bv.render_screen(scene)
            image,mask=bv.downsample_keys(frame)
            images.append(image);keys.append(mask)
            files.append('shotgun_reload_%s_%d.png'%(phase,sample))
        rows.append(dict(phase=phase,clip=name,ticks=clip.count,frames=samples,files=files))
    quantised,palette=pixel.quantise(images,15,reserved=bv.TEAM_KEYS,key_maps=keys)
    files=[name for row in rows for name in row['files']]
    receipts={};mask_receipts={}
    armor_keys={tuple(rgb):index for index,rgb in pixel.TEAM_KEYS.items()}
    for image,original,key_map,name in zip(quantised,images,keys,files):
        expected=bytes(key if pixel_[3] else 0 for key,pixel_ in zip(key_map,original.getdata()))
        actual=bytes(armor_keys.get(pixel_[:3],0) if pixel_[3] else 0 for pixel_ in image.getdata())
        if expected!=actual:raise ValueError('Shotgun reload armor mask changed: '+name)
        path=out_path('weapons/'+name);pixel.save(image,path)
        receipts[name]=hashlib.sha256(path.read_bytes()).hexdigest()
        mask_receipts[name]=dict(mask_sha256=hashlib.sha256(expected).hexdigest(),armor_pixels=sum(bool(v) for v in expected))
    report=dict(schema='hce-gba-fp-reload-v1',weapon='shotgun',cache=cache.name,
        model=model.name,graph=graph.name,tick_hz=30,phases=rows,
        source_animation_type_bindings=bindings,source_magazine=magazine,
        hands=fp_hands.receipt(cache),palette=palette,files_sha256=receipts,
        armor_mask_exact=True,mask_receipts=mask_receipts,
        sampling='Four complete-source poses per phase including first and last frame; nearest source pose at 30 Hz',
        timing='Source weapon_get_first_person_animation_time overrides first-shell duration with enter frame count; reload-empty frame count for subsequent shells. Enter duration is not added to another insert duration. Source exits are visual and do not add an invented magazine transfer delay.',
        timing_reference=dict(file='items/weapons.c',functions=['weapon_magazine_start_reload','weapon_get_first_person_animation_time','weapon_magazine_finish_reload'],
            first_shell='first_round selects shotgun_enter and overrides timer with that clip frame count',
            subsequent_shell='first_round false selects reload-while-empty clip frame count',
            completion='state timer expiry calls magazine finish, transfers rounds_reloaded, then starts next shell with first_round false'))
    out_path('weapons/reload.json').write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps({row['phase']:dict(ticks=row['ticks'],frames=row['frames']) for row in rows},indent=2))

MAGAZINE_WEAPONS = ('pistol','assault_rifle','sniper_rifle','rocket_launcher','needler','flamethrower')


def reload_types(cache,graph):
    names=cache.clip_names(graph)
    rows=cache.block(graph.address+cache.fields('ModelAnimations')['first person weapons'],
        'ModelAnimationsAnimationGraphFirstPersonWeaponAnimations',8)
    if not rows:raise ValueError('Missing first-person animation type table: '+graph.name)
    entries=cache.block(rows[0]+cache.fields('ModelAnimationsAnimationGraphFirstPersonWeaponAnimations')['animations'],
        'ModelAnimationsFirstPersonWeapon',32)
    result=[]
    for phase,slot in (('empty',7),('full',8)):
        index=struct.unpack('<h',cache.read(entries[slot],2))[0] if slot<len(entries) else -1
        if index>=len(names):raise ValueError('Invalid source reload animation index')
        result.append(dict(phase=phase,type_slot=slot,animation_index=index,
                           clip=names[index] if index>=0 else None))
    return result


def _write_poses(images,keys,files,palette_images=None,palette_keys=None):
    quantised,palette=pixel.quantise(palette_images or images,15,reserved=bv.TEAM_KEYS,key_maps=palette_keys or keys)
    if palette_images is not None:
        quantised=[pixel.apply_palette(image,palette,key) for image,key in zip(images,keys)]
    receipts,masks={},{}
    armor_keys={tuple(rgb):index for index,rgb in pixel.TEAM_KEYS.items()}
    for image,original,key_map,name in zip(quantised,images,keys,files):
        expected=bytes(key if px[3] else 0 for key,px in zip(key_map,original.getdata()))
        actual=bytes(armor_keys.get(px[:3],0) if px[3] else 0 for px in image.getdata())
        if expected!=actual:raise ValueError('Reload armor mask changed: '+name)
        path=out_path('weapons/'+name);pixel.save(image,path)
        receipts[name]=hashlib.sha256(path.read_bytes()).hexdigest()
        masks[name]=dict(mask_sha256=hashlib.sha256(expected).hexdigest(),armor_pixels=sum(bool(v) for v in expected))
    return palette,receipts,masks


def occupied_tiles(image):
    """Native OBJ tile grid is anchored16px left of the240px screen."""
    from PIL import Image
    pad=Image.new('RGBA',(256,160),(0,0,0,0));pad.paste(image,(16,0))
    alpha=pad.getchannel('A')
    return sum(bool(alpha.crop((x,y,x+8,y+8)).getbbox()) for y in range(0,160,8) for x in range(0,256,8))


def bounded_rocket_sample(cache,model,graph,parts,clip,canonical,image,keys,palette):
    """One complete source key pose may move at most2ticks to fit OBJ VRAM."""
    candidates=[]
    for index in (canonical,canonical-1,canonical+1,canonical-2,canonical+2):
        if not 0<=index<clip.count:continue
        if index!=canonical:
            _,frame=bv.render_screen(bv.posed_frame(cache,model,graph,parts,clip,index))
            image,keys=bv.downsample_keys(frame)
        import reload_obj
        encoded=pixel.apply_palette(image,palette,keys)
        cells,count=reload_obj.source_cells(encoded)
        candidates.append(dict(frame=index,occupied_tiles=occupied_tiles(image),packed_tiles=count,
            cells=len(cells) if cells is not None else None,
            rgba_sha256=hashlib.sha256(image.tobytes()).hexdigest(),
            mask_sha256=hashlib.sha256(bytes(keys)).hexdigest()))
        if cells is not None and count<=361:
            return image,keys,index,dict(policy='nearest complete source pose within2ticks; no cropping/scaling; retain8 ordered poses',
                canonical_frame=canonical,selected_frame=index,maximum_shift_ticks=2,tile_limit=361,candidates=candidates)
    raise ValueError('No source rocket reload pose within2ticks fits the six-HUD-strip OBJ budget')


def bake_magazines(samples_per_phase=8):
    """Resolve graph slots, not guessed clip names; heat weapons remain explicit N/A."""
    report=dict(schema='hce-gba-fp-magazine-reload-v1',tick_hz=30,samples_per_phase=samples_per_phase,
        sampling='Eight complete-source poses per distinct clip including first/last; actual reload timer maps proportionally onto the source clip',
        geometry='owned first-person weapon and skinned hands, full source geometry',
        palette_policy='Map reload poses into the unchanged existing per-weapon OBJ bank; preserve all previous idle/fire/melee pixels',
        weapons={})
    cache_hashes={}
    for name,stem in WEAPONS:
        cache=weapon_cache(stem);weapon,model,graph=weapon_fp(cache,stem)
        bindings=reload_types(cache,graph)
        if cache.name not in cache_hashes:
            digest=hashlib.sha256()
            with cache.path.open('rb') as source:
                for block in iter(lambda:source.read(1<<20),b''):digest.update(block)
            cache_hashes[cache.name]=digest.hexdigest()
        row=dict(cache=cache.name,cache_sha256=cache_hashes[cache.name],model=model.name,graph=graph.name,
                 source_animation_type_bindings=bindings,supported=name in MAGAZINE_WEAPONS)
        if name=='needler':
            import needler_source
            row['source_emissive']=needler_source.glow_source(cache)
            row['material_recipe']='owned-needle-glass-core-source-hue-v1'
        report['weapons'][name]=row
        if name not in MAGAZINE_WEAPONS:
            row['reason']='Separate source enter/insert/exit phases are in reload.json' if name=='shotgun' else 'Source battery/heat weapon; no magazine reload animation is selected'
            continue
        if any(not binding['clip'] or not binding['clip'].startswith('first-person reload-') for binding in bindings):
            raise ValueError('Missing source magazine reload clip: '+name)
        parts=cache.model(model.name,material_reader=bv.fp_material_reader)
        bv.set_view_stem(stem)
        images,keys,files,phases,clips=[],[],[],[],{}
        palette_images,palette_keys=[],[]
        for binding in bindings:
            clip=cache.clip(graph,binding['clip'])
            if isinstance(clip,halo.Overlay) or not 1<=clip.count<=255:
                raise ValueError('Unsupported source reload clip: '+binding['clip'])
            samples=[round(i*(clip.count-1)/(samples_per_phase-1)) for i in range(samples_per_phase)]
            canonical_samples=list(samples);adjustments=[]
            if binding['animation_index'] not in clips:
                clip_files=[]
                for sample,index in enumerate(samples):
                    scene=bv.posed_frame(cache,model,graph,parts,clip,index)
                    _,frame=bv.render_screen(scene)
                    image,mask=bv.downsample_keys(frame)
                    palette_images.append(image);palette_keys.append(mask)
                    images.append(image);keys.append(mask)
                    filename='%s_reload_%s_%d.png'%(name,binding['phase'],sample)
                    files.append(filename);clip_files.append(filename)
                clips[binding['animation_index']]=clip_files
            phases.append(dict(**binding,ticks=clip.count,frames=samples,canonical_frames=canonical_samples,
                               sampling_adjustments=adjustments,files=clips[binding['animation_index']]))
        if name=='rocket_launcher':
            phase=phases[1];sample=5;position=files.index(phase['files'][sample])
            _,palette=pixel.quantise(palette_images,15,reserved=bv.TEAM_KEYS,key_maps=palette_keys)
            clip=cache.clip(graph,phase['clip'])
            image,mask,index,proof=bounded_rocket_sample(cache,model,graph,parts,clip,phase['frames'][sample],
                images[position],keys[position],palette)
            images[position]=image;keys[position]=mask;phase['frames'][sample]=index
            if index!=phase['canonical_frames'][sample]:phase['sampling_adjustments']=[dict(sample=sample,**proof)]
        palette,receipts,masks=_write_poses(images,keys,files,palette_images,palette_keys)
        row.update(phases=phases,hands=fp_hands.receipt(cache),palette=palette,files_sha256=receipts,
                   armor_mask_exact=True,mask_receipts=masks)
        print('reload %-16s %d distinct source poses; %s'%(name,len(files),[(p['phase'],p['clip'],p['ticks']) for p in phases]),flush=True)
    out_path('weapons/reload_magazines.json').write_text(json.dumps(report,indent=2)+'\n')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--magazines-only',action='store_true',help='Scoped new magazine poses; retain existing shotgun outputs')
    args=parser.parse_args()
    if not args.magazines_only:bake_shotgun()
    bake_magazines()


if __name__=='__main__':main()
