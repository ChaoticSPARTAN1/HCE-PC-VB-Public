"""Weapon tuning numbers read from the owned weapon / projectile / damage tags.

Writes assets-local/baked/weapons/tuning.json: for each of the ten weapons the
source-unit values (seconds, Halo world units, radians) plus 30 Hz tick
conversions (ticks = round(seconds * 30), per-tick rates, degrees, units per
tick), the projectile and damage-effect numbers, and `gba_notes` where the port
must approximate. The needler super-combine threshold is a constant in the
engine (items/projectiles.c SUPER_DETONATION_PROJECTILE_COUNT), not a tag
field, and is recorded from the decomp snapshot.

    python -B tools/bake/bake_tuning.py
"""
import json
import math
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common  # noqa: E402
from common import WEAPONS, BIPED_CLASS, out_path  # noqa: E402

TICK_HZ = 30
# items/projectiles.c (halo-matching-decomp snapshot, private/prep-2026-10-28):
#   SUPER_DETONATION_PROJECTILE_COUNT = 6; a needle that attaches when the target already
#   carries >= 6 un-exploded needles of the same projectile sets 'will super explode';
#   the 7th needle therefore triggers the super detonation of all attached needles.
SUPER_DETONATION_PROJECTILE_COUNT = 6

WEAPON_TYPE = ['undefined', 'shotgun', 'needler', 'plasma pistol', 'plasma rifle', 'rocket launcher']
OVERCHARGED_ACTION = ['none', 'explode', 'discharge']
DISTRIBUTION = ['point', 'horizontal fan']
DAMAGE_CATEGORY = ['none', 'falling', 'bullet', 'grenade', 'high explosive', 'sniper', 'melee', 'flame',
                   'mounted weapon', 'vehicle', 'plasma', 'needle', 'shotgun']
DAMAGE_FLAGS = ['does not hurt owner', 'can cause headshots', 'pings resistant units', 'does not hurt friends',
                'does not ping units', 'detonates explosives', 'only hurts shields', 'causes flaming death',
                'damage indicators always point down', 'skips shields', 'only hurts one infection form',
                'can cause multiplayer headshots', 'infection form pop', 'ignore seat scale for dir dmg',
                'forces hard ping', 'does not hurt players', 'use 3d instantaneous acceleration',
                'allow any non-zero acceleration value']
TRIGGER_FLAGS = ['tracks fired projectile', 'random firing effects', 'can fire with partial ammo',
                 'does not repeat automatically', 'locks in on off state', 'projectiles use weapon origin',
                 'sticks when dropped', 'ejects during chamber', 'discharging spews', 'analog rate of fire',
                 'use error when unzoomed', 'projectile vector cannot be adjusted', 'projectiles have identical error',
                 'projectile is client side only', 'use original unit adjust projectile ray']
PROJECTILE_FLAGS = ['oriented along velocity', 'ai must use ballistic aiming', 'detonation max time if attached',
                    'has super combining explosion', 'combine initial velocity with parent velocity',
                    'random attached detonation time', 'minimum unattached detonation time']
RESPONSE = ['disappear', 'detonate', 'reflect', 'overpenetrate', 'attach']
TIMER_STARTS = ['immediately', 'after first bounce', 'when at rest']
# damage effect material multipliers that matter for the GBA (player materials)
MATERIALS = ['cyborg armor', 'cyborg energy shield', 'human armor', 'human skin', 'dirt', 'stone', 'metal thick']


def r(v, n=4):
    return round(v, n) if isinstance(v, float) else v


def ticks(seconds):
    return int(round(seconds * TICK_HZ)) if seconds else 0


def deg(rad):
    return round(math.degrees(rad), 3)


class Reader:
    def __init__(self, cache):
        self.c = cache

    def f(self, kind):
        return self.c.fields(kind)

    def val(self, addr, kind, name, fmt):
        v = struct.unpack(fmt, self.c.read(addr + self.f(kind)[name], struct.calcsize(fmt)))
        return v[0] if len(v) == 1 else list(v)

    def flt(self, addr, kind, name):
        return r(self.val(addr, kind, name, '<f'))

    def bounds(self, addr, kind, name):
        return [r(v) for v in self.val(addr, kind, name, '<2f')]

    def i16(self, addr, kind, name):
        return self.val(addr, kind, name, '<h')

    def u16(self, addr, kind, name):
        return self.val(addr, kind, name, '<H')

    def u32(self, addr, kind, name):
        return self.val(addr, kind, name, '<I')

    def dep(self, addr, kind, name):
        return self.c.dependency(addr + self.f(kind)[name])

    def block(self, addr, kind, name, struct_name, limit=32):
        return self.c.block(addr + self.f(kind)[name], struct_name, limit)


def flags(value, names):
    return [n for i, n in enumerate(names) if value & (1 << i)]


def damage_effect(rd, tag):
    if tag is None:
        return None
    a = tag.address
    k = 'DamageEffect'
    radius = rd.bounds(a, k, 'radius')
    lower = rd.flt(a, k, 'damage lower bound')
    upper = rd.bounds(a, k, 'damage upper bound')
    dflags = rd.u32(a, k, 'damage flags')
    mods = {m: rd.flt(a, k, m) for m in MATERIALS}
    shield_mod = mods['cyborg energy shield'] or 1.0
    armor_mod = mods['cyborg armor'] or 1.0
    typical = (upper[0] + upper[1]) / 2 if upper[1] else upper[0]
    return dict(
        tag=tag.name,
        category=DAMAGE_CATEGORY[rd.u16(a, k, 'damage category')] if rd.u16(a, k, 'damage category') < len(DAMAGE_CATEGORY) else rd.u16(a, k, 'damage category'),
        flags=flags(dflags, DAMAGE_FLAGS),
        headshots=bool(dflags & (1 << 1)), multiplayer_headshots=bool(dflags & (1 << 11)),
        only_hurts_shields=bool(dflags & (1 << 6)), skips_shields=bool(dflags & (1 << 9)),
        radius=radius, cutoff_scale=rd.flt(a, k, 'cutoff scale'),
        aoe_core_radius=rd.flt(a, k, 'damage aoe core radius'),
        damage_lower_bound=lower, damage_upper_bound=upper,
        stun=rd.flt(a, k, 'damage stun'), maximum_stun=rd.flt(a, k, 'damage maximum stun'),
        stun_time=rd.flt(a, k, 'damage stun time'), stun_time_ticks=ticks(rd.flt(a, k, 'damage stun time')),
        instantaneous_acceleration=[r(v) for v in rd.val(a, k, 'damage instantaneous acceleration', '<3f')],
        active_camo_damage=rd.flt(a, k, 'damage active camouflage damage'),
        material_modifiers=mods,
        # multipliers of 0 in the tag mean "use 1.0" in the engine (unset)
        typical_vs_shield=r(typical * shield_mod, 2), typical_vs_flesh=r(typical * armor_mod, 2),
        note='damage falls from upper bound at the aoe core radius to lower bound at radius[1] (cutoff scale); '
             'a 0 material modifier means unmodified (1.0). Player shield = 75 "shield", health = 75 "body" points in CE MP.',
    )


def projectile(rd, tag):
    if tag is None:
        return None
    a = tag.address
    k = 'Projectile'
    pflags = rd.u32(a, k, 'projectile flags')
    vi, vf = rd.flt(a, k, 'initial velocity'), rd.flt(a, k, 'final velocity')
    timer = rd.bounds(a, k, 'timer')
    gav = rd.flt(a, k, 'guided angular velocity')
    responses = []
    for ra in rd.block(a, k, 'projectile material response', 'ProjectileMaterialResponse', 64):
        kk = 'ProjectileMaterialResponse'
        responses.append(dict(default=RESPONSE[rd.u16(ra, kk, 'default response')],
                              potential=RESPONSE[rd.u16(ra, kk, 'potential response')],
                              potential_skip_fraction=rd.flt(ra, kk, 'potential skip fraction'),
                              angular_noise_deg=deg(rd.flt(ra, kk, 'angular noise')),
                              velocity_noise=rd.flt(ra, kk, 'velocity noise'),
                              maximum_distance=rd.flt(ra, kk, 'maximum distance')))
    cyborg = responses[22] if len(responses) > 22 else None   # material index 22 = cyborg armor
    out = dict(
        tag=tag.name,
        flags=flags(pflags, PROJECTILE_FLAGS),
        super_combining=bool(pflags & (1 << 3)),
        detonation_timer_starts=TIMER_STARTS[rd.u16(a, k, 'detonation timer starts')],
        collision_radius=rd.flt(a, k, 'collision radius'),
        arming_time=rd.flt(a, k, 'arming time'), arming_time_ticks=ticks(rd.flt(a, k, 'arming time')),
        danger_radius=rd.flt(a, k, 'danger radius'),
        timer=timer, timer_ticks=[ticks(t) for t in timer],
        minimum_velocity=rd.flt(a, k, 'minimum velocity'),
        maximum_range=rd.flt(a, k, 'maximum range'),
        air_gravity_scale=rd.flt(a, k, 'air gravity scale'),
        air_damage_range=rd.bounds(a, k, 'air damage range'),
        water_gravity_scale=rd.flt(a, k, 'water gravity scale'),
        initial_velocity=vi, final_velocity=vf,
        initial_velocity_per_tick=r(vi / TICK_HZ, 5), final_velocity_per_tick=r(vf / TICK_HZ, 5),
        guided_angular_velocity_deg_per_s=deg(gav), guided_angular_velocity_deg_per_tick=r(math.degrees(gav) / TICK_HZ, 4),
        effects=dict(effect=(rd.dep(a, k, 'effect') or type('x', (), {'name': None})).name,
                     detonation_started=(rd.dep(a, k, 'detonation started') or type('x', (), {'name': None})).name,
                     super_detonation=(rd.dep(a, k, 'super detonation') or type('x', (), {'name': None})).name),
        attached_detonation_damage=damage_effect(rd, rd.dep(a, k, 'attached detonation damage')),
        impact_damage=damage_effect(rd, rd.dep(a, k, 'impact damage')),
        super_detonation_damage=None,
        response_vs_cyborg_armor=cyborg,
        response_default=responses[0] if responses else None,
    )
    sd = rd.dep(a, k, 'super detonation')
    if sd is not None and sd.group_name == 'effe':
        dmg = effect_damage(rd, sd)
        out['super_detonation_damage'] = damage_effect(rd, dmg)
        out['effects']['super_detonation_damage_tag'] = dmg.name if dmg else None
    # rockets / grenades carry their damage inside the detonation effect's parts
    if out['impact_damage'] is None and out['attached_detonation_damage'] is None:
        for key in ('effect', 'detonation started'):
            eff = rd.dep(a, k, key)
            if eff is not None and eff.group_name == 'effe':
                dmg = effect_damage(rd, eff)
                if dmg is not None:
                    out['impact_damage'] = damage_effect(rd, dmg)
                    out['impact_damage']['from_effect'] = eff.name
                    break
    return out


def effect_damage(rd, effect_tag):
    """The damage effect ('jpt!') referenced by an effect's event parts, if any."""
    ef = rd.f('Effect')
    best, best_dmg = None, -1.0
    for ev in rd.c.block(effect_tag.address + ef['events'], 'EffectEvent', 32):
        for part in rd.c.block(ev + rd.f('EffectEvent')['parts'], 'EffectPart', 32):
            d = rd.c.dependency(part + rd.f('EffectPart')['type'])
            if d is not None and d.group_name == 'jpt!':
                # an explosion effect may carry several damage effects (blast + shock wave):
                # take the one that actually deals damage
                hi = rd.bounds(d.address, 'DamageEffect', 'damage upper bound')[1] or rd.bounds(d.address, 'DamageEffect', 'damage upper bound')[0]
                if hi > best_dmg:
                    best, best_dmg = d, hi
    return best


def trigger(rd, ta, index):
    k = 'WeaponTrigger'
    tflags = rd.u32(ta, k, 'flags')
    rof = rd.bounds(ta, k, 'maximum rate of fire')
    err = rd.bounds(ta, k, 'error')
    err_angle = rd.bounds(ta, k, 'error angle')
    charging = rd.flt(ta, k, 'charging time')
    charged = rd.flt(ta, k, 'charged time')
    proj = rd.dep(ta, k, 'projectile')
    return dict(
        index=index, flags=flags(tflags, TRIGGER_FLAGS),
        automatic=not bool(tflags & (1 << 3)),
        rounds_per_second=rof, rounds_per_tick=[r(v / TICK_HZ, 4) for v in rof],
        ticks_per_round=[(r(TICK_HZ / v, 2) if v else None) for v in rof],
        acceleration_time=rd.flt(ta, k, 'acceleration time'), acceleration_ticks=ticks(rd.flt(ta, k, 'acceleration time')),
        deceleration_time=rd.flt(ta, k, 'deceleration time'), deceleration_ticks=ticks(rd.flt(ta, k, 'deceleration time')),
        blurred_rate_of_fire=rd.flt(ta, k, 'blurred rate of fire'),
        magazine=rd.i16(ta, k, 'magazine'),
        rounds_per_shot=rd.i16(ta, k, 'rounds per shot'),
        minimum_rounds_loaded=rd.i16(ta, k, 'minimum rounds loaded'),
        projectiles_between_contrails=rd.i16(ta, k, 'projectiles between contrails'),
        error=err, error_acceleration_time=rd.flt(ta, k, 'error acceleration time'),
        error_deceleration_time=rd.flt(ta, k, 'error deceleration time'),
        error_acceleration_ticks=ticks(rd.flt(ta, k, 'error acceleration time')),
        error_deceleration_ticks=ticks(rd.flt(ta, k, 'error deceleration time')),
        charging_time=charging, charging_ticks=ticks(charging),
        charged_time=charged, charged_ticks=ticks(charged),
        overcharged_action=OVERCHARGED_ACTION[rd.u16(ta, k, 'overcharged action')],
        charged_illumination=rd.flt(ta, k, 'charged illumination'),
        spew_time=rd.flt(ta, k, 'spew time'), spew_ticks=ticks(rd.flt(ta, k, 'spew time')),
        distribution_function=DISTRIBUTION[rd.u16(ta, k, 'distribution function')],
        projectiles_per_shot=rd.i16(ta, k, 'projectiles per shot'),
        distribution_angle_deg=deg(rd.flt(ta, k, 'distribution angle')),
        minimum_error_deg=deg(rd.flt(ta, k, 'minimum error')),
        error_angle_deg=[deg(v) for v in err_angle],
        first_person_offset=[r(v) for v in rd.val(ta, k, 'first person offset', '<3f')],
        ejection_port_recovery_time=rd.flt(ta, k, 'ejection port recovery time'),
        illumination_recovery_time=rd.flt(ta, k, 'illumination recovery time'),
        heat_generated_per_round=rd.flt(ta, k, 'heat generated per round'),
        age_generated_per_round=rd.flt(ta, k, 'age generated per round'),
        overload_time=rd.flt(ta, k, 'overload time'),
        shots_to_overheat=(int(math.ceil(1.0 / rd.flt(ta, k, 'heat generated per round'))) if rd.flt(ta, k, 'heat generated per round') else None),
        shots_to_depleted_battery=(int(math.ceil(1.0 / rd.flt(ta, k, 'age generated per round'))) if rd.flt(ta, k, 'age generated per round') else None),
        projectile=projectile(rd, proj),
    )


def magazine(rd, ma):
    k = 'WeaponMagazine'
    reload_t = rd.flt(ma, k, 'reload time')
    chamber = rd.flt(ma, k, 'chamber time')
    return dict(rounds_recharged=rd.i16(ma, k, 'rounds recharged'), rounds_total_initial=rd.i16(ma, k, 'rounds total initial'),
                rounds_reserved_maximum=rd.i16(ma, k, 'rounds reserved maximum'), rounds_loaded_maximum=rd.i16(ma, k, 'rounds loaded maximum'),
                reload_time=reload_t, reload_ticks=ticks(reload_t), rounds_reloaded=rd.i16(ma, k, 'rounds reloaded'),
                chamber_time=chamber, chamber_ticks=ticks(chamber),
                flags=flags(rd.u32(ma, k, 'flags'), ['wastes rounds when reloaded', 'every round must be chambered']))


def weapon(asset, stem):
    cache = common.weapon_cache(stem)
    rd = Reader(cache)
    wt = cache.tag('weap', 'weapons\\%s\\%s' % (stem, stem))
    a = wt.address
    k = 'Weapon'
    heat_loss = rd.flt(a, k, 'heat loss rate')
    ready = rd.flt(a, k, 'ready time')
    zoom_levels = rd.i16(a, k, 'zoom levels')
    melee = rd.dep(a, k, 'player melee damage')
    mags = [magazine(rd, ma) for ma in rd.block(a, k, 'magazines', 'WeaponMagazine', 2)]
    trigs = [trigger(rd, ta, i) for i, ta in enumerate(rd.block(a, k, 'triggers', 'WeaponTrigger', 2))]
    wflags = rd.u32(a, k, 'weapon flags')
    out = dict(
        asset=asset, tag=wt.name, cache=cache.name + '.map',
        weapon_type=WEAPON_TYPE[rd.u16(a, k, 'weapon type')],
        biped_animation_class=BIPED_CLASS[stem],
        flags=flags(wflags, ['vertical heat display', 'mutually exclusive triggers', 'attacks automatically on bump', 'must be readied',
                             "doesn't count toward maximum", 'aim assists only when zoomed', 'prevents grenade throwing', 'must be picked up',
                             'holds triggers when dropped', 'prevents melee attack', 'detonates when dropped', 'cannot fire at maximum age',
                             'secondary trigger overrides grenades', 'does not depower active camo in multilplayer',
                             'enables integrated night vision', 'ais use weapon melee damage', 'prevents crouching', 'uses 3rd person camera']),
        ready_time=ready, ready_ticks=ticks(ready),
        heat=dict(recovery_threshold=rd.flt(a, k, 'heat recovery threshold'), overheated_threshold=rd.flt(a, k, 'overheated threshold'),
                  detonation_threshold=rd.flt(a, k, 'heat detonation threshold'), detonation_fraction=rd.flt(a, k, 'heat detonation fraction'),
                  loss_rate_per_second=heat_loss, loss_per_tick=r(heat_loss / TICK_HZ, 5),
                  seconds_full_to_zero=(r(1.0 / heat_loss, 2) if heat_loss else None),
                  ticks_full_to_zero=(ticks(1.0 / heat_loss) if heat_loss else None),
                  illumination=rd.flt(a, k, 'heat illumination')),
        age=dict(heat_recovery_penalty=rd.flt(a, k, 'age heat recovery penalty'), rate_of_fire_penalty=rd.flt(a, k, 'age rate of fire penalty'),
                 misfire_start=rd.flt(a, k, 'age misfire start'), misfire_chance=rd.flt(a, k, 'age misfire chance')),
        reticle_ranges=dict(near=rd.flt(a, k, 'near reticle range'), far=rd.flt(a, k, 'far reticle range'), intersection=rd.flt(a, k, 'intersection reticle range')),
        zoom=dict(levels=zoom_levels, magnification_range=rd.bounds(a, k, 'zoom magnification range'),
                  fov_scale_per_level=[r(1.0 / m, 4) for m in rd.bounds(a, k, 'zoom magnification range') if m] if zoom_levels else []),
        autoaim=dict(angle_deg=deg(rd.flt(a, k, 'autoaim angle')), range=rd.flt(a, k, 'autoaim range'),
                     magnetism_angle_deg=deg(rd.flt(a, k, 'magnetism angle')), magnetism_range=rd.flt(a, k, 'magnetism range'),
                     deviation_angle_deg=deg(rd.flt(a, k, 'deviation angle')), only_when_zoomed=bool(wflags & (1 << 5))),
        movement=dict(forward_penalty=rd.flt(a, k, 'forward movement penalty'), sideways_penalty=rd.flt(a, k, 'sideways movement penalty')),
        light=dict(power_on_time=rd.flt(a, k, 'light power on time'), power_off_time=rd.flt(a, k, 'light power off time')),
        melee=dict(damage=damage_effect(rd, melee), response=(rd.dep(a, k, 'player melee response') or type('x', (), {'name': None})).name,
                   range_note='melee reach is engine-side (units.c melee: ~0.5-0.6 world units lunge), not a weapon field'),
        magazines=mags, triggers=trigs,
        active_camo_ding=rd.flt(a, k, 'active camo ding'), active_camo_regrowth_rate=rd.flt(a, k, 'active camo regrowth rate'),
    )
    out['animation_times'] = animation_times(cache, wt)
    out['gba_notes'] = notes(out)
    return out


def animation_times(cache, wt):
    """First-person clip lengths (30 fps source) - the engine uses these where the tag's
    ready/reload/chamber times are 0 (sniper reload, every weapon's ready)."""
    wf = cache.fields('Weapon')
    graph = cache.dependency(wt.address + wf['first person animations'], 'antr')
    if graph is None:
        return {}
    kf = cache.fields('ModelAnimationsAnimation')
    out = {}
    for a in cache.block(graph.address + cache.fields('ModelAnimations')['animations'], 'ModelAnimationsAnimation', 512):
        name = cache.string(a)
        if not name.startswith('first-person '):
            continue
        frames = struct.unpack('<H', cache.read(a + kf['frame count'], 2))[0]
        out[name.removeprefix('first-person ')] = dict(frames=frames, seconds=r(frames / 30.0, 3), ticks=frames)
    return out


def notes(w):
    n = []
    t0 = w['triggers'][0] if w['triggers'] else None
    if t0:
        if t0['acceleration_time'] or t0['deceleration_time']:
            n.append('rate-of-fire spin-up/down (%.2fs/%.2fs): step the per-tick fire interval linearly between the two bounds' % (t0['acceleration_time'], t0['deceleration_time']))
        if t0['error'][1] > t0['error'][0]:
            n.append('bloom: error grows toward %.3f over %d ticks of firing and decays over %d ticks; use an 8.8 fixed-point error accumulator' % (t0['error'][1], t0['error_acceleration_ticks'], t0['error_deceleration_ticks']))
        if t0['projectiles_per_shot'] > 1:
            n.append('%d projectiles per shot in a %s of %.1f deg: cast %d rays per shot or 1 ray with a widened hit cone' % (t0['projectiles_per_shot'], t0['distribution_function'], t0['distribution_angle_deg'], t0['projectiles_per_shot']))
        p = t0['projectile']
        if p:
            if p['guided_angular_velocity_deg_per_s']:
                n.append('homing: turn toward the target at most %.2f deg per tick (source %.1f deg/s)' % (p['guided_angular_velocity_deg_per_tick'], p['guided_angular_velocity_deg_per_s']))
            if p['final_velocity'] != p['initial_velocity']:
                n.append('projectile decelerates %.2f -> %.2f u/s over its range: GBA may use a constant speed and the mean' % (p['initial_velocity'], p['final_velocity']))
            if p['air_gravity_scale']:
                n.append('ballistic (gravity scale %.2f): integrate z velocity per tick' % p['air_gravity_scale'])
            d = p['impact_damage'] or p['attached_detonation_damage']
            if d and d['radius'][1] > 0:
                n.append('area damage: linear falloff from %.2f at core radius %.2f to the lower bound at %.2f; a 2-ring approximation (full/half) is acceptable' % (d['damage_upper_bound'][1] or d['damage_upper_bound'][0], d['aoe_core_radius'], d['radius'][1]))
            if p['super_combining']:
                n.append('super-combine: the engine constant is %d attached needles; the 7th attaching needle (count >= 6 already stuck) fires the super detonation; attached needles otherwise detonate after their timer' % SUPER_DETONATION_PROJECTILE_COUNT)
        if t0['heat_generated_per_round']:
            n.append('heat: +%.3f per round, -%.4f per tick; overheats at %.2f, fires again below %.2f' % (t0['heat_generated_per_round'], w['heat']['loss_per_tick'], w['heat']['overheated_threshold'], w['heat']['recovery_threshold']))
        if t0['age_generated_per_round']:
            n.append('battery: +%.4f age per round (%d shots); misfires start at age %.2f' % (t0['age_generated_per_round'], t0['shots_to_depleted_battery'] or 0, w['age']['misfire_start']))
        if t0['charging_time']:
            n.append('charge: hold %d ticks to charge, %s after %d charged ticks' % (t0['charging_ticks'], t0['overcharged_action'], t0['charged_ticks']))
        if not t0['rounds_per_second'][1]:
            n.append('rate of fire 0 in the tag = uncapped semi-automatic: limited by trigger pulls and the fire-1 clip (%s frames); cap at ~5 shots/s (6 ticks)' % (w['animation_times'].get('fire-1', {}).get('frames')))
    for m in w['magazines']:
        if m['rounds_loaded_maximum'] and not m['reload_time']:
            n.append('reload time 0 in the tag: the engine runs the reload-empty/full clips (%s / %s frames = ticks)' % (w['animation_times'].get('reload-empty', {}).get('frames'), w['animation_times'].get('reload-full', {}).get('frames')))
    if not w['ready_time']:
        n.append('ready time 0 in the tag: weapon swap takes the first-person ready clip (%s frames = ticks)' % w['animation_times'].get('ready', {}).get('frames'))
    if w['zoom']['levels']:
        n.append('zoom: %d level(s), FOV scale %s; the GBA world renderer may fake zoom by narrowing the FOV table' % (w['zoom']['levels'], w['zoom']['fov_scale_per_level']))
    n.append('autoaim %.1f deg / %.0f u and magnetism %.1f deg / %.0f u: implement as a yaw/pitch nudge toward the closest target inside the cone' % (w['autoaim']['angle_deg'], w['autoaim']['range'], w['autoaim']['magnetism_angle_deg'], w['autoaim']['magnetism_range']))
    return n


def key_numbers(w):
    t = w['triggers'][0]
    p = t['projectile'] or {}
    d = (p.get('impact_damage') or p.get('attached_detonation_damage') or {})
    mag = w['magazines'][0] if w['magazines'] else {}
    per_shot = t['projectiles_per_shot'] or 1
    anim = w['animation_times']
    return dict(rounds_per_second=t['rounds_per_second'], ticks_per_round=t['ticks_per_round'],
                ready_clip_ticks=anim.get('ready', {}).get('frames'),
                reload_clip_ticks=[anim.get('reload-empty', {}).get('frames'), anim.get('reload-full', {}).get('frames')],
                projectiles_per_shot=per_shot,
                magazine=mag.get('rounds_loaded_maximum'), reload_ticks=mag.get('reload_ticks'), chamber_ticks=mag.get('chamber_ticks'),
                ready_ticks=w['ready_ticks'],
                damage_per_projectile=d.get('damage_upper_bound'),
                damage_vs_shield=d.get('typical_vs_shield'), damage_vs_flesh=d.get('typical_vs_flesh'),
                aoe_radius=(d.get('radius') or [0, 0])[1],
                velocity=p.get('initial_velocity'), velocity_per_tick=p.get('initial_velocity_per_tick'),
                headshots=d.get('headshots'), heat_per_round=t['heat_generated_per_round'],
                age_per_round=t['age_generated_per_round'], zoom_levels=w['zoom']['levels'])


def main():
    weapons = {}
    for asset, stem in WEAPONS:
        weapons[asset] = weapon(asset, stem)
    summary = {a: key_numbers(w) for a, w in weapons.items()}
    data = dict(
        schema='HCE-GBA-WEAPON-TUNING-1', tick_hz=TICK_HZ,
        units='seconds, Halo world units (1 unit ~ 3.048 m), radians in source; *_ticks / *_per_tick / *_deg are the 30 Hz conversions',
        super_detonation_projectile_count=SUPER_DETONATION_PROJECTILE_COUNT,
        super_detonation_source='halo-matching-decomp items/projectiles.c: SUPER_DETONATION_PROJECTILE_COUNT = 6 (engine constant; the 7th attached needle super-explodes)',
        key_numbers=summary, weapons=weapons,
    )
    p = out_path('weapons/tuning.json')
    p.write_text(json.dumps(data, indent=2) + '\n')
    print('%-16s %-9s %-4s %-12s %-6s %-14s %-8s %-8s %-7s %s' % ('weapon', 'rps', 'mag', 'reload(tag/clip)', 'ready', 'dmg/proj', 'vs shld', 'vs flesh', 'aoe', 'vel u/s'))
    for a, s in summary.items():
        print('%-16s %-9s %-4s %-12s %-6s %-14s %-8s %-8s %-7s %s' % (a, '%s-%s' % tuple(s['rounds_per_second']), s['magazine'],
                                                                 '%s/%s' % (s['reload_ticks'], s['reload_clip_ticks'][0] or s['reload_clip_ticks'][1]), s['ready_clip_ticks'],
                                                                 s['damage_per_projectile'], s['damage_vs_shield'], s['damage_vs_flesh'], s['aoe_radius'], s['velocity']))
    return data


if __name__ == '__main__':
    main()
