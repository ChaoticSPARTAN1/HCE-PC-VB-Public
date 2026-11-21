"""Derive custom sandbox pads from each cooked map's real collision surfaces.

Original scenario records are never changed. Derived records are explicitly
custom-only, use positive floor hits and source vehicle collision-sphere wall
clearance, and are separated by their source mesh footprints. All coordinates
are cooked Q8, so the generated placements need no additional runtime RAM.
"""
import hashlib,json,math,re
from functools import lru_cache
from pathlib import Path
from pack_maps import read_cook,numbers

CUSTOM_ONLY=0x8000
ORDER=(5,2,7,3,0,4,1)  # fit the largest hulls before the smaller ones
TYPES=('warthog','ghost','scorpion','banshee','rwarthog','turret','warthog_mp','wraith')
SUPPORT_SPREAD8=24
SUPPORT_CENTER8=32
PARKING_GAP8=384  # 1.5 source world units between swept vehicle envelopes
TURRET_LANE8=2048
TURRET_BASE_RADIUS8=3072
ENABLED={'bloodgulch','sidewinder','dangercanyon','icefields','timberland','gephyrophobia','deathisland','infinity'}

def tdiv(a,b):return (abs(a)//b)*(1 if a>=0 else -1)

class Collision:
    def __init__(self,name):
        self.c=read_cook(name);self.d=self.c['defs']
        self.v=numbers(self.c,'col_verts');self.t=numbers(self.c,'col_tris')
        self.start=numbers(self.c,'col_cell_start');self.cells=numbers(self.c,'col_cell_list')
        self.nav=numbers(self.c,'nav_nodes');self.spawns=numbers(self.c,'world_spawns')

    def ids(self,x,z):
        cx=(x-self.d['COL_GRID_X0'])>>8;cz=(z-self.d['COL_GRID_Z0'])>>8
        if not 0<=cx<self.d['COL_GRID_W'] or not 0<=cz<self.d['COL_GRID_H']:return ()
        cell=cz*self.d['COL_GRID_W']+cx
        return self.cells[self.start[cell]:self.start[cell+1]]

    def triangle(self,i):
        w=self.t[i*10:i*10+10]
        return w,[self.v[k*3:k*3+3] for k in w[:3]]

    @lru_cache(maxsize=None)
    def floor(self,x,y,z):
        best=None
        for i in self.ids(x,z):
            w,v=self.triangle(i)
            if w[4]<2867:continue
            edges=[(v[(k+1)%3][0]-v[k][0])*(z-v[k][2])-(v[(k+1)%3][2]-v[k][2])*(x-v[k][0]) for k in range(3)]
            if not (min(edges)>=0 or max(edges)<=0):continue
            d=(w[6]&65535)|((w[7]&65535)<<16)
            if d>=1<<31:d-=1<<32
            height=tdiv((d<<12)-w[3]*x-w[5]*z,w[4])
            if height<=y and (best is None or height>best):best=height
        return best

    @lru_cache(maxsize=8192)
    def wall_ids(self,x,z,r):
        ids=set()
        for cz in range((z-r-self.d['COL_GRID_Z0'])>>8,((z+r-self.d['COL_GRID_Z0'])>>8)+1):
            for cx in range((x-r-self.d['COL_GRID_X0'])>>8,((x+r-self.d['COL_GRID_X0'])>>8)+1):
                if 0<=cx<self.d['COL_GRID_W'] and 0<=cz<self.d['COL_GRID_H']:
                    cell=cz*self.d['COL_GRID_W']+cx;ids.update(self.cells[self.start[cell]:self.start[cell+1]])
        return tuple(sorted(ids))

    def sphere_clear(self,x,y,z,r):
        for i in self.wall_ids(x,z,r):
            w,v=self.triangle(i);normal=w[3:6]
            # Touching a supporting floor is expected. Wall/ceiling penetration
            # is not. Use closest triangle distance, including edges and vertices.
            if normal[1]>=2867:continue
            a,b,c=v
            ab=[b[k]-a[k] for k in range(3)];ac=[c[k]-a[k] for k in range(3)];ap=[(x,y,z)[k]-a[k] for k in range(3)]
            dot=lambda u,v:sum(p*q for p,q in zip(u,v))
            nn=dot(normal,normal)
            if not nn:continue
            # Exact rational closest-point comparisons; no host floating-point
            # precision or external compiler is part of installer acceptance.
            d=dot(ap,normal);projection=[ap[k]*nn-normal[k]*d for k in range(3)]
            aa=dot(ab,ab);bb=dot(ab,ac);cc=dot(ac,ac);dd=dot(projection,ab);ee=dot(projection,ac);den=aa*cc-bb*bb
            if den:
                u=cc*dd-bb*ee;vv=aa*ee-bb*dd
                if u>=0 and vv>=0 and u+vv<=den*nn and d*d<r*r*nn:return False
            for p,q in ((a,b),(b,c),(c,a)):
                edge=[q[k]-p[k] for k in range(3)];delta=[(x,y,z)[k]-p[k] for k in range(3)];length=dot(edge,edge)
                along=dot(delta,edge)
                if length and 0<along<length:
                    if dot(delta,delta)*length-along*along<r*r*length:return False
                else:
                    if along>=length and length:delta=[delta[k]-edge[k] for k in range(3)]
                    if dot(delta,delta)<r*r:return False
        return True

    @lru_cache(maxsize=8192)
    def proxy_clear(self,x,y,z,radius,height,step,reset,rest,settle):
        # cached_col_slide's capsule differs from the source pathfinding
        # spheres. Reject any wall/ceiling touching either of its real sphere
        # centers at reset, settled floor, and the Ghost's unpowered rest.
        # One extra Q8 unit also covers the preceding fractional gravity step.
        for offset in dict.fromkeys((0,reset,rest,settle)):
            for center in (y+offset+step+radius,y+offset+height-radius):
                if not self.sphere_clear(x,center,z,radius+1):return False
        return True

def source_spheres(folder):
    data=json.loads((folder/'vehicles.json').read_text())['vehicles'];out={}
    for kind,key in enumerate(TYPES):
        if key not in data:
            spheres=json.loads((folder/(key+'_spheres.json')).read_text())['spheres']
            out[kind]=[tuple(round(p*256) for p in (*s['pos'],s['r'])) for s in spheres];continue
        v=data[key];nodes=v['model_nodes'];rows=[]
        for sphere in v['collision']['pathfinding_spheres']:
            p=list(sphere['center']);node=sphere['node']
            while 0<=node<len(nodes):
                p=[p[k]+nodes[node]['translation'][k] for k in range(3)];node=nodes[node]['parent']
            rows.append(tuple(round(n*256) for n in (-p[1],p[2],p[0],sphere['radius'])))
        out[kind]=rows
    return out

@lru_cache(maxsize=1)
def runtime_trig():
    root=Path(__file__).resolve().parents[1]
    values=tuple(map(int,re.findall(r'-?\d+',(root/'build/gen/sin_lut.inc').read_text())))
    if len(values)!=1024 or max(values)!=16383 or min(values)!=-16384:raise ValueError('Unexpected runtime yaw LUT')
    return values

def basis(yaw):
    table=runtime_trig();i=(yaw&65535)>>6
    return table[i]/16384,table[(i+256)&1023]/16384

@lru_cache(maxsize=1)
def runtime_proxies():
    """Read the actual portable runtime proxy contract; never substitute mesh bounds."""
    root=Path(__file__).resolve().parents[1]
    source=(root/'src/vehicle.c').read_text()
    table=source.split('const VehInfo veh_info[VEH_TYPES] = {',1)[1].split('\n};',1)[0]
    rows=[]
    for line in table.splitlines():
        match=re.match(r'\s*\{\s*((?:-?\d+\s*,\s*){13})',line)
        if match:
            values=[int(value) for value in match[1].split(',') if value.strip()]
            rows.append((values[11],values[12]))
    if len(rows)!=len(TYPES) or any(radius<=0 or height<=0 for radius,height in rows):
        raise ValueError('Cannot resolve runtime vehicle radius/height; CUSTOM placement stopped')
    slide=(root/'src/collide.arm.c').read_text()
    step=int(re.search(r'^#define STEP\s+(\d+)\b',slide,re.M)[1])
    reset=int(re.search(r'v->y\s*=\s*\(p->y\s*\+\s*(\d+)\)\s*<<\s*4',source)[1])
    # Empty Ghost hull uses f+24 in the source floor step, before powered hover.
    ghost_rest=int(re.search(r'if \(y8 < f \+ (\d+)\) \{ v->y = \(f \+ \1\)',source)[1])
    settle=int(re.search(r'y8\s*-\s*ground\s*<\s*(\d+)',source)[1])
    return rows,step,reset,ghost_rest,settle

def runtime_proxy_contract():
    proxies,step,reset,rest,settle=runtime_proxies()
    return dict(radius_height_q8=proxies,step_q8=step,reset_lift_q8=reset,
                ghost_rest_q8=rest,settle_clearance_q8=settle,clearance_q8=1,source_hull_separation=True,parking_gap_q8=PARKING_GAP8,
                support_floor_spread_q8=SUPPORT_SPREAD8,support_center_delta_q8=SUPPORT_CENTER8,swept_turret_envelope=True,parking_geometry='highest-source-and-all-rendered-tiers-v2',yaw_lut_sha256=hashlib.sha256(json.dumps(runtime_trig(),separators=(',',':')).encode()).hexdigest(),turret_los='geometric-plus-runtime-q15-s32-v4',turret_approach_step_q8=32,turret_approach_near_q8=224,turret_markers_q8=turret_contract()[0],actor_capsule_q8=turret_contract()[1:],turret_forward_lane_q8=TURRET_LANE8,turret_base_radius_q8=TURRET_BASE_RADIUS8)

def validate_custom_layout(name,row,folder,vehicle_source,map_index=None):
    """Recheck actual emitted placement tuples, not only self-declared metadata."""
    from cook_vehicles import PLACE_TYPE,MESH_OF
    match=re.search(r'static const VehPlace vp_'+re.escape(name)+r'\[(\d+)\]\s*=\s*\{(.*?)\};',vehicle_source,re.S)
    pointers=re.search(r'const VehPlace \*const veh_places\[[^\]]*\]\s*=\s*\{([^}]+)\};',vehicle_source,re.S)
    counts=re.search(r'const u8 veh_nplaces\[[^\]]*\]\s*=\s*\{([^}]+)\};',vehicle_source,re.S)
    if not pointers or not counts:raise ValueError('Missing actual runtime vehicle pointer/count table')
    pointers=[value.strip() for value in pointers[1].split(',') if value.strip()]
    counts=[int(value.strip(),0) for value in counts[1].split(',') if value.strip()]
    if map_index is None:
        if 'vp_'+name not in pointers:raise ValueError('Map index required for an empty runtime vehicle table: '+name)
        map_index=pointers.index('vp_'+name)
    if len(pointers)!=len(counts) or not 0<=map_index<len(counts):
        raise ValueError('Invalid runtime vehicle map index: '+name)
    if match:
        emitted=[tuple(int(value.strip(),0) for value in record.split(','))
                 for record in re.findall(r'\{([^{}]+)\}',match[2])]
        if pointers[map_index]!='vp_'+name or counts[map_index]!=len(emitted) or int(match[1])!=len(emitted):
            raise ValueError('Runtime vehicle pointer/count/array length differs from actual records: '+name)
    else:
        if pointers[map_index] not in ('0','NULL') or counts[map_index]!=0:
            raise ValueError('Missing nonempty emitted vehicle placement table: '+name)
        emitted=[]
    if any(len(record)!=7 for record in emitted):raise ValueError('Invalid emitted vehicle placement: '+name)
    col=Collision(name);off=col.c['stats'].get('map_offset',[0,0,0])
    placement_file=folder/'placements'/(name+'.json')
    source=json.loads(placement_file.read_text())['placements'] if placement_file.is_file() else []
    original=[]
    for p in source:
        kind=PLACE_TYPE.get(p['vehicle'])
        if kind is None or 'not automatic' in p.get('not_placed',[]) or any(n.startswith('automatic') for n in p.get('not_placed',[])):continue
        x,y,z=p['gba_q8'];side=p.get('multiplayer_team_index',0)
        original.append((x-off[0]*256,y-off[2]*256,z-off[1]*256,p['gba_yaw16']&65535,kind,
                         side if side in (0,1) else 0,p.get('spawn_flags_raw',0)&65535))
    if [p for p in emitted if not p[6]&CUSTOM_ONLY]!=original:
        raise ValueError('Original scenario placements changed: '+name)
    custom=[p for p in emitted if p[6]&CUSTOM_ONLY]
    if name not in ENABLED:
        if custom:raise ValueError('Indoor/small map contains CUSTOM vehicles: '+name)
        return dict(original_records=len(original),custom_records=0,validated=True)
    capacities=[[sum(p[5]==side and (0 if p[4]==6 else p[4])==kind for p in custom)
                 for kind in range(len(TYPES))] for side in range(2)]
    if capacities!=row.get('custom_capacity') or any(not 1<=capacities[side][kind]<=4 for side in (0,1) for kind in ORDER):
        raise ValueError('Actual CUSTOM type/team records differ from required safe capacities: '+name)
    layout=row.get('custom_layout',{})
    # Normalize only tuple/list serialization; no numeric/boolean exceptions.
    expected=json.loads(json.dumps(runtime_proxy_contract()))
    if layout.get('proxy_contract')!=expected:
        raise ValueError('Missing/stale actual runtime capsule contract: '+name)
    declared=[]
    for p in layout.get('placements',[]):
        if 'yaw' not in p:raise ValueError('Missing actual CUSTOM pad orientation: '+name)
        declared.append((p['x'],p['y'],p['z'],p['yaw'],TYPES.index(p['type']),p['team'],CUSTOM_ONLY))
    if custom!=declared:raise ValueError('CUSTOM metadata differs from emitted placement table: '+name)
    wanted={(side,TYPES[kind],copy) for side in (0,1) for kind in ORDER for copy in range(4)}
    chosen=[];ordinal={}
    for p in layout.get('placements',[]):
        kind='warthog' if p['type']=='warthog_mp' else p['type'];key=(p['team'],kind)
        if p.get('copy')!=ordinal.get(key,0):raise ValueError('CUSTOM type/team ordinals are not consecutive: '+name)
        ordinal[key]=ordinal.get(key,0)+1;chosen.append((*key,p['copy']))
    missing=[(p.get('team'),p.get('type'),p.get('copy')) for p in layout.get('unavailable',[])]
    if len(chosen)+len(missing)!=56 or len(set(chosen+missing))!=56 or set(chosen+missing)!=wanted:
        raise ValueError('CUSTOM safe limits lack complete source-layout demand accounting: '+name)
    meshes=[json.loads((folder/(MESH_OF.get(key,key)+'.json')).read_text()) for key in TYPES]
    geometry=parking_meshes(meshes,folder)
    if layout.get('parking_geometry')!=geometry:raise ValueError('Missing/stale full-source parking geometry: '+name)
    # All enabled source maps have a team base flag; do not trust declared anchors.
    package=Path(__file__).resolve().parents[1]/'assets-local/maps'/name
    flags=json.loads((package/'netgame.json').read_text()).get('flags',[]);base_roots=[]
    for side in (0,1):
        flag=next((f for f in flags if f['type']==0 and f['usage_id']==side),None)
        if not flag:raise ValueError('Missing source team base anchor: '+name)
        p=flag['position'];base_roots.append(tuple(round(v*256) for v in (p[0]-off[0],p[2]-off[2],p[1]-off[1])))
    if json.loads(json.dumps(base_roots))!=layout.get('base_roots'):raise ValueError('CUSTOM defensive anchors differ from source flags: '+name)
    polygons=[];lanes=[]
    for index,(x,y,z,yaw,kind,side,flags) in enumerate(custom):
        support=supported_site(col,x,y,z,yaw,kind,meshes[kind])
        if support is None or support!=layout['placements'][index].get('support_floors_q8'):raise ValueError('CUSTOM parking support is not stable source geometry: '+name)
        poly=footprint(x,z,yaw,meshes[kind])
        if any(abs(y-p[1])<512 and overlap(poly,polygons[k]) for k,p in enumerate(custom[:index])):
            raise ValueError('CUSTOM swept source mesh parking envelopes overlap: '+name)
        polygons.append(poly)
        if kind==5:
            root=base_roots[side];other=base_roots[1-side]
            if (x-root[0])**2+(z-root[2])**2>TURRET_BASE_RADIUS8**2:raise ValueError('CUSTOM turret is outside its source base defense area: '+name)
            aim=round(math.atan2(other[0]-x,other[2]-z)*65536/(2*math.pi))&65535
            if yaw!=aim:raise ValueError('CUSTOM turret does not face outward from its source base: '+name)
            site=turret_site(col,x,y,z,yaw)
            if not site or json.loads(json.dumps(site[0]))!=layout['placements'][index].get('defensive_site'):
                raise ValueError('CUSTOM turret lacks usable actual barrel lane/boarding approach: '+name)
            lanes.extend((index,y,lane) for lane in site[1])
    for owner,y,lane in lanes:
        if any(index!=owner and abs(y-p[1])<512 and overlap(lane,polygons[index]) for index,p in enumerate(custom)):
            raise ValueError('CUSTOM vehicle blocks a defensive turret firing/boarding lane: '+name)
    proxies,step,reset,rest,settle=runtime_proxies();spheres=source_spheres(folder);hulls=[]
    for x,y,z,yaw,kind,side,flags in custom:
        if not 0<=kind<len(TYPES) or side not in (0,1) or flags!=CUSTOM_ONLY:
            raise ValueError('Invalid CUSTOM placement type/team/flags: '+name)
        if col.floor(x,y+128,z)!=y:raise ValueError('CUSTOM pad lacks its declared source floor: '+name)
        radius,height=proxies[kind]
        if kind!=5 and not col.proxy_clear(x,y,z,radius,height,step,reset,rest,settle):
            raise ValueError('CUSTOM pad contacts runtime wall proxy: '+name)
        sn,cs=basis(yaw);sn=round(sn*16384);cs=round(cs*16384)
        hull=tuple((x+((lx*cs+lz*sn)>>14),y+ly,z+((lz*cs-lx*sn)>>14),r) for lx,ly,lz,r in spheres[kind])
        if any(not source_hulls_clear(hull,other,settle) for other in hulls):
            raise ValueError('CUSTOM source hulls overlap while settling: '+name)
        hulls.append(hull)
    col.floor.cache_clear();col.wall_ids.cache_clear();col.proxy_clear.cache_clear()
    return dict(original_records=len(original),custom_records=len(custom),runtime_proxy_checked=True,
                source_hull_settle_band_q8=settle,parking_gap_q8=PARKING_GAP8,defensive_turrets_checked=sum(p[4]==5 for p in custom),validated=True)

def parking_meshes(meshes,folder):
    """Bind parking bounds to full original near geometry AND all live mesh tiers."""
    records=[];memo={}
    for mesh in meshes:
        key=mesh['key']
        if key not in memo:
            path=folder/'sprites'/(key+'_near.json');near=json.loads(path.read_text());source=near['source']
            if near.get('source_lod')!='super high' or source.get('lod')!='super high':raise ValueError('Parking needs original highest geometry: '+key)
            pos=source['pos'];parts=source['parts'];group=source['part'];pivot=source['pivot']
            if not pos or len(pos)!=len(group):raise ValueError('Incomplete highest source parking vertices: '+key)
            low=[min(v[k] for v in pos) for k in range(3)];high=[max(v[k] for v in pos) for k in range(3)]
            turret=[v for v,g in zip(pos,group) if parts[g][0]==1]
            if turret:
                radius=max(math.sqrt(sum((v[k]-pivot[k])**2 for k in range(3))) for v in turret)
                for axis in (0,2):low[axis]=min(low[axis],pivot[axis]-radius);high[axis]=max(high[axis],pivot[axis]+radius)
            tier_proofs=[]
            for filename in [folder/(key+'.json')]+sorted((folder/'tiers').glob('*/'+key+'.json')):
                variant=json.loads(filename.read_text());lo,hi=variant['bounds'];vp=variant['pivot'];n=variant['turret_vertices']
                lo=list(lo);hi=list(hi)
                if n:
                    radius=max(math.sqrt(sum((v[k]-vp[k])**2 for k in range(3))) for v in variant['verts'][-n:])
                    for axis in (0,2):lo[axis]=min(lo[axis],vp[axis]-radius);hi[axis]=max(hi[axis],vp[axis]+radius)
                for k in range(3):low[k]=min(low[k],lo[k]);high[k]=max(high[k],hi[k])
                tier_proofs.append(dict(file=filename.relative_to(folder).as_posix(),geometry_sha256=hashlib.sha256(json.dumps({k:variant[k] for k in ('verts','turret_vertices','pivot','bounds')},sort_keys=True,separators=(',',':')).encode()).hexdigest()))
            geometry={k:source[k] for k in ('pos','part','parts','pivot')}
            record=dict(key=key,bounds=[low,high],highest_vertices=len(pos),highest_turret_vertices=len(turret),
                        source_geometry_sha256=hashlib.sha256(json.dumps(geometry,sort_keys=True,separators=(',',':')).encode()).hexdigest(),rendered_mesh_tiers=tier_proofs)
            memo[key]=record
        record=memo[key];mesh['_parking_bounds']=record['bounds'];records.append(record)
    return records

def parking_bounds(mesh):
    if '_parking_bounds' not in mesh:raise ValueError('Unbound original-source parking envelope')
    return mesh['_parking_bounds']

def local_poly(x,z,yaw,x0,z0,x1,z1):
    sn,cs=basis(yaw)
    return [(x+lx*cs+lz*sn,z+lz*cs-lx*sn) for lx,lz in ((x0,z0),(x1,z0),(x1,z1),(x0,z1))]

def supported_site(col,x,y,z,yaw,kind,mesh):
    low,high=mesh['bounds'];r=min(round(max(abs(v[k]) for v in (low,high) for k in (0,2))*256),384)
    points=[(0,0),(-r,0),(r,0),(0,-r),(0,r)]
    if kind in (0,4,6):points.extend((sx*97,front) for sx in (-1,1) for front in (172,-161))
    elif kind==2:points.extend((sx*211,front) for sx in (-1,1) for front in (307,-297))
    sn,cs=basis(yaw);sn=round(sn*16384);cs=round(cs*16384)
    floors=[col.floor(x+((lx*cs+lz*sn)>>14),y+96,z+((lz*cs-lx*sn)>>14)) for lx,lz in points]
    return None if any(f is None or abs(f-y)>SUPPORT_CENTER8 for f in floors) or max(floors)-min(floors)>SUPPORT_SPREAD8 else floors

def signed32(value):return ((value+(1<<31))&0xffffffff)-(1<<31)

def runtime_inside(normal,vertices,point):
    nx,ny,nz=normal;ax,ay,az=abs(nx),abs(ny),abs(nz)
    if ay>=ax and ay>=az:i,j=0,2;sgn=-1 if ny>0 else 1
    elif ax>=az:i,j=1,2;sgn=1 if nx>0 else -1
    else:i,j=0,1;sgn=1 if nz>0 else -1
    edges=[]
    for k in range(3):
        u=vertices[k];v=vertices[(k+1)%3]
        edge=signed32((v[i]-u[i])*(point[j]-u[j])-(v[j]-u[j])*(point[i]-u[i]))
        edges.append(signed32(-edge) if sgn<0 else edge)
    return min(edges)>=0 or max(edges)<=0

def segment_clear(col,a,b):
    # Exact rational segment/triangle intersection, including walkable floors.
    dx=[b[k]-a[k] for k in range(3)]
    r=max(abs(dx[0]),abs(dx[2]))//2+2
    for index in col.wall_ids((a[0]+b[0])//2,(a[2]+b[2])//2,r):
        w,v=col.triangle(index);n=w[3:6]
        # The runtime uses its quantized stored plane (not the exact plane
        # through vertex zero), reciprocal Q15 fraction, and rounded inside
        # point. Preserve those semantics too; geometric LOS alone can miss an
        # edge hit on packed sloping surfaces.
        pd=(w[6]&65535)|((w[7]&65535)<<16)
        if pd>=1<<31:pd-=1<<32
        da=signed32((signed32(sum(n[k]*a[k] for k in range(3)))>>12)-pd);db=signed32((signed32(sum(n[k]*b[k] for k in range(3)))>>12)-pd)
        if da>=0 and db<0:
            numerator=da;denominator=da-db
            if denominator>=1<<19:denominator>>=8;numerator>>=8
            if denominator>=1<<15:denominator>>=4;numerator>>=4
            while denominator>=4096:denominator>>=1;numerator>>=1
            tq=(numerator*((1<<24)//denominator))>>9
            if tq<1<<15:
                hit=[a[k]+((dx[k]*tq)>>15) for k in range(3)]
                if runtime_inside(n,v,hit):return False
        den=sum(n[k]*dx[k] for k in range(3));num=sum(n[k]*(v[0][k]-a[k]) for k in range(3))
        if den<0:den=-den;num=-num
        if not den or num<=0 or num>den:continue
        drop=max(range(3),key=lambda k:abs(n[k]));axes=[k for k in range(3) if k!=drop]
        point=[a[k]*den+dx[k]*num for k in axes];edges=[]
        for k in range(3):
            u=v[k];vv=v[(k+1)%3];i,j=axes
            edges.append((vv[i]-u[i])*(point[1]-u[j]*den)-(vv[j]-u[j])*(point[0]-u[i]*den))
        if min(edges)>=0 or max(edges)<=0:return False
    return True

@lru_cache(maxsize=1)
def turret_contract():
    root=Path(__file__).resolve().parents[1];game=(root/'src/game.c').read_text()
    match=re.search(r'mk_turret\[3\]\[3\]\s*=\s*\{(.*?)\};',game,re.S)
    if not match:raise ValueError('Cannot resolve actual turret projectile origins')
    markers=[tuple(map(int,re.findall(r'-?\d+',row))) for row in re.findall(r'\{([^{}]+)\}',match[1])]
    radius=int(re.search(r'^#define RADIUS8\s+(\d+)',game,re.M)[1]);height=int(re.search(r'^#define HEIGHT8\s+(\d+)',game,re.M)[1])
    if len(markers)!=3 or any(len(m)!=3 for m in markers):raise ValueError('Unexpected turret marker contract')
    return markers,radius,height

def turret_site(col,x,y,z,yaw):
    markers,radius,height=turret_contract();sn,cs=basis(yaw);sn=round(sn*16384);cs=round(cs*16384)
    lift=runtime_proxies()[2]  # fixed turret keeps the actual reset lift; physics returns before settling
    unit=runtime_trig()[256]
    xr0=(cs*unit)>>14;xr2=(-sn*unit)>>14;zp0=(sn*unit)>>14;zp2=(cs*unit)>>14;yp1=(unit*unit)>>14
    world=lambda lx,ly,lz:(x+((lx*xr0+lz*zp0)>>14),y+lift+((ly*yp1)>>14),z+((lx*xr2+lz*zp2)>>14))
    segments=[]
    for m in markers:
        # veh_proj first rotates the marker by its zero relative turret yaw.
        a=world((m[0]*unit)>>14,m[1],(m[2]*unit)>>14);b=(a[0]+((TURRET_LANE8*sn)>>14),a[1],a[2]+((TURRET_LANE8*cs)>>14))
        if not segment_clear(col,a,b):return None
        segments.append((a,b))
    stands=[]
    for back in range(224,513,32):
        q=world(0,0,-back);fy=col.floor(q[0],y+64,q[2])
        if fy is None or abs(fy-y)>48 or not col.proxy_clear(q[0],fy,q[2],radius,height,runtime_proxies()[1],0,0,0):return None
        if stands and abs(fy-stands[-1][1])>runtime_proxies()[1]:return None
        stands.append((q[0],fy,q[2]))
    if not segment_clear(col,(stands[0][0],stands[0][1]+height//2,stands[0][2]),(stands[-1][0],stands[-1][1]+height//2,stands[-1][2])):return None
    # The nearest supported stand is within the real 1WU boarding test of
    # the source gunner marker (0,134,-15), using standing actor-center y.
    marker=world(0,134,-15)
    delta=(stands[0][0]-marker[0],stands[0][1]+height//2-marker[1],stands[0][2]-marker[2])
    if sum(v*v for v in delta)>=256*256:return None
    return dict(approach=stands,barrel_segments=segments,forward_lane_q8=TURRET_LANE8),[
        local_poly(x,z,yaw,-96,0,96,217+TURRET_LANE8),
        local_poly(x,z,yaw,-radius-32,-512,radius+32,-128)]

def footprint(x,z,yaw,mesh):
    sn,cs=basis(yaw);low,high=parking_bounds(mesh);margin=PARKING_GAP8//2+16;lo=[math.floor(v*256)-margin for v in low];hi=[math.ceil(v*256)+margin for v in high]
    return [(x+lx*cs+lz*sn,z+lz*cs-lx*sn) for lx,lz in ((lo[0],lo[2]),(hi[0],lo[2]),(hi[0],hi[2]),(lo[0],hi[2]))]

def overlap(a,b):
    for shape in (a,b):
        for k in (0,1):
            u=shape[k];v=shape[(k+1)%4];axis=(u[1]-v[1],v[0]-u[0])
            pa=[p[0]*axis[0]+p[1]*axis[1] for p in a];pb=[p[0]*axis[0]+p[1]*axis[1] for p in b]
            if max(pa)<=min(pb) or max(pb)<=min(pa):return False
    return True

def source_hulls_clear(first,second,settle):
    """No source-sphere contact, including each empty hull's settling lift band."""
    for ax,ay,az,ar in first:
        for bx,by,bz,br in second:
            radius=ar+br;dx=ax-bx;dz=az-bz
            if dx>=radius or dx<=-radius or dz>=radius or dz<=-radius:continue
            dy=max(0,abs(ay-by)-settle)
            if dx*dx+dy*dy+dz*dz<radius*radius:return False
    return True

def derive(name,original,folder,meshes):
    if name not in ENABLED:
        return [],dict(rule='Indoor/small maps do not spawn sandbox vehicles',placements=[],unavailable=[],roots=[])
    geometry=parking_meshes(meshes,folder)
    col=Collision(name);off=col.c['stats'].get('map_offset',[0,0,0]);package=Path(__file__).resolve().parents[1]/'assets-local/maps'/name
    roots=[];base_roots=[];flags=json.loads((package/'netgame.json').read_text()).get('flags',[])
    for side in range(2):
        placed=[p for p in original if p[5]==side]
        flag=next((f for f in flags if f['type']==0 and f['usage_id']==side),None)
        if placed:
            p=next((p for p in placed if p[4]==2),placed[0]);root=p[:3]
        elif flag:
            p=flag['position'];root=tuple(round(v*256) for v in (p[0]-off[0],p[2]-off[2],p[1]-off[1]))
        else:
            starts=list(zip(*[iter(col.spawns)]*4));root=starts[0 if not side else len(starts)//2][:3]
        roots.append(root)
        if flag:
            p=flag['position'];base_roots.append(tuple(round(v*256) for v in (p[0]-off[0],p[2]-off[2],p[1]-off[1])))
        else:base_roots.append(root)
    candidates=set()
    for vals,stride in ((col.nav,3),(col.spawns,4)):
        for k in range(0,len(vals),stride):candidates.add(tuple(vals[k:k+3]))
    for index in range(len(col.t)//10):
        w,vertices=col.triangle(index)
        if w[4]<2867:continue
        candidates.add(tuple(round(sum(v[k] for v in vertices)/3) for k in range(3)))
        # Cover source floors omitted from the player nav graph (large pads or
        # rooftops). Every candidate still needs a positive exact triangle hit.
        lo=[min(v[k] for v in vertices) for k in range(3)];hi=[max(v[k] for v in vertices) for k in range(3)]
        for z in range((lo[2]//256)*256,hi[2]+1,256):
            for x in range((lo[0]//256)*256,hi[0]+1,256):
                fy=col.floor(x,hi[1]+32,z)
                if fy is not None and fy>=lo[1]-32:candidates.add((x,fy,z))
    # The nav graph is deliberately sparse. Sample around real scenario anchors,
    # never an invented floor, to give large hulls a chance to fit nearby.
    for root in roots+base_roots:
        for dz in range(-3072,3073,256):
            for dx in range(-3072,3073,256):candidates.add((root[0]+dx,root[1]+256,root[2]+dz))
    spheres=source_spheres(folder);proxies,proxy_step,proxy_reset,ghost_rest,proxy_settle=runtime_proxies()
    accepted=[];rejected=[];details=[];polygons=[];source_hulls=[];reserved=[]
    radii={i:round(max(abs(meshes[i]['bounds'][0][k]) for k in (0,2))*256) for i in ORDER}
    for i in ORDER:radii[i]=max(radii[i],round(max(abs(meshes[i]['bounds'][1][k]) for k in (0,2))*256))
    for copy in range(4):
        for kind in ORDER:
            for side in range(2):
                root=base_roots[side] if kind==5 else roots[side];other=base_roots[1-side]
                actual=6 if kind==0 and any(p[4]==6 for p in original) else kind
                ranked=sorted(candidates,key=lambda p:((p[0]-root[0])**2+(p[2]-root[2])**2+4*(p[1]-root[1])**2,p))
                found=None
                for x,y,z in ranked:
                    if kind==5 and (x-root[0])**2+(z-root[2])**2>TURRET_BASE_RADIUS8**2:continue
                    fy=col.floor(x,y+128,z)
                    if fy is None:continue
                    # Require every source tyre/track footprint to have a nearby
                    # supporting floor; a centre hit over a ledge is insufficient.
                    r=min(radii[kind],384)
                    floors=[col.floor(x+dx,fy+96,z+dz) for dx,dz in ((0,0),(-r,0),(r,0),(0,-r),(0,r))]
                    if any(v is None or abs(v-fy)>SUPPORT_CENTER8 for v in floors) or max(floors)-min(floors)>SUPPORT_SPREAD8:continue
                    aim=round(math.atan2(other[0]-x,other[2]-z)*65536/(2*math.pi))&65535
                    for yaw in dict.fromkeys((aim,0,16384,32768,49152)):
                        support=supported_site(col,x,fy,z,yaw,actual,meshes[actual])
                        if support is None:continue
                        site=None
                        poly=footprint(x,z,yaw,meshes[actual])
                        if any(abs(fy-ry)<512 and overlap(poly,rp) for ry,rp in reserved):continue
                        if any(abs(fy-p[1])<512 and overlap(poly,polygons[k]) for k,p in enumerate(accepted)):continue
                        if kind==5:
                            # Source base anchors and an outward aim take precedence
                            # over convenient crowded vehicle-parking candidates.
                            if yaw!=aim:continue
                            site=turret_site(col,x,fy,z,yaw)
                            if not site:continue
                            if any(abs(fy-p[1])<512 and any(overlap(lane,polygons[k]) for lane in site[1]) for k,p in enumerate(accepted)):continue
                        radius,height=proxies[kind]
                        if kind!=5 and not col.proxy_clear(x,fy,z,radius,height,proxy_step,proxy_reset,ghost_rest,proxy_settle):continue
                        sn,cs=basis(yaw);sn=round(sn*16384);cs=round(cs*16384)
                        hull=tuple((x+((lx*cs+lz*sn)>>14),fy+ly,z+((lz*cs-lx*sn)>>14),radius)
                                   for lx,ly,lz,radius in spheres[actual])
                        if any(not source_hulls_clear(hull,previous,proxy_settle) for previous in source_hulls):continue
                        # Match the runtime's source tyre/tread contact offsets,
                        # including diagonal contacts that a centre-only pad misses.
                        probes=[]
                        if kind in (0,4):probes=[(sx*97,front) for sx in (-1,1) for front in (172,-161)]
                        elif kind==2:probes=[(sx*211,front) for sx in (-1,1) for front in (307,-297)]
                        if any((h:=col.floor(x+((lx*cs+lz*sn)>>14),fy+96,z+((lz*cs-lx*sn)>>14))) is None or abs(h-fy)>96 for lx,lz in probes):continue
                        good=True
                        for lx,ly,lz,radius in spheres[actual]:
                            if not col.sphere_clear(x+((lx*cs+lz*sn)>>14),fy+16+ly,z+((lz*cs-lx*sn)>>14),max(1,radius-4)):
                                good=False;break
                        if good:
                            found=(x,fy,z,yaw,actual,side,CUSTOM_ONLY);break
                    if found:break
                if found:
                    accepted.append(found);polygons.append(footprint(found[0],found[2],found[3],meshes[actual]));source_hulls.append(hull)
                    detail=dict(team=side,type=TYPES[found[4]],copy=copy,x=found[0],y=found[1],z=found[2],yaw=found[3],support_floors_q8=support)
                    if site:
                        detail['defensive_site']=site[0];reserved.extend((found[1],lane) for lane in site[1])
                    details.append(detail)
                else:rejected.append(dict(team=side,type=TYPES[kind],copy=copy,reason='No source-supported parking pad with capsule, swept-mesh clearance and usable defensive site'))
    # Round-robin allocation gives both teams every requested type before extras.
    col.floor.cache_clear()  # release source geometry/query keys before the next map
    col.wall_ids.cache_clear();col.proxy_clear.cache_clear()
    return accepted,dict(rule='source collision and actual runtime capsule-clear custom-only pads; original default placements preserved',
                         proxy_contract=runtime_proxy_contract(),
                         placements=details,unavailable=rejected,roots=roots,base_roots=base_roots,parking_geometry=geometry)
