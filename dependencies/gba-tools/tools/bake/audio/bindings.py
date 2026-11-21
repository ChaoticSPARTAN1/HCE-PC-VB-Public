"""Resolve multiplayer and mounted-weapon audio through owned tag dependencies."""
import re
import struct

import xbox_sound as xs
import engine_contract
import weapon_actions

VEHICLES = (
    ('warthog', 'bloodgulch', r'vehicles\warthog\warthog'),
    ('rwarthog', 'deathisland', r'vehicles\rwarthog\rwarthog'),
    ('ghost', 'bloodgulch', r'vehicles\ghost\ghost_mp'),
    ('scorpion', 'bloodgulch', r'vehicles\scorpion\scorpion_mp'),
    ('banshee', 'deathisland', r'vehicles\banshee\banshee_mp'),
    ('turret', 'deathisland', r'vehicles\c gun turret\c gun turret_mp'),
    ('wraith', 'pc:a50', r'vehicles\wraith\wraith'),
)


def effect_sounds_event(cache,event):
    sounds=[]
    for part in cache.block(event+cache.fields('EffectEvent')['parts'],'EffectPart',64):
        dep=cache.dependency(part+cache.fields('EffectPart')['type'])
        if dep and dep.group_name=='snd!':
            fields=cache.fields('EffectPart')
            if any(struct.unpack('<H',cache.read(part+fields[field],2))[0] for field in ('create in','violence mode','flags')):
                raise ValueError('Conditional Wraith sound part requires a separate group contract')
            sounds.append(dep)
    return sounds


def effect_sounds(cache, effect):
    if effect.group_name == 'snd!':
        return [effect]
    if effect.group_name != 'effe':
        return []
    sounds = []
    for event in cache.block(effect.address + cache.fields('Effect')['events'], 'EffectEvent', 64):
        for part in cache.block(event + cache.fields('EffectEvent')['parts'], 'EffectPart', 64):
            dep = cache.dependency(part + cache.fields('EffectPart')['type'])
            if dep and dep.group_name == 'snd!' and dep.name not in [s.name for s in sounds]:
                sounds.append(dep)
    return sounds


def resolve(base_rows):
    rows = list(base_rows)
    groups = []
    names = {r[0] for r in rows}
    by_source = {(r[1], r[2]): r[0] for r in rows}
    report = {'multiplayer': [], 'vehicles': {}}

    def add(name, cache, tag, klass, note, loop=False):
        if name in names:
            return name
        extra = {'preserve': True}
        if loop:
            extra['native_loop'] = True
        existing = by_source.get((cache.name, tag.name))
        if existing and not loop:
            extra['alias'] = existing
        rows.append((name, cache.name, tag.name, 0, klass, None, note, extra))
        names.add(name)
        by_source.setdefault((cache.name, tag.name), name)
        return name

    c = xs.cache('beavercreek')
    globals_tag = c.tag('matg', r'globals\globals')
    for block in c.block(globals_tag.address + c.fields('Globals')['multiplayer information'], 'GlobalsMultiplayerInformation', 4):
        unit = c.dependency(block + c.fields('GlobalsMultiplayerInformation')['unit'])
        report['character'] = {'unit': unit.name if unit else None, 'dialogue': None, 'fields': {}}
        if unit:
            variants = c.block(unit.address + c.fields('Unit')['dialogue variants'], 'UnitDialogueVariant', 16)
            if variants:
                dialogue = c.dependency(variants[0] + c.fields('UnitDialogueVariant')['dialogue'])
                if dialogue:
                    report['character']['dialogue'] = dialogue.name
                    for field, event in (('death quiet', 'death'), ('death violent', 'death_violent'),
                                         ('death falling', 'death_falling'), ('pain body minor', 'pain_minor'),
                                         ('pain body major', 'pain_major'), ('pain shield', 'pain_shield')):
                        sound = c.dependency(dialogue.address + c.fields('Dialogue')[field], 'snd!')
                        report['character']['fields'][field] = {'tag': sound.name if sound else None, 'event': event if sound else None}
                        if sound:
                            row = (event, c.name, sound.name, 0, 'feedback', None,
                                   '%s dialogue -> %s %s' % (unit.name, dialogue.name, field),
                                   {'preserve': True, 'permutations': 'all'})
                            rows = [row if r[0] == event else r for r in rows] if event in names else rows + [row]
                            names.add(event)
        for index, at in enumerate(c.block(block + c.fields('GlobalsMultiplayerInformation')['sounds'], 'GlobalsSound', 60)):
            sound = c.dependency(at, 'snd!')
            if not sound:
                report['multiplayer'].append({'slot': index, 'tag': None, 'event': None})
                continue
            event = by_source.get((c.name, sound.name))
            if event is None:
                stem = re.sub(r'[^a-z0-9]+', '_', sound.name.rsplit('\\', 1)[-1].lower()).strip('_')
                name = 'respawn_finish' if stem == 'player_respawn' else 'mp_' + stem
                event = add(name, c, sound, 'announcer' if 'dialog' in sound.name.split(chr(92)) else 'ui',
                            'globals multiplayer information sounds[%d]' % index)
            report['multiplayer'].append({'slot': index, 'tag': sound.name, 'event': event})

    for key, cache_name, path in VEHICLES:
        c = xs.cache(cache_name)
        vehicle = c.tag('vehi', path)
        record = {'cache': cache_name, 'tag': path, 'triggers': [], 'loops': [], 'impacts': []}
        if key == 'wraith':
            projectile = c.tag('proj', r'vehicles\wraith\wraith mortar')
            effect = c.dependency(projectile.address + c.fields('Projectile')['effect'], 'effe')
            record['explosion_events'] = [add('vehicle_wraith_explode_%d' % i, c, sound, 'explosion',
                    projectile.name + ' effect -> ' + effect.name) for i, sound in enumerate(effect_sounds(c, effect))]
            record['projectile_loops'] = []
            for attachment in c.block(projectile.address + c.fields('Object')['attachments'], 'ObjectAttachment', 32):
                looping=c.dependency(attachment + c.fields('ObjectAttachment')['type'])
                if not looping or looping.group_name!='lsnd':continue
                for track in c.block(looping.address+c.fields('SoundLooping')['tracks'],'SoundLoopingTrack',16):
                    sound=c.dependency(track+c.fields('SoundLoopingTrack')['loop'],'snd!')
                    if sound:
                        event=add('vehicle_wraith_projectile_loop',c,sound,'ambient',
                                  projectile.name+' attachment -> '+looping.name+' loop',True)
                        record['projectile_loops'].append(dict(tag=looping.name,sound=sound.name,event=event))
        for wi, at in enumerate(c.block(vehicle.address + c.fields('Vehicle')['weapons'], 'UnitWeapon', 16)):
            weapon = c.dependency(at, 'weap')
            if not weapon:
                continue
            for ti, trigger in enumerate(c.block(weapon.address + c.fields('Weapon')['triggers'], 'WeaponTrigger', 4)):
                found = []
                for effect in c.block(trigger + c.fields('WeaponTrigger')['firing effects'], 'WeaponTriggerFiringEffect', 32):
                    fx = c.dependency(effect + c.fields('WeaponTriggerFiringEffect')['firing effect'])
                    if fx:
                        found.extend(effect_sounds(c, fx))
                events = []
                for si, sound in enumerate(found):
                    name = 'vehicle_%s_fire_%d' % (key, ti)
                    if si:
                        name += '_%d' % si
                    events.append(add(name, c, sound, 'fire',
                                      '%s weapons[%d] -> %s trigger[%d] firing effect sound' % (path, wi, weapon.name, ti)))
                trigger_record={'weapon': weapon.name, 'trigger': ti, 'events': events}
                if key=='wraith' and ti==0:
                    # Both source sounds are emitted by event zero at the same
                    # instant. Keep their relative source PCM levels in one
                    # mixer voice so one layer cannot be lost under voice load.
                    if len(found)!=2:raise ValueError('Wraith firing effect no longer has its two source layers')
                    for effect_row in c.block(trigger+c.fields('WeaponTrigger')['firing effects'],'WeaponTriggerFiringEffect',32):
                        fx=c.dependency(effect_row+c.fields('WeaponTriggerFiringEffect')['firing effect'])
                        if not fx or fx.group_name!='effe':raise ValueError('Unsupported Wraith launch effect')
                        for source_event in c.block(fx.address+c.fields('Effect')['events'],'EffectEvent',32):
                            sounds=effect_sounds_event(c,source_event)
                            if sounds:
                                fields=c.fields('EffectEvent')
                                delay=struct.unpack('<2f',c.read(source_event+fields['delay bounds'],8))
                                skip=struct.unpack('<f',c.read(source_event+fields['skip fraction'],4))[0]
                                if any(delay) or skip:raise ValueError('Wraith launch sound timing changed; update its group contract')
                    name='vehicle_wraith_fire_group'
                    mix=[dict(cache=c.name,tag=sound.name,permutation=0,delay_seconds=0) for sound in found]
                    groups.append((name,c.name,found[0].name,0,'fire',None,
                                   'Atomic playback of both simultaneous owned Wraith firing-effect sound parts',
                                   dict(preserve=True,mix_sources=mix)))
                    names.add(name);trigger_record['group_event']=name
                record['triggers'].append(trigger_record)
        for ai, attachment in enumerate(c.block(vehicle.address + c.fields('Vehicle')['attachments'], 'ObjectAttachment', 64)):
            dep = c.dependency(attachment + c.fields('ObjectAttachment')['type'])
            if not dep or dep.group_name != 'lsnd':
                continue
            for ti, track in enumerate(c.block(dep.address + c.fields('SoundLooping')['tracks'], 'SoundLoopingTrack', 4)):
                info = {'tag': dep.name, 'track': ti, 'gain': struct.unpack('<f', c.read(track + c.fields('SoundLoopingTrack')['gain'], 4))[0], 'events': {},
                        'scale': engine_contract.attachment(c, vehicle, attachment), 'phase_modifiers': {}}
                for field in ('start', 'loop', 'end', 'alternate loop', 'alternate end'):
                    sound = c.dependency(track + c.fields('SoundLoopingTrack')[field], 'snd!')
                    if sound:
                        info['phase_modifiers'][field] = engine_contract.phase(c, sound)
                        label = 'vehicle_%s_engine_%d_%d_%s' % (key, ai, ti, field.replace(' ', '_'))
                        info['events'][field] = add(label, c, sound, 'ambient' if 'loop' in field else 'foley',
                                                  '%s attachment[%d] -> %s track[%d] %s' % (path, ai, dep.name, ti, field), 'loop' in field)
                record['loops'].append(info)
        for field in ('suspension sound', 'crash sound'):
            sound = c.dependency(vehicle.address + c.fields('Vehicle')[field], 'snd!')
            if sound:
                name = add('vehicle_%s_%s' % (key, field.split()[0]), c, sound, 'impact', '%s %s' % (path, field))
                record['impacts'].append({'field': field, 'tag': sound.name, 'event': name})
        report['vehicles'][key] = record
    rows.extend(groups)  # append new groups without changing existing event IDs
    report['weapon_actions'] = weapon_actions.resolve(add)
    expanded = []
    for row in rows:
        extra = row[7] if len(row) > 7 else {}
        if extra.get('permutations') == 'all':
            count = len(xs.SoundTag(xs.cache(row[1]), row[2]).permutations)
            variations = [row[0]] + [row[0] + '_perm_%d' % i for i in range(1, count)]
            expanded.append(row[:7] + ({**extra, 'variation_events': variations},))
            for i in range(1, count):
                expanded.append((variations[i], row[1], row[2], i, row[4], None, row[6], {'preserve': True}))
        else:
            expanded.append(row)
    return expanded, report
