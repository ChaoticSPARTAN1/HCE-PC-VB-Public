"""Resolve equipped-weapon ready/melee cues from owned animation references.

The runtime keeps source permutation zero for these one-shots. Every source
permutation is listed in the binding receipt; no sound is substituted for an
empty animation sound slot. PC-only weapons resolve against the retail PC cache.
"""
import struct
import xbox_sound as xs

WEAPONS = (
    ('pistol', 'pistol'), ('assault_rifle', 'assault rifle'),
    ('sniper_rifle', 'sniper rifle'), ('rocket_launcher', 'rocket launcher'),
    ('needler', 'needler'), ('plasma_rifle', 'plasma rifle'),
    ('shotgun', 'shotgun'), ('plasma_pistol', 'plasma pistol'),
    ('fuel_rod', 'plasma_cannon'), ('flamethrower', 'flamethrower'),
)
REVISION = 'owned-fp-ready-melee-material-v1'


def signed_short(cache, address):
    return struct.unpack('<h', cache.read(address, 2))[0]


def resolve(add):
    """Append source rows through bindings.add and return the runtime contract."""
    report = dict(revision=REVISION, permutation_policy='source permutation zero; full waveform', weapons=[])
    for key, stem in WEAPONS:
        cache = xs.cache('pc:dangercanyon' if key in ('fuel_rod', 'flamethrower') else 'beavercreek')
        weapon = cache.tag('weap', 'weapons\\' + stem + '\\' + stem)
        graph = cache.dependency(weapon.address + cache.fields('Weapon')['first person animations'], 'antr')
        if graph is None:
            raise ValueError('Missing first-person source graph: ' + key)
        refs = cache.block(graph.address + cache.fields('ModelAnimations')['sound references'],
                           'ModelAnimationsAnimationGraphSoundReference', 256)
        animations = cache.block(graph.address + cache.fields('ModelAnimations')['animations'],
                                 'ModelAnimationsAnimation', 512)
        fields = cache.fields('ModelAnimationsAnimation')
        record = dict(weapon=key, cache=cache.name, tag=weapon.name, graph=graph.name, actions={})
        for action in ('ready', 'melee'):
            clip = 'first-person ' + action
            matches = [at for at in animations if cache.string(at) == clip]
            if len(matches) != 1:
                raise ValueError('Expected one source animation for ' + key + ' ' + clip)
            at = matches[0]
            index = signed_short(cache, at + fields['sound'])
            frame = signed_short(cache, at + fields['sound frame index'])
            count = signed_short(cache, at + fields['frame count'])
            entry = dict(clip=clip, frames=count, sound_index=index, sound_frame=frame, tag=None, event=None)
            if index != -1:
                if not 0 <= index < len(refs):
                    raise ValueError('Invalid animation sound index: ' + key + ' ' + clip)
                sound = cache.dependency(refs[index], 'snd!')
                if sound is None:
                    raise ValueError('Animation points at an empty sound reference: ' + key + ' ' + clip)
                if frame != 0:
                    raise ValueError('Nonzero ready/melee sound frame requires a runtime timer: ' + key + ' ' + clip)
                tag = xs.SoundTag(cache, sound.name)
                if not tag.permutations:
                    raise ValueError('Animation sound has no permutations: ' + key + ' ' + clip)
                event = add('weapon_' + action + '_' + key, cache, sound, 'foley',
                            weapon.name + ' first person animations -> ' + graph.name + ' ' + clip +
                            ' sound[%d] at source frame %d; source permutation zero' % (index, frame))
                entry.update(tag=sound.name, event=event,
                             permutations=[dict(index=i, name=p['name']) for i, p in enumerate(tag.permutations)])
            record['actions'][action] = entry
        # A ready effect may emit additional sound parts. Do not silently omit
        # one if future source data adds it; this renderer currently handles the
        # animation cue and the ready effects in these caches contain no audio.
        effect = cache.dependency(weapon.address + cache.fields('Weapon')['ready effect'])
        record['ready_effect'] = effect.name if effect else None
        record['ready_effect_parts'] = []
        if effect:
            if effect.group_name != 'effe':
                raise ValueError('Unsupported weapon ready effect: ' + key)
            for event in cache.block(effect.address + cache.fields('Effect')['events'], 'EffectEvent', 64):
                for part in cache.block(event + cache.fields('EffectEvent')['parts'], 'EffectPart', 64):
                    dependency = cache.dependency(part + cache.fields('EffectPart')['type'])
                    if dependency:
                        record['ready_effect_parts'].append(dict(group=dependency.group_name, tag=dependency.name))
                        if dependency.group_name in ('snd!', 'lsnd', 'effe'):
                            raise ValueError('Additional ready-effect sound needs an explicit contract: ' + key)
        report['weapons'].append(record)

    cache = xs.cache('beavercreek')
    globals_tag = cache.tag('matg', r'globals\globals')
    info = cache.block(globals_tag.address + cache.fields('Globals')['multiplayer information'],
                       'GlobalsMultiplayerInformation', 4)
    if len(info) != 1:
        raise ValueError('Ambiguous multiplayer unit for melee sound response')
    unit = cache.dependency(info[0] + cache.fields('GlobalsMultiplayerInformation')['unit'])
    collision = cache.dependency(unit.address + cache.fields('Object')['collision model'], 'coll')
    collision_fields = cache.fields('ModelCollisionGeometry')
    body_materials = [signed_short(cache, at + cache.fields('ModelCollisionGeometryMaterial')['material type'])
                      for at in cache.block(collision.address + collision_fields['materials'],
                                            'ModelCollisionGeometryMaterial', 64)]
    if len(set(body_materials)) != 1:
        raise ValueError('Melee capsule response requires a uniform source body material')
    shield_material = signed_short(cache, collision.address + collision_fields['shield material type'])
    materials = cache.block(globals_tag.address + cache.fields('Globals')['materials'], 'GlobalsMaterial', 64)
    impacts = dict(unit=unit.name, collision=collision.name, materials={})
    for label, index in (('body', body_materials[0]), ('shield', shield_material)):
        if not 0 <= index < len(materials):
            raise ValueError('Invalid multiplayer melee response material: ' + label)
        sound = cache.dependency(materials[index] + cache.fields('GlobalsMaterial')['melee hit sound'], 'snd!')
        event = add('weapon_melee_hit_' + label, cache, sound, 'impact',
                    unit.name + ' collision ' + collision.name + ' ' + label + ' material[%d] -> globals melee hit sound' % index) if sound else None
        impacts['materials'][label] = dict(material=index, tag=sound.name if sound else None, event=event)
    report['melee_impact'] = impacts
    return report


def header(report, event_names):
    """Generate event tables from the checked binding receipt, never tag paths."""
    if report.get('revision') != REVISION or [row['weapon'] for row in report['weapons']] != [row[0] for row in WEAPONS]:
        raise ValueError('Missing/stale per-weapon action audio receipt; rerun the installer audio stage')
    def index(event):
        return event_names.index(event) if event is not None else -1
    rows = [[index(row['actions'][action]['event']) for action in ('ready', 'melee')] for row in report['weapons']]
    impacts = [index(report['melee_impact']['materials'][kind]['event']) for kind in ('body', 'shield')]
    return ['static const short weapon_action_sfx[10][2] = {%s}; // ready, melee: owned animation sound slots' %
            ','.join('{%d,%d}' % tuple(row) for row in rows),
            'static const short weapon_melee_hit_sfx[2] = {%d,%d}; // owned MP collision body/shield material response' % tuple(impacts)]
