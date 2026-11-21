"""Per-weapon world player sheets: sprites/soldier_<weapon>.png (768x3072).

8 facings x 32 rows of padded 96x96 cells. The owned multiplayer model is driven by
its source animation graph and holds each owned weapon model. Source clip
samples and armor-mask provenance are recorded beside every sheet.
The final shared palette has at most 96 colors, including exact armor keys;
lighting is the viewmodel rig so world and first-person art match.

    python -B tools/bake/bake_soldier_weapons.py [weapon ...] [--debug]
"""
import math
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from PIL import Image  # noqa: E402

import halo, raster, pixel, soldier, player_body  # noqa: E402
import bake_viewmodels  # noqa: E402
import muzzle  # noqa: E402
from common import WEAPONS, MUZZLE_FLASH, BIPED_CLASS, weapon_cache, out_path, Timer  # noqa: E402

CELL = (96, 96)
COLS, ROWS = 8, 32
SEQUENCES = [('idle', 2), ('walk', 8), ('fire', 4), ('melee', 4),
             ('reload', 4), ('air', 2), ('dead', 6), ('crouch', 2)]
SS = 4
KEYS = [(255, 0, 255), (192, 0, 192), (128, 0, 128)]
FOV = math.radians(28)
PITCH = math.radians(12)
RIG = bake_viewmodels.RIG

# weapon stem -> source animation class (common.BIPED_CLASS) and the weapon grip offset in the
# right-hand frame (x fwd, y left, z up). Models with a 'right hand' marker use it directly.
CLASS = BIPED_CLASS
GRIP = {'pistol': (0.0, 0.0, -0.01), 'assault rifle': (-0.02, 0.0, -0.025), 'sniper rifle': (-0.03, 0.0, -0.025),
        'rocket launcher': (-0.08, 0.0, -0.02), 'needler': (-0.01, 0.0, -0.02), 'plasma rifle': (-0.01, 0.0, -0.02),
        'shotgun': (-0.03, 0.0, -0.022), 'plasma pistol': (0.0, 0.0, -0.012),
        'plasma_cannon': (0.0, 0.0, 0.0), 'flamethrower': (-0.012, 0.001, -0.02)}   # cannon attaches by its 'right hand' marker
# weapons whose fire effect is a stream from the muzzle rather than a flash
STREAM = {'flamethrower': (3, -0.25, 0.055)}   # stamps, origin shift along the aim (the nozzle marker sits 1.4 m out, beyond the cell), spacing
# the flame stance's hand points ~41 degrees down; pitch the hip-held flamethrower back up to level
HOLD_PITCH = {'flamethrower': math.radians(-41)}
WALK_FRAMES = 4
# Biped melee clips (type-2 replacement animations in characters\cyborg\cyborg), per weapon stem.
MELEE_CLIPS = {'pistol': 'stand pistol hp melee', 'assault rifle': 'stand rifle ar melee', 'sniper rifle': 'stand rifle sr melee',
               'rocket launcher': 'stand missile rl melee', 'needler': 'stand pistol ne melee', 'plasma rifle': 'stand rifle pr melee',
               'shotgun': 'stand rifle sg melee', 'plasma pistol': 'stand pistol pp melee', 'plasma_cannon': 'zstand cannon melee',
               'flamethrower': 'zstand flame melee'}
MELEE_PHASE = 0.4   # fraction of the swing sampled for the single melee row (mid-strike)


def hand_matrix(world, offset):
    m = world['bip01 r hand']
    t = halo.transform_point(m, offset)
    return (m[0][:3] + (t[0],), m[1][:3] + (t[1],), m[2][:3] + (t[2],), (0, 0, 0, 1))


class Rows:
    """Pose list per row for one weapon class."""

    def __init__(self, driver, cls, stem=None):
        self.d = driver
        self.cls = cls
        prefix = 'stand' if driver.has_clip('stand %s idle' % cls) else 'zstand'   # PC classes: zstand cannon/flame
        self.idle = '%s %s idle' % (prefix, cls)
        self.move = '%s %s move-front' % (prefix, cls)
        fire = {'pistol': 'stand pistol hp fire-1', 'assault rifle': 'stand rifle ar fire-1',
                'rocket launcher': 'stand missile rl fire-1', 'shotgun': 'stand rifle sg fire-1'}
        self.fire_clip = fire.get(stem)
        if self.fire_clip and not driver.has_clip_any(self.fire_clip):
            raise ValueError('Expected source firing clip missing: ' + self.fire_clip)
        reload = {'pistol': 'stand pistol hp reload-1', 'assault rifle': 'stand rifle ar reload-1',
                  'sniper rifle': 'stand rifle sr reload-1', 'rocket launcher': 'stand missile rl reload-1',
                  'needler': 'stand pistol ne reload-1', 'shotgun': 'stand rifle sg reload-1'}
        self.reload = reload.get(stem)
        self.air = '%s %s airborne' % (prefix, cls)
        self.crouch = '%s %s idle' % ('crouch' if prefix == 'stand' else 'zcrouch', cls)
        self.dead = 'stand landing-dead'
        # per-weapon melee clips are type-2 replacement animations over the stance
        self.melee = MELEE_CLIPS.get(stem) if stem else None
        if self.melee and not driver.has_clip_any(self.melee):
            self.melee = None
        self.melee_frame = None
        self.meta = []

    def poses(self):
        out = []
        clips = dict(idle=self.idle, walk=self.move, fire=self.fire_clip,
                     melee=self.melee, reload=self.reload, air=self.air,
                     dead=self.dead, crouch=self.crouch)
        for state, count in SEQUENCES:
            name = clips[state]
            if name and not self.d.has_clip_any(name):
                raise ValueError('Source animation missing: ' + name)
            try:
                clip = self.d.clip(name or self.idle)
            except ValueError:
                clip = self.d.replacement(name)
            loop = state in ('idle', 'walk', 'crouch')
            samples = [i * clip.count // count if loop else round(i * (clip.count - 1) / (count - 1)) for i in range(count)]
            self.meta.append(dict(state=state, first=len(out), count=count,
                                  clip=name, duration=clip.count, frames=samples,
                                  note=None if name else 'No dedicated body clip; retain source idle pose'))
            for index in samples:
                if name and isinstance(clip, halo.Overlay):
                    world = self.d.pose_replaced(self.idle, 0, name, index, ground=False)
                else:
                    world = self.d.pose(name or self.idle, index, ground=False)
                out.append((state, world))
        return out


def camera(distance, look, pitch, size):
    eye = (distance * math.cos(pitch), 0.0, look[2] + distance * math.sin(pitch))
    eye = (eye[0] + look[0], look[1], eye[2])
    basis = raster.look_at(eye, look)
    return raster.Camera(eye, basis, FOV, size)


def render_cell(parts, facing, row, marker=None, flash=None, cache=None, stream=None, aim=None, stem=None):
    rot = soldier.rot_z4(-facing * math.pi / 4)
    parts = [soldier.transform_part4(p, rot) for p in parts]
    if marker is not None:
        marker = halo.transform_point(rot, marker)
    if aim is not None:
        aim = halo.transform_vector(rot, aim)
    if stream is not None:
        stream = [halo.transform_point(rot, p) for p in stream]
    size = (CELL[0] * SS, CELL[1] * SS)
    # One camera and scale for every cycle, including death: no pose-dependent
    # zoom or pitch change which would make the body jump during playback.
    cam = camera(2.0, (0.0, 0.0, 0.335), PITCH, size)
    cam.focal *= 64 / 96
    # Keep an explicit ground anchor and enough padding for raised long guns,
    # feet and falling poses. Runtime uses this same anchor, not the cell edge.
    _x, origin_y = cam.project(cam.to_camera((0.0, 0.0, 0.0)))
    anchor = CELL[1] - (32 if row == 'dead' else 16)
    cam.cy += anchor * SS - origin_y
    frame, _ = raster.render(parts, cam, RIG, key_lookup=lambda m: m.get('key') or 0)
    raster.glow(frame, radius=6, gain=0.8, spill=0.6, cell=2)
    im, km = pixel.downsample(frame, SS, threshold=0.5, edge_darken=0.18, key_threshold=0.6)
    box = im.getchannel('A').getbbox()
    if box and (box[0] == 0 or box[1] == 0 or box[2] == CELL[0] or box[3] == CELL[1]):
        raise ValueError('Source body/weapon silhouette clipped: %s %s facing %d %s' % (stem,row,facing,box))
    if flash and stream and cache is not None:
        # flame stream: the source flame plate stamped along the aim line, growing with distance
        for i, p in enumerate(stream):
            im = bake_viewmodels.add_flash(im, cache, (flash[0], flash[1], flash[2] * (0.9 + 0.45 * i)), p, cam, 0.3)
    elif flash and marker is not None and cache is not None:
        # the weapon's real firing-effect flash (muzzle.py), projected at the held weapon's marker
        im = muzzle.composite(im, cache, stem, marker, aim or (1.0, 0.0, 0.0), cam, SS, max_px=48, visual=1.0, min_px=1)
    return im, km


def _invert_rigid(m):
    r = [[m[i][j] for j in range(3)] for i in range(3)]
    t = [m[i][3] for i in range(3)]
    inv_t = [-(r[0][i] * t[0] + r[1][i] * t[1] + r[2][i] * t[2]) for i in range(3)]
    return tuple(tuple(r[j][i] for j in range(3)) + (inv_t[i],) for i in range(3)) + ((0, 0, 0, 1),)


def weapon_parts(cache, stem):
    """World weapon parts in a hand-relative frame: if the model has a 'right hand' marker its
    frame is mapped onto the hand bone (the source's attachment rule); else GRIP offsets apply."""
    tag = cache.tag('mode', 'weapons\\%s\\%s' % (stem, stem))
    parts = cache.model(tag.name, material_reader=bake_viewmodels.material_reader)
    parts = halo.skin_parts(parts, halo.bind_pose(cache, tag))
    markers = cache.markers(tag)
    trigger = next((m['translation'] for m in markers if m['name'] == 'primary trigger'), None)
    # Attachment comes from the animation graph's weapon class, not from the
    # mere presence of an IK marker on the weapon model.
    graph = cache.tag('antr', r'characters\cyborg\cyborg')
    gf = cache.fields('ModelAnimations')
    sf = cache.fields('ModelAnimationsAnimationGraphUnitSeat')
    wf = cache.fields('ModelAnimationsAnimationGraphWeapon')
    tf = cache.fields('ModelAnimationsAnimationGraphWeaponType')
    weap = cache.tag('weap', 'weapons\\%s\\%s' % (stem, stem))
    label = cache.string(weap.address + cache.fields('Weapon')['label'])
    binding = None
    for seat in cache.block(graph.address + gf['units'], 'ModelAnimationsAnimationGraphUnitSeat', 64):
        if cache.string(seat + sf['label']) != 'stand': continue
        for weapon in cache.block(seat + sf['weapons'], 'ModelAnimationsAnimationGraphWeapon', 64):
            labels = [cache.string(t + tf['label']) for t in cache.block(weapon + wf['weapon types'], 'ModelAnimationsAnimationGraphWeaponType', 64)]
            if label in labels:
                binding = dict(label=label, weapon_class=cache.string(weapon + wf['name']),
                               hand=cache.string(weapon + wf['hand marker']),
                               grip=cache.string(weapon + wf['grip marker']))
                break
    if binding is None or binding['hand'] != 'right hand':
        raise ValueError('Unsupported source weapon attachment: %s' % binding)
    rh = next((m for m in markers if m['name'] == binding['grip']), None) if binding['grip'] else None
    if binding['grip'] and rh is None:
        raise ValueError('Missing source grip marker: ' + binding['grip'])
    if rh is not None:
        fix = _invert_rigid(halo.orientation(rh['rotation'], rh['translation']))
        parts = [soldier.transform_part4(p, fix) for p in parts]
        if trigger:
            trigger = halo.transform_point(fix, trigger)
        aim = halo.transform_vector(fix, (1.0, 0.0, 0.0))
    weapon_parts.aim = aim if rh is not None else (1.0, 0.0, 0.0)
    weapon_parts.binding = binding
    return parts, trigger


def bake_sheet(cache, driver, asset, stem, debug=False):
    wparts, trigger = weapon_parts(cache, stem)
    body = player_body.Body(weapon_cache('assault rifle'))
    rows_obj = Rows(driver, CLASS[stem], stem)
    rows = rows_obj.poses()
    cells = []
    keys = []
    for row, world in rows:
        world = body.grounded(world)
        hm = body.hand_matrix(world)
        parts = body.posed(world)
        if row != 'dead':
            parts += [soldier.transform_part4(p, hm) for p in wparts]
        marker = halo.transform_point(hm, trigger) if trigger else None
        stream = None   # the flame jet is the projectile's effect (engine-drawn), not baked into the sheet
        for facing in range(COLS):
            im, km = render_cell(parts, facing, row, marker if row == 'fire' else None,
                                 MUZZLE_FLASH.get(stem) if row == 'fire' else None, cache, stream,
                                 aim=halo.transform_vector(hm, weapon_parts.aim) if row == 'fire' else None, stem=stem)
            cells.append(im)
            keys.append(km)
        if debug:
            break

    def boost(c):
        gold = c[0] > 150 and c[1] > 100 and c[2] < 110 and c[0] - c[2] > 80
        return 30.0 if gold else 1.0
    pal = pixel.build_palette(cells, 48, KEYS, keys, weight_boost=boost)
    quant = [pixel.apply_palette(im, pal, km) for im, km in zip(cells, keys)]
    sheet = Image.new('RGBA', (CELL[0] * COLS, CELL[1] * ROWS), (0, 0, 0, 0))
    for i, im in enumerate(quant):
        sheet.paste(im, ((i % COLS) * CELL[0], (i // COLS) * CELL[1]))
    name = 'sprites/soldier_%s.png' % asset
    if debug:
        name = 'preview/debug_soldier_%s.png' % asset
    pixel.save(sheet, out_path(name))
    # Keep a keyed full-color render for one shared palette across all weapons.
    # Identical armor pixels then stay identical in the lossless row dictionary.
    raw = Image.new('RGBA', sheet.size, (0, 0, 0, 0))
    for i, (im, km) in enumerate(zip(cells, keys)):
        keyed = im.copy()
        keyed.putdata([pixel.TEAM_KEYS[k] + (p[3],) if k and p[3] else p for p, k in zip(im.getdata(), km)])
        raw.paste(keyed, ((i % COLS) * CELL[0], (i // COLS) * CELL[1]))
    pixel.save(raw, out_path('preview/source_soldier_%s.png' % asset))
    meta = dict(body.receipt(), file=name, cell=list(CELL), facings=COLS,
                attachment=weapon_parts.binding, animation_cache=cache.name,
                rows=rows_obj.meta, keys=KEYS, geometry='owned model, full source geometry')
    if asset == 'pistol' and not debug:
        import world_pistol_flash
        meta['world_flash'] = world_pistol_flash.write_receipt(cache,raw,
            out_path('preview/source_soldier_pistol.png'),out_path)
    out_path(name.replace('.png', '.json')).write_text(json.dumps(meta, indent=2) + '\n')
    cols = pixel.opaque_colours(sheet)
    return dict(file=name, colours=len(cols), keys=all(k in cols for k in KEYS), size=sheet.size,
                clips=[r['clip'] for r in rows_obj.meta])


def main(argv):
    debug = '--debug' in argv
    only = [a for a in argv if not a.startswith('--')]
    drivers = {}
    report = {}
    for asset, stem in WEAPONS:
        if only and asset not in only:
            continue
        cache = weapon_cache(stem)   # beavercreek, or the normalized PC map for PC-only weapons
        if cache.name not in drivers:
            drivers[cache.name] = soldier.Driver(cache)
        with Timer('soldier sheet ' + asset):
            report[asset] = bake_sheet(cache, drivers[cache.name], asset, stem, debug)
    for asset, r in report.items():
        ok = r['size'] == (768, 3072) and r['colours'] <= 48 and r['keys']
        print('%s %s %dx%d %d colours keys=%s clips=%s' % ('PASS' if ok else 'FAIL', r['file'], *r['size'], r['colours'], r['keys'], r['clips']))
    return report


if __name__ == '__main__':
    main(sys.argv[1:])
