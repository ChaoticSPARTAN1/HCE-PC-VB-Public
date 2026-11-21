"""Read vehicle placements and collision spheres directly from the owned caches."""
import json,math,struct,sys
from pathlib import Path
sys.path[:0]=[str(Path(__file__).resolve().parent),str(Path(__file__).resolve().parents[1]),str(Path(__file__).resolve().parents[1]/'extract')]
import halo
import mapcache
import source_vehicle_metadata
from common import OUT
SPECS={
    'warthog':('bloodgulch',r'vehicles\warthog\warthog'),
    'warthog_mp':('deathisland',r'vehicles\warthog\mp_warthog'),
    'ghost':('bloodgulch',r'vehicles\ghost\ghost_mp'),
    'scorpion':('bloodgulch',r'vehicles\scorpion\scorpion_mp'),
    'banshee':('deathisland',r'vehicles\banshee\banshee_mp'),
    'rwarthog':('deathisland',r'vehicles\rwarthog\rwarthog'),
    'turret':('deathisland',r'vehicles\c gun turret\c gun turret_mp'),
}
TAG_KEYS={tag:key for key,(_,tag) in SPECS.items()}

def child(c,kind,name):
    return next(f['struct'] for f in c.defs.structs[kind]['fields'] if f.get('name')==name)

def spheres(c,tag,nodes):
    collision=c.dependency(tag.address+c.fields('Vehicle')['collision model'])
    f=c.fields('ModelCollisionGeometry');kind=child(c,'ModelCollisionGeometry','pathfinding spheres');sf=c.fields(kind)
    nk=child(c,'ModelCollisionGeometry','nodes');nf=c.fields(nk)
    collision_names=[c.string(a+nf['name']) for a in c.block(collision.address+f['nodes'],nk,256)]
    names=[n['name'] for n in nodes];world=halo.hierarchy(nodes,[(n['rotation'],n['translation'],1.) for n in nodes])
    result=[]
    for a in c.block(collision.address+f['pathfinding spheres'],kind,256):
        node=struct.unpack('<h',c.read(a+sf['node'],2))[0]
        center=struct.unpack('<3f',c.read(a+sf['center'],12));radius=struct.unpack('<f',c.read(a+sf['radius'],4))[0]
        if node<0:position=center;label='object root'
        else:
            label=collision_names[node]
            if label not in names:raise ValueError('Collision bone missing from model: '+label)
            position=halo.transform_point(world[names.index(label)],center)
        result.append(dict(node=label,pos=[-position[1],position[2],position[0]],r=radius))
    return dict(source=c.name+'.map '+collision.name,spheres=result)

def bake(names):
    folder=OUT/'vehicles';folder.mkdir(parents=True,exist_ok=True);caches={}
    # Resolve and validate the inexpensive downstream physics/combat contract
    # before any expensive model rendering. Never replace it with empty data.
    source_vehicle_metadata.write_metadata(folder)
    for key,(mapname,path) in SPECS.items():
        c=caches.setdefault(mapname,None)
        if c is None:c=caches[mapname]=halo.Cache(mapname)
        vehicle=c.tag('vehi',path);model=c.dependency(vehicle.address+c.fields('Vehicle')['model'])
        (folder/(key+'_spheres.json')).write_text(json.dumps(spheres(c,vehicle,c.model_nodes(model)),indent=2)+'\n')
    placements=folder/'placements';placements.mkdir(exist_ok=True)
    for name in names:
        c=caches.get(name) or halo.Cache(name);sf=c.fields('Scenario');scenario=c.map.scenario.address
        pk=child(c,'Scenario','vehicle palette')
        palette=[c.dependency(a) for a in c.block(scenario+sf['vehicle palette'],pk,256)]
        vf=c.fields('ScenarioVehicle');rows=[]
        for index,a in enumerate(c.block(scenario+sf['vehicles'],'ScenarioVehicle',1024)):
            data=c.read(a,c.size('ScenarioVehicle'));typ=struct.unpack_from('<h',data,vf['type'])[0]
            if not 0<=typ<len(palette) or palette[typ] is None:raise ValueError('Invalid vehicle palette index')
            tag=palette[typ];key=TAG_KEYS.get(tag.name)
            if key=='ghost' and mapcache.ORIGIN[name]=='pc':key='ghost_pc'
            if key is None:raise ValueError('Unsupported source vehicle: '+tag.name)
            pos=struct.unpack_from('<3f',data,vf['position']);rot=struct.unpack_from('<3f',data,vf['rotation'])
            flags=struct.unpack_from('<H',data,vf['not placed'])[0]
            rows.append(dict(index=index,tag=tag.name,vehicle=key,halo_position=pos,halo_rotation_rad=rot,
                gba_q8=[round(pos[0]*256),round(pos[2]*256),round(pos[1]*256)],
                gba_yaw16=round((math.pi/2-rot[0])*65536/(2*math.pi))&65535,
                not_placed=['automatic'] if flags&1 else [],not_placed_raw=flags,
                multiplayer_team_index=struct.unpack_from('<h',data,vf['multiplayer team index'])[0],
                spawn_flags_raw=struct.unpack_from('<H',data,vf['multiplayer spawn flags'])[0]))
        (placements/(name+'.json')).write_text(json.dumps(dict(schema='HCE-GBA-VEHICLE-PLACEMENTS-2',map=name,cache=str(c.path),palette=[t.name if t else None for t in palette],placements=rows),indent=2)+'\n')
        print('Vehicle placements:',name,len(rows),flush=True)

if __name__=='__main__':bake(sys.argv[1:])
