"""Cook baked Halo sound effects for the mixer: build/gen/sfx.bin, sfx.s, sfx_data.h.

Reads assets-local/baked/audio/manifest.json + WAVs (8-bit mono, 13379 Hz,
extracted from the user's owned disc). Missing required events stop the cook;
source-defined silent/not-applicable events remain silent. Retail-derived; stays in build/.
"""
import json
import hashlib
import sys
import wave
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'tools/bake/audio'))
import xbox_sound
import engine_contract
import weapon_actions
AUDIO = ROOT / 'assets-local' / 'baked' / 'audio'
OUT = ROOT / 'build' / 'gen'
EVENTS = ['fire_pistol', 'fire_assault_rifle', 'fire_sniper_rifle', 'fire_rocket_launcher', 'fire_needler', 'fire_plasma_rifle',
          'reload_pistol', 'reload_assault_rifle', 'reload_sniper_rifle', 'reload_rocket_launcher', 'reload_needler', 'reload_plasma_rifle',
          'empty', 'overheat', 'melee', 'melee_hit', 'frag_throw', 'frag_bounce', 'explode_frag', 'plasma_stick', 'explode_plasma',
          'explode_rocket', 'impact_ground', 'impact_metal', 'impact_plasma', 'impact_needle', 'supercombine',
          'shield_hit', 'shield_down', 'shield_recharge', 'hit_flesh', 'death',
          'pickup_weapon', 'pickup_ammo', 'pickup_grenade', 'pickup_health', 'pickup_overshield', 'pickup_camo',
          'weapon_ready', 'land', 'respawn_tick', 'menu_move', 'menu_select', 'menu_back',
          'ann_slayer', 'ann_game_over', 'ann_double_kill', 'ann_triple_kill', 'ann_killtacular', 'ann_killing_spree',
          'ann_running_riot', 'ann_one_minute', 'ann_30_seconds', 'menu_error',
          'fire_shotgun', 'reload_shotgun', 'pump_shotgun', 'pickup_shotgun',
          'fire_plasma_pistol', 'plasma_pistol_charge', 'fire_plasma_pistol_overcharge', 'overheat_plasma_pistol',
          'flame_start', 'flame_loop', 'reload_flamethrower', 'pickup_fuel_rod',
          'fire_fuel_rod', 'reload_fuel_rod', 'explode_fuel_rod', 'shield_low', 'overheat_fuel_rod',
          ]                                       # + the ambience permutations named in audio/ambient.json (ambient_events)
# Seamless loops (the game starts them with audio_loop and stops them itself).
LOOPS = ['plasma_pistol_charge', 'flame_loop']


# The cursor tick is about -32 dBFS in the source, i.e. a few LSB at 8 bits: lift it.
GAIN = {'menu_move': 6.0}
# The multiplayer unit's own dialogue is resolved from globals by the installer.
EXCLUDE_TAGS = ()


def ambient_header():
    """audio/ambient.json: the creek's stream emitters (render basis, Q8) with
    their gain (mixer volume, 64 = unity) and min/max distance (full gain
    inside min, silent beyond max), and the BSP-wide background loop."""
    path = AUDIO / 'ambient.json'
    em, bg = [], 0
    d = {}
    if path.is_file():
        try:
            d = json.loads(path.read_text())
        except ValueError:
            d = {}
    for e in d.get('emitters', []) if isinstance(d.get('emitters'), list) else []:
        if not e.get('position') or 'stream' not in str(e.get('sound') or e.get('event') or ''):
            continue
        x, y, z = e['position']
        em += [int(round(x * 256)), int(round(y * 256)), int(round(z * 256)), int(round(e.get('gain', 0.3) * 64)),
               int(round(e.get('min_distance', 4.0) * 256)), int(round(e.get('max_distance', 16.0) * 256))]
    for b in d.get('background_sounds', []) if isinstance(d.get('background_sounds'), list) else []:
        g = b.get('gain', ((b.get('tracks') or [{}])[0]).get('gain', 0.4))
        bg = int(round(g * 64))
        break
    h = ['#define AMBIENT_EMITTERS %d' % (len(em) // 6)]
    h.append('static const int ambient_emitter[%d] = {%s};   // x, y, z, gain (vol), min, max (Q8)' % (max(6, len(em)), ','.join(map(str, em or [0] * 6))))
    h.append('#define AMBIENT_BG_VOL %d' % bg)
    # Permutations per slot (0 background forest, 1 stream), shuffled without repeat by the mixer.
    perms = ambient_perms(d)
    rows, counts = [], []
    for base in ('ambient_forest', 'ambient_stream'):
        evs = [EVENTS.index(p) for p in perms.get(base, []) if p in EVENTS][:8]
        counts.append(len(evs))
        evs = evs or [0]                                  # none baked: count 0, the slot stays silent
        rows.append(evs + [evs[0]] * (8 - len(evs)))
    h.append('static const unsigned char ambient_perm_ev[2][8] = {{%s},{%s}};   // forest, stream' % (
        ','.join(map(str, rows[0])), ','.join(map(str, rows[1]))))
    h.append('static const unsigned char ambient_perm_n[2] = {%d,%d};' % tuple(counts))
    return h


def ambient_perms(d):
    """{'ambient_forest': [event, ...], 'ambient_stream': [...]} from ambient.json 'perms'
    (lists of file names or {event|file}); events are the file stems."""
    out = {}

    def stem(x):
        if isinstance(x, dict):
            x = x.get('event') or x.get('file') or ''
        return Path(str(x)).stem

    def add(base, items):
        if isinstance(items, list):
            lst = out.setdefault(base, [])
            for it in items:
                s = stem(it)
                if s and s not in lst:
                    lst.append(s)

    snd = d.get('sounds') if isinstance(d, dict) else None   # {stream|forest: {play, permutations: [{event, ...}]}}
    if isinstance(snd, dict):
        for k, v in snd.items():
            if isinstance(v, dict):
                add('ambient_forest' if 'forest' in k else 'ambient_stream' if 'stream' in k else k, v.get('permutations'))
    p = d.get('perms') if isinstance(d, dict) else None
    if isinstance(p, dict):
        for k, v in p.items():
            add('ambient_forest' if 'forest' in k else 'ambient_stream' if 'stream' in k else k, v)
    for key in ('emitters', 'background_sounds'):
        for e in d.get(key, []) if isinstance(d.get(key), list) else []:
            if isinstance(e, dict) and e.get('perms'):
                base = str(e.get('event') or ('ambient_forest' if key == 'background_sounds' else 'ambient_stream'))
                add('ambient_forest' if 'forest' in base else 'ambient_stream', e['perms'])
    return out


def ambient_events():
    """Permutation events named in ambient.json (cooked like any other event)."""
    path = AUDIO / 'ambient.json'
    if not path.is_file():
        return []
    try:
        d = json.loads(path.read_text())
    except ValueError:
        return []
    return [e for v in ambient_perms(d).values() for e in v]


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    manifest = json.loads((AUDIO / 'manifest.json').read_text()) if (AUDIO / 'manifest.json').is_file() else {}
    entries = manifest.get('events', manifest)
    if not isinstance(entries, dict) or not entries:
        sys.exit('No source-derived audio manifest: run the installer audio stage')
    if manifest.get('decoder_revision') != xbox_sound.DECODER_REVISION:
        sys.exit('Stale Xbox ADPCM decode: regenerate the complete source audio set')
    source_bindings = json.loads((AUDIO / 'bindings.json').read_text())
    for name in entries:
        if name not in EVENTS:
            EVENTS.append(name)
        if entries[name].get('loop') and name not in LOOPS:
            LOOPS.append(name)
    if len(EVENTS) > 255:
        sys.exit('Audio event table exceeds its 8-bit index contract')
    optional = set(manifest.get('missing', {}))
    blob = bytearray(); starts = []; lens = []; found = 0
    shared, missing, records = {}, [], {}
    for name in EVENTS:
        e = entries.get(name) if isinstance(entries, dict) else None
        f = None
        if isinstance(e, dict):
            f = e.get('file')
            if not f and e.get('alias_of'):          # aliases share another event's file
                tgt = entries.get(e['alias_of'], {})
                f = tgt.get('file') if isinstance(tgt, dict) else None
        elif isinstance(e, str):
            f = e
        path = AUDIO / f if f else AUDIO / (name + '.wav')
        data = b''
        tag = json.dumps(e) if e else ''
        if any(x in tag for x in EXCLUDE_TAGS):
            path = Path('/nonexistent')
        if path.is_file():
            if not isinstance(e, dict) or not e.get('source_sha256') or not e.get('file_sha256'):
                sys.exit('%s lacks source provenance; rerun the installer audio stage' % name)
            if hashlib.sha256(path.read_bytes()).hexdigest() != e['file_sha256']:
                sys.exit('%s differs from its source bake receipt' % name)
            with wave.open(str(path)) as w:
                if w.getframerate() != 13379:
                    sys.exit('%s: %d Hz, the mixer plays 13379 Hz' % (path.name, w.getframerate()))
                if w.getnchannels() != 1 or w.getsampwidth() != 1:
                    sys.exit('sfx: %s is not 8-bit mono' % path.name)
                if w.getnchannels() == 1 and w.getsampwidth() == 1:
                    raw = w.readframes(w.getnframes())
                    g = GAIN.get(name, 1.0)
                    data = bytes(max(-128, min(127, int((b - 128) * g))) & 0xFF for b in raw)   # WAV 8-bit is unsigned
                    found += 1
        if name in LOOPS and 0 < len(data) < 224:
            sys.exit('%s: a loop must be at least one mixer block (224 samples)' % name)
        if not data and name not in optional:
            missing.append(name)
        if data not in shared:
            shared[data] = len(blob)
            blob += data
            blob += bytes((-len(blob)) % 4)
        starts.append(shared[data]); lens.append(len(data))
        records[name] = {'samples': len(data), 'offset': shared[data], 'source_tag': e.get('source_tag') if isinstance(e, dict) else None}
    (OUT / 'sfx_report.json').write_text(json.dumps({'events': records, 'missing_required': missing, 'unique_payloads': len(shared), 'synthesized_fallbacks': False,
        'weapon_actions': source_bindings.get('weapon_actions', {})}, indent=2) + '\n')
    if missing:
        sys.exit('Required source audio missing/excluded: ' + ', '.join(missing))
    blob += bytes(256)
    (OUT / 'sfx.bin').write_bytes(blob)
    (OUT / 'sfx.s').write_text('.section .rodata\n.align 4\n.global sfx_pcm\nsfx_pcm:\n.incbin "build/gen/sfx.bin"\n')
    h = ['#pragma once', 'extern const signed char sfx_pcm[];', '#define SFX_EVENTS %d' % len(EVENTS)]
    h += ['#define EV_%s %d' % (n.upper(), i) for i, n in enumerate(EVENTS)]
    h.append('static const unsigned int sfx_start[%d] = {%s};' % (len(EVENTS), ','.join(map(str, starts))))
    h.append('static const unsigned int sfx_len[%d] = {%s};' % (len(EVENTS), ','.join(map(str, lens))))
    perm_first, perm_count, perm_events = [], [], []
    for name in EVENTS:
        variants = entries.get(name, {}).get('variation_events', [])
        perm_first.append(len(perm_events)); perm_count.append(len(variants))
        perm_events += [EVENTS.index(v) for v in variants]
    h.append('static const unsigned short sfx_perm_first[%d] = {%s};' % (len(EVENTS), ','.join(map(str, perm_first))))
    h.append('static const unsigned char sfx_perm_count[%d] = {%s};' % (len(EVENTS), ','.join(map(str, perm_count))))
    h.append('static const unsigned char sfx_perm_events[%d] = {%s};' % (max(1, len(perm_events)), ','.join(map(str, perm_events or [0]))))
    h += ['#define EV_LOOP_%s 1' % n.upper() for n in LOOPS]
    bindings = source_bindings['vehicles']
    engine_rows = []
    engine_modifiers = []
    for key in ('warthog', 'ghost', 'scorpion', 'banshee', 'rwarthog', 'turret', 'warthog', 'wraith'):
        tracks = bindings.get(key, {}).get('loops', [])
        for slot in range(2):
            track = tracks[slot] if slot < len(tracks) else {}
            evs = track.get('events', {})
            engine_rows += [EVENTS.index(evs[k]) if evs.get(k) else -1 for k in ('start', 'loop', 'end')]
            engine_rows += [round(track.get('gain', 0) * 64)]
            scale = track.get('scale', {})
            if track and scale.get('revision') != engine_contract.REVISION:
                sys.exit('%s: stale source engine-scale receipt; rerun audio binding stage' % key)
            mods = [scale.get('input', 0) if scale.get('supported') else 0]
            for phase in ('start', 'loop', 'end'):
                m = track.get('phase_modifiers', {}).get(phase, {})
                if m and (m['zero_gain_modifier'] != 1 or m['one_gain_modifier'] != 1):
                    sys.exit('%s: source engine gain modulation needs runtime support' % key)
                mods += [round(m.get(p + '_pitch_modifier', 1) * 4096) for p in ('zero', 'one')]
            engine_modifiers.append(mods)
            if evs.get('loop') and lens[EVENTS.index(evs['loop'])] < 224:
                sys.exit('%s: native engine loop is shorter than a mixer block' % key)
    h.append('static const short vehicle_engine[8][2][4] = {%s};' % ','.join(
        '{%s}' % ','.join('{%s}' % ','.join(map(str, engine_rows[t * 8 + s * 4:t * 8 + s * 4 + 4])) for s in range(2)) for t in range(8)))
    h.append('static const short vehicle_engine_scale[8][2][7] = {%s}; // source input, start/loop/end pitch endpoints Q12; gains unity' % ','.join(
        '{%s}' % ','.join('{%s}' % ','.join(map(str, engine_modifiers[t * 2 + s])) for s in range(2)) for t in range(8)))
    h += weapon_actions.header(source_bindings.get('weapon_actions', {}), EVENTS)
    h += ambient_header()
    (OUT / 'sfx_data.h').write_text('\n'.join(h) + '\n')
    print('sfx: %d of %d events, %d bytes' % (found, len(EVENTS), len(blob)))


if __name__ == '__main__':
    main()
