"""Export original highest-LOD vehicle geometry and full-resolution source maps.

Separate from the runtime mesh decimation recipe. These inputs feed detailed
near sprites; they never replace collision geometry or the actual source cache.
"""
import hashlib,json,sys
from pathlib import Path
from pipeline_config import WORK,PROJECT
sys.path.insert(0,str(PROJECT/'tools/bake'))
import bake_vehicles as BV
import extract_source as E

def main(key):
    folder=WORK/'work/detail_source';folder.mkdir(parents=True,exist_ok=True)
    if key=='wraith':
        import pc_source
        pc_source.main(lod='super high',source_folder='detail_source')
        path=folder/'wraith.json';meta=json.loads(path.read_text())
    else:
        source=BV.source(key,lod='super high');names=list(source['bases'])
        for index,name in enumerate(names):source['bases'][name].save(folder/(key+'_base%d.png'%index))
        meta=dict(key=key,cache=source['cache'],model=source['model'],lod='super high',pivot=list(source['pivot']),
                  turret_nodes=list(BV.VEHICLES[key][3]),pos=[list(v) for v in source['pos']],part=source['part'],parts=[list(v) for v in source['parts']],
                  bases=[dict(name=name,file=key+'_base%d.png'%index,size=list(source['bases'][name].size)) for index,name in enumerate(names)],
                  tris=[dict(v=list(t[:3]),uv=[list(uv) for uv in t[3:6]],base=names.index(t[6])) for t in source['tris']],markers=E.markers(key))
        if key in E.REFLECT_KEYS:
            # Same declared source-derived cubemap mean term as source materials;
            # retain full base-map resolution, rather than a 64-pixel mesh atlas.
            reflected,details=E.reflected_bases(key,source,lod='super high')
            for index,name in enumerate(names):
                filename=key+'_base%d_refl.png'%index;reflected[name].save(folder/filename)
                meta['bases'][index].update(file_refl=filename,reflection=details.get(name))
        path=folder/(key+'.json')
    for base in meta['bases']:
        base['sha256']=hashlib.sha256((folder/base['file']).read_bytes()).hexdigest()
        if base.get('file_refl'):base['reflection_sha256']=hashlib.sha256((folder/base['file_refl']).read_bytes()).hexdigest()
    meta['geometry']='original highest source geometry, complete solid source regions and bind pose'
    meta['source_vertices']=len(meta['pos']);meta['source_triangles']=len(meta['tris'])
    path.write_text(json.dumps(meta,indent=1)+'\n')
    print(key,'original highest source',len(meta['pos']),'vertices',len(meta['tris']),'triangles',flush=True)

if __name__=='__main__':
    for key in sys.argv[1:]:main(key)
