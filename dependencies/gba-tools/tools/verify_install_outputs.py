"""Fail an installer build on stale/missing source assets or hardware-budget errors."""
import argparse,hashlib,json,os,subprocess,sys
from pathlib import Path
from PIL import Image
ROOT=Path(__file__).resolve().parents[1];BAKED=ROOT/'assets-local/baked';GEN=ROOT/'build/gen'

def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()

def verify_source_materials(folder,name):
    materials=json.loads((Path(folder)/'materials.json').read_text())['materials']
    if any(row.get('developer_preview') or str(row.get('note','')).startswith('water re-baked by bake_water.py:') for row in materials):
        raise ValueError('Authored water preview is not a source install; rebake world materials: '+name)

def verify_armor_mask(file,digest,shades=False):
    if Path(file).name!=file:raise ValueError('Invalid first-person mask filename')
    keys={(255,0,255):1,(192,0,192):2,(128,0,128):3}
    with Image.open(BAKED/'weapons'/file) as image:
        pixels=image.convert('RGBA')
        mask=bytes((keys.get(p[:3],0) if shades else int(p[:3] in keys)) if p[3] else 0 for p in pixels.getdata())
    if hashlib.sha256(mask).hexdigest()!=digest:raise ValueError('First-person source armor mask changed: '+file)

def verify_pickups(folder):
    bounds=json.loads((folder/'pickups_physical.json').read_text())
    source=json.loads((folder/'pickups.json').read_text())
    layout=['width8','height8','right_offset8','bottom_offset8']
    if bounds.get('schema')!='hce-gba-pickup-bounds-v1' or bounds.get('layout')!=layout or source.get('cell')!=[32,24]:
        raise ValueError('Missing source pickup bounds')
    if len(bounds['items'])!=12 or len(source['items'])!=12:
        raise ValueError('Incomplete source pickup bounds')
    with Image.open(folder/'pickups.png') as image:sheet=image.convert('RGBA')
    if sheet.size!=(384,24):raise ValueError('Invalid source pickup sheet dimensions')
    for index,(row,original) in enumerate(zip(bounds['items'],source['items'])):
        if row.get('cell')!=index or original.get('cell')!=index or row.get('model')!=original.get('model'):
            raise ValueError('Source pickup order mismatch: '+str(index))
        values=row.get('bounds8',[])
        if len(values)!=4 or any(type(v) is not int or not -32768<=v<=32767 for v in values) or min(values[:2])<=0:
            raise ValueError('Invalid physical pickup bounds: '+str(index))
        digest=hashlib.sha256(sheet.crop((index*32,0,(index+1)*32,24)).tobytes()).hexdigest()
        if digest!=row.get('pixels_sha256') or digest!=original.get('pixels_sha256'):
            raise ValueError('Stale source pickup bounds: '+str(index))

def verify(phase,maps):
    import cook_art
    import cook_vehicles
    import fx_palette
    import mortar_glow
    from pack_maps import read_cook
    baked_art_inputs=cook_art.require_baked_inputs(maps)
    palette_recipe=None
    if os.environ.get('HCE_GBA_REQUIRE_BAKED')=='1':
        import palette_basis
        palette_recipe=palette_basis.certificate(cook_art,palette_basis.images(cook_art))
    required=[]
    protected_profile=fx_palette.source(BAKED)
    source_glow=mortar_glow.load(BAKED)
    required += [BAKED/'sprites/mortar_core.png',BAKED/'sprites/mortar_core.json']
    mask=json.loads((BAKED/'sprites/player_palette.json').read_text())
    if not mask.get('armor_keys_exact') or not mask.get('nonarmor_palette_excludes_keys'):
        raise ValueError('Player armor mask audit missing; run tools/finalize_player_palette.py')
    expected={'soldier_'+name for name in ('pistol','assault_rifle','sniper_rifle','rocket_launcher','needler','plasma_rifle','shotgun','plasma_pistol','fuel_rod','flamethrower')}|{'soldier_seated'}
    if set(mask.get('mask_receipts',{}))!=expected:raise ValueError('Incomplete player armor mask receipt')
    for name,receipt in mask['mask_receipts'].items():
        if sha(BAKED/'sprites'/(name+'.png'))!=receipt['output_sha256']:
            raise ValueError('Stale player armor mask receipt: '+name)
    verify_pickups(BAKED/'sprites')
    palette_sha=hashlib.sha256(json.dumps(mask['colors']).encode()).hexdigest()
    melee=json.loads((BAKED/'weapons/melee.json').read_text())['weapons']
    for weapon in ('pistol','assault_rifle','sniper_rifle','rocket_launcher','needler','plasma_rifle','shotgun','plasma_pistol','fuel_rod','flamethrower'):
        path=BAKED/'sprites'/('soldier_'+weapon+'.json');meta=json.loads(path.read_text())
        if meta.get('geometry')!='owned model, full source geometry' or meta.get('cell')!=[96,96]:
            raise ValueError('Retired player art; re-run the art bake: '+weapon)
        required += [path,path.with_suffix('.png')]
        fp=BAKED/'weapons'/(weapon+'_source.json')
        first_person=json.loads(fp.read_text());hands=first_person.get('hands',{})
        if (hands.get('geometry')!='owned first-person hands, full source geometry' or
            hands.get('procedural_fallback') is not False or not hands.get('model') or
            not hands.get('geometry_sha256') or min(hands.get('vertices',0),hands.get('triangles',0),hands.get('nodes',0))<=0):
            raise ValueError('First-person hands need an owned-source rebake: '+weapon)
        required.append(fp)
        for proof in (first_person,melee[weapon]):
            if not proof.get('armor_mask_exact') or not proof.get('source_armor_masks_sha256'):
                raise ValueError('Missing first-person armor mask audit: '+weapon)
            for file,digest in proof['source_armor_masks_sha256'].items():verify_armor_mask(file,digest)
        for file,digest in first_person.get('outputs_sha256',{}).items():
            if Path(file).name!=file or sha(BAKED/'weapons'/file)!=digest:raise ValueError('Stale source viewmodel: '+file)
        direction=BAKED/'players'/('directional_'+weapon+'.json');dm=json.loads(direction.read_text())
        if not dm.get('armor_keys_exact') or len(dm.get('rows',[]))!=7 or sha(direction.with_suffix('.png'))!=dm['output_sha256']:
            raise ValueError('Missing or stale source directional cycles: '+weapon)
        if dm.get('palette_colors_sha256')!=palette_sha:
            raise ValueError('Directional cycles use a stale player palette: '+weapon)
        with Image.open(direction.with_suffix('.png')) as image:
            if image.size!=(768,2688):raise ValueError('Invalid directional sheet dimensions: '+weapon)
        required += [direction,direction.with_suffix('.png')]
    certificate=json.loads((BAKED/'vehicles/tiers/fidelity.json').read_text())
    reload_meta=json.loads((BAKED/'weapons/reload.json').read_text())
    if (reload_meta.get('schema')!='hce-gba-fp-reload-v1' or reload_meta.get('tick_hz')!=30 or
        tuple(row['phase'] for row in reload_meta.get('phases',[]))!=('enter','loop','exit_empty','exit_full') or
        len(reload_meta.get('files_sha256',{}))!=16 or not reload_meta.get('armor_mask_exact') or
        set(reload_meta.get('mask_receipts',{}))!=set(reload_meta.get('files_sha256',{})) or
        reload_meta.get('hands',{}).get('procedural_fallback') is not False):
        raise ValueError('Missing source shotgun reload phases; run tools/bake_reload.py')
    for file,digest in reload_meta['files_sha256'].items():
        path=BAKED/'weapons'/file
        if path.parent!=BAKED/'weapons' or sha(path)!=digest:raise ValueError('Stale source reload frame: '+file)
        verify_armor_mask(file,reload_meta['mask_receipts'][file]['mask_sha256'],shades=True)
    import reload_contract
    magazine_reloads=reload_contract.load(BAKED)
    required.append(BAKED/'weapons/reload_magazines.json')
    for row in magazine_reloads['weapons'].values():
        required.extend(BAKED/'weapons'/file for file in row.get('files_sha256',{}))
    combat=json.loads((BAKED/'vehicles/combat.json').read_text())
    if combat.get('schema')!='hce-gba-vehicle-combat-v1' or combat.get('tick_hz')!=30:
        raise ValueError('Missing source vehicle combat contract; run tools/bake_vehicle_combat.py')
    if not combat['wraith'].get('projectile_flags',0)&2 or combat['wraith'].get('super_ballistic_range',0)<=0:
        raise ValueError('Missing source Wraith ballistic aiming contract')
    audio=json.loads((BAKED/'audio/manifest.json').read_text())
    if audio.get('decoder_revision')!='xbox-ima-predictor63-mulround-v2':
        raise ValueError('Audio uses the retired Xbox ADPCM decoder; rebake Xbox and PC audio')
    group=audio['events'].get('vehicle_wraith_fire_group',{})
    if (len(group.get('source_mix',[]))!=2 or not group.get('native_mix_pcm_sha256') or
        any(part.get('delay_seconds')!=0 for part in group['source_mix']) or
        Path(group.get('file','')).name!=group.get('file') or
        sha(BAKED/'audio'/group['file'])!=group.get('file_sha256')):
        raise ValueError('Missing or stale atomic source Wraith launch mix')
    bindings=json.loads((BAKED/'audio/bindings.json').read_text())
    if bindings['vehicles']['wraith']['triggers'][0].get('group_event')!='vehicle_wraith_fire_group':
        raise ValueError('Wraith launch is not bound to its complete source sound layers')
    for vehicle,entry in bindings['vehicles'].items():
        for track in entry.get('loops',[]):
            if track.get('scale',{}).get('revision')!='source-engine-scale-v1' or not track.get('phase_modifiers'):
                raise ValueError('Stale source engine pitch contract: '+vehicle)
    particles=json.loads((BAKED/'sprites/vehicle_fx.json').read_text())
    if (particles.get('schema')!='hce-gba-mounted-particles-v1' or len(particles.get('params',[]))!=6 or
        sha(BAKED/'sprites/vehicle_fx.png')!=particles.get('png_sha256')):
        raise ValueError('Missing or stale source mounted-weapon particles')
    with Image.open(BAKED/'sprites/vehicle_fx.png') as image:
        if image.size!=(128,64):raise ValueError('Retired mounted-particle sheet dimensions')
    if not particles.get('core') or not particles.get('ribbon_style') or not particles.get('flare_params'):
        raise ValueError('Wraith source core, ribbon or flare missing')
    if (particles.get('core_reduction',{}).get('revision')!='source-additive-core-reduction-v1' or
        particles['core_reduction'].get('cells')!=[2,3,4,5]):
        raise ValueError('Wraith core needs its source blue-halo reduction')
    pistol=json.loads((BAKED/'weapons/pistol_flash_source.json').read_text())
    if (pistol.get('renderer_revision')!='source-registered-quads-v1' or
        not pistol.get('sprite_registration_exact') or not pistol.get('additive_before_reduction') or
        sha(BAKED/'weapons/pistol_flash.png')!=pistol.get('flash_png_sha256')):
        raise ValueError('Pistol flash needs its source-registered additive bake')
    import plasma_rifle_flash_contract
    required.extend(BAKED/file for file in plasma_rifle_flash_contract.validate(BAKED)['files'])
    import world_pistol_flash_contract
    required.extend(BAKED/file for file in world_pistol_flash_contract.validate(BAKED)['files'])
    mounted=json.loads((BAKED/'vehicles/hud/manifest.json').read_text())['vehicles']
    if not mounted.get('wraith',{}).get('file') or mounted['wraith'].get('alias'):
        raise ValueError('Missing source Wraith targeting reticle')
    for vehicle in set(cook_vehicles.MESH_OF.get(key,key) for key in cook_vehicles.TYPES):
        for suffix in ('.json','_far.json','_atlas.png'):required.append(BAKED/'vehicles'/(vehicle+suffix))
        required.append(BAKED/'vehicles/sprites'/(vehicle+'_far.json'))
        near_path=BAKED/'vehicles/sprites'/(vehicle+'_near.json')
        near=json.loads(near_path.read_text())
        if (near.get('schema')!='hce-gba-original-near-sprites-v1' or near.get('native_cell')!=96 or
            near.get('source_lod')!='super high' or not near.get('source_geometry_sha256') or
            near.get('fidelity',{}).get('min',0)<.95 or near.get('fidelity',{}).get('checked',0)<48 or
            near.get('source',{}).get('source_triangles',0)<=0):
            raise ValueError('Missing original highest vehicle near sprites: '+vehicle)
        required.append(near_path)
        for file,receipt in near['sheets'].items():
            path=near_path.parent/file
            if Path(file).name!=file or sha(path)!=receipt['sha256']:
                raise ValueError('Stale detailed vehicle sprite sheet: '+vehicle+' '+file)
            with Image.open(path) as image:
                if image.size!=(receipt['width'],receipt['height']):raise ValueError('Detailed vehicle sheet size changed: '+file)
            required.append(path)
        for tier in ('high','medium'):
            path=BAKED/'vehicles/tiers'/tier/(vehicle+'.json')
            if certificate['models'][vehicle][tier]['geometry_sha256']!=sha(path):raise ValueError('Stale vehicle fidelity receipt: '+vehicle+' '+tier)
    required += [BAKED/'vehicles/hud/manifest.json',BAKED/'weapons/assault_rifle_flash_source.json',BAKED/'audio/manifest.json']
    for path in required:
        if not path.is_file():raise FileNotFoundError('Missing prepared source asset: '+str(path.relative_to(ROOT)))
    for name in maps:
        world=BAKED/'world' if name=='beavercreek' else BAKED/'maps'/name/'world'
        verify_source_materials(world,name)
        c=read_cook(name)
        fx_palette.validate(c['pal'],c['meta'],protected_profile)
        if palette_recipe is not None:
            recorded=c['meta'].get('palette_basis',{})
            if any(recorded.get(key)!=value for key,value in palette_recipe.items()):
                raise ValueError('Missing or stale world palette source recipe: '+name)
        if c['defs'].get('WORLD_MATERIAL_BITS')!=10:raise ValueError('Legacy world material packing: '+name)
        if c['stats'].get('collision_vertices_out_of_range'):
            clipping=c['stats'].get('collision_range_clip',{})
            if (clipping.get('output_triangles')!=c['defs']['COL_TRIS'] or
                clipping.get('retained_triangles',0)+clipping.get('clipped_triangles',0)!=c['defs']['COL_TRIS'] or
                clipping.get('plane_error_max',1)>1e-7):
                raise ValueError('Collision range repair missing or stale: '+name)
        if not (c['dir']/'texture_layout.json').is_file():raise ValueError('Missing world UV layout: '+name)
        sky=BAKED/'sky'/(name+'_sky.png');sky_meta=json.loads(sky.with_suffix('.json').read_text())
        with Image.open(sky) as image:
            if image.size!=(sky_meta['width'],sky_meta['height']):raise ValueError('Stale sky dimensions: '+name)
        layers=sky_meta.get('source_layers',[])
        if (not layers or not any(layer.get('selected_bitmap') for layer in layers) or
            any(not layer.get('shader') or not layer.get('role') for layer in layers) or
            any(not layer.get('selected_bitmap') for layer in layers if layer.get('role') in ('sky','space','ring'))):
            raise ValueError('Sky source layer audit missing: '+name)
        if sky_meta.get('fallback') and not any(layer.get('role')=='ring' for layer in sky_meta['source_layers']):
            raise ValueError('Fallback sky lacks its owned ring plate: '+name)
        if not c['defs'].get('WORLD_SKY') or (c['defs'].get('WORLD_SKY_W'),c['defs'].get('WORLD_SKY_H'),c['defs'].get('WORLD_SKY_HORIZON'))!=(sky_meta['width'],sky_meta['height'],sky_meta['horizon_row']):
            raise ValueError('Cooked sky missing or stale: '+name)
    result=dict(schema='hce-gba-installer-output-v4',phase=phase,maps=maps,prepared_files=len(required),
                baked_art_inputs_verified=True,required_art_files=len(baked_art_inputs['files']))
    if phase=='built':
        art_report=json.loads((GEN/'art_report.json').read_text())
        if any(art_report.get(name) is not True for name in ('hud','font','title','menu_bg','map_preview')) or art_report.get('menu_anim_frames')!=16:
            raise ValueError('Cooked art contains a placeholder or missing source animation')
        inputs_path=GEN/'art_inputs.json'
        if cook_art.require_baked() and not inputs_path.is_file():
            raise ValueError('Missing strict baked-art input receipt')
        if inputs_path.is_file():
            inventory=json.loads(inputs_path.read_text())
            expected=cook_art.require_baked_inputs()
            if inventory!=expected:
                raise ValueError('Cooked source-art input hashes changed; recook the art')
        glow_report=json.loads((GEN/'mortar_glow.json').read_text())
        if (glow_report['source']['png_sha256']!=source_glow['proof']['source']['png_sha256'] or
            glow_report['indices_sha256']!=source_glow['proof']['indices_sha256'] or glow_report['classes']!=32):
            raise ValueError('Stale source additive mortar frame classes')
        sprite_report=json.loads((GEN/'vehicle_sprite_report.json').read_text())
        sprite_palettes=json.loads((GEN/'vehicle_sprite_palette_report.json').read_text())
        if set(sprite_report)!={cook_vehicles.MESH_OF.get(key,key) for key in cook_vehicles.TYPES}:
            raise ValueError('Detailed vehicle sprite model coverage mismatch')
        for vehicle,row in sprite_report.items():
            folder=BAKED/'vehicles/sprites'
            if (not row.get('source_indices_bound') or not row.get('pose_source_round_trip') or
                row.get('pose_source_bindings_checked',0)<=0 or not row.get('near_original_geometry') or
                row.get('near_native_cell')!=96 or not row.get('palette_audit',{}).get('colors_are_source_pixels') or
                row.get('near_pitch_max')!=45 or not row.get('lossless_pixel_round_trip') or
                not 0<row.get('maximum_decoded_cell_bytes',0)<=2560 or not row.get('extension_checkpoint_sha256') or
                row.get('near_source_sha256')!=sha(folder/(vehicle+'_near.json')) or
                row.get('source_sha256')!=sha(folder/(vehicle+'_far.json')) or
                len(row.get('source_cell_ids',[]))!=row.get('cells') or
                len(set(row['source_cell_ids']))!=row['cells']):
                raise ValueError('Stale or unbound detailed vehicle poses: '+vehicle)
            for file,digest in row['sheet_sha256'].items():
                if Path(file).name!=file or sha(folder/file)!=digest:raise ValueError('Stale cooked vehicle sheet: '+file)
        if set(sprite_palettes.get('maps',{}))!=set(maps):raise ValueError('Vehicle sprite palette map coverage mismatch')
        for name,vehicles in sprite_palettes['maps'].items():
            if set(vehicles)!=set(cook_vehicles.TYPES):raise ValueError('Vehicle sprite type coverage mismatch: '+name)
            for vehicle,row in vehicles.items():
                if len(row['indices'])!=15 or any(index<=0 or index>=256 or 16<=index<32 for index in row['indices']):
                    raise ValueError('Vehicle palette uses transparent or dynamic armor colors: '+name+' '+vehicle)
        music=json.loads((GEN/'music_report.json').read_text())
        if music.get('source')!='cache' or music.get('decoder_revision')!=audio['decoder_revision']:
            raise ValueError('Menu music needs the corrected owned-source decoder')
        rom=ROOT/'build/halo-ce-gba-quick-battle.gba';elf=rom.with_suffix('.elf')
        player_report=json.loads((GEN/'player_sprite_report.json').read_text())
        if (player_report.get('row_reference_width')!=3 or not player_report.get('roundtrip') or
            '#define SPR_PLAYER_ROW_REF_BYTES 3' not in (GEN/'art_data.h').read_text().splitlines()):
            raise ValueError('Player row references need the lossless U24 source cook')
        from verify_install_parity import ELF
        linked=ELF(elf)
        refs=linked.payload(linked.unique('spr_player_row_refs'))
        pixels=linked.payload(linked.unique('spr_player_pixels'))
        if (len(refs)!=3*player_report['logical_references'] or len(pixels)!=player_report['pixel_bytes'] or
            hashlib.sha256(refs).hexdigest()!=player_report.get('reference_stream_sha256') or
            hashlib.sha256(pixels).hexdigest()!=player_report.get('pixels_sha256')):
            raise ValueError('Linked player storage differs from the checked lossless cook')
        for at in range(0,len(refs),3):
            offset=int.from_bytes(refs[at:at+3],'little')
            if (offset+2>len(pixels) or pixels[offset]>pixels[offset+1] or pixels[offset+1]>96 or
                offset+2+pixels[offset+1]-pixels[offset]>len(pixels)):
                raise ValueError('Linked player row bounds are invalid')
        if not 192<=rom.stat().st_size<=32*1024*1024:raise ValueError('ROM exceeds the GBA cartridge size limit')
        if rom.read_bytes()[0xB2]!=0x96:raise ValueError('Invalid GBA header')
        for file in ('map_pack.json','overhead_report.json','ground_detail.json'):
            packed=json.loads((GEN/file).read_text());actual=[row['map'] for row in packed['maps']]
            if actual!=maps:raise ValueError('Map order mismatch: '+file)
            if file=='map_pack.json' and any(not row.get('pvs_round_trip') or row.get('pvs_codec') not in ('raw','word16') for row in packed['maps']):
                raise ValueError('Missing lossless visibility packing receipt')
            if file=='map_pack.json' and any(not row.get('sky_round_trip') or row.get('sky_codec') not in ('raw','row16') for row in packed['maps']):
                raise ValueError('Missing lossless sky row packing receipt')
            if file=='map_pack.json' and any(row.get('mortar_glow_bytes')!=8192 or row.get('mortar_glow_classes')!=32 or
                row.get('mortar_glow_source_sha256')!=source_glow['proof']['source']['png_sha256'] or
                row.get('mortar_glow_indices_sha256')!=source_glow['proof']['indices_sha256'] for row in packed['maps']):
                raise ValueError('Missing or stale per-map additive mortar light tables')
        placements=json.loads((GEN/'vehicle_places.json').read_text())
        from vehicle_spawn_layout import ENABLED,validate_custom_layout
        if list(placements['maps'])!=maps:raise ValueError('Vehicle placement map order/coverage mismatch')
        placement_source=(GEN/'vehicle_data.c').read_text()
        placement_proofs={}
        for map_index,(name,row) in enumerate(placements['maps'].items()):
            enabled=name in ENABLED
            if row.get('custom_enabled')!=enabled:raise ValueError('Vehicle map policy mismatch: '+name)
            capacities=row.get('custom_capacity',[])
            if len(capacities)!=2 or any(len(side)!=8 for side in capacities):raise ValueError('Missing per-team vehicle limits: '+name)
            for side in capacities:
                if any((not 1<=side[t]<=4) if enabled else side[t]!=0 for t in (0,1,2,3,4,5,7)):
                    raise ValueError('Incomplete safe custom vehicle placements: '+name)
            placement_proofs[name]=validate_custom_layout(name,row,BAKED/'vehicles',placement_source,map_index)
        result['custom_source_proxy_placement_checks']=placement_proofs
        for name in maps:
            overview=json.loads((BAKED/'overheads'/(name+'.json')).read_text())
            if overview.get('style')!='GBA native pixel overview' or not overview.get('full_land_outline'):raise ValueError('Retired loading-screen style: '+name)
        dka=Path(os.environ.get('DEVKITARM',r'C:\msys64\opt\devkitpro\devkitARM'))
        symbols=subprocess.check_output([str(dka/'bin/arm-none-eabi-nm.exe'),str(elf)],text=True)
        table={fields[2]:int(fields[0],16) for line in symbols.splitlines() if len(fields:=line.split())==3}
        stack=0x03007F00-table['__iwram_overlay_end'];free=0x02040000-table['__end__']
        if stack<3072 or free<0:raise ValueError('Build exceeds the GBA RAM/stack budget')
        if 'mortar_glow_frames' not in table or 'dbg_audio_overruns' not in table:
            raise ValueError('Compile the source additive renderer and audio timing observer')
        result.update(rom=str(rom),rom_sha256=sha(rom),bytes=rom.stat().st_size,iwram_stack_region=stack,ewram_free=free,
                      source_mortar_additive='mortar_glow_frames' in table,
                      audio_timing_observer='dbg_audio_overruns' in table,
                      vehicle_identity=certificate.get('input_identity'),runtime_performance_options='world resolution, source surface detail, vehicle detail',
                      exact_vehicle_rest_cache='dbg_veh_sleep' in table,
                      exact_vehicle_world_slide_cache='dbg_veh_slide' in table,
                      exact_vehicle_negative_pair_cache='dbg_veh_pairmemo' in table,
                      vehicle_pair_sphere_cache='dbg_veh_sphere_off' in table)
        result['visibility_packing']='lossless per-map raw/word16; camera row cached in EWRAM'
        (GEN/'installer-output.json').write_text(json.dumps(result,indent=2)+'\n')
    print(json.dumps(result,indent=2))

if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('--phase',choices=('prepared','built'),required=True);ap.add_argument('--maps',nargs='+',required=True)
    a=ap.parse_args();verify(a.phase,a.maps)
