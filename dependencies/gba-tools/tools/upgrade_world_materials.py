"""Recover source material IDs in old 8-bit cooks without changing world geometry.

Large material tables cannot be repaired by masking the old packed word: the
material's high bits overlap lighting. Reconstruct both values from the owned
render input and require an exact match of positions, UVs and the legacy word.
"""
import hashlib,json,math,re,sys,tempfile
from collections import defaultdict
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'tools'))
import cook_map
from pack_maps import read_cook,numbers,ARRAY

def upgrade(name):
    c=read_cook(name)
    if c['defs'].get('WORLD_MATERIAL_BITS',8)==10:return dict(map=name,already=True)
    triangles=numbers(c,'world_tris');before=triangles[:];recovered=0
    if c['defs']['WORLD_MATERIALS']>256:
        import cook_battle_creek as b
        world=cook_map.bake_map_world.world_dir(name)
        work=ROOT/'build/material-upgrade-work';work.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(prefix='hce-materials-',dir=work) as folder:
            src=Path(folder);vlight=[]
            cook_map.compat_inputs(name,src,False,lambda *_:None,max_tris=cook_map.PROFILES.get(name,{}).get('max_tris'),vlight_out=vlight)
            original=c['dir']/'src/render-mesh.bin'
            if (src/'render-mesh.bin').read_bytes()!=original.read_bytes():
                raise ValueError('Owned source geometry differs from the saved cook; full cook required: '+name)
            b.SRC=src;b.MAX_EDGE=cook_map.PROFILES.get(name,{}).get('max_edge',8)
            verts,tris=b.load_mesh();b.VLIGHT=vlight or None
            if not b.VLIGHT:
                raw=(world/'vertex_light.bin').read_bytes()
                if len(raw)==len(verts)*3:
                    b.VLIGHT=[min(1.,sum(raw[i*3+k]*w for k,w in enumerate((.3,.59,.11)))/255) for i in range(len(verts))]
            rows=json.loads((world/'materials.json').read_text())['materials']
            layout=json.loads((c['dir']/'texture_layout.json').read_text())
            runtime=numbers(c,'world_verts');indices={tuple(runtime[i:i+3]):i//3 for i in range(0,len(runtime),3)}
            candidates=defaultdict(list)
            for a,bb,cc,material in b.tessellate(verts,tris):
                row=rows[material]
                if row.get('no_draw'):continue
                corners=(a,bb,cc);positions=[tuple(b.q8(x) for x in v[0]) for v in corners]
                if len(set(positions))<3:continue
                if any(p not in indices for p in positions):continue  # an omitted legacy surface; every stored triangle must still match below
                uv=[]
                if layout[material] is not None:
                    ws,hs=layout[material];us=[v[1][0]*(1<<ws) for v in corners];vs=[v[1][1]*(1<<hs) for v in corners]
                    ou=math.floor(min(us)/(1<<ws))*(1<<ws);ov=math.floor(min(vs)/(1<<hs))*(1<<hs)
                    for u,v in zip(us,vs):uv += [max(-32768,min(32767,round((u-ou)*16))),max(-32768,min(32767,round((v-ov)*16)))]
                else:uv=[0]*6
                level=15 if row.get('emissive') else max(0,min(15,round(((a[2]+bb[2]+cc[2])/3)*15)))
                key=tuple(indices[p] for p in positions)+tuple(uv)+(material|(level<<8),)
                candidates[key].append((material,level))
            if c['defs'].get('WORLD_BSP_TRIS')!=len(triangles)//10:raise ValueError('Scenery migration requires a full cook')
            for i in range(0,len(triangles),10):
                key=tuple(triangles[i:i+3])+tuple(triangles[i+4:i+10])+(triangles[i+3]&65535,)
                found=candidates.get(key)
                if not found:
                    close=[(k[3:],v) for k,v in candidates.items() if k[:3]==key[:3]]
                    raise ValueError('Source triangle/UV/light mismatch in '+name+' at '+str(i//10)+' expected '+str(key)+' source '+str(close[:8]))
                material,level=found.pop(0);triangles[i+3]=material|(level<<10);recovered+=material>255
    else:
        for i in range(3,len(triangles),10):triangles[i]=(triangles[i]&255)|(((triangles[i]>>8)&15)<<10)
    if any(before[i]!=triangles[i] for i in range(len(before)) if i%10!=3):raise ValueError('Geometry/UV mutation')
    writer=cook_map.ROOT/'build/gen/maps'/name
    backup=writer/'world_data.material8.c'
    if not backup.exists():backup.write_text(c['src'])
    import cook_battle_creek as b
    w=b.CWriter();w.array('short','world_tris',triangles,10)
    replacement='\n'.join(w.parts)
    current=re.sub(r'^const short world_tris\[\d+\] = \{.*?\};',lambda _:replacement,c['src'],flags=re.S|re.M)
    (writer/'world_data.c').write_text(current)
    header=writer/'world_data.h';header.write_text(header.read_text()+'\n#define WORLD_MATERIAL_BITS 10\n')
    report=dict(map=name,triangles=len(triangles)//10,source_high_material_triangles=recovered,
                positions_uv_collision_nav_visibility_unchanged=True,source_sha256=hashlib.sha256(current.encode()).hexdigest())
    (writer/'material_upgrade.json').write_text(json.dumps(report,indent=2)+'\n');print(report,flush=True)
    return report

if __name__=='__main__':
    for name in sys.argv[1:]:upgrade(name)
