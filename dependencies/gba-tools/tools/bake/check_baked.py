"""Verify assets-local/baked/ against the art/SPEC.md file contract.

Checks every present file for exact size, no partial alpha, colour limits
(shared palettes where the spec says so), the three exact team keys on the
soldier sheet, the font's 2-colour rule, the menu animation's shared palette
and the hud.json element names. Missing files are reported as SKIP (the
engine's cooker falls back to art/). Exits 1 on any FAIL.

Run:  python -B tools/bake/check_baked.py
"""
import json
import hashlib
import os
import sys
from pathlib import Path

from PIL import Image

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from common import OUT, WEAPONS  # noqa: E402

ROOT = HERE.parents[1]
FILES = [
    ('menu/title_bg.png', (240, 160), 200),
    ('menu/menu_bg.png', (240, 160), 64),
    ('menu/font8.png', (128, 48), 1),
    ('menu/map_battle_creek.png', (96, 64), 64),
    ('hud/hud.png', (128, 112), 15),
    ('hud/font_small.png', None, 1),
    ('sprites/soldier_seated.png', (768, 768), 96),
    ('sprites/pickups.png', (384, 24), 288),
    ('sprites/powerups.png', (64, 16), 24),
    ('sprites/effects.png', (128, 64), 32),
    ('sprites/effects2.png', (128, 48), 32),
    ('sprites/vehicle_fx.png', (128, 64), 32),
    ('sprites/streaks.png', (352, 8), 32),
    ('sprites/powerfx.png', (256, 144), 32),
    ('sprites/flame.png', None, 32),
    ('sprites/impacts.png', (256, 288), 32),
    ('sprites/supercombine.png', (256, 48), 32),
    ('sprites/decals.png', (256, 112), 32),
]
# Viewmodels: full 240x160 screen at the game's FP framing (engine cuts 32x32 cells).
for _asset, _ in WEAPONS:
    FILES.append(('weapons/%s.png' % _asset, (240, 160), 15))
    FILES.append(('weapons/%s_fire.png' % _asset, (240, 160), 15))
    FILES.append(('sprites/soldier_%s.png' % _asset, (768, 3072), 96))
FILES.append(('weapons/plasma_pistol_charge.png', (240, 160), 15))
TEAM_KEYS = {(255, 0, 255), (192, 0, 192), (128, 0, 128)}


def colours(path):
    im = Image.open(path).convert('RGBA')
    partial = 0
    cols = set()
    for p in im.getdata():
        if p[3] == 0:
            continue
        if p[3] != 255:
            partial += 1
        cols.add(p[:3])
    return im, cols, partial


def main():
    rows = []
    fails = 0

    def row(name, ok, note=''):
        nonlocal fails
        rows.append(('PASS' if ok is True else 'SKIP' if ok is None else 'FAIL', name, note))
        if ok is False:
            fails += 1

    if os.environ.get('HCE_GBA_REQUIRE_BAKED') == '1':
        sys.path.insert(0,str(ROOT/'tools'))
        import viewmodel_color_contract
        for weapon in ('plasma_pistol','needler'):
            try:
                viewmodel_color_contract.validate(OUT,weapon)
                row(weapon+' source material color proof',True)
            except (OSError,ValueError,KeyError,TypeError) as error:
                row(weapon+' source material color proof',False,str(error))
        import needler_color_contract
        try:
            needler_color_contract.validate(OUT)
            row('Needler original ARGB and projectile glow',True)
        except (OSError,ValueError,KeyError,TypeError) as error:
            row('Needler original ARGB and projectile glow',False,str(error))
        import needler_world_contract
        try:
            needler_world_contract.load(OUT)
            row('Needler source-visible world blade emission',True)
        except (OSError,ValueError,KeyError,TypeError) as error:
            row('Needler source-visible world blade emission',False,str(error))
        import plasma_rifle_flash_contract
        try:
            plasma_rifle_flash_contract.validate(OUT)
            row('plasma_rifle original registered flash',True)
        except (OSError,ValueError,KeyError,TypeError) as error:
            row('plasma_rifle original registered flash',False,str(error))
        import world_pistol_flash_contract
        try:
            world_pistol_flash_contract.validate(OUT)
            row('world pistol original source layers',True)
        except (OSError,ValueError,KeyError,TypeError) as error:
            row('world pistol original source layers',False,str(error))

    mounted = OUT / 'sprites/vehicle_fx.png'
    if mounted.is_file():
        try:
            meta = json.loads((OUT / 'sprites/vehicle_fx.json').read_text())
            receipt = meta['core_reduction']
            assert receipt['revision'] == 'source-additive-core-reduction-v1'
            assert meta['png_sha256'] == hashlib.sha256(mounted.read_bytes()).hexdigest()
            image = Image.open(mounted).convert('RGBA')
            assert receipt['cells'] == [2,3,4,5]
            for cell,frame in zip(receipt['cells'],receipt['frames']):
                crop = image.crop((cell%8*16,cell//8*16,cell%8*16+16,cell//8*16+16))
                assert hashlib.sha256(crop.getchannel('A').tobytes()).hexdigest() == frame['alpha_sha256']
            for item in receipt['unchanged_cells']:
                cell = item['cell'];crop = image.crop((cell%8*16,cell//8*16,cell%8*16+16,cell//8*16+16))
                assert hashlib.sha256(crop.tobytes()).hexdigest() == item['rgba_sha256']
            row('sprites/vehicle_fx.json', True, 'source additive core alpha and all other cells exact')
        except (OSError,KeyError,ValueError,AssertionError) as error:
            row('sprites/vehicle_fx.json', False, 'stale/mismatched source core receipt: '+str(error))
    core = OUT / 'sprites/mortar_core.png'
    if mounted.is_file() or core.is_file():
        try:
            meta = json.loads((OUT / 'sprites/mortar_core.json').read_text())
            assert meta['schema'] == 'hce-gba-source-mortar-additive-v1'
            assert meta['png_sha256'] == hashlib.sha256(core.read_bytes()).hexdigest()
            image = Image.open(core)
            assert image.mode == 'RGB' and image.size == (64,16) and len(meta['frames']) == 4
            assert meta['framebuffer_blend'] == 3 and meta['gamma_exposure_or_recolour'] is False
            for frame,item in enumerate(meta['frames']):
                assert hashlib.sha256(image.crop((frame*16,0,frame*16+16,16)).tobytes()).hexdigest() == item['reduced_rgb_sha256']
            row('sprites/mortar_core.json', True, 'all four fullprecision source additive RGB frames exact')
        except (OSError,KeyError,ValueError,AssertionError) as error:
            row('sprites/mortar_core.json', False, 'stale/missing source additive core: '+str(error))

    for rel, size, limit in FILES:
        p = OUT / rel
        if not p.is_file():
            row(rel, None, 'not baked (falls back to art/)')
            continue
        im, cols, partial = colours(p)
        problems = []
        # a viewmodel with a meter band map keeps 4 palette entries for the engine's fill bands
        meter = OUT / rel.replace('.png', '_meter.png') if rel.startswith('weapons/') else None
        if meter and meter.is_file():
            limit = 11
            mim = Image.open(meter).convert('RGBA')
            bad = [q for q in mim.getdata() if q[3] and (q[0] < 1 or q[0] > 4 or q[1] or q[2])]
            if mim.size != size:
                problems.append('meter map size %s' % (mim.size,))
            if bad:
                problems.append('%d meter pixels outside band 1..4' % len(bad))
            if not any(q[3] for q in mim.getdata()):
                problems.append('meter map empty')
        if size is not None and im.size != size:
            problems.append('size %dx%d != %dx%d' % (im.size + size))
        if rel == 'hud/font_small.png':
            fj = OUT / 'hud/font_small.json'
            if im.size[1] != 6:
                problems.append('cell height %d != 6' % im.size[1])
            if cols and cols != {(255, 255, 255)}:
                problems.append('font must be pure white')
            if not fj.is_file():
                problems.append('font_small.json missing')
            else:
                g = json.loads(fj.read_text()).get('glyphs', {})
                need = set('ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789' + ".,:!?-'/()+%[]_")
                missing = sorted(need - set(g))
                if missing:
                    problems.append('glyphs missing: %s' % ''.join(missing))
                if any(v['x'] + v['w'] > im.size[0] for k, v in g.items() if v['w']):
                    problems.append('glyph rect outside image')
        if partial:
            problems.append('%d partial-alpha pixels' % partial)
        if len(cols) > limit:
            problems.append('%d colours > %d' % (len(cols), limit))
        if rel == 'menu/font8.png' and cols and cols != {(255, 255, 255)}:
            problems.append('font must be pure white: %s' % sorted(cols)[:3])
        if rel.startswith('sprites/soldier_') and not TEAM_KEYS <= cols:
            problems.append('missing team keys %s' % sorted(TEAM_KEYS - cols))
        row(rel, not problems, '; '.join(problems) or '%d colours' % len(cols))

    # idle + fire share one palette
    for asset, _ in WEAPONS:
        a, b = OUT / ('weapons/%s.png' % asset), OUT / ('weapons/%s_fire.png' % asset)
        if a.is_file() and b.is_file():
            union = colours(a)[1] | colours(b)[1]
            c = OUT / ('weapons/%s_charge.png' % asset)
            if c.is_file():
                union |= colours(c)[1]
            row('weapons/%s (+fire%s palette)' % (asset, '/charge' if c.is_file() else ''), len(union) <= 15, '%d shared colours' % len(union))
        receipt=OUT/'weapons'/(asset+'_source.json')
        if receipt.is_file():
            metadata=json.loads(receipt.read_text());issues=[]
            if not metadata.get('armor_mask_exact') or not metadata.get('source_armor_masks_sha256'):
                issues.append('source armor-mask audit missing')
            for file,digest in metadata.get('source_armor_masks_sha256',{}).items():
                with Image.open(OUT/'weapons'/file) as image:
                    mask=bytes(bool(p[3] and p[:3] in TEAM_KEYS) for p in image.convert('RGBA').getdata())
                if hashlib.sha256(mask).hexdigest()!=digest:issues.append(file+' source armor mask differs')
            for file,digest in metadata.get('outputs_sha256',{}).items():
                if hashlib.sha256((OUT/'weapons'/file).read_bytes()).hexdigest()!=digest:issues.append(file+' output differs')
            row('weapons/'+asset+' source armor masks',not issues,'; '.join(issues) or 'exact source coverage')

    # menu animation: up to 16 frames, one palette <= 200
    frames = sorted(OUT.glob('menu/main_anim_*.png'))
    if frames:
        union = set()
        problems = []
        if len(frames) > 16:
            problems.append('%d frames > 16' % len(frames))
        for f in frames:
            im, cols, partial = colours(f)
            union |= cols
            if im.size != (240, 160):
                problems.append('%s size %s' % (f.name, im.size))
            if partial or any(p[3] == 0 for p in im.getdata()):
                problems.append('%s not fully opaque' % f.name)
        if len(union) > 200:
            problems.append('%d colours > 200 across frames' % len(union))
        row('menu/main_anim_*.png', not problems, '; '.join(problems) or '%d frames, %d shared colours' % (len(frames), len(union)))
        lay = OUT / 'menu/layout.json'
        if lay.is_file():
            d = json.loads(lay.read_text())
            ok = all(k in d for k in ('title', 'items', 'colors'))
            row('menu/layout.json', ok, 'keys: ' + ', '.join(sorted(d)))
        else:
            row('menu/layout.json', None, 'not written')
    else:
        row('menu/main_anim_*.png', None, 'not baked')

    # sky panorama: 616x120, opaque, <= 40 colours, seamless wrap, json keys
    skyp = OUT / 'sky/beavercreek_sky.png'
    if skyp.is_file():
        im, cols, partial = colours(skyp)
        problems = []
        if im.size != (616, 120):
            problems.append('size %s != 616x120' % (im.size,))
        if partial or any(p[3] == 0 for p in im.getdata()):
            problems.append('not fully opaque')
        if len(cols) > 40:
            problems.append('%d colours > 40' % len(cols))
        if im.size == (616, 120):
            px = im.load()
            # wrap seam: every row's 615->0 step must be within the row's median neighbour step + 12
            bad = []
            for y in range(120):
                diffs = sorted(sum(abs(px[c, y][i] - px[c + 1, y][i]) for i in range(3)) for c in range(615))
                wrap = sum(abs(px[0, y][i] - px[615, y][i]) for i in range(3))
                if wrap > diffs[len(diffs) // 2] + 12:
                    bad.append((y, wrap, diffs[len(diffs) // 2]))
            if bad:
                problems.append('seam rows (row, wrap, median): %s' % bad[:8])
        row('sky/beavercreek_sky.png', not problems, '; '.join(problems) or '%d colours, seamless' % len(cols))
        skyj = OUT / 'sky/beavercreek_sky.json'
        if skyj.is_file():
            d = json.loads(skyj.read_text())
            need = ('width', 'height', 'horizon_row', 'px_per_degree', 'colors')
            ok = all(k in d for k in need) and d.get('horizon_row') == 80 and d.get('width') == 616
            row('sky/beavercreek_sky.json', ok, 'keys: ' + ', '.join(sorted(d)))
        else:
            row('sky/beavercreek_sky.json', False, 'sky baked without json')
    else:
        row('sky/beavercreek_sky.png', None, 'not baked')

    # world material package: 65 textures (pot, <= 64), materials.json, vertex light
    wj = OUT / 'world/materials.json'
    if wj.is_file():
        d = json.loads(wj.read_text())
        mats = d.get('materials', [])
        problems = []
        if len(mats) != 65:
            problems.append('%d materials != 65' % len(mats))
        for m in mats:
            p = OUT / 'world' / m['texture']
            if not p.is_file():
                problems.append('missing ' + m['texture'])
                continue
            im, cols, partial = colours(p)
            w, h = im.size
            if w > 64 or h > 64 or (w & (w - 1)) or (h & (h - 1)):
                problems.append('%s size %dx%d not power-of-two <= 64' % (m['texture'], w, h))
            if partial:
                problems.append('%s partial alpha' % m['texture'])
            if not m.get('alpha_test') and any(px[3] == 0 for px in im.getdata()):
                problems.append('%s transparent texels without alpha_test' % m['texture'])
            for k in ('emissive', 'water', 'alpha_test', 'two_sided', 'no_draw', 'uv_scale', 'shader'):
                if k not in m:
                    problems.append('%s missing key %s' % (m['texture'], k))
                    break
        if len(problems) > 6:
            problems = problems[:6] + ['...']
        s = d.get('summary', {})
        row('world/materials.json + mat_NN.png', not problems,
            '; '.join(problems) or '%d materials, %d emissive, %d water, %d alpha-tested' % (len(mats), s.get('emissive', 0), s.get('water', 0), s.get('alpha_test', 0)))
        vl = OUT / 'world/vertex_light.bin'
        vj = OUT / 'world/vertex_light.json'
        if vl.is_file() and vj.is_file():
            r = json.loads(vj.read_text())
            n = r.get('vertices', 0)
            ok = vl.stat().st_size == n * 3 and n > 0
            vp = OUT / 'world/vertex_light_positions.bin'
            if vp.is_file() and vp.stat().st_size != n * 12:
                ok = False
            row('world/vertex_light.bin', ok, '%d vertices (%d bytes)' % (n, vl.stat().st_size))
        else:
            row('world/vertex_light.bin', False, 'missing bin or json')
    else:
        row('world/materials.json', None, 'not baked')
    pg = OUT / 'sprites/powerups_glow.png'
    if pg.is_file():
        im, cols, partial = colours(pg)
        problems = []
        if im.size != (192, 24):
            problems.append('size %s != 192x24' % (im.size,))
        if partial:
            problems.append('%d partial-alpha pixels' % partial)
        if len(cols) > 32:
            problems.append('%d colours > 32' % len(cols))
        row('sprites/powerups_glow.png', not problems, '; '.join(problems) or '%d colours' % len(cols))
    else:
        row('sprites/powerups_glow.png', None, 'not baked')

    # effect sheets' json cell maps must lie inside their sheets; tuning json completeness
    for rel in ('sprites/impacts.json', 'sprites/supercombine.json', 'sprites/decals.json'):
        jp = OUT / rel
        if not jp.is_file():
            continue
        d = json.loads(jp.read_text())
        png = OUT / rel.replace('.json', '.png')
        problems = []
        if not png.is_file():
            problems.append('sheet missing')
        else:
            w, h = Image.open(png).size
            for name, r in d.get('cells', {}).items():
                if r['x'] + r['w'] > w or r['y'] + r['h'] > h:
                    problems.append('cell %s outside sheet' % name)
                    break
        if 'cells' not in d or ('sequences' not in d and 'decals' not in d):
            problems.append('missing cells/sequences')
        row(rel, not problems, '; '.join(problems) or '%d cells' % len(d.get('cells', {})))
    tj = OUT / 'weapons/tuning.json'
    if tj.is_file():
        d = json.loads(tj.read_text())
        weps = d.get('weapons', d)
        names = [a for a, _ in WEAPONS]
        missing = [n for n in names if n not in weps]
        row('weapons/tuning.json', not missing, 'missing %s' % missing if missing else '%d weapons, key_numbers %s' % (len(names), 'yes' if 'key_numbers' in d else 'no'))

    # powerup fx json + HUD shield colours
    pj = OUT / 'sprites/powerfx.json'
    if pj.is_file():
        d = json.loads(pj.read_text())
        cells = d.get('cells', {})
        ok = all(k in d for k in ('cells', 'overlay', 'camo', 'sounds')) and len(cells) >= 24
        row('sprites/powerfx.json', ok, '%d cells, camo tint %s' % (len(cells), d.get('camo', {}).get('tint')))
    scj = OUT / 'hud/shield_colors.json'
    if scj.is_file():
        d = json.loads(scj.read_text())
        ok = all(k in d for k in ('normal', 'flash', 'overcharge', 'value_scale')) and len(d['overcharge'].get('layers', [])) >= 2
        row('hud/shield_colors.json', ok, 'overcharge layers %s' % d.get('overcharge', {}).get('layers'))

    # streak descriptions + animated water frames
    stj = OUT / 'sprites/streaks.json'
    if stj.is_file():
        d = json.loads(stj.read_text())
        ok = 'streaks' in d and all(all(k in v for k in ('col', 'head', 'tail', 'length', 'width')) for v in d['streaks'].values())
        row('sprites/streaks.json', ok, '%d streak types' % len(d.get('streaks', {})))
    wj = OUT / 'world/materials.json'
    if wj.is_file():
        mats = json.loads(wj.read_text())
        mats = mats['materials'] if isinstance(mats, dict) else mats
        water = [m for m in mats if m.get('water')]
        problems = []
        for m in water:
            for f in m.get('frames', []):
                fp = OUT / 'world' / f
                if not fp.is_file():
                    problems.append('missing ' + f)
                    continue
                im, cols, partial = colours(fp)
                if partial or len(cols) > 16:
                    problems.append('%s %d colours / %d partial' % (f, len(cols), partial))
            if 'water_rgb' not in m:
                problems.append('no water_rgb')
        if water:
            row('world water frames', not problems, '; '.join(problems) or '%d water material(s), %d frames' % (len(water), sum(len(m.get('frames', [])) for m in water)))

    # first-person layers: flash / glow layers (<= 8 colours, 240x160), melee frames (<= 15 incl. keys)
    flj = OUT / 'weapons/flash_layers.json'
    if flj.is_file():
        d = json.loads(flj.read_text())
        problems = []
        n = 0
        for wname, e in d.items():
            files = [e.get('flash')] + list(e.get('variants', [])) + [e.get('glow'), e.get('charge_glow')]
            for f in files:
                if not f:
                    continue
                fp = OUT / 'weapons' / f
                if not fp.is_file():
                    problems.append('missing ' + f)
                    continue
                im, cols, partial = colours(fp)
                n += 1
                if im.size != (240, 160) or partial or len(cols) > 8:
                    problems.append('%s %s %d colours %d partial' % (f, im.size, len(cols), partial))
        row('weapons/flash_layers.json', not problems, '; '.join(problems[:4]) or '%d layers for %d weapons' % (n, len(d)))
    mj = OUT / 'weapons/melee.json'
    if mj.is_file():
        d = json.loads(mj.read_text()).get('weapons', {})
        problems = []
        for wname, e in d.items():
            union = set()
            if not e.get('armor_mask_exact') or set(e.get('source_armor_masks_sha256',{}))!=set(e.get('files',[])):
                problems.append(wname+' source melee armor-mask receipt missing')
            for f in e.get('files', []):
                fp = OUT / 'weapons' / f
                if not fp.is_file():
                    problems.append('missing ' + f)
                    continue
                im, cols, partial = colours(fp)
                mask=bytes(bool(p[3] and p[:3] in TEAM_KEYS) for p in im.convert('RGBA').getdata())
                if hashlib.sha256(mask).hexdigest()!=e.get('source_armor_masks_sha256',{}).get(f):
                    problems.append(f+' source armor mask differs')
                union |= cols
                if im.size != (240, 160) or partial:
                    problems.append('%s size/alpha' % f)
            if len(union) > 15:
                problems.append('%s %d colours' % (wname, len(union)))
        row('weapons/melee.json', not problems, '; '.join(problems[:4]) or '%d weapons x 4 frames' % len(d))
    fj = OUT / 'sprites/flame.json'
    if fj.is_file():
        d = json.loads(fj.read_text())
        png = OUT / 'sprites/flame.png'
        ok = png.is_file() and 'cells' in d and 'sequences' in d and 'decals' in d
        if ok:
            w, h = Image.open(png).size
            ok = all(r['x'] + r['w'] <= w and r['y'] + r['h'] <= h for r in d['cells'].values())
        row('sprites/flame.json', ok, '%d cells' % len(d.get('cells', {})))
    if (OUT / 'sprites/flame_source.json').is_file():
        sys.path.insert(0, str(HERE.parent))
        import flame_source
        try:
            packed, source = flame_source.load(OUT)
            ok = True; detail = '%d original PC frames; %d packed bytes' % (source['runtime_frames'], len(packed))
        except (ValueError, KeyError, OSError) as exc:
            ok = False; detail = str(exc)
        row('sprites/flame_source.json', ok, detail)

    # needler magazine states share one palette with the plain needler files
    nj = OUT / 'weapons/needler_ammo.json'
    if nj.is_file():
        d = json.loads(nj.read_text())
        problems = []
        union = set()
        count = 0
        for n in range(d.get('frames', 21)):
            for suffix in ('', '_fire'):
                p = OUT / ('weapons/needler%s_%d.png' % (suffix, n))
                if not p.is_file():
                    problems.append('missing needler%s_%d.png' % (suffix, n))
                    continue
                im, cols, partial = colours(p)
                union |= cols
                count += 1
                if im.size != (240, 160) or partial:
                    problems.append('%s size/alpha' % p.name)
        for base in ('needler.png', 'needler_fire.png'):
            if (OUT / 'weapons' / base).is_file():
                union |= colours(OUT / 'weapons' / base)[1]
        if len(union) > 15:
            problems.append('%d colours > 15 across magazine states' % len(union))
        if 'depletion' not in d or 'state_for_rounds' not in d:
            problems.append('json missing depletion/state_for_rounds')
        row('weapons/needler_<n>.png + needler_ammo.json', not problems, '; '.join(problems) or '%d images, %d shared colours' % (count, len(union)))

    # every map selector card: 96x64, <= 64 colours, opaque
    cards = sorted(OUT.glob('menu/map_*.png'))
    if cards:
        problems = []
        for cp in cards:
            im, cols, partial = colours(cp)
            if im.size != (96, 64) or partial or len(cols) > 64:
                problems.append('%s %s %d colours' % (cp.name, im.size, len(cols)))
        row('menu/map_*.png', not problems, '; '.join(problems[:4]) or '%d cards' % len(cards))

    # AR ammo-counter screen package (digits + arrow are one <=3 colour OBJ bank)
    sj = OUT / 'weapons/assault_rifle_screen.json'
    if sj.is_file():
        problems = []
        d = json.loads(sj.read_text())
        for k in ('frames', 'digit_cell', 'arrow_cell'):
            if k not in d:
                problems.append('missing ' + k)
        for k in ('idle', 'fire'):
            if k not in d.get('frames', {}):
                problems.append('missing frames.' + k)
        union = set()
        for name, glyphs in (('assault_rifle_digits.png', 10), ('assault_rifle_arrow.png', None)):
            p = OUT / 'weapons' / name
            if not p.is_file():
                problems.append('missing ' + name)
                continue
            im, cols, partial = colours(p)
            union |= cols
            if partial:
                problems.append('%s partial alpha' % name)
            if glyphs and d.get('digit_cell') and im.size[0] != d['digit_cell'][0] * glyphs:
                problems.append('%s width %d != 10 digit cells' % (name, im.size[0]))
        if len(union) > 3:
            problems.append('%d colours > 3 across digits+arrow' % len(union))
        row('weapons/assault_rifle_screen.json', not problems, '; '.join(problems) or '%d colours in digit/arrow bank' % len(union))

    # meter descriptions
    for mj in sorted(OUT.glob('weapons/*_meter.json')):
        d = json.loads(mj.read_text())
        need = ('source', 'empty', 'min', 'max', 'bands', 'threshold_mode', 'tag')
        ok = all(k in d for k in need) and d['bands'] == 4 and all((OUT / 'weapons' / f).is_file() for f in d.get('files', []))
        row('weapons/' + mj.name, ok, '%s, %d band maps' % (d.get('source'), len(d.get('files', []))))

    # scenery (placed scenario objects) mesh package
    sm = OUT / 'world/scenery_mesh.bin'
    sj = OUT / 'world/scenery_materials.json'
    if sm.is_file() and sj.is_file():
        import struct
        data = sm.read_bytes()
        problems = []
        try:
            magic, nv, nt, nm = struct.unpack_from('<8s3I', data, 0)
            if magic != b'HFXMESH1':
                problems.append('bad magic %r' % magic)
            if len(data) != 20 + nv * 44 + nt * 16:
                problems.append('size mismatch for %d vertices / %d triangles' % (nv, nt))
            mats = json.loads(sj.read_text())
            mats = mats['materials'] if isinstance(mats, dict) else mats
            ids = {m['id'] for m in mats}
            if min(ids) != 65 or len(mats) != nm:
                problems.append('material ids %s / count %d vs header %d' % (sorted(ids)[:3], len(mats), nm))
            for m in mats:
                tp = OUT / 'world' / m['texture']
                if not tp.is_file():
                    problems.append('missing ' + m['texture'])
                    continue
                w, h = Image.open(tp).size
                if w > 64 or h > 64 or (w & (w - 1)) or (h & (h - 1)):
                    problems.append('%s not power-of-two <= 64' % m['texture'])
            for i in range(nt):
                a, b, c2, mid = struct.unpack_from('<4I', data, 20 + nv * 44 + i * 16)
                if max(a, b, c2) >= nv or mid not in ids:
                    problems.append('triangle %d out of range' % i)
                    break
        except Exception as e:  # noqa: BLE001
            problems.append('unreadable: %s' % e)
        row('world/scenery_mesh.bin', not problems, '; '.join(problems) or '%d vertices, %d triangles, %d materials' % (nv, nt, nm))
    else:
        row('world/scenery_mesh.bin', None, 'not baked')

    # hud.json must mirror the art/ schema (new per-weapon icon/reticle names may be appended)
    hj = OUT / 'hud/hud.json'
    if hj.is_file():
        ours = json.loads(hj.read_text())
        ref = json.loads((ROOT / 'art/hud/hud.json').read_text())
        problems = []
        if not set(ref['elements']) <= set(ours.get('elements', {})):
            problems.append('art/hud/hud.json element names missing')
        else:
            for k, v in ref['elements'].items():
                if ours['elements'][k] != v:
                    problems.append('element %s rect differs' % k)
                    break
        for k in ('image', 'tile', 'palette'):
            if k not in ours:
                problems.append('missing key ' + k)
        if (OUT / 'hud/hud.png').is_file() and 'palette' in ours:
            cols = colours(OUT / 'hud/hud.png')[1]
            pal = {tuple(int(h[i:i + 2], 16) for i in (1, 3, 5)) for h in ours['palette']}
            if not cols <= pal:
                problems.append('hud.png uses colours outside hud.json palette')
        row('hud/hud.json', not problems, '; '.join(problems) or '%d elements' % len(ours.get('elements', {})))
    elif (OUT / 'hud/hud.png').is_file():
        row('hud/hud.json', False, 'hud.png baked without hud.json')

    width = max(len(r[1]) for r in rows)
    for status, name, note in rows:
        print('%s  %-*s  %s' % (status, width, name, note))
    print('\n%d checks, %d failed' % (len(rows), fails))
    return 1 if fails else 0


if __name__ == '__main__':
    sys.exit(main())
