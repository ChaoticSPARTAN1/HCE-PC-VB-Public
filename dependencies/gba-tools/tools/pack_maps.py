"""Pack several cooked maps into one ROM: a runtime map table (src/map.h MapDesc).

    python -B tools/pack_maps.py beavercreek hangemhigh chillout ...   # first map = art reference + default

Reads each map's cook (build/gen/maps/<map>/world_data.c/.h, world_palette*.json,
world_stats.json from tools/cook_map.py) and writes into build/gen/:

  map_<map>.c     the map's tables (symbols renamed and file-static) plus its
                  `const MapDesc map_<map>`: counts, pointers, ROM triangle
                  planes and cluster spheres (render.arm.c used to build those in
                  EWRAM at boot; same integer maths), and a 256-byte sprite remap
                  (world sprites are cooked into the reference map's palette; the
                  remap sends each sprite index to the nearest colour of this
                  map's palette; identity for the reference map)
  map_table.c/.h  map_table[], MAP_COUNT and the MAP_MAX_* sizes the engine's
                  EWRAM arrays are dimensioned by

Range checks: every map must fit Q8 positions in 16-bit words after the
cooker's per-map origin offset. A map whose cook clipped render triangles or
left collision vertices out of range is refused unless --allow-clip (then it is
reported in map_table.h).
"""
import argparse
import hashlib
import json
import math
import re
import sys
from pathlib import Path
from pvs_words import pack_rows
from sky_rows import pack as pack_sky
import mortar_glow

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
GEN = ROOT / 'build' / 'gen'
PACKAGES = ROOT / 'assets-local' / 'maps'

ARRAY = re.compile(r'^const (unsigned short|unsigned char|short|unsigned int) (\w+)\[(\d+)\] = \{(.*?)\};', re.S | re.M)
DEFINE = re.compile(r'^#define (\w+) (-?\d+)\s*$', re.M)


def read_cook(key):
    d = GEN / 'maps' / key
    src = (d / 'world_data.c').read_text()
    defs = {k: int(v) for k, v in DEFINE.findall((d / 'world_data.h').read_text())}
    arrays = {m.group(2): (m.group(1), int(m.group(3)), m.start(), m.end()) for m in ARRAY.finditer(src)}
    stats = json.loads((d / 'world_stats.json').read_text()) if (d / 'world_stats.json').is_file() else {}
    pal = [tuple(c) for c in json.loads((d / 'world_palette.json').read_text())]
    meta = json.loads((d / 'world_palette_meta.json').read_text()) if (d / 'world_palette_meta.json').is_file() else {}
    return dict(key=key, dir=d, src=src, defs=defs, arrays=arrays, stats=stats, pal=pal, meta=meta)


def numbers(cook, name):
    t, n, a, b = cook['arrays'][name]
    body = cook['src'][a:b]
    body = body[body.index('{') + 1:body.rindex('}')]
    body = re.sub(r'/\*.*?\*/', '', body, flags=re.S)
    vals = [int(x) for x in body.replace('\n', ' ').split(',') if x.strip()]
    assert len(vals) == n, (name, len(vals), n)
    return vals


def planes(verts, tris, n_planed):
    """render.arm.c's former boot-time plane build, bit for bit (C truncating division)."""
    out = []
    for i in range(n_planed):
        w = tris[i * 10:i * 10 + 3]
        a, b, c = (verts[w[0] * 3:w[0] * 3 + 3], verts[w[1] * 3:w[1] * 3 + 3], verts[w[2] * 3:w[2] * 3 + 3])
        e1 = [b[k] - a[k] for k in range(3)]
        e2 = [c[k] - a[k] for k in range(3)]
        nx = e1[1] * e2[2] - e1[2] * e2[1]
        ny = e1[2] * e2[0] - e1[0] * e2[2]
        nz = e1[0] * e2[1] - e1[1] * e2[0]
        while max(abs(nx), abs(ny), abs(nz)) > 16383:
            nx >>= 1; ny >>= 1; nz >>= 1
        ln = math.isqrt(nx * nx + ny * ny + nz * nz)
        if ln == 0:
            out.append((0, 0, 0, -1))
            continue
        tdiv = lambda p, q: abs(p) // q * (1 if p >= 0 else -1)
        nx, ny, nz = tdiv(nx * 16384, ln), tdiv(ny * 16384, ln), tdiv(nz * 16384, ln)
        out.append((nx, ny, nz, nx * a[0] + ny * a[1] + nz * a[2]))
    return out


def spheres(clusters, n):
    out = []
    for c in range(n):
        k = clusters[c * 8:c * 8 + 8]
        hx, hy, hz = [int((k[3 + j] - k[j]) / 2) for j in range(3)]
        out += [k[0] + hx, k[1] + hy, k[2] + hz, math.isqrt(hx * hx + hy * hy + hz * hz) + 8]
    return out


def sprite_remap(ref, ref_meta, pal, meta):
    """Reference-palette sprite index -> nearest colour of this palette (tools/cook_art.py metric)."""
    tex0_ref, tex0 = ref_meta.get('tex0', 32), meta.get('tex0', 32)
    remap = list(range(256))
    if pal != ref:
        for i in range(tex0_ref, 256):
            r, g, b = ref[i]
            best, bi = 1 << 30, tex0
            for j in range(tex0, 256):
                pr, pg, pb = pal[j]
                d = 2 * (pr - r) ** 2 + 4 * (pg - g) ** 2 + 3 * (pb - b) ** 2
                if d < best:
                    best, bi = d, j
            remap[i] = bi
    if ref_meta.get('protected_fx') or meta.get('protected_fx'):
        import fx_palette
        original=fx_palette.validate(ref,ref_meta);target=fx_palette.validate(pal,meta)
        destinations={tuple(key['rgb']):key['slot'] for key in target['keys']}
        for key in original['keys']:
            if tuple(key['rgb']) not in destinations:raise ValueError('Mounted source palette differs between maps')
            remap[key['slot']]=destinations[tuple(key['rgb'])]
    return remap


def c_array(ctype, name, vals, per=16):
    rows = [','.join(str(v) for v in vals[i:i + per]) for i in range(0, len(vals), per)]
    return 'static const %s %s[%d] = {\n%s\n};\n' % (ctype, name, len(vals), ',\n'.join(rows))


def display_name(key):
    try:
        name = json.loads((PACKAGES / key / 'map.json').read_text()).get('display') or key
    except (OSError, ValueError):
        name = key
    return {'beavercreek': 'Battle Creek', 'carousel': 'Derelict', 'putput': 'Chiron TL-34'}.get(key, name).upper()


GLOW_GAIN = (0.55, 1.0, 1.6)      # shield colour added per glow level (additive blend; the brightest texels saturate)


def glow_lut(pal, colour, tex0):
    """3 x 256: each palette index -> the nearest index of this palette to (colour + shield colour x gain)."""
    out = []
    for g in GLOW_GAIN:
        for i in range(256):
            r, gg, b = pal[i]
            want = (min(255, r + colour[0] * g), min(255, gg + colour[1] * g), min(255, b + colour[2] * g))
            best, bi = 1 << 30, i
            for j in range(tex0, 256):
                pr, pg, pb = pal[j]
                d = 2 * (pr - want[0]) ** 2 + 4 * (pg - want[1]) ** 2 + 3 * (pb - want[2]) ** 2
                if d < best:
                    best, bi = d, j
            out.append(bi)
    return out


def traversal(c, log):
    import cook_traversal
    n = lambda name: numbers(c, name)
    ns = c['stats'].get('nav_step', 2.5)
    return cook_traversal.cook(c['key'], n('nav_nodes'), n('nav_start'), n('nav_list'), n('world_spawns'), n('world_pickups'), c['stats'],
                               log=log, nav_edge=4.2 if ns == 2.5 else ns * 1.68)


def pack(keys, allow_clip=False, log=print):
    cooks = [read_cook(k) for k in keys]
    mortar_core=mortar_glow.load(ROOT/'assets-local/baked')
    for c in cooks:
        if c['defs'].get('WORLD_MATERIAL_BITS',8)!=10:
            raise ValueError('Legacy material packing: run tools/upgrade_world_materials.py '+c['key']+' or re-cook the world')
        c['trav'] = traversal(c, log)
        c['defs']['NAV_NODES'] = len(c['trav']['nodes']) // 3
    sfile = ROOT / 'assets-local' / 'traversal' / 'shield.json'
    shield = json.loads(sfile.read_text()) if sfile.is_file() else None
    ref = cooks[0]
    data_hash = hashlib.sha1()
    art_h = (GEN / 'art_data.h').read_text() if (GEN / 'art_data.h').is_file() else ''
    problems = []
    for c in cooks:
        s = c['stats']
        bad = s.get('clipped_render_tris', 0), s.get('collision_tris_dropped', s.get('collision_vertices_out_of_range', 0))
        if any(bad):
            msg = '%s: %d render tris and %d collision tris beyond the Q8 range dropped (offset %s)' % (c['key'], bad[0], bad[1], s.get('map_offset'))
            if not s.get('range_safe') and not allow_clip:
                raise SystemExit('pack_maps: ' + msg + '; widen the position format or pass --allow-clip')
            problems.append(msg)
        if c['pal'][16:32] != ref['pal'][16:32]:
            raise SystemExit('pack_maps: %s: team colour range 16..31 differs from %s' % (c['key'], ref['key']))
    sizes = dict(VERTS='WORLD_VERTS', TRIS='WORLD_TRIS', MATERIALS='WORLD_MATERIALS', TEX_EWRAM='WORLD_TEX_EWRAM',
                 CLUSTERS='WORLD_CLUSTERS', IMPOSTORS='WORLD_IMPOSTORS', COL_TRIS='COL_TRIS', NAV_NODES='NAV_NODES',
                 PICKUPS='WORLD_PICKUPS', SPAWNS='WORLD_SPAWNS', PVS_WORDS='PVS_WORDS')
    maxima = {k: max(c['defs'].get(v, 0) for c in cooks) for k, v in sizes.items()}
    report = []
    for c in cooks:
        key, d = c['key'], c['defs']
        out = ['// Generated by tools/pack_maps.py from build/gen/maps/%s (retail-derived: build/ only).' % key,
               '#include "map.h"', '#include "art_data.h"']
        src = c['src']
        pieces, last = [], 0
        for name, (t, n, a, b) in sorted(c['arrays'].items(), key=lambda kv: kv[1][2]):
            if name in ('world_sky', 'world_pvs', 'col_cell_start', 'col_cell_list', 'nav_nodes', 'nav_start', 'nav_list'):
                continue                       # re-emitted below (deduplicated / 32-bit / with traversal links)
            pieces.append('static ' + src[a:b].replace(' %s[' % name, ' %s_%s[' % (key, name), 1))
        out += pieces
        sky_codes='0'
        sky_pack=dict(codec='none',words=[],rows=None,raw_bytes=0,packed_bytes=0,unique_rows=0,round_trip=True)
        if d.get('WORLD_SKY'):
            sky_pack=pack_sky(numbers(c,'world_sky'),d['WORLD_SKY_W'],d['WORLD_SKY_H'])
            out.append(c_array('unsigned short',key+'_world_sky',sky_pack['words']))
            if sky_pack['rows'] is not None:
                sky_codes=key+'_sky_rows'
                out.append(c_array('unsigned short',sky_codes,sky_pack['rows']))
        elif 'world_sky' in c['arrays']:
            raise ValueError(key+': sky pixels present but WORLD_SKY disabled')
        verts, tris, clusters = numbers(c, 'world_verts'), numbers(c, 'world_tris'), numbers(c, 'world_clusters')
        pl = planes(verts, tris, d['WORLD_PLANED_TRIS'])
        out.append('static const MapPlane %s_planes[%d] = {\n%s\n};' % (key, max(1, len(pl)), ',\n'.join('{%d,%d,%d,0,%d}' % p for p in pl) or '{0}'))
        out.append(c_array('int', key + '_spheres', spheres(clusters, d['WORLD_CLUSTERS'])))
        # PVS: cell -> index of a unique row (open terrain repeats rows heavily)
        pw = d['PVS_WORDS']
        raw = numbers(c, 'world_pvs')
        rows, index = {}, []
        for i in range(0, len(raw), pw):
            index.append(rows.setdefault(tuple(raw[i:i + pw]), len(rows)))
        assert len(rows) < 0xFFFF
        pvs_pack=pack_rows(rows)
        out.append(c_array('unsigned int', key + '_pvs_rows', pvs_pack['words']))
        pvs_codes='0'
        if pvs_pack['codes'] is not None:
            pvs_codes=key+'_pvs_codes'
            out.append(c_array('unsigned short',pvs_codes,pvs_pack['codes']))
        out.append(c_array('unsigned short', key + '_pvs_index', index))
        starts, original = numbers(c, 'col_cell_start'), numbers(c, 'col_cell_list')
        dictionary, offsets, records = {}, [], []
        for cell in range(len(starts) - 1):
            row = tuple(original[starts[cell]:starts[cell + 1]])
            if row not in dictionary:
                dictionary[row] = len(records)
                records += [len(row), *row]
            offsets.append(dictionary[row])
        # Prove every ordered candidate list is unchanged, including empty
        # cells and boundary cells. No geometry or collision order is pruned.
        for cell, at in enumerate(offsets):
            if records[at + 1:at + 1 + records[at]] != original[starts[cell]:starts[cell + 1]]:
                raise ValueError('%s: collision dictionary round trip failed at cell %d' % (key, cell))
        out.append(c_array('unsigned int', key + '_cell_start', offsets))
        out.append(c_array('unsigned short', key + '_col_cell_list', records))
        old_cell_bytes = len(starts) * (4 if c['arrays']['col_cell_start'][0] == 'unsigned int' else 2) + len(original) * 2
        new_cell_bytes = len(offsets) * 4 + len(records) * 2
        # nav edge costs, as game.c computed them at match start
        tr = c['trav']
        nn, ns, nl, nk = tr['nodes'], tr['start'], tr['list'], tr['kinds']
        ecost = [0] * len(nl)
        for u in range(len(nn) // 3):
            for k in range(ns[u], ns[u + 1]):
                v = nl[k]
                dx, dy, dz = nn[v * 3] - nn[u * 3], nn[v * 3 + 1] - nn[u * 3 + 1], nn[v * 3 + 2] - nn[u * 3 + 2]
                if nk[k] == 1:                 # teleport: the trip itself is free
                    ecost[k] = 2
                elif nk[k] == 2:               # ladder lift: the climb (2 units/s) plus the step off
                    ecost[k] = min(255, ((abs(dy) * 3 // 2 + math.isqrt(dx * dx + dz * dz)) >> 4) + 2)
                else:
                    ecost[k] = min(255, (math.isqrt(dx * dx + dz * dz) >> 4) + 1 + (4 if nk[k] >= 3 else 0))
        out.append(c_array('short', key + '_nav_nodes', nn))
        out.append(c_array('unsigned short', key + '_nav_start', ns))
        out.append(c_array('unsigned short', key + '_nav_list', nl or [0]))
        out.append(c_array('unsigned char', key + '_nav_kind', nk or [0]))
        out.append(c_array('unsigned char', key + '_nav_ecost', ecost or [0]))
        out.append(c_array('short', key + '_tp', tr['tp'] or [0]))
        out.append(c_array('short', key + '_ladders', tr['ladders'] or [0]))
        out.append(c_array('short', key + '_glow', tr['glow'] or [0]))
        out.append(c_array('unsigned char', key + '_glow_lut', glow_lut(c['pal'], shield['colour'], c['meta'].get('tex0', 32))
                           if shield and tr['glow'] else [0]))
        core_lut=mortar_glow.lut(c['pal'],mortar_core['colours'])
        out.append(c_array('unsigned char',key+'_mortar_glow_lut',core_lut))
        (GEN / 'maps' / key / 'reach.json').write_text(json.dumps(tr['report'], indent=1))
        remap = sprite_remap(ref['pal'], ref['meta'], c['pal'], c['meta'])
        out.append(c_array('unsigned char', key + '_spr_remap', remap))
        out.append('static const char %s_name[] = "%s";' % (key, display_name(key)))

        def p(name):
            return '%s_%s' % (key, name) if name in c['arrays'] else '0'
        preview = 'map_preview_' + key
        fields = [
            ('name', key + '_name'), ('key', '"%s"' % key),
            ('palette', p('world_palette')), ('colormap', p('world_colormap')),
            ('sky', p('world_sky') if d.get('WORLD_SKY') else '0'), ('sky_w', d.get('WORLD_SKY_W', 0)),
            ('sky_h', d.get('WORLD_SKY_H', 0)), ('sky_horizon', d.get('WORLD_SKY_HORIZON', 0)),
            ('texels', p('world_texels')), ('tex_rom', p('world_tex_rom')), ('tex_info', p('world_tex_info')),
            ('n_tex_ewram', d['WORLD_TEX_EWRAM']),
            ('water_frames', p('world_water_frames')), ('n_water_frames', d.get('WORLD_WATER_FRAMES', 0)),
            ('water_mat', d.get('WORLD_WATER_MAT', 0)), ('water_rate', d.get('WORLD_WATER_RATE', 0)),
            ('water_solid', d.get('WORLD_WATER_SOLID', 256)),
            ('materials', p('world_materials')), ('n_materials', d['WORLD_MATERIALS']),
            ('verts', p('world_verts')), ('n_verts', d['WORLD_VERTS']),
            ('tris', p('world_tris')), ('n_tris', d['WORLD_TRIS']), ('n_planed_tris', d['WORLD_PLANED_TRIS']),
            ('planes', key + '_planes'), ('spheres', key + '_spheres'),
            ('clusters', p('world_clusters')), ('cluster_imp', p('world_cluster_imp')), ('n_clusters', d['WORLD_CLUSTERS']),
            ('impostors', p('world_impostors')), ('imp_sheet', p('world_imp_sheet')), ('imp_rows', p('world_imp_rows')),
            ('n_impostors', d.get('WORLD_IMPOSTORS', 0)), ('imp_w', d.get('WORLD_IMP_W', 32)), ('imp_h', d.get('WORLD_IMP_H', 48)),
            ('imp_sheet_w', d.get('WORLD_IMP_SHEET_W', 32)),
            ('cverts', p('col_verts')), ('n_col_verts', d['COL_VERTS']),
            ('ctris', p('col_tris')), ('n_col_tris', d['COL_TRIS']),
            ('pvs', key + '_pvs_rows'), ('pvs_codes',pvs_codes), ('pvs_index', key + '_pvs_index'), ('pvs_x0', d['PVS_X0']), ('pvs_z0', d['PVS_Z0']), ('pvs_w', d['PVS_W']),
            ('pvs_h', d['PVS_H']), ('pvs_words', d['PVS_WORDS']),
            ('pvs_shift', 8 + {1: 0, 2: 1, 4: 2}[int(c['stats'].get('pvs_cell', 1))]),
            ('col_x0', d['COL_GRID_X0']), ('col_z0', d['COL_GRID_Z0']), ('col_w', d['COL_GRID_W']), ('col_h', d['COL_GRID_H']),
            ('cell_start', key + '_cell_start'), ('cell_top', p('col_cell_top')), ('cell_list', p('col_cell_list')),
            ('n_col_cell_list', len(records)),
            ('spawns', p('world_spawns')), ('n_spawns', d['WORLD_SPAWNS']),
            ('pickups', p('world_pickups')), ('n_pickups', d['WORLD_PICKUPS']),
            ('nav_xyz', key + '_nav_nodes'), ('nav_first', key + '_nav_start'), ('nav_edges', key + '_nav_list'),
            ('n_nav_nodes', len(nn) // 3), ('n_nav_edges', len(nl)),
            ('nav_ecost', key + '_nav_ecost'),
            ('spr_remap', key + '_spr_remap'),
            ('preview', preview if re.search(r'\b%s\[' % preview, art_h) else '0'),
            ('nav_kind', key + '_nav_kind'),
            ('tp', key + '_tp'), ('n_tp', len(tr['tp']) // 5), ('ladders', key + '_ladders'), ('n_ladders', len(tr['ladders']) // 12),
            ('glow', key + '_glow'), ('n_glow', len(tr['glow']) // 15), ('glow_lut', key + '_glow_lut'),
            ('sky_rows', sky_codes),
            ('mortar_glow_lut',key+'_mortar_glow_lut'),
        ]
        out.append('const MapDesc map_%s = {\n%s\n};' % (key, ',\n'.join('    .%s = %s' % (f, v) for f, v in fields)))
        text = '\n'.join(out) + '\n'
        data_hash.update(text.encode())
        (GEN / ('map_%s.c' % key)).write_text(text)
        rom = sum({'unsigned char': 1, 'short': 2, 'unsigned short': 2, 'unsigned int': 4}[t] * n for t, n, _, _ in c['arrays'].values())
        rom += 12 * len(pl) + 16 * d['WORLD_CLUSTERS'] + 256 + len(ecost) - 4 * len(raw) + 4 * pw * len(rows) + 2 * len(index)
        rom += 2 * len(nn) + 2 * len(ns) + 3 * len(nl) - 2 * (len(numbers(c, 'nav_nodes')) + len(numbers(c, 'nav_start')) + len(numbers(c, 'nav_list')))
        rom += 2 * (len(tr['tp']) + len(tr['ladders']) + len(tr['glow'])) + (768 if tr['glow'] else 1)
        rom += new_cell_bytes - old_cell_bytes
        rom += pvs_pack['packed_bytes'] - pvs_pack['raw_bytes'] + 4
        rom += sky_pack['packed_bytes'] - sky_pack['raw_bytes'] + 4
        rom += len(core_lut) + 4
        report.append(dict(map=key, name=display_name(key), rom_bytes=rom, verts=d['WORLD_VERTS'], tris=d['WORLD_TRIS'],
                           clusters=d['WORLD_CLUSTERS'], col_tris=d['COL_TRIS'], nav=d['NAV_NODES'], textures_ewram=d['WORLD_TEX_EWRAM'],
                           sky=bool(d.get('WORLD_SKY')), pvs_rows=len(rows), pvs_cells=len(index), remap_changed=sum(1 for i, v in enumerate(remap) if v != i),
                           preview=preview in art_h, offset=c['stats'].get('map_offset'),
                           collision_cells=len(offsets), collision_unique_lists=len(dictionary),
                           collision_original_bytes=old_cell_bytes, collision_packed_bytes=new_cell_bytes,
                           collision_round_trip=True,pvs_codec=pvs_pack['codec'],
                           pvs_original_bytes=pvs_pack['raw_bytes'],pvs_packed_bytes=pvs_pack['packed_bytes'],
                           pvs_round_trip=pvs_pack['round_trip'],sky_codec=sky_pack['codec'],
                           sky_original_bytes=sky_pack['raw_bytes'],sky_packed_bytes=sky_pack['packed_bytes'],
                           sky_unique_rows=sky_pack['unique_rows'],sky_round_trip=sky_pack['round_trip'],
                           mortar_glow_bytes=len(core_lut),mortar_glow_classes=mortar_glow.CLASSES,
                           mortar_glow_source_sha256=mortar_core['proof']['source']['png_sha256'],
                           mortar_glow_indices_sha256=mortar_core['proof']['indices_sha256']))
    h = ['#pragma once', '// Generated by tools/pack_maps.py: maps in this ROM and the largest per-map counts.',
         '#define MAP_COUNT %d' % len(cooks)]
    h += ['#define MAP_MAX_%s %d' % (k, max(1, v)) for k, v in maxima.items()]
    h += ['// range: ' + m for m in problems]
    (GEN / 'map_table.h').write_text('\n'.join(h) + '\n')
    t = ['// Generated by tools/pack_maps.py.', '#include "map.h"']
    t += ['extern const MapDesc map_%s;' % c['key'] for c in cooks]
    t.append('const MapDesc *const map_table[MAP_COUNT] = { %s };' % ', '.join('&map_' + c['key'] for c in cooks))
    # Teleporter shield maps (tools/bake/bake_teleporter.py), shared by every map: 64x64 intensity.
    tdir = ROOT / 'assets-local' / 'traversal'
    for nm in ('static', 'plasma'):
        f = tdir / ('shield_%s.png' % nm)
        if f.is_file():
            from PIL import Image
            vals = list(Image.open(f).convert('L').resize((64, 64)).tobytes())
        else:
            vals = [0] * 4096
        t.append('const unsigned char glow_%s[4096] = {%s};' % (nm, ','.join(str(v) for v in vals)))
    # Hash of every packed map's tables, for net.c's build hash: hashing ~8 MB of
    # sim data on the console froze the menu for seconds when the lobby opened.
    t.append('const unsigned int map_data_hash = 0x%08xu;' % int.from_bytes(data_hash.digest()[:4], 'little'))
    (GEN / 'map_table.c').write_text('\n'.join(t) + '\n')
    (GEN / 'map_pack.json').write_text(json.dumps(dict(maps=report, maxima=maxima, range_problems=problems), indent=2))
    for r in report:
        log('%-14s %8d B ROM  %5d verts %5d tris %4d clusters %4d col %3d nav  remap %3d  preview %s' % (
            r['map'], r['rom_bytes'], r['verts'], r['tris'], r['clusters'], r['col_tris'], r['nav'], r['remap_changed'], r['preview']))
    log('maxima: %s' % maxima)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('maps', nargs='+')
    ap.add_argument('--allow-clip', action='store_true', help='pack maps whose cook clipped geometry (reported in map_table.h)')
    a = ap.parse_args(argv)
    pack(a.maps, a.allow_clip)
    return 0


if __name__ == '__main__':
    sys.exit(main())
