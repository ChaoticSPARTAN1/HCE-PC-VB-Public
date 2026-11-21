"""Source-mesh overhead loading plates, supersampled then reduced for GBA.

Reads owned map packages/material bakes; writes ignored local renders only.
Downward-facing ceilings are omitted so indoor floors can be seen from above.
No geometry, corridors, labels or structures are painted into the map.
"""
import argparse
import hashlib
import json
import math
import struct
import sys
from pathlib import Path

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools/extract'))
from extract_map import read_mesh
from mapcache import MULTIPLAYER
import halo, sources, bake_world


def bake(name, supersample=4):
    package = ROOT / 'assets-local/maps' / name
    world = ROOT / 'assets-local/baked' / ('world' if name == 'beavercreek' else 'maps/' + name + '/world')
    mesh = package / 'render_mesh.bin'
    vertices, triangles, count = read_mesh(mesh)
    vertices = np.asarray(vertices, dtype=np.float64)
    light = np.frombuffer((world / 'vertex_light.bin').read_bytes(), dtype=np.uint8).reshape(-1, 3)
    if len(light) != len(vertices): raise ValueError('Map light/mesh vertex mismatch: ' + name)
    mats = json.loads((world / 'materials.json').read_text())['materials']
    if len(mats) != count: raise ValueError('Map material count mismatch')
    cache = halo.Cache(name)
    _bsp, lightmap_bitmap, source_mats = bake_world.bsp_materials(cache)
    if len(source_mats) != len(mats): raise ValueError('Source BSP/material order mismatch')
    bake_world.MAX_TEX = 256
    tex_cache = ROOT / 'assets-local/baked/overheads/source-materials' / name
    tex_cache.mkdir(parents=True, exist_ok=True)
    textures = []
    for index, row in enumerate(mats):
        path = tex_cache / row['texture']
        if not path.is_file():
            shader = source_mats[index]['shader']
            if shader and shader.group_name == 'senv':
                image,_ = bake_world.bake_senv(cache,shader)
            else:
                image = Image.open(world / row['texture']).convert('RGBA')
            image.save(path)
        textures.append(np.asarray(Image.open(path).convert('RGBA')))
    gain = 1.0  # source lightmaps, without the gameplay palette's median boost
    lightmaps = {}
    # Align the long axis with the landscape screen, keeping the rotation in
    # the receipt rather than stretching the map or cropping its boundaries.
    points = vertices[:, :2]
    locations = json.loads((package/'spawns.json').read_text())
    equipment = json.loads((package/'items.json').read_text())['equipment']
    arena = np.asarray([p['position'] for p in locations + equipment],dtype=np.float64)
    if len(arena) < 2: raise ValueError('Map has no playable placement bounds')
    center = (arena[:,:2].min(axis=0)+arena[:,:2].max(axis=0))/2
    fit_points = arena[:,:2]
    ceiling = float(arena[:,2].max()+5) if vertices[:,2].max() > arena[:,2].max()+30 else None
    # Choose the rotation that fits the largest uniform scale in the GBA
    # landscape viewport. A square map stays axis-aligned when equally good.
    options = []
    for k in range(64):
        angle = k * math.pi / 64
        r = np.array([math.cos(angle), math.sin(angle)])
        u = np.array([-r[1], r[0]])
        extents = np.ptp(np.column_stack(((fit_points-center)@r,(fit_points-center)@u)),axis=0)*1.2
        options.append((min(208/extents[0],108/extents[1]),-k,r))
    right = max(options,key=lambda option:option[:2])[2]
    up = np.array([-right[1], right[0]])
    xy = np.column_stack(((points - center) @ right, (points - center) @ up))
    arena_xy = np.column_stack(((fit_points-center)@right,(fit_points-center)@up))
    lo,hi = arena_xy.min(axis=0),arena_xy.max(axis=0)
    midpoint=(lo+hi)/2; radius=(hi-lo)*.6
    lo,hi=midpoint-radius,midpoint+radius
    width, height = 216 * supersample, 116 * supersample
    scale = min((width - 8 * supersample) / (hi[0] - lo[0]), (height - 8 * supersample) / (hi[1] - lo[1]))
    xy[:, 0] = (xy[:, 0] - (lo[0] + hi[0]) / 2) * scale + width / 2
    xy[:, 1] = height / 2 - (xy[:, 1] - (lo[1] + hi[1]) / 2) * scale
    colors = np.zeros((height, width, 3), dtype=np.float32)
    depth = np.full((height, width), -np.inf, dtype=np.float64)
    owner = np.full((height,width),-1,dtype=np.int16)
    kept, hidden = 0, 0
    for a, b, c, material in triangles:
        ids = [a, b, c]
        row = mats[material]
        if row.get('no_draw') or vertices[ids, 5].mean() < -0.05 or (ceiling is not None and vertices[ids,2].min()>ceiling):
            hidden += 1; continue
        p = xy[ids]
        x0,y0 = np.maximum(np.floor(p.min(axis=0)).astype(int), 0)
        x1,y1 = np.minimum(np.ceil(p.max(axis=0)).astype(int), [width-1,height-1])
        if x0 > x1 or y0 > y1: continue
        den = (p[1,1]-p[2,1])*(p[0,0]-p[2,0])+(p[2,0]-p[1,0])*(p[0,1]-p[2,1])
        if abs(den) < 1e-10: continue
        gx,gy = np.meshgrid(np.arange(x0,x1+1)+.5,np.arange(y0,y1+1)+.5)
        wa = ((p[1,1]-p[2,1])*(gx-p[2,0])+(p[2,0]-p[1,0])*(gy-p[2,1]))/den
        wb = ((p[2,1]-p[0,1])*(gx-p[2,0])+(p[0,0]-p[2,0])*(gy-p[2,1]))/den
        wc = 1-wa-wb
        z = wa*vertices[a,2]+wb*vertices[b,2]+wc*vertices[c,2]
        mask = (wa>=-1e-7)&(wb>=-1e-7)&(wc>=-1e-7)&(z>depth[y0:y1+1,x0:x1+1])
        if not mask.any(): continue
        uv = wa[...,None]*vertices[a,6:8]+wb[...,None]*vertices[b,6:8]+wc[...,None]*vertices[c,6:8]
        texture = textures[material]; th,tw = texture.shape[:2]
        texels = texture[(np.floor(uv[...,1]*th).astype(int)%th),(np.floor(uv[...,0]*tw).astype(int)%tw)]
        mask &= texels[...,3]>=128
        illumination = (wa[...,None]*light[a]+wb[...,None]*light[b]+wc[...,None]*light[c])/255
        page = source_mats[material]['page']
        if page >= 0 and lightmap_bitmap is not None and np.all(vertices[ids,8:10] >= 0):
            if page not in lightmaps:
                lightmaps[page] = np.asarray(cache.image(lightmap_bitmap,page).convert('RGB'))
            lm = lightmaps[page]; lh,lw = lm.shape[:2]
            luv = wa[...,None]*vertices[a,8:10]+wb[...,None]*vertices[b,8:10]+wc[...,None]*vertices[c,8:10]
            fx = np.clip(luv[...,0]*(lw-1),0,lw-1); fy = np.clip(luv[...,1]*(lh-1),0,lh-1)
            ix,iy = fx.astype(int),fy.astype(int)
            jx,jy = np.minimum(ix+1,lw-1),np.minimum(iy+1,lh-1)
            dx,dy = (fx-ix)[...,None],(fy-iy)[...,None]
            illumination = ((lm[iy,ix]*(1-dx)+lm[iy,jx]*dx)*(1-dy)+(lm[jy,ix]*(1-dx)+lm[jy,jx]*dx)*dy)*gain/255
        if row.get('emissive'): illumination = np.ones_like(illumination)
        rgb = np.clip(texels[...,:3]*illumination,0,255)
        colors[y0:y1+1,x0:x1+1][mask] = rgb[mask]
        depth[y0:y1+1,x0:x1+1][mask] = z[mask]
        owner[y0:y1+1,x0:x1+1][mask] = material
        kept += 1
    if not np.isfinite(depth).any(): raise ValueError('Empty overhead: '+name)
    dest = ROOT / 'assets-local/baked/overheads'
    dest.mkdir(parents=True, exist_ok=True)
    high = Image.fromarray(np.uint8(colors.round()))
    high.save(dest / (name + '_source.png'))
    native = high.resize((216,116),Image.Resampling.LANCZOS)
    plate = Image.new('RGB',(240,160),(0,0,0)); plate.paste(native,(12,24))
    plate.save(dest / (name + '.png'))
    receipt = dict(map=name, source=json.loads((package/'map.json').read_text())['source'],
                   mesh_sha256=hashlib.sha256(mesh.read_bytes()).hexdigest(),
                   source_render=list(high.size), native=list(plate.size), supersample=supersample,
                   projected_triangles=kept, omitted_backfaces_or_invisible=hidden,
                   rotation_degrees=math.degrees(math.atan2(right[1],right[0])),
                   projection='orthographic; all source player/item placements plus 20% framing margin; uniform scale',
                   cutaway_height=ceiling,
                   lighting='bilinear owned BSP lightmaps at source gain; source vertex colors for unlightmapped faces',
                   texture_limit=256,
                   visible_materials=[dict(index=i,shader=mats[i]['shader'],group=mats[i]['shader_group'],pixels=int((owner==i).sum()))
                                      for i in range(count) if (owner==i).any()],
                   coverage_pixels=int(np.isfinite(depth).sum()))
    (dest/(name+'.json')).write_text(json.dumps(receipt,indent=2)+'\n')
    print(name,kept,'triangles',flush=True)
    return receipt


if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('maps',nargs='*')
    parser.add_argument('--all',action='store_true')
    parser.add_argument('--source-reference',action='store_true',help='High-resolution source reference, rather than the native GBA loading style')
    args=parser.parse_args()
    if not args.source_reference:
        from bake_overheads_gba import bake
    for name in ([n for n,_,_ in MULTIPLAYER] if args.all else args.maps): bake(name)
