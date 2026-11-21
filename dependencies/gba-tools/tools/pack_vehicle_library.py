"""Create portable Blender vehicle files without changing geometry bake outputs."""
import argparse,hashlib,json,subprocess,sys,time
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'tools/bake'))
import sources

def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()

def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('--blender',required=True);a=ap.parse_args()
    target=sources.OUT/'vehicles';prepared=json.loads((target/'pipeline-prepare.json').read_text())
    work=Path(prepared['work']).resolve()
    work.relative_to((sources.OUT/'vehicle_work').resolve())
    if not sources.is_output_path(work):raise ValueError('Vehicle source escaped ignored output folders')
    output=target/'library';output.mkdir(exist_ok=True)
    helper=Path(__file__).with_name('pack_vehicle_library_blender.py');files=[];originals=[]
    def pack_file(key,source,destination):
        if destination.exists():
            stem=destination.stem.removesuffix('_002');stamp=time.time_ns()
            for index in range(1000):
                candidate=destination.with_name('%s_%d_%d_002.blend'%(stem,stamp,index))
                if not candidate.exists():destination=candidate;break
            else:raise ValueError('Unable to version portable Blender output')
        before=sha(source)
        subprocess.run([a.blender,'--background','--factory-startup','--threads','2',str(source),'--python-exit-code','1','--python',str(helper),'--',str(destination)],
            cwd=ROOT,check=True,stdout=sys.stdout,stderr=subprocess.STDOUT,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        if sha(source)!=before:raise ValueError('Packing changed the original checkpoint')
        receipt=json.loads(destination.with_suffix('.json').read_text())
        return dict(vehicle=key,file=destination.name,sha256=sha(destination),source_sha256=before,packed_images=len(receipt['packed_images']))
    for key in prepared['vehicles']:
        if key not in ('warthog','ghost','scorpion','banshee','rwarthog','turret','wraith'):raise ValueError('Unknown vehicle key')
        latest=work/'view'/(key+'_latest.json')
        source=Path(json.loads(latest.read_text())['checkpoint']) if latest.is_file() else work/'view'/(key+'_002.blend')
        source.resolve().relative_to((work/'view').resolve());destination=output/source.name
        files.append(pack_file(key,source,destination))
        near=target/'sprites'/(key+'_near.json')
        if near.is_file():
            metadata=json.loads(near.read_text());source=Path(metadata['checkpoint'])
            source.resolve().relative_to((work/'view').resolve())
            if metadata.get('source_lod')!='super high' or sha(source)!=metadata['checkpoint_sha256']:
                raise ValueError('Original highest checkpoint does not match its near-sprite bake: '+key)
            entry=pack_file(key,source,output/source.name)
            entry.update(source_lod='super high',source_geometry_sha256=metadata['source_geometry_sha256'])
            originals.append(entry)
    result=dict(schema='hce-gba-portable-vehicle-library-v1',geometry_identity=prepared['identity'],packing_recipe=sha(helper),files=files,original_highest_files=originals)
    (output/'manifest.json').write_text(json.dumps(result,indent=2)+'\n')
    print(json.dumps(result,indent=2),flush=True)

if __name__=='__main__':main()
