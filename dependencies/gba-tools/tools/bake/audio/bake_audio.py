"""Bake the GBA DirectSound sound set from the owned Xbox caches.

    python -B tools/bake/audio/bake_audio.py [--out assets-local/baked/audio] [--only name,...]

Writes one mono 8-bit WAV per event at 13379 Hz plus manifest.json and
preview.html into the ignored assets-local/baked/audio/ folder. Retail-derived
output never leaves assets-local/.
"""
import argparse
import hashlib
import html
import json
import math
import struct
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import ambient  # noqa: E402
import dsp  # noqa: E402
import events  # noqa: E402
import xbox_sound as xs  # noqa: E402
import bindings  # noqa: E402

ROOT = HERE.parents[2]
OUT = ROOT / 'assets-local' / 'baked' / 'audio'
RATE = 13379
BUDGET = 3 * 1024 * 1024 + 512 * 1024  # source ready/melee cues; the final 32 MiB cartridge guard remains mandatory
SCHEMA = 'hce-gba-audio-set-v2'


def db_gain(db):
    return 10 ** (db / 20)


def title_music_reference():
    """Peak of the title music the menus play under -> gain that puts it at TITLE_TARGET_DBFS."""
    rows = []
    for cache_name, tag, perm in events.TITLE_MUSIC:
        t = xs.SoundTag(xs.cache(cache_name), tag)
        mono = xs.fold_mono(t.decode(perm))
        rows.append(dict(cache=cache_name, tag=tag, permutation=perm, permutation_name=t.permutations[perm]['name'],
                         source_rate=t.rate, channels=t.channels, seconds=round(len(mono) / t.rate, 3),
                         peak_dbfs=round(dsp.dbfs(dsp.peak(mono)), 2), rms_dbfs=round(dsp.dbfs(dsp.rms(mono)), 2)))
    loudest = max(r['peak_dbfs'] for r in rows)
    gain_db = events.TITLE_TARGET_DBFS - loudest
    return dict(tracks=rows, loudest_peak_dbfs=loudest, full_scale_target_dbfs=events.TITLE_TARGET_DBFS,
                menu_gain_db=round(gain_db, 2)), db_gain(gain_db)


def bake_one(row, menu_gain):
    name, cache_name, tag, perm, klass, cap, note = row[:7]
    extra = row[7] if len(row) > 7 else {}
    target_db, default_cap, cap_fade, tail_db = events.CLASSES[klass]
    cap = cap if cap is not None else default_cap
    t = xs.SoundTag(xs.cache(cache_name), tag)
    channels = t.decode(perm)
    source_peaks = [round(dsp.dbfs(dsp.peak(c)), 2) for c in channels]
    mono = xs.fold_mono(channels)
    mix_receipts=[]
    native_mix_sha=None
    if extra.get('mix_sources'):
        combined=[0.0]*len(mono)
        for source in extra['mix_sources']:
            layer=xs.SoundTag(xs.cache(source['cache']),source['tag']);index=source['permutation']
            if source.get('delay_seconds')!=0 or layer.rate!=t.rate:
                raise ValueError('Atomic launch group requires simultaneous equal-rate source layers')
            samples=xs.fold_mono(layer.decode(index));weight=layer.permutations[index]['gain']
            if len(samples)>len(combined):raise ValueError('Atomic launch primary must span every source layer')
            for i,value in enumerate(samples):combined[i]+=value*weight
            mix_receipts.append(dict(source,source_rate=layer.rate,source_channels=layer.channels,
                                     source_samples=len(samples),permutation_gain=weight,
                                     source_sha256=hashlib.sha256(layer.raw(index)).hexdigest()))
        mono=combined
        native_mix_sha=hashlib.sha256(b''.join(struct.pack('<i',round(value*32768)) for value in mono)).hexdigest()
    source_seconds = len(mono) / t.rate
    source_peak = dsp.peak(mono)
    pcm = dsp.resample(mono, t.rate, RATE)
    loop = extra.get('loop')
    if loop:
        # search +-100 ms around the requested offset (10 ms steps) for the cleanest seam
        best = None
        for k in range(-10, 11):
            off = loop['offset'] + k * 0.01
            try:
                cand = dsp.make_loop(pcm, RATE, off, loop['seconds'], loop['crossfade'])
            except ValueError:
                continue
            step = dsp.mean_step(cand)
            seam = dsp.loop_seam(cand)
            score = seam / step if step > 0 else seam
            if best is None or score < best[0]:
                best = (score, off, cand)
        if best is None:
            raise ValueError('%s: loop window does not fit the source' % name)
        _, loop_offset, pcm = best
        lead_cut = tail_cut = 0
        cut = False
    elif extra.get('chain'):
        # full length, natural start/end; equal-power head (sin) and tail (cos) ramps so
        # any permutation's end abuts any other's start without a click
        ramp = int(round(extra['chain']['blend'] * RATE))
        for i in range(min(ramp, len(pcm))):
            pcm[i] *= math.sin(0.5 * math.pi * (i + 0.5) / ramp)
        n = len(pcm)
        for i in range(min(ramp, n)):
            pcm[n - 1 - i] *= math.sin(0.5 * math.pi * (i + 0.5) / ramp)
        lead_cut = tail_cut = 0
        cut = False
    elif extra.get('preserve', True) or extra.get('native_loop'):
        lead_cut = tail_cut = 0
        cut = False
    else:
        pcm, lead_cut, tail_cut = dsp.trim(pcm, RATE, tail_db=tail_db)
        pcm, cut = dsp.cap_length(pcm, RATE, cap, cap_fade)
        dsp.fade_in(pcm, int(RATE * 0.002))
        dsp.fade_out(pcm, int(RATE * 0.008))
    if klass == 'menu':
        gain = menu_gain
        target = None
    else:
        p = dsp.peak(pcm)
        gain = db_gain(target_db) / p if p > 0 else 1.0
        target = target_db
    pcm = dsp.apply_gain(pcm, gain)
    seed = int.from_bytes(hashlib.sha256(t.raw(perm)).digest()[:4], 'little')
    data, clipped = dsp.quantise8(pcm, seed)
    signed = [((b ^ 0x80) - 128) / 128.0 for b in data]
    record = dict(
        file=name + '.wav', source_cache=cache_name, source_tag=tag, permutation=perm,
        permutation_name=t.permutations[perm]['name'], permutations_available=len(t.permutations),
        permutation_gain=round(t.permutations[perm]['gain'], 4), source_rate=t.rate, source_channels=t.channels,
        source_seconds=round(source_seconds, 3), source_samples=len(mono),
        preserve_full=not loop and not cut and not lead_cut and not tail_cut,
        source_peak_dbfs=round(dsp.dbfs(source_peak), 2),
        source_channel_peaks_dbfs=source_peaks, seconds=round(len(data) / RATE, 3), samples=len(data),
        bytes=len(data) + 44, peak_dbfs=round(dsp.dbfs(dsp.peak(signed)), 2), rms_dbfs=round(dsp.dbfs(dsp.rms(signed)), 2),
        loudness_class=klass, target_peak_dbfs=target, gain_db=round(dsp.dbfs(gain), 2),
        trimmed_lead_seconds=round(lead_cut / RATE, 4), trimmed_tail_seconds=round(tail_cut / RATE, 4),
        cut_at_seconds=cap if cut else None, clipped_samples=clipped, note=note,
        source_sha256=hashlib.sha256(t.raw(perm)).hexdigest())
    if loop:
        record.update(loop=True, loop_start_sample=0, loop_end_sample=len(data),
                      loop_source_offset_seconds=round(loop_offset, 3), loop_requested_offset_seconds=loop['offset'],
                      loop_crossfade_seconds=loop['crossfade'],
                      loop_seam_lsb=round(dsp.loop_seam(signed) * 128, 2), loop_mean_step_lsb=round(dsp.mean_step(signed) * 128, 2))
    if extra.get('chain'):
        record.update(chain=True, chain_sound=extra['chain']['sound'], chain_blend_seconds=extra['chain']['blend'],
                      head_lsb=round(signed[0] * 128, 2), tail_lsb=round(signed[-1] * 128, 2), mean_step_lsb=round(dsp.mean_step(signed) * 128, 2))
    if extra.get('native_loop'):
        record.update(loop=True, native_loop=True, loop_start_sample=0, loop_end_sample=len(data),
                      loop_source_offset_seconds=0, loop_seam_lsb=round(dsp.loop_seam(signed) * 128, 2),
                      loop_mean_step_lsb=round(dsp.mean_step(signed) * 128, 2))
    if extra.get('variation_events'):
        record['variation_events'] = extra['variation_events']
    if mix_receipts:
        record.update(source_mix=mix_receipts,native_mix_pcm_sha256=native_mix_sha,
                      native_mix_format='signed 32-bit little-endian sum at source rate; source permutation gains applied',
                      normalization='One common peak gain after summing simultaneous raw source layers')
    record['file_sha256'] = hashlib.sha256(dsp.wav_u8(data, RATE)).hexdigest()
    return data, record


def preview_html(manifest):
    groups = {}
    for name, r in manifest['events'].items():
        groups.setdefault(r['loudness_class'], []).append((name, r))
    parts = ['<!doctype html><html><head><meta charset="utf-8"><title>Halo CE GBA sound set</title>',
             '<style>body{font:14px system-ui,sans-serif;margin:24px;background:#111;color:#ddd}table{border-collapse:collapse}'
             'td,th{padding:4px 10px;border-bottom:1px solid #333;text-align:left}h2{margin-top:28px}audio{height:28px}'
             'code{color:#9cf}</style></head><body>',
             '<h1>Halo CE GBA sound set (%d Hz, 8-bit mono)</h1>' % manifest['rate'],
             '<p>%d events, %d bytes total (budget %d). Local preview only; retail-derived files stay in assets-local/.</p>'
             % (len(manifest['events']), manifest['total_bytes'], manifest['budget_bytes'])]
    for klass in events.CLASSES:
        if klass not in groups:
            continue
        parts.append('<h2>%s</h2><table><tr><th>event</th><th>play</th><th>s</th><th>peak dBFS</th><th>rms</th><th>source tag</th><th>perm</th><th>kind</th></tr>' % html.escape(klass))
        for name, r in groups[klass]:
            kind = 'alias of %s' % r['alias_of'] if r.get('alias_of') else ('loop (seam %.1f LSB)' % r['loop_seam_lsb'] if r.get('loop') else 'one-shot')
            parts.append('<tr><td><code>%s</code></td><td><audio controls preload="none" src="%s"%s></audio></td>'
                         '<td>%.3f</td><td>%.1f</td><td>%.1f</td><td>%s</td><td>%d/%d</td><td>%s</td></tr>'
                         % (html.escape(name), html.escape(r['file']), ' loop' if r.get('loop') else '', r['seconds'], r['peak_dbfs'], r['rms_dbfs'],
                            html.escape(r['source_tag']), r['permutation'], r['permutations_available'], html.escape(kind)))
        parts.append('</table>')
    if manifest['missing']:
        parts.append('<h2>missing</h2><ul>' + ''.join('<li><code>%s</code>: %s</li>' % (html.escape(k), html.escape(v))
                                                       for k, v in manifest['missing'].items()) + '</ul>')
    parts.append('</body></html>')
    return '\n'.join(parts)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--out', type=Path, default=OUT)
    ap.add_argument('--only', default='', help='comma-separated event names (debug)')
    args = ap.parse_args()
    out = args.out.resolve()
    if (ROOT / 'assets-local').resolve() not in out.parents:
        raise SystemExit('retail-derived audio must be written under assets-local/')
    out.mkdir(parents=True, exist_ok=True)
    only = {s for s in args.only.split(',') if s}
    started = time.time()
    reference, menu_gain = title_music_reference()
    resolved_rows, source_bindings = bindings.resolve(events.EVENTS)
    (out / 'bindings.json').write_text(json.dumps(source_bindings, indent=2) + '\n', encoding='utf-8')
    print('title music: loudest peak %.2f dBFS -> menu gain %+.2f dB' % (reference['loudest_peak_dbfs'], reference['menu_gain_db']))
    manifest = dict(schema=SCHEMA, decoder_revision=xs.DECODER_REVISION, rate=RATE, channels=1, bits=8,
                    sample_format='pcm_u8 in the RIFF container (8-bit WAV is unsigned by spec); signed GBA sample = byte ^ 0x80',
                    budget_bytes=BUDGET, events={}, missing=dict(events.MISSING), title_music_reference=reference,
                    loudness_classes={k: dict(target_peak_dbfs=v[0], default_cap_seconds=v[1], cap_fade_seconds=v[2], tail_trim_db=v[3]) for k, v in events.CLASSES.items()},
                    sources={n: str(xs.cache(n).path) for n in sorted({row[1] for row in resolved_rows})},
                    source_bindings='bindings.json')
    total = 0
    unique_payloads = set()
    chained = {}
    for row in resolved_rows:
        if only and row[0] not in only:
            continue
        extra = row[7] if len(row) > 7 else {}
        alias = extra.get('alias')
        if alias:
            target = manifest['events'].get(alias)
            if target is None or target['source_tag'] != row[2] or target['permutation'] != row[3]:
                raise SystemExit('%s aliases %s but that event is not baked from the same tag/permutation' % (row[0], alias))
            record = dict(target, alias_of=alias, bytes_counted=0, note=row[6], loudness_class=row[4])
            manifest['events'][row[0]] = record
            print('%-28s -> alias of %s (%s)' % (row[0], alias, record['file']))
            continue
        data, record = bake_one(row, menu_gain)
        (out / record['file']).write_bytes(dsp.wav_u8(data, RATE))
        manifest['events'][row[0]] = record
        payload_hash = hashlib.sha256(data).hexdigest()
        if payload_hash not in unique_payloads:
            unique_payloads.add(payload_hash)
            total += record['bytes']
        if record.get('chain'):
            chained[row[0]] = [((b ^ 0x80) - 128) for b in data]      # signed LSB values for the pair-seam matrix
        print('%-28s %5.3f s %7d B  peak %6.1f  rms %6.1f  %s%s%s' % (
            row[0], record['seconds'], record['bytes'], record['peak_dbfs'], record['rms_dbfs'],
            'cut ' if record['cut_at_seconds'] else '', 'loop(seam %.1f LSB) ' % record['loop_seam_lsb'] if record.get('loop') else '',
            'CLIP%d ' % record['clipped_samples'] if record['clipped_samples'] else ''))
    manifest['total_bytes'] = total
    manifest['unique_payloads'] = len(unique_payloads)
    manifest['logical_bytes'] = sum(r['bytes'] for r in manifest['events'].values() if not r.get('alias_of'))
    manifest['event_count'] = len(manifest['events'])
    if not only:
        # end -> start seam of every ordered pair of chained permutations of the same sound (signed LSB)
        seams = {}
        for a, sa in chained.items():
            for b, sb in chained.items():
                if manifest['events'][a]['chain_sound'] == manifest['events'][b]['chain_sound']:
                    seams[(a, b)] = abs(sa[-1] - sb[0])
        amb = ambient.resolve(xs.cache('beavercreek'), manifest['events'], seams)
        worst = max(seams.values()) if seams else 0
        manifest['ambient_worst_pair_seam_lsb'] = worst
        print('ambient chain: %d ordered pairs checked, worst end->start seam %d LSB' % (len(seams), worst))
        (out / 'ambient.json').write_text(json.dumps(amb, indent=2) + '\n', encoding='utf-8')
        manifest['ambient'] = dict(file='ambient.json', emitters=len(amb['emitters']),
                                   sounds={k: [p['event'] for p in s['permutations']] for k, s in amb['sounds'].items()},
                                   background_sounds=[b.get('sound') for b in amb['background_sounds']])
        print('ambient: %d emitters, background %s, %d clusters' % (len(amb['emitters']), manifest['ambient']['background_sounds'], amb['cluster_count']))
    (out / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n', encoding='utf-8')
    (out / 'preview.html').write_text(preview_html(manifest), encoding='utf-8')
    print('%d events, %d bytes (%.1f KB of %d KB budget), %.1f s' % (
        len(manifest['events']), total, total / 1024, BUDGET // 1024, time.time() - started))
    if total > BUDGET:
        print('OVER BUDGET by %d bytes' % (total - BUDGET))
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
