"""Stage a collision-only Q8-range repair without recooking world rendering.

Reads the existing three affected source cooks; writes separate staged C/header/
stats files. All unrelated arrays and metadata remain byte-identical. Original
in-range collision vertices/triangles remain an exact prefix. Optional --filter-nav
removes only old base walk edges newly blocked by the restored source faces.
This tool never integrates staged outputs or writes a card.
"""
import argparse,hashlib,json,math,re,sys
from pathlib import Path
import cook_battle_creek as cb
from pack_maps import read_cook,numbers,ARRAY

ROOT=Path(__file__).resolve().parents[1]
AFFECTED=('boardingaction','deathisland','gephyrophobia')
COL_ARRAYS={'col_verts','col_tris','col_cell_start','col_cell_top','col_cell_list'}


def sha(data):return hashlib.sha256(data).hexdigest()


def collision_tables(triangles):
    vertices=[];ids={};words=[]
    for triangle in triangles:
        row=[]
        for point in triangle['p']:
            quantized=tuple(cb.q8(value) for value in point)
            if quantized not in ids:ids[quantized]=len(vertices);vertices.append(quantized)
            row.append(ids[quantized])
        normal=[round(value*4096) for value in triangle['n']]
        distance=triangle.get('plane_d8',round(cb.dot(triangle['n'],triangle['p'][0])*256))
        row+=normal+[distance&65535,(distance>>16)&65535,triangle['flags'],0]
        words.extend(value if value<32768 else value-65536 for value in row)
    if len(vertices)>32767 or len(triangles)>65535:raise ValueError('Collision index budget exceeded')
    grid=cb.Grid(triangles,.45)
    def overlaps(triangle,cx,cz):
        x0,z0=grid.x0+cx*cb.CELL-.3,grid.z0+cz*cb.CELL-.3
        x1,z1=x0+cb.CELL+.6,z0+cb.CELL+.6
        points=[(p[0],p[2]) for p in triangle['p']];rect=((x0,z0),(x1,z0),(x1,z1),(x0,z1))
        for index,(ax,az) in enumerate(points):
            bx,bz=points[(index+1)%3];nx,nz=-(bz-az),bx-ax
            if nx*nx+nz*nz<1e-12:continue
            a=[nx*x+nz*z for x,z in points];b=[nx*x+nz*z for x,z in rect]
            if max(a)<min(b) or max(b)<min(a):return False
        return True
    starts=[];cells=[];tops=[]
    for index,candidates in enumerate(grid.cells):
        starts.append(len(cells));cz,cx=divmod(index,grid.w)
        row=[i for i in candidates if overlaps(triangles[i],cx,cz)];cells.extend(row)
        height=max((p[1] for i in row for p in triangles[i]['p']),default=None)
        tops.append(min(32767,math.ceil(height*256)+1) if height is not None else -32768)
    starts.append(len(cells))
    definitions=dict(COL_VERTS=len(vertices),COL_TRIS=len(triangles),COL_GRID_X0=cb.q8(grid.x0),COL_GRID_Z0=cb.q8(grid.z0),COL_GRID_W=grid.w,COL_GRID_H=grid.h)
    for key in ('COL_GRID_X0','COL_GRID_Z0'):
        if not -32768<=definitions[key]<=32767:raise ValueError('Collision grid origin exceeded Q8 budget')
    arrays=dict(col_verts=('short',[v for point in vertices for v in point]),col_tris=('short',words),
                col_cell_start=('unsigned int' if max(starts)>65535 else 'unsigned short',starts),
                col_cell_top=('short',tops),col_cell_list=('unsigned short',cells))
    return definitions,arrays


def audit_nav(cook,old_triangles,new_triangles):
    coords=numbers(cook,'nav_nodes');nodes=[tuple(v/256 for v in coords[k:k+3]) for k in range(0,len(coords),3)]
    starts=numbers(cook,'nav_start');edges=numbers(cook,'nav_list')
    old_grid=cb.Grid(old_triangles,.45);new_grid=cb.Grid(new_triangles,.45)
    removed=[];new_start=[];new_list=[]
    for a in range(len(nodes)):
        new_start.append(len(new_list))
        for b in edges[starts[a]:starts[a+1]]:
            if not cb.walk_test(new_triangles,new_grid,nodes[a],nodes[b]) and cb.walk_test(old_triangles,old_grid,nodes[a],nodes[b]):
                removed.append([a,b]);continue
            new_list.append(b)
    new_start.append(len(new_list))
    return dict(old_edges=len(edges),newly_blocked_edges=removed,remaining_edges=len(new_list)),new_start,new_list


def refresh(name,output,filter_nav=False):
    cook=read_cook(name);source=cook['dir'];target=output/name
    if target.resolve()==source.resolve():raise ValueError('Use a separate staging folder')
    if cook['stats'].get('trunk_col_tris'):raise ValueError('Scenery collision requires a full cook')
    cb.SRC=source/'src';cb.COL_RANGE=127.;triangles=cb.load_collision();clip=dict(cb.COL_RANGE_REPORT)
    definitions,arrays=collision_tables(triangles)
    old_v=numbers(cook,'col_verts');old_t=numbers(cook,'col_tris')
    if arrays['col_verts'][1][:len(old_v)]!=old_v or arrays['col_tris'][1][:len(old_t)]!=old_t:
        raise ValueError('Retained collision changed; this source cook requires review: '+name)
    nav,nav_start,nav_list=audit_nav(cook,triangles[:clip['retained_triangles']],triangles)
    if filter_nav and nav['newly_blocked_edges']:
        arrays.update(nav_start=('unsigned short',nav_start),nav_list=('unsigned short',nav_list))
    text=cook['src'];header=(source/'world_data.h').read_text()
    for key,(ctype,values) in arrays.items():
        writer=cb.CWriter();writer.array(ctype,key,values)
        matches=[m for m in ARRAY.finditer(text) if m.group(2)==key]
        if len(matches)!=1:raise ValueError('Collision array missing or duplicated: '+key)
        match=matches[0];text=text[:match.start()]+writer.parts[0]+'\n'+'\n'.join(writer.parts[1:])+text[match.end():]
        header,count=re.subn(r'extern const (?:unsigned short|unsigned char|short|unsigned int) '+key+r'\[\d+\];',f'extern const {ctype} {key}[{len(values)}];',header)
        if count!=1:raise ValueError('Collision array declaration missing: '+key)
    for key,value in definitions.items():
        header,count=re.subn(r'^#define '+key+r' -?\d+\s*$',f'#define {key} {value}',header,flags=re.M)
        if count!=1:raise ValueError('Collision definition missing: '+key)
    old_arrays={m.group(2):m.group(0) for m in ARRAY.finditer(cook['src'])}
    new_arrays={m.group(2):m.group(0) for m in ARRAY.finditer(text)}
    if set(old_arrays)!=set(new_arrays):raise ValueError('Unexpected array inventory change')
    untouched={key:sha(value.encode()) for key,value in old_arrays.items() if key not in arrays}
    if any(new_arrays[key]!=old_arrays[key] for key in untouched):raise ValueError('Noncollision array changed')
    stats=dict(cook['stats'],col_tris=definitions['COL_TRIS'],col_cells=definitions['COL_GRID_W']*definitions['COL_GRID_H'],
               col_refs=len(arrays['col_cell_list'][1]),collision_tris_dropped=clip['wholly_outside_triangles'],collision_range_clip=clip)
    if filter_nav:stats['nav_edges']=len(nav_list)
    target.mkdir(parents=True,exist_ok=True)
    (target/'world_data.c').write_text(text);(target/'world_data.h').write_text(header)
    (target/'world_stats.json').write_text(json.dumps(stats,indent=2)+'\n')
    receipt=dict(schema='hce-gba-collision-refresh-v1',map=name,input_world_sha256=sha(cook['src'].encode()),
                 input_header_sha256=sha((source/'world_data.h').read_bytes()),
                 clipping_recipe_sha256=sha((ROOT/'tools/collision_geometry.py').read_bytes()),
                 refresh_recipe_sha256=sha(Path(__file__).read_bytes()),
                 source_collision_sha256=sha((source/'src/collision/tables.json').read_bytes()),clipping=clip,
                 old_vertices=len(old_v)//3,new_vertices=definitions['COL_VERTS'],old_triangles=len(old_t)//10,new_triangles=definitions['COL_TRIS'],
                 retained_vertex_and_triangle_prefix_exact=True,unchanged_arrays=untouched,nav=nav,nav_filter_applied=filter_nav,
                 output_c_sha256=sha((target/'world_data.c').read_bytes()),output_h_sha256=sha((target/'world_data.h').read_bytes()))
    (target/'collision-refresh.json').write_text(json.dumps(receipt,indent=2)+'\n')
    print(name,json.dumps({key:value for key,value in receipt.items() if key not in ('unchanged_arrays','nav')}),flush=True)
    print(name,'newly blocked base walk edges',len(nav['newly_blocked_edges']),flush=True)
    return receipt


def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('--maps',nargs='+',choices=AFFECTED,default=list(AFFECTED));ap.add_argument('--out',type=Path,required=True);ap.add_argument('--filter-nav',action='store_true');args=ap.parse_args()
    output=args.out.resolve()
    try:relative=output.relative_to(ROOT)
    except ValueError:raise ValueError('Stage collision repairs inside this project')
    if not relative.parts or relative.parts[0] not in ('private','assets-local','build'):raise ValueError('Use an ignored project output folder')
    existing=ROOT/'build/gen/maps'
    if output==existing or output.is_relative_to(existing) or existing.is_relative_to(output):raise ValueError('Do not overwrite existing source cooks')
    output.mkdir(parents=True,exist_ok=True)
    results=[refresh(name,output,args.filter_nav) for name in args.maps]
    (output/'manifest.json').write_text(json.dumps(dict(maps=results,production_changed=False),indent=2)+'\n')


if __name__=='__main__':main()
