"""Reproducible vehicle assets from owned media; Blender runs headless.

prepare: source metadata, tuned complete meshes, detail tiers and sprite sheets.
audit: palette-aware source comparisons after the selected worlds are cooked.
Generated work, checkpoints and receipts stay under assets-local/baked/.
"""
import argparse,hashlib,json,os,shutil,subprocess,sys,time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
HERE=Path(__file__).resolve().parent;ROOT=HERE.parents[1];PIPE=HERE/'vehicle_pipeline'
sys.path.insert(0,str(HERE))
sys.path.insert(0,str(ROOT/'tools'))
import sources
import vehicle_cache
KEYS=['warthog','ghost','scorpion','banshee','rwarthog','turret','wraith']

def digest(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def fingerprint(blender,maps,vehicles):
    # Selected maps affect cheap placements and the final palette audit, not the
    # original vehicle models. Follow static model imports rather than all art.
    paths=vehicle_cache.recipe_files(ROOT)+list((PIPE/'params').glob('*.json'))
    paths += [ROOT/'tools/extract/mapcache.py',ROOT/'tools/simplify_mesh.py']
    paths += [sources.cache_path(n) for n in ('bloodgulch','deathisland','dangercanyon')]
    paths += [sources.PC_CAMPAIGN_MAPS/p for p in ('a50.map','bitmaps.map')]
    paths += sorted(sources.DEFINITIONS.glob('*.json'))
    paths += [sources.DEFINITIONS.parents[3]/'include/invader/hek/fourcc.hpp']
    records={str(p):digest(p) for p in paths}
    records[str(Path(blender).resolve())]=digest(blender)
    records['environment']=vehicle_cache.environment_versions()
    code=hashlib.sha256(json.dumps(dict(files=records,vehicles=vehicles),sort_keys=True).encode()).hexdigest()
    return code,records

def main(argv=None):
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--blender',required=True);ap.add_argument('--phase',choices=('prepare','audit'),default='prepare')
    ap.add_argument('--maps',nargs='+',required=True);ap.add_argument('--vehicles',nargs='+',choices=KEYS,default=KEYS)
    ap.add_argument('--jobs',type=int,choices=(1,2,3,4),default=max(1,min(4,(os.cpu_count() or 4)//4)),help='independent vehicle bakes at once; two Blender threads each (automatic default, maximum four)')
    a=ap.parse_args(argv)
    # The stage receipts, not the directory name, decide whether work is reusable.
    # A changed unrelated source helper must not discard verified model renders.
    work=sources.OUT/'vehicle_work'/'verified-v2';work.mkdir(parents=True,exist_ok=True)
    with vehicle_cache.writer_lock(work):return execute(a,work)

def execute(a,work):
    identity,records=fingerprint(a.blender,a.maps,a.vehicles)
    (work/'inputs.json').write_text(json.dumps(dict(identity=identity,inputs=records),indent=2)+'\n')
    shutil.copytree(PIPE/'params',work/'params',dirs_exist_ok=True)
    env=dict(os.environ,HCE_BV_ROOT=str(work),HCE_VEH_PROJ=str(ROOT),HCE_VEH_SUBDIR='vehicles',
             PYTHONDONTWRITEBYTECODE='1',PYTHONUNBUFFERED='1',OPENBLAS_NUM_THREADS='2',OMP_NUM_THREADS='2')
    env.pop('SPRITE_LIMIT',None);env.pop('HCE_NEAR_TRIS',None)
    done=work/'completed';done.mkdir(exist_ok=True)
    render_files=vehicle_cache.recipe_files(ROOT,[PIPE/'run_blender.py'])
    render_recipe={str(p):digest(p) for p in render_files}
    render_recipe.update(blender=digest(a.blender),environment=vehicle_cache.environment_versions())
    render_recipe['stage_contract']=vehicle_cache.contract_digest(__file__,('stage_identity','stage_outputs'))
    render_recipe['environment']['sprite_engine']=env.get('SPRITE_ENGINE','CYCLES')
    def stage_identity(label,command):
        phase,_,key=label.partition('-')
        # Sheet stage names have two words; retain the complete vehicle key.
        for prefix in ('detail-sheet-','tyre-sheet-','near-extensions-','extension-sheet-'):
            if label.startswith(prefix):phase=prefix[:-1];key=label[len(prefix):]
        if phase not in ('tiers','sprites','details','tyres','sheet','detail-sheet','tyre-sheet','near-extensions','extension-sheet'):
            return identity
        files=[]
        for folder in ('work/src','work/cinematic','params'):
            files += list((work/folder).glob(key+'.*'))+list((work/folder).glob(key+'_*'))
        files += list((work/'out').glob(key+'_cinematic.json'))
        if phase in ('details','detail-sheet','near-extensions','extension-sheet'):
            files += list((work/'work/detail_source').glob(key+'.*'))+list((work/'work/detail_source').glob(key+'_*'))
        for folder in ('work/src',)+(('work/detail_source',) if phase in ('details','detail-sheet','near-extensions','extension-sheet') else ()):
            manifest=work/folder/(key+'.json')
            if manifest.is_file():
                for base in json.loads(manifest.read_text()).get('bases',[]):
                    for field in ('file','file_refl'):
                        if base.get(field):
                            path=work/folder/base[field]
                            path.resolve().relative_to((work/folder).resolve())
                            if not path.is_file():raise ValueError('Missing vehicle source texture: '+str(path))
                            files.append(path)
        if phase in ('sheet','detail-sheet','tyre-sheet','extension-sheet'):
            folder={'sheet':'work/sprites/'+key,'detail-sheet':'work/detail_sprites/'+key,'tyre-sheet':'work/sprites/'+key+'_tyre','extension-sheet':'work/detail_extension_sprites/'+key}[phase]
            files += [p for p in (work/folder).rglob('*') if p.is_file()]
        recipe=dict(render_recipe)
        # Sheet assemblers run outside Blender and have their own source closure.
        if phase in ('sheet','detail-sheet','tyre-sheet','extension-sheet'):
            for p in vehicle_cache.recipe_files(ROOT,[Path(command[4])]):recipe[str(p)]=digest(p)
        recipe['inputs']={str(p):digest(p) for p in sorted(set(files)) if p.is_file()}
        return hashlib.sha256(json.dumps(recipe,sort_keys=True).encode()).hexdigest()
    def stage_outputs(label):
        if label=='tune':return [target/'targets.json']
        if label=='base':return [target/(k+s) for k in original for s in ('.json','_far.json','_atlas.png')]
        if label in ('extract','wraith-source','wraith-base','cinematic-parts'):
            keys={'extract':original,'wraith-source':['wraith'],'wraith-base':['wraith'],'cinematic-parts':a.vehicles}[label]
            folders={'extract':['work/src','work/cinematic'],'wraith-source':['work/src'],
                     'wraith-base':['work/cinematic'],'cinematic-parts':['out','work/cinematic_plus']}[label]
            paths=[p for folder in folders for k in keys for p in (work/folder).glob(k+'*') if p.is_file() and (label!='cinematic-parts' or folder!='out' or p.name in (k+'_cinematic.json',k+'_cinematic_far.json'))]
            for key in keys:
                if label=='cinematic-parts':paths += [work/'out'/(key+'_cinematic'+s) for s in ('.json','_far.json')]
                else:
                    for folder in folders:paths.append(work/folder/(key+'.json'))
            return paths
        if label.startswith('detail-source-'):
            key=label[len('detail-source-'):]
            return [work/'work/detail_source'/(key+'.json')]+[p for p in (work/'work/detail_source').glob(key+'*') if p.is_file()]
        for prefix,folder in (('sprites-','work/sprites'),('details-','work/detail_sprites'),('tyres-','work/sprites'),('near-extensions-','work/detail_extension_sprites')):
            if label.startswith(prefix):
                key=label[len(prefix):];name=key+('_tyre' if prefix=='tyres-' else '')
                paths=[p for p in (work/folder/name).rglob('*') if p.is_file()]
                meta=json.loads((work/folder/name/'cells.json').read_text())
                frames=[cell['frame_file'] for cell in meta['cells']]
                if not frames or len(set(frames))!=len(frames) or any(Path(f).name!=f for f in frames):
                    raise ValueError('Invalid or empty vehicle frame inventory: '+label)
                paths += [work/folder/name/frame for frame in frames]
                checkpoint=Path(meta['checkpoint']);paths += [checkpoint,checkpoint.with_suffix('.json')]
                return paths
        if label.startswith('tiers-'):
            key=label[6:];paths=[work/'out'/(key+'_'+tier+suffix) for tier in ('high','medium') for suffix in ('.json','_far.json','_atlas.png')]
            latest=work/'view'/(key+'_latest.json');checkpoint=Path(json.loads(latest.read_text())['checkpoint'])
            paths += [latest,checkpoint,checkpoint.with_suffix('.json')]
            # Every intermediate scene used for the source, both remesh tiers,
            # and their UV bakes is a saved, packed, versioned checkpoint too.
            for stage in ('source','remesh_high','uv_bake_high','remesh_medium','uv_bake_medium'):
                receipts=list((work/'view').glob(key+'_'+stage+'*_002.json'))
                if not receipts:raise ValueError('Missing saved tier scene: '+key+' '+stage)
                receipt=max(receipts,key=lambda p:p.stat().st_mtime_ns)
                record=json.loads(receipt.read_text());scene=Path(record['file'])
                if digest(scene)!=record['sha256']:raise ValueError('Saved tier scene hash changed: '+str(scene))
                paths += [receipt,scene]
            return paths
        for prefix,stem,review in (('sheet-','far','sprites'),('detail-sheet-','near',None),('tyre-sheet-','tyre','tyres'),('extension-sheet-','near',None)):
            if label.startswith(prefix):
                key=label[len(prefix):];paths=[p for p in (work/'sprites').glob(key+'_'+stem+'*') if p.is_file()]
                if review:paths.append(work/'review'/(key+'_'+review+'.png'))
                return paths
        raise ValueError('No output contract for vehicle stage '+label)
    def run(label,command):
        stamp=done/(label+'.json')
        stage_id=stage_identity(label,command)
        miss=vehicle_cache.verify(stamp,stage_id,command) if label!='metadata' else 'source metadata and selected-map placements are checked every prepare'
        if not miss:print('Vehicle cache hit:',label,'(all output hashes verified)',flush=True);return
        print('Vehicle cache miss:',label,';',miss,flush=True)
        print('Vehicle stage:',label,flush=True)
        started=time.monotonic()
        subprocess.run([str(x) for x in command],cwd=ROOT,env=env,check=True,
                       stdout=sys.stdout,stderr=subprocess.STDOUT,
                       creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        seconds=time.monotonic()-started
        if label!='metadata':vehicle_cache.save(stamp,stage_id,command,stage_outputs(label),seconds)
        print('Vehicle completed:',label,'; %.2f seconds'%seconds,flush=True)
    def py(label,script,*args):run(label,[sys.executable,'-B','-W','ignore',script,*args])
    def bpy(label,phase,key):run(label,[a.blender,'--background','--factory-startup','--threads','2','--python-exit-code','1','--python',PIPE/'run_blender.py','--',phase,key])
    target=sources.OUT/'vehicles';target.mkdir(exist_ok=True)
    original=[k for k in a.vehicles if k!='wraith']
    if a.phase=='prepare':
        py('metadata',HERE/'bake_vehicle_metadata.py',*a.maps)
        if original:
            py('tune',HERE/'vehicle_fidelity.py','tune',*original)
            py('base',HERE/'bake_vehicles.py',*original)
            py('extract',PIPE/'extract_source.py',*original)
        if 'wraith' in a.vehicles:
            py('wraith-source',PIPE/'pc_source.py');py('wraith-base',PIPE/'cinematic_wraith.py')
            sys.path.insert(0,str(PIPE));os.environ['HCE_BV_ROOT']=str(work)
            import pc_source,bake_vehicle_metadata
            reader=pc_source.Reader();vehicle=reader.c.tag('vehi',pc_source.VEHI)
            model=reader.c.dependency(vehicle.address+reader.f('Vehicle')['model'])
            (target/'wraith_spheres.json').write_text(json.dumps(bake_vehicle_metadata.spheres(reader.c,vehicle,reader.nodes(model)),indent=2)+'\n')
        py('cinematic-parts',PIPE/'cinematic_plus.py',*a.vehicles)
        def render_type(key):
            bpy('tiers-'+key,'tiers',key)
            bpy('sprites-'+key,'sprites',key)
            py('sheet-'+key,PIPE/'sprite_sheet.py',key)
            py('detail-source-'+key,PIPE/'detail_source.py',key)
            bpy('details-'+key,'details',key)
            py('detail-sheet-'+key,PIPE/'detail_sheet.py',key)
            bpy('near-extensions-'+key,'near-extensions',key)
            py('extension-sheet-'+key,ROOT/'tools/extend_vehicle_near.py',key)
            if key in ('warthog','rwarthog'):
                bpy('tyres-'+key,'tyres',key);py('tyre-sheet-'+key,PIPE/'tyre_sheet.py',key)
        with ThreadPoolExecutor(max_workers=a.jobs) as pool:
            list(pool.map(render_type,a.vehicles))
        for key in a.vehicles:
            for suffix in ('.json','_far.json'):
                shutil.copy2(work/'out'/(key+'_cinematic'+suffix),target/(key+suffix))
            source=work/'work/cinematic'/(key+'_atlas_refl.png')
            if not source.is_file():source=work/'work/cinematic'/(key+'_atlas.png')
            shutil.copy2(source,target/(key+'_atlas.png'))
            for tier in ('high','medium'):
                folder=target/'tiers'/tier;folder.mkdir(parents=True,exist_ok=True)
                for suffix in ('.json','_far.json','_atlas.png'):
                    shutil.copy2(work/'out'/(key+'_'+tier+suffix),folder/(key+suffix))
        shutil.copytree(work/'sprites',target/'sprites',dirs_exist_ok=True)
        (target/'pipeline-prepare.json').write_text(json.dumps(dict(identity=identity,work=str(work),vehicles=a.vehicles,maps=a.maps),indent=2)+'\n')
    else:
        prepared=json.loads((target/'pipeline-prepare.json').read_text())
        if prepared['identity']!=identity:raise ValueError('Vehicle inputs changed; run the prepare phase again')
        env['HCE_BV_DEFAULT_PALETTE']=a.maps[0]
        # Palette files can change independently of mesh work, so audit is rerun.
        subprocess.run([sys.executable,'-B',str(PIPE/'fidelity.py'),*a.vehicles],cwd=ROOT,env=env,check=True)
        models={}
        for key in a.vehicles:
            record=json.loads((work/'fidelity'/(key+'.json')).read_text());models[key]={}
            for tier in ('high','medium'):
                models[key][tier]=dict(geometry_sha256=digest(target/'tiers'/tier/(key+'.json')),
                    near_min=record['tiers'][tier]['near_min'],sprite_parts=record['tiers'][tier]['sprite_parts'])
        (target/'tiers/fidelity.json').write_text(json.dumps(dict(input_identity=identity,whole_vehicle_goal=.95,models=models),indent=2)+'\n')
        shutil.copytree(work/'fidelity',target/'tiers/review',dirs_exist_ok=True)
    print('Vehicle pipeline:',a.phase,'complete;',work,flush=True)

if __name__=='__main__':main()
