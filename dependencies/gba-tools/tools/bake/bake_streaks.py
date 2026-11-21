"""Projectile / tracer streak art for the engine's oriented streaks.

For each projectile type the weapon tag's trigger -> projectile tag is read from
the owned caches: its contrail attachments (point states: width, colour bounds,
durations), light attachments (colour), model shaders (needle crystal, rocket
hull, fuel rod shell) and velocities. From those we derive a head colour, a
3-4 colour tail gradient, a length and width in world units and the additive
flag, and render each as a horizontal 32x8 streak cell (head at the right,
tail fading to the left). Values the source does not provide (projectiles with
no contrail/model are invisible in CE) are marked "estimated" in the json.

Output: sprites/streaks.png (<= 32 colours, no partial alpha), sprites/streaks.json.
"""
import json
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from PIL import Image  # noqa: E402

import pixel  # noqa: E402
from common import weapon_cache, out_path, Timer  # noqa: E402

CELL = (32, 8)

# name, weapon stem, trigger index, head/tail overrides (None = derive), notes
TYPES = [
    ('ar_tracer', 'assault rifle', 0),
    ('pistol_tracer', 'pistol', 0),
    ('sniper_trail', 'sniper rifle', 0),
    ('rocket', 'rocket launcher', 0),
    ('plasma_rifle_bolt', 'plasma rifle', 0),
    ('plasma_pistol_bolt', 'plasma pistol', 0),
    ('overcharge_bolt', 'plasma pistol', 1),
    ('needle', 'needler', 0),
    ('fuel_rod_bolt', 'plasma_cannon', 0),
    ('flame', 'flamethrower', 0),
    ('shotgun_pellet', 'shotgun', 0),
]

# Where the source gives no renderable colour (no contrail/model, the bolt body is an
# effect's particles) these are used and flagged as estimated.
ESTIMATED = {
    'pistol_tracer': dict(head=(255, 240, 200), tail=[(255, 230, 170), (200, 170, 110), (90, 70, 40)], length=0.35, width=0.03, additive=True,
                          note='pistol bullet has no contrail or model in CE (invisible); subtle default tracer'),
    'shotgun_pellet': dict(head=(255, 230, 180), tail=[(230, 200, 140), (150, 120, 70), (60, 45, 25)], length=0.2, width=0.025, additive=True,
                           note='shotgun pellets have no contrail or model in CE (invisible); subtle default'),
    'flame': dict(head=(255, 220, 90), tail=[(255, 150, 30), (210, 60, 10), (70, 40, 35)], length=0.45, width=0.35, additive=True,
                  note="flame projectile has no contrail/model; the flame is the firing effect's 'burning flame' particles; length = velocity 0.12 x timer 1.3 + puff radius, width ~ collision radius 0.5 x 0.7"),
    'plasma_rifle_bolt': dict(head=(190, 255, 255), note="bolt body is the projectile effect's particles (no model); head from the bolt light colour (0.5,1,1) brightened; tail from the 'plasma' contrail"),
    'plasma_pistol_bolt': dict(head=(120, 255, 130), tail=[(60, 230, 90), (20, 150, 60), (10, 70, 40)], length=0.3, width=0.08, additive=True,
                               note="no contrail/model; head and tail from the 'plasma' light colour (0.2,1.0,0.24) green; length = light radius x velocity fraction (estimated)"),
    'overcharge_bolt': dict(head=(220, 255, 230), note="head from the charged bolt light (0.52,1.0,0.51) whitened; tail from the 'plasma charged bolt' contrail"),
    'ar_tracer': dict(length=0.45, note="contrail state transition 0.01 s x 10.8 u/s gives ~0.11 u; drawn 0.45 u so the tracer reads at GBA scale (estimated); only every 4th bullet carries a contrail ('projectiles between contrails' 3)"),
    'needle': dict(head=(255, 120, 240), note="head = needle crystal model (needler needles, schi additive, 0.18 u long) brightened to its glow; tail = 'needler' contrail white -> transparent"),
    'rocket': dict(head=(120, 85, 55), note="head = rocket hull model (0.16 u, brown-grey soso); tail = 'exhaust' contrail yellow-white -> grey -> dark smoke; a second 'rocket exhaust' particle system adds fire at the nozzle"),
    'fuel_rod_bolt': dict(head=(170, 255, 110), note="head = fuel rod shell model (soso illum (0.51,1,0.15)); tail = 'plasma_cannon_tail' contrail green"),
    'sniper_trail': dict(length=1.5, note="contrail persists ~1.1 s over the whole shot path at 33 u/s; length capped to 1.5 u per streak; width 0.025 -> 0.087"),
}


def rgba(cache, at):
    return struct.unpack('<4f', cache.read(at, 16))


def to8(c):
    return [max(0, min(255, int(round(v * 255)))) for v in c]


def read_type(name, stem, trigger_index):
    cache = weapon_cache(stem)
    wt = cache.tag('weap', 'weapons\\%s\\%s' % (stem, stem))
    wf, tf = cache.fields('Weapon'), cache.fields('WeaponTrigger')
    triggers = cache.block(wt.address + wf['triggers'], 'WeaponTrigger', 2)
    t = triggers[trigger_index]
    proj = cache.dependency(t + tf['projectile'])
    src = dict(cache=cache.name, weapon=wt.name, trigger=trigger_index, projectile=proj.name if proj else None)
    est = dict(ESTIMATED.get(name, {}))
    out = dict(head=None, tail=None, length=None, width=None, additive=False, lifetime=None, source=src, estimated=[])
    if proj is None:
        return out
    pf, of = cache.fields('Projectile'), cache.fields('Object')
    v0 = struct.unpack('<f', cache.read(proj.address + pf['initial velocity'], 4))[0]
    v1 = struct.unpack('<f', cache.read(proj.address + pf['final velocity'], 4))[0]
    src['velocity'] = [round(v0, 3), round(v1, 3)]
    model = cache.dependency(proj.address + of['model'])
    if model is not None:
        src['model'] = model.name
    af = cache.fields('ObjectAttachment')
    contrail = light = None
    for a in cache.block(proj.address + of['attachments'], 'ObjectAttachment', 16):
        dep = cache.dependency(a + af['type'])
        if dep is None:
            continue
        if dep.group_name == 'cont' and contrail is None:
            cf, sf = cache.fields('Contrail'), cache.fields('ContrailPointState')
            bm = cache.dependency(dep.address + cf['bitmap'])
            blend = struct.unpack('<H', cache.read(dep.address + cf['framebuffer blend function'], 2))[0]
            states = []
            for s_ in cache.block(dep.address + cf['point states'], 'ContrailPointState', 16):
                states.append(dict(duration=struct.unpack('<f', cache.read(s_ + sf['duration'], 4))[0],
                                   transition=struct.unpack('<f', cache.read(s_ + sf['transition duration'], 4))[0],
                                   width=struct.unpack('<f', cache.read(s_ + sf['width'], 4))[0],
                                   lo=rgba(cache, s_ + sf['color lower bound']), hi=rgba(cache, s_ + sf['color upper bound'])))
            tint = (1.0, 1.0, 1.0)
            if bm is not None:
                # the contrail bitmap's mean colour carries the hue (the point-state colour tints it)
                im = cache.image(bm, 0, target=32).convert('RGBA')
                pxs = [q for q in im.getdata() if q[3] > 8] or list(im.getdata())
                mean = [sum(q[k] for q in pxs) / len(pxs) for k in range(3)]
                mx = max(mean) or 1.0
                tint = tuple(m / mx for m in mean)
            contrail = dict(tag=dep.name, bitmap=bm.name if bm else None, blend=blend, states=states, tint=tint)
        elif dep.group_name == 'ligh' and light is None:
            lf = cache.fields('Light')
            light = dict(tag=dep.name, radius=struct.unpack('<f', cache.read(dep.address + lf['radius'], 4))[0],
                         lo=rgba(cache, dep.address + lf['color lower bound']), hi=rgba(cache, dep.address + lf['color upper bound']))
    if contrail:
        src['contrail'] = dict(tag=contrail['tag'], bitmap=contrail['bitmap'], blend=contrail['blend'],
                               states=[dict(duration=round(s['duration'], 3), transition=round(s['transition'], 3), width=round(s['width'], 3),
                                            color=to8(s['lo'][1:4]) + [round(s['lo'][0], 2)]) for s in contrail['states']])
        out['additive'] = contrail['blend'] == 3
        # tail gradient: the states' colours (ARGB, alpha = opacity) in order, dropping fully transparent ones
        cols = []
        tint = contrail['tint']
        additive = contrail['blend'] == 3
        src['contrail']['bitmap_tint'] = to8(tint)
        for s in contrail['states']:
            a = s['lo'][0]
            rgb = [s['lo'][1 + k] * tint[k] for k in range(3)]
            bright = max(rgb)
            # additive: black or alpha 0 = invisible; alpha blend: alpha 0 = invisible -> fade stop
            if cols and (a <= 0.001 or (additive and bright < 0.08)):
                cols.append(tuple(int(c * 0.3) for c in cols[-1]))
                continue
            k = 1.0 if additive else (0.45 + 0.55 * a)
            cols.append(tuple(max(0, min(255, int(round(c * 255 * k)))) for c in rgb))
        while len(cols) < 3:
            cols.append(tuple(int(c * 0.5) for c in cols[-1]))
        out['tail'] = cols[:4]
        widths = [s['width'] for s in contrail['states']]
        out['width'] = round(max(widths), 3)
        life = sum(s['duration'] + s['transition'] for s in contrail['states'])
        out['lifetime'] = round(life, 3)
        out['length'] = round(min(1.5, max(0.15, life * (v0 + v1) / 2)), 3)
        out['head'] = tuple(min(255, int(c * 1.15 + 20)) for c in cols[0])
    if light:
        src['light'] = dict(tag=light['tag'], radius=round(light['radius'], 3), color=to8(light['lo'][1:4]))
        if out['head'] is None:
            out['head'] = tuple(to8(light['lo'][1:4]))
        if out['width'] is None:
            out['width'] = round(light['radius'] * 0.08, 3)
    if model is not None and out['width'] is None:
        out['width'] = 0.06
    # overrides / estimates
    for key in ('head', 'tail', 'length', 'width', 'additive'):
        if key in est:
            if out.get(key) is not None and key in ('head', 'tail') and name in ('plasma_rifle_bolt', 'overcharge_bolt', 'needle', 'rocket', 'fuel_rod_bolt') and key == 'head':
                pass  # head override is a deliberate brightening of the model/light colour
            elif out.get(key) is not None and key not in ('head',):
                out['estimated'].append(key + ' (adjusted from source)')
            else:
                out['estimated'].append(key)
            out[key] = est[key]
    if 'note' in est:
        out['note'] = est['note']
    if name=='needle' and src.get('contrail',{}).get('bitmap_tint'):
        # The original additive contrail supplies the glow hue. Do not replace
        # it with an authored RGB head or pass alpha through as a color.
        out['head']=tuple(src['contrail']['bitmap_tint'])
        out['note']='Needle head uses the original additive contrail bitmap hue; source state alpha remains opacity.'
        out['source_color_revision']='owned-needle-contrail-rgb-v1'
    if out['head'] is None:
        out['head'] = out['tail'][0] if out['tail'] else (255, 255, 255)
    if out['tail'] is None:
        h = out['head']
        out['tail'] = [tuple(int(c * k) for c in h) for k in (0.85, 0.5, 0.2)]
        out['estimated'].append('tail')
    if out['length'] is None:
        out['length'] = 0.3
        out['estimated'].append('length')
    if out['width'] is None:
        out['width'] = 0.04
        out['estimated'].append('width')
    out['head'] = tuple(out['head'])
    out['tail'] = [tuple(c) for c in out['tail']]
    return out


def draw_cell(im, x0, spec):
    """Horizontal streak: head disc at the right, tail tapering/fading to the left."""
    w, h = CELL
    px = im.load()
    head = spec['head']
    tail = spec['tail']
    # width ratio: head thickness in px from world width relative to length
    thick = max(1, min(h, int(round(h * min(1.0, spec['width'] / max(spec['length'], 1e-3) * 2.5)))))
    head_r = max(1, thick // 2 + (1 if thick >= 3 else 0))
    cx, cy = w - 1 - head_r, h // 2
    tail_len = w - 2 * head_r - 2
    for x in range(tail_len):
        t = x / max(1, tail_len - 1)              # 0 at the tail end, 1 near the head
        # colour stop along the tail: index 0 near the head .. last at the tail end
        pos = (1.0 - t) * (len(tail) - 1)
        i = min(len(tail) - 1, int(pos))
        f = pos - i
        c0, c1 = tail[i], tail[min(len(tail) - 1, i + 1)]
        col = tuple(int(c0[k] * (1 - f) + c1[k] * f) for k in range(3))
        # taper: full thickness at the head end, 1 px at the tail end, dropping pixels for fade
        th = max(1, int(round(1 + (thick - 1) * t)))
        if t < 0.25 and (x % 2):
            continue  # sparse pixels at the very end read as a fade without partial alpha
        for dy in range(-(th // 2), th - th // 2):
            yy = cy + dy
            if 0 <= yy < h:
                px[x0 + 1 + x, yy] = col + (255,)
    for dy in range(-head_r, head_r + 1):
        for dx in range(-head_r, head_r + 1):
            if dx * dx + dy * dy <= head_r * head_r + (1 if head_r > 1 else 0):
                xx, yy = cx + dx, cy + dy
                if 0 <= xx < w and 0 <= yy < h:
                    px[x0 + xx, yy] = head + (255,)
    if head_r >= 2:
        px[x0 + cx, cy] = tuple(min(255, int(c * 0.5 + 128)) for c in head) + (255,)


def main():
    specs = {}
    with Timer('streak sources'):
        for name, stem, ti in TYPES:
            specs[name] = read_type(name, stem, ti)
    sheet = Image.new('RGBA', (CELL[0] * len(TYPES), CELL[1]), (0, 0, 0, 0))
    for col, (name, _, _) in enumerate(TYPES):
        draw_cell(sheet, col * CELL[0], specs[name])
    reserved = []
    for s in specs.values():
        for c in [s['head']] + s['tail'][:1]:
            if tuple(c) not in reserved and len(reserved) < 16:
                reserved.append(tuple(c))
    (q,), pal = pixel.quantise([sheet], 32, reserved=reserved, boost=2.0)
    pixel.save(q, out_path('sprites/streaks.png'))
    data = dict(cell=list(CELL), image='sprites/streaks.png', units='Halo world units (1 unit ~ 3.05 m); head at the right of each cell, tail to the left',
                streaks={})
    for col, (name, stem, ti) in enumerate(TYPES):
        s = specs[name]
        data['streaks'][name] = dict(col=col, head=list(s['head']), tail=[list(c) for c in s['tail']], length=s['length'], width=s['width'],
                                     additive=bool(s['additive']), lifetime=s.get('lifetime'), estimated=s['estimated'], note=s.get('note'),
                                     source=s['source'])
        if name=='needle':data['streaks'][name]['source_color_revision']=s['source_color_revision']
    out_path('sprites/streaks.json').write_text(json.dumps(data, indent=2) + '\n')
    cols = pixel.opaque_colours(q)
    print('streaks.png %dx%d, %d colours' % (q.width, q.height, len(cols)))
    for name in data['streaks']:
        s = data['streaks'][name]
        print('  %-20s head %s len %.2f width %.3f additive %s estimated %s' % (name, s['head'], s['length'], s['width'], s['additive'], s['estimated']))
    return data


if __name__ == '__main__':
    main()
