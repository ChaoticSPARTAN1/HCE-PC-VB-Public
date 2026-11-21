"""Battle Creek ambient audio: the scenario's sound scenery emitters, the BSP's
cluster background sound and sound environment, resolved from the owned
beavercreek.map (read-only) into assets-local/baked/audio/ambient.json.

Positions are given twice: 'position_halo' as stored (Halo world units,
x, y, z with z up) and 'position' in the render-mesh basis the world/scenery
bakes use (X = Halo X, Y = Halo Z (height), Z = Halo Y; same units).
"""
import struct

LOOP_EVENT_BY_TAG = {}      # filled by events.py rows that carry {'loop': ..., 'ambient': True}


def _lsnd(cache, d):
    lf, lt = cache.fields('SoundLooping'), cache.fields('SoundLoopingTrack')
    sf = cache.fields('Sound')
    out = dict(lsnd=d.name, lsnd_max_distance=round(struct.unpack('<f', cache.read(d.address + lf['maximum distance'], 4))[0], 3),
               tracks=[], detail_sounds=[])
    for tr in cache.block(d.address + lf['tracks'], 'SoundLoopingTrack', 16):
        row = dict(gain=round(struct.unpack('<f', cache.read(tr + lt['gain'], 4))[0], 4),
                   flags=struct.unpack('<I', cache.read(tr + lt['flags'], 4))[0],
                   fade_in_seconds=round(struct.unpack('<f', cache.read(tr + lt['fade in duration'], 4))[0], 3),
                   fade_out_seconds=round(struct.unpack('<f', cache.read(tr + lt['fade out duration'], 4))[0], 3))
        for k in ('start', 'loop', 'end', 'alternate loop', 'alternate end'):
            dd = cache.dependency(tr + lt[k])
            if dd is not None:
                mind, maxd = struct.unpack('<2f', cache.read(dd.address + sf['minimum distance'], 8))
                row[k.replace(' ', '_')] = dict(tag=dd.name, min_distance=round(mind, 3), max_distance=round(maxd, 3))
        out['tracks'].append(row)
    df = cache.fields('SoundLoopingDetail')
    for ds in cache.block(d.address + lf['detail sounds'], 'SoundLoopingDetail', 16):
        dd = cache.dependency(ds + df['sound'])
        if dd is not None:
            out['detail_sounds'].append(dict(tag=dd.name,
                                             random_period_bounds=[round(v, 3) for v in struct.unpack('<2f', cache.read(ds + df['random period bounds'], 8))],
                                             gain=round(struct.unpack('<f', cache.read(ds + df['gain'], 4))[0], 4)))
    return out


def _loop_tag(info):
    for tr in info['tracks']:
        if 'loop' in tr:
            return tr['loop']['tag'], tr
    return None, None


def resolve(cache, manifest_events, seams=None):
    """-> dict for ambient.json; manifest_events maps event name -> manifest record,
    seams maps (event_a, event_b) -> |end of a - start of b| in signed 8-bit LSB."""
    seams = seams or {}
    # chained permutations grouped per sound: 'stream' / 'forest' -> list of perms (one WAV each)
    sounds = {}
    tag_to_sound = {}
    for name, r in manifest_events.items():
        if r.get('chain'):
            s = sounds.setdefault(r['chain_sound'], dict(tag=r['source_tag'], play='shuffle_no_repeat',
                                                        chain_blend_seconds=r['chain_blend_seconds'], rate=13379, permutations=[]))
            s['permutations'].append(dict(event=name, file=r['file'], permutation=r['permutation'], permutation_name=r['permutation_name'],
                                          samples=r['samples'], seconds=r['seconds'], bytes=r['bytes']))
            tag_to_sound[r['source_tag']] = r['chain_sound']
    for key, s in sounds.items():
        s['permutations'].sort(key=lambda p: p['permutation'])
        names = [p['event'] for p in s['permutations']]
        s['pair_seams_lsb'] = {'%s->%s' % (a, b): seams[(a, b)] for a in names for b in names if (a, b) in seams}
        s['worst_pair_seam_lsb'] = max(s['pair_seams_lsb'].values()) if s['pair_seams_lsb'] else None
        s['total_bytes'] = sum(p['bytes'] for p in s['permutations'])
        s['total_seconds'] = round(sum(p['seconds'] for p in s['permutations']), 3)
    tag_to_event = tag_to_sound          # emitters/backgrounds point at the sound group
    sf = cache.fields('Scenario')
    sa = cache.map.scenario.address
    pal = [cache.dependency(a) for a in cache.block(sa + sf['sound scenery palette'], 'ScenarioSoundSceneryPalette', 256)]
    of, af = cache.fields('Object'), cache.fields('ObjectAttachment')
    ssf = cache.fields('ScenarioSoundScenery')
    palette = []
    for t in pal:
        entry = dict(tag=t.name if t else None, looping_sounds=[])
        if t is not None:
            for at in cache.block(t.address + of['attachments'], 'ObjectAttachment', 64):
                d = cache.dependency(at + af['type'])
                if d is not None and d.group_name == 'lsnd':
                    entry['looping_sounds'].append(_lsnd(cache, d))
        palette.append(entry)
    emitters = []
    for i, a in enumerate(cache.block(sa + sf['sound scenery'], 'ScenarioSoundScenery', 1024)):
        typ, _name, not_placed = struct.unpack('<hhH', cache.read(a, 6))
        x, y, z = struct.unpack('<3f', cache.read(a + ssf['position'], 12))
        row = dict(index=i, palette_index=typ, position_halo=[round(x, 4), round(y, 4), round(z, 4)],
                   position=[round(x, 4), round(z, 4), round(y, 4)], not_placed_flags=not_placed)
        entry = palette[typ] if 0 <= typ < len(palette) else None
        if entry and entry['looping_sounds']:
            info = entry['looping_sounds'][0]
            loop_tag, track = _loop_tag(info)
            row.update(sound_scenery=entry['tag'], lsnd=info['lsnd'], loop_tag=loop_tag,
                       gain=track['gain'] if track else None,
                       min_distance=track['loop']['min_distance'] if track else None,
                       max_distance=track['loop']['max_distance'] if track else None,
                       lsnd_max_distance=info['lsnd_max_distance'],
                       sound=tag_to_event.get(loop_tag))
        else:
            row.update(sound_scenery=entry['tag'] if entry else None, sound=None, skipped='no looping sound attachment')
        emitters.append(row)
    # BSP: background sound / sound environment palettes and per-cluster indices
    tag, _base, _size = cache.map.load_bsp(0)
    bf = cache.fields('ScenarioStructureBSP')
    bgf = cache.fields('ScenarioStructureBSPBackgroundSoundPalette')
    backgrounds = []
    for p in cache.block(tag.address + bf['background sound palette'], 'ScenarioStructureBSPBackgroundSoundPalette', 64):
        d = cache.dependency(p + bgf['background sound'])
        row = dict(name=cache.string(p), scale_function=cache.string(p + bgf['scale function']) or None)
        if d is not None:
            info = _lsnd(cache, d)
            loop_tag, track = _loop_tag(info)
            row.update(info, loop_tag=loop_tag, gain=track['gain'] if track else None, sound=tag_to_event.get(loop_tag))
        backgrounds.append(row)
    sef = cache.fields('ScenarioStructureBSPSoundEnvironmentPalette')
    ef = cache.fields('SoundEnvironment')
    environments = []
    for p in cache.block(tag.address + bf['sound environment palette'], 'ScenarioStructureBSPSoundEnvironmentPalette', 64):
        d = cache.dependency(p + sef['sound environment'])
        row = dict(name=cache.string(p), tag=d.name if d else None)
        if d is not None:
            row['priority'] = struct.unpack('<h', cache.read(d.address + ef['priority'], 2))[0]
            for k in ('room intensity', 'room intensity hf', 'room rolloff', 'decay time', 'decay hf ratio', 'reflections intensity',
                      'reflections delay', 'reverb intensity', 'reverb delay', 'diffusion', 'density', 'hf reference'):
                row[k.replace(' ', '_')] = round(struct.unpack('<f', cache.read(d.address + ef[k], 4))[0], 4)
        environments.append(row)
    clusters = []
    for a in cache.block(tag.address + bf['clusters'], 'ScenarioStructureBSPCluster', 1024):
        _sky, _fog, bg, env, weather = struct.unpack('<5h', cache.read(a, 10))
        clusters.append(dict(background_sound=bg, sound_environment=env, weather=weather))
    return dict(schema='hce-gba-ambient-v1', source=str(cache.path), scenario=cache.map.scenario.name, bsp=tag.name,
                basis='render-mesh basis as world/scenery_instances.json: X = Halo X, Y = Halo Z (height), Z = Halo Y; Halo world units. position_halo is the raw scenario value',
                distance_note='min/max distance are the loop snd! tag fields (full gain inside min, silent beyond max); gain is the lsnd track gain to apply on top of the normalised WAV',
                chain_note='each sound is its full-length permutations played back to back, picked shuffle_no_repeat (never the same permutation twice in a row), as the CE lsnd loop track does; every WAV has a 20 ms equal-power head/tail ramp so any end abuts any start (pair_seams_lsb lists |end - start| in signed 8-bit LSB for every ordered pair)',
                sounds=sounds,
                sound_scenery_palette=palette, emitters=emitters, background_sounds=backgrounds, sound_environments=environments,
                clusters=clusters, cluster_count=len(clusters))
