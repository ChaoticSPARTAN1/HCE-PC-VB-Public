"""Owned PC flame particles and the explicit GBA spatial/alpha reduction.

This module does not implement or borrow an outside game's particle engine.
The source bitmap, registration, state bounds and blend modes remain in the
contract, so the smaller runtime representation cannot masquerade as exact HEK
particle simulation.
"""
import hashlib
import json
import struct
import sys
from pathlib import Path

from PIL import Image

BAKE = Path(__file__).resolve().parent / 'bake'
sys.path.insert(0, str(BAKE / 'audio'))
sys.path.insert(0, str(BAKE))

CLOUD = r'weapons\flamethrower\bitmaps\cloud fire'
WEAPON = r'weapons\flamethrower\flamethrower'
SYSTEMS = ('defoliant', 'defoliant2', 'fp_defoliant2', 'fp_defoliant3')
SIZE, FRAMES = 18, 60
BAYER = ((0, 8, 2, 10), (12, 4, 14, 6), (3, 11, 1, 9), (15, 7, 13, 5))


def _values(cache, address, kind, field, count=1, fmt='f'):
    return list(cache.value(address, kind, field, '<' + str(count) + fmt))


def particle_system(cache, name):
    tag = cache.tag('pctl', 'weapons\\flamethrower\\effects\\' + name)
    kind = 'ParticleSystem'
    types = cache.block(tag.address + cache.fields(kind)['particle types'], 'ParticleSystemType', 16)
    if len(types) != 1:
        raise ValueError('Unexpected PC flame particle type count')
    at = types[0]; kind = 'ParticleSystemType'; fields = cache.fields(kind)
    result = {'tag': tag.name, 'flags': _values(cache, at, kind, 'flags', fmt='I')[0],
              'complex_sprite_render_mode': _values(cache, at, kind, 'complex sprite render mode', fmt='H')[0],
              'radius': _values(cache, at, kind, 'radius')[0], 'states': []}
    constants = cache.block(at + fields['physics constants'], 'ParticleSystemPhysicsConstant', 16)
    result['jet_constants'] = [_values(cache, p, 'ParticleSystemPhysicsConstant', 'k')[0] for p in constants]
    type_states = cache.block(at + fields['states'], 'ParticleSystemTypeStates', 16)
    result['scale_multiplier'] = _values(cache, type_states[0], 'ParticleSystemTypeStates', 'scale multiplier')[0]
    result['creation_rate'] = _values(cache, type_states[0], 'ParticleSystemTypeStates', 'particle creation rate')[0]
    result['type_radius_multiplier'] = _values(cache, type_states[0], 'ParticleSystemTypeStates', 'radius multiplier')[0]
    for st in cache.block(at + fields['particle states'], 'ParticleSystemTypeParticleState', 32):
        kind = 'ParticleSystemTypeParticleState'; sf = cache.fields(kind)
        row = {'name': cache.string(st + sf['name'])}
        for field in ('duration bounds', 'transition time bounds', 'scale', 'animation rate'):
            row[field] = _values(cache, st, kind, field, 2)
        for field in ('color 1', 'color 2'):
            row[field] = _values(cache, st, kind, field, 4)
        row['radius multiplier'] = _values(cache, st, kind, 'radius multiplier')[0]
        physics = cache.dependency(st + sf['point physics'], 'pphy')
        row['point physics'] = {'tag': physics.name}
        for field in ('flags', 'mass scale', 'air friction', 'water friction'):
            row['point physics'][field] = _values(cache, physics.address, 'PointPhysics', field,
                                                fmt='I' if field == 'flags' else 'f')[0]
        for field in ('sequence index', 'framebuffer blend function'):
            row[field] = _values(cache, st, kind, field, fmt='H')[0]
        bitm = cache.dependency(st + sf['bitmaps'], 'bitm')
        row['bitmap'] = bitm.name if bitm else None
        if row['bitmap'] != CLOUD or row['sequence index'] != 0:
            raise ValueError('PC flame bitmap binding changed')
        result['states'].append(row)
    return result


def read_source():
    import pcmap
    cache = pcmap.PCCache('dangercanyon')
    source = cache.sprites(cache.tag('bitm', CLOUD), 0)
    if len(source) != FRAMES or any(im.size != (36, 36) for im, _ in source):
        raise ValueError('Expected all 60 original 36x36 PC flame sprites')
    systems = {name: particle_system(cache, name) for name in SYSTEMS}
    # Match the original animation and marker used by the viewmodel bake.
    import common
    import bake_viewmodels
    fp_cache = common.weapon_cache('flamethrower')
    _, model, graph = bake_viewmodels.weapon_fp(fp_cache, 'flamethrower')
    clip = fp_cache.clip(graph, common.FIRE_CLIPS['flamethrower'])
    frame_index = 0 if common.FIRE_CLIPS['flamethrower'] == 'first-person idle' else max(1, clip.count // 6)
    marker = bake_viewmodels.marker_frame(fp_cache, model, graph, clip, frame_index, 'spawn fire')
    if marker is None:
        raise ValueError('Missing original FP spawn fire marker')
    normalized = fp_cache.sprites(fp_cache.tag('bitm', CLOUD), 0)
    if len(normalized) != FRAMES or any(a.tobytes() != b.tobytes() for (a, _), (b, _) in zip(source, normalized)):
        raise ValueError('PC retail and normalized flame plates disagree')
    frames, records = [], []
    for im, meta in source:
        im = im.convert('RGBA')
        frames.append(im)
        records.append(dict(meta, rgba_sha256=hashlib.sha256(im.tobytes()).hexdigest()))
    return frames, {'schema': 'hce-gba-pc-flame-v1', 'bitmap': CLOUD, 'weapon': WEAPON,
                    'source_cache': 'retail PC dangercanyon', 'source_frame_size': [36, 36],
                    'source_frames': records, 'particle_systems': systems,
                    'fp_nozzle': {'marker': 'spawn fire', 'clip': common.FIRE_CLIPS['flamethrower'],
                                  'frame': frame_index, 'position': list(marker[0]), 'direction': list(marker[1])},
                    'normalized_retail_rgba_equal': True,
                    'source_units': {'scale': 'world units per pixel', 'animation rate': 'frames per second'},
                    'source_registration_note': 'bitmap-normalized registration retained; 0.0703125 x 256 = 18 source pixels',
                    'runtime_frame_size': [SIZE, SIZE], 'runtime_frames': FRAMES,
                    'runtime_visual_lod': {'first_person_emission_divisor': 8, 'world_emission_divisor': 64,
                                           'first_person_particle_cap': 8, 'world_particle_cap_per_actor': 2,
                                           'note': 'GBA presentation budget, not original emission counts; at most14 flame slots of the shared32 FX pool'},
                    'reduction': '2:1 BOX spatial reduction; shared 15 RGB colours; ordered source-alpha coverage; no gain or invented hue',
                    'limitations': ['Visual particles use the existing bounded FX pool and explicit count LOD; damage projectiles remain separate.',
                                    'Alpha-keyed source coverage approximates additive/alpha blending; original blend modes are retained here.',
                                    'Rotational secondary sequence, wind and inherited emitter motion are not implemented by this representation.',
                                    'Primary FP/world attachment states use midpoint bounds; secondary emitters remain unimplemented.',
                                    'Global flipbook phase is a GBA presentation choice, not a claim about original per-particle initial phase.',
                                    'Visual particles use point ray collision rather than the original swept particle radius.']}


def reduce_frames(frames):
    small = [im.resize((SIZE, SIZE), Image.Resampling.BOX) for im in frames]
    rgb = Image.new('RGB', (SIZE * 10, SIZE * 6))
    for i, im in enumerate(small):
        rgb.paste(im.convert('RGB'), ((i % 10) * SIZE, (i // 10) * SIZE))
    q = rgb.quantize(colors=15, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE)
    palette = [[0, 0, 0]] + [q.getpalette()[i:i + 3] for i in range(0, 45, 3)]
    atlas = Image.new('P', rgb.size, 0)
    atlas.putpalette(sum(palette, []) + [0] * (768 - 48))
    indices = []; packed = bytearray()
    for i, im in enumerate(small):
        values = []
        for y in range(SIZE):
            for x in range(SIZE):
                alpha = im.getpixel((x, y))[3]
                value = q.getpixel(((i % 10) * SIZE + x, (i // 10) * SIZE + y)) + 1
                # Original alpha is coverage, including genuine transparent texels.
                if alpha * 16 <= (BAYER[y & 3][x & 3] * 2 + 1) * 128:
                    value = 0
                values.append(value)
                atlas.putpixel(((i % 10) * SIZE + x, (i // 10) * SIZE + y), value)
        indices.extend(values)
        packed.extend(values[j] | (values[j + 1] << 4) for j in range(0, len(values), 2))
    atlas.info['transparency'] = 0
    if len(packed) != FRAMES * SIZE * SIZE // 2:
        raise ValueError('Flame packing length mismatch')
    return atlas, bytes(packed), palette


def source_digest(meta):
    fields = ('bitmap', 'weapon', 'source_cache', 'source_frame_size', 'source_frames',
              'particle_systems', 'fp_nozzle', 'normalized_retail_rgba_equal', 'source_units')
    contract = {key: meta.get(key) for key in fields}
    return hashlib.sha256(json.dumps(contract, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def load(baked):
    """Strict runtime consumer: no procedural fallback or silently stale atlas."""
    folder = Path(baked) / 'sprites'
    meta = json.loads((folder / 'flame_source.json').read_text())
    data = (folder / 'flame_source.4bpp').read_bytes()
    if (meta.get('schema') != 'hce-gba-pc-flame-v1' or meta.get('runtime_frames') != FRAMES or
            meta.get('runtime_frame_size') != [SIZE, SIZE] or len(data) != FRAMES * SIZE * SIZE // 2 or
            hashlib.sha256(data).hexdigest() != meta.get('packed_sha256') or len(meta.get('palette', [])) != 16 or
            len(meta.get('source_frames', [])) != FRAMES or
            any(len(f.get('rgba_sha256', '')) != 64 for f in meta.get('source_frames', [])) or
            not meta.get('normalized_retail_rgba_equal') or not meta.get('fp_nozzle') or
            meta.get('bitmap') != CLOUD or meta.get('weapon') != WEAPON or
            meta.get('source_frame_size') != [36, 36] or
            set(meta.get('particle_systems', {})) != set(SYSTEMS) or
            meta.get('source_contract_sha256') != source_digest(meta)):
        raise ValueError('Missing or stale source-derived PC flame contract')
    with Image.open(folder / 'flame.png') as atlas:
        if atlas.mode != 'P' or atlas.size != (SIZE * 10, SIZE * 6):
            raise ValueError('PC flame atlas shape/palette changed')
        decoded = bytearray()
        for i in range(FRAMES):
            for y in range(SIZE):
                for x in range(0, SIZE, 2):
                    at = (i % 10 * SIZE + x, i // 10 * SIZE + y)
                    a, b = atlas.getpixel(at), atlas.getpixel((at[0] + 1, at[1]))
                    if not (0 <= a < 16 and 0 <= b < 16):
                        raise ValueError('PC flame atlas exceeds packed palette')
                    decoded.append(a | (b << 4))
        if decoded != data or atlas.getpalette()[:48] != sum(meta['palette'], []):
            raise ValueError('PC flame source image and runtime bytes disagree')
    return data, meta


def runtime_contract(meta, nearest):
    """Bounded GBA representation; sample tag bounds at their midpoints.

    Two original attachment systems are represented: the local first-person
    primary jet and the world primary jet. Independent secondary emitters and
    Source hold/transition times are retained; runtime interpolates size/alpha
    and uses ordered palette coverage for the source color transition.
    Record rows: end tick, world width Q8, rate Q8 fps, alpha Q4, hold ticks.
    """
    params, palettes = [], []
    for name in ('fp_defoliant3', 'defoliant'):
        system = meta['particle_systems'][name]
        elapsed = 0.0
        states = system['states']
        for i in range(6):
            st = states[min(i, len(states) - 1)]
            if i < len(states):
                elapsed += (sum(st['duration bounds']) + sum(st['transition time bounds'])) / 2
            width = round(sum(st['scale']) / 2 * 36 * system['scale_multiplier'] * 256)
            rate = round(sum(st['animation rate']) / 2 * 256)
            color = [(a + b) / 2 for a, b in zip(st['color 1'], st['color 2'])]
            params.extend((max(1, round(elapsed * 30)), width, rate, round(color[0] * 16),
                           round(sum(st['duration bounds']) / 2 * 30)))
            palettes.extend([0] + [nearest(tuple(round(v * tint) for v, tint in zip(rgb, color[1:])))
                                   for rgb in meta['palette'][1:]])
    return params, palettes


def motion_contract(meta):
    """Source jet/point-physics coefficients, independently expressed in Q12.

    Fact reference: original jet initializes constant/30 velocity, then point
    physics integrates seconds (1/30 at this tick rate). No engine code copied.
    The existing vehicle particle helper uses the same still-medium drag law.
    """
    speeds, rates, drag = [], [], []
    for name in ('fp_defoliant3', 'defoliant'):
        system = meta['particle_systems'][name]
        if len(system['jet_constants']) != 3 or system['jet_constants'][1:] != [0.0, 0.0]:
            raise ValueError('Unsupported nonzero source flame spread/rotation')
        speeds.append(round(system['jet_constants'][0] / (30 * 30) * 4096))
        rates.append(round(system['creation_rate']))
        for i in range(6):
            state = system['states'][min(i, len(system['states']) - 1)]
            physics = state['point physics']
            if not physics['flags'] & 32:
                raise ValueError('Source flame gravity requires explicit support')
            radius = system['radius'] * system['type_radius_multiplier'] * state['radius multiplier']
            for medium, density in (('air', .0011), ('water', 1.0)):
                mass = physics['mass scale'] + density * 118613.34
                coefficient = min(1, max(0, physics[medium + ' friction'] / (30 * mass * radius)))
                drag.append(round(coefficient * 65535))
    return speeds, rates, drag
