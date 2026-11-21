"""Muzzle emitters resolved from owned firing effects and camera applicability."""
import struct

import halo

_CACHE = {}


def source_layers(cache, first_person, variant=0, stem='assault rifle'):
    key = cache.name, first_person, variant, stem
    if key in _CACHE: return _CACHE[key]
    if stem not in ('assault rifle', 'pistol', 'plasma rifle'):raise ValueError('Unsupported source flash recipe: '+stem)
    weapon = cache.tag('weap', 'weapons\\'+stem+'\\'+stem)
    trigger = cache.block(weapon.address + cache.fields('Weapon')['triggers'], 'WeaponTrigger', 8)[0]
    firing = cache.block(trigger + cache.fields('WeaponTrigger')['firing effects'], 'WeaponTriggerFiringEffect', 16)[0]
    effect = cache.dependency(firing + cache.fields('WeaponTriggerFiringEffect')['firing effect'], 'effe')
    pf, ef = cache.fields('Particle'), cache.fields('EffectParticle')
    layers = []
    for event in cache.block(effect.address + cache.fields('Effect')['events'], 'EffectEvent', 32):
        for row in cache.block(event + cache.fields('EffectEvent')['particles'], 'EffectParticle', 128):
            particle = cache.dependency(row + ef['particle type'])
            prefix={'assault rifle':'flash h ar', 'pistol':'flash h pistol',
                    'plasma rifle':'flash c generic'}[stem]
            if not particle or not particle.name.rsplit('\\', 1)[-1].startswith(prefix): continue
            rd = lambda field, fmt: struct.unpack(fmt, cache.read(row + ef[field], struct.calcsize(fmt)))
            create = rd('create', '<H')[0]
            if create == (2 if first_person else 1): continue
            low, high = rd('count', '<2h')
            if high <= 0: continue
            bitmap = cache.dependency(particle.address + pf['bitmap'], 'bitm')
            first, count = struct.unpack('<2h', cache.read(particle.address + pf['first sequence index'], 4))
            orient = struct.unpack('<H', cache.read(particle.address + pf['orientation'], 2))[0]
            lo,hi = rd('radius', '<2f')
            tint = rd('tint lower bound', '<4f')
            layer = dict(part=particle.name.rsplit('\\',1)[-1],
                         particle=particle.name,bitmap=bitmap.name,
                         seq=first + ((variant + len(layers)) % max(1,count)),
                         orient={0:'screen',1:'parallel',2:'perpendicular'}[orient],
                         r=(lo+hi)/2,tint=tint[1:],gain=tint[0],
                         offset=rd('relative offset','<3f'),
                         direction=rd('relative direction vector','<3f'),
                         camera_mode=create)
            layers.append(layer)
    minimum={'assault rifle':7, 'pistol':3, 'plasma rifle':5}[stem]
    if len(layers) < minimum: raise ValueError('Source flash ray/center emitters missing: '+stem)
    _CACHE[key] = layers
    return layers
