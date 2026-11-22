"""Cook the menu music for GBA DirectSound: build/gen/music.bin + music.h.

Input is the user's owned ui.map title1 cue (intro, loop 0..2), read-only,
from one of two sources (HCE_GBA_MUSIC_SOURCE, or --source):
  snes   the SNES lane's 16 kHz mono s16 extraction (the historical input)
  cache  decoded directly from ui.map (tools/bake/audio/xbox_sound.py), folded
         to mono, low-passed and resampled here (what the installer uses)
  auto   snes when its files exist, else cache (default)
Set HCE_GBA_SNES_MENU_MUSIC to a local directory containing SNES inputs.
Output is signed 8-bit at 13379 Hz, which is exactly 224 samples per GBA frame.
Retail-derived; stays in build/ (ignored).
"""
import argparse
import hashlib
import json
import os
import struct
import sys
from array import array
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
SRC = Path(os.environ.get('HCE_GBA_SNES_MENU_MUSIC') or ROOT / 'assets-local/inputs/snes-menu-music')
OUT = ROOT / 'build' / 'gen'
PIECES = ['music-in-0', 'music-loop-0', 'music-loop-1', 'music-loop-2']
IN_RATE = 16000
OUT_RATE = 13379
PER_FRAME = 224
# ui.map cue pieces: (sound tag, permutation) in PIECES order
CACHE_PIECES = [(r'sound\music\title1\in', 0), (r'sound\music\title1\loops', 0),
                (r'sound\music\title1\loops', 1), (r'sound\music\title1\loops', 2)]
CACHE_GAIN = 0.6          # the SNES extraction's fixed gain, so both sources sound alike
CACHE_RECEIPTS = []


def resample(samples, in_rate=IN_RATE):
    # 3-tap box prefilter then linear interpolation; plenty for an 8-bit target.
    n = len(samples)
    filt = array('f', [0.0]) * n
    for i in range(n):
        a = samples[i - 1] if i else samples[i]
        b = samples[i + 1] if i + 1 < n else samples[i]
        filt[i] = (a + 2 * samples[i] + b) * 0.25
    m = int(n * OUT_RATE / in_rate)
    out = bytearray(m)
    step = in_rate / OUT_RATE
    err = 0.0
    for j in range(m):
        x = j * step
        i = int(x)
        f = x - i
        v = filt[i] if i + 1 >= n else filt[i] * (1 - f) + filt[i + 1] * f
        v = v / 256.0 * 1.15 + err            # error-feedback dither into 8 bits
        q = int(round(v))
        q = -128 if q < -128 else 127 if q > 127 else q
        err = (v - q) * 0.5
        out[j] = q & 0xFF
    return out


def cache_pieces():
    """(s16 samples, rate) per piece decoded from the owned ui.map."""
    sys.path.insert(0, str(ROOT / 'tools' / 'bake' / 'audio'))
    import numpy as np
    import xbox_sound as xs
    ui = xs.cache('ui')
    out = []
    for tag, perm in CACHE_PIECES:
        t = xs.SoundTag(ui, tag)
        CACHE_RECEIPTS.append(dict(cache='ui',tag=tag,permutation=perm,format='Xbox IMA ADPCM',
                                  channels=t.channels,rate=t.rate,source_sha256=hashlib.sha256(t.raw(perm)).hexdigest()))
        mono = np.asarray(xs.fold_mono(t.decode(perm)), dtype=np.float64)
        # windowed-sinc low-pass at 6 kHz before the linear resampler (anti-alias)
        taps = 127
        fc = 6000.0 / t.rate
        k = np.arange(taps) - (taps - 1) / 2
        h = 2 * fc * np.sinc(2 * fc * k) * np.blackman(taps)
        h /= h.sum()
        mono = np.convolve(mono, h, mode='same')
        pcm = np.clip(np.round(mono * CACHE_GAIN * 32767), -32768, 32767).astype('<i2')
        samples = array('h'); samples.frombytes(pcm.tobytes())
        out.append((samples, t.rate))
    return out


def snes_pieces():
    out = []
    for name in PIECES:
        samples = array('h'); samples.frombytes((SRC / (name + '.pcm')).read_bytes())
        out.append((samples, IN_RATE))
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description='Cook the menu music')
    ap.add_argument('--source', choices=('auto', 'snes', 'cache'), default=os.environ.get('HCE_GBA_MUSIC_SOURCE', 'auto'))
    a = ap.parse_args(argv)
    source = a.source
    if source == 'auto':
        source = 'snes' if all((SRC / (n + '.pcm')).is_file() for n in PIECES) else 'cache'
    pieces = snes_pieces() if source == 'snes' else cache_pieces()
    OUT.mkdir(parents=True, exist_ok=True)
    blob = bytearray()
    offsets = []
    for samples, rate in pieces:
        pcm = resample(samples, rate)
        # No padding: the mixer chains pieces sample-exactly, so zero padding
        # would put up to 223 samples (17 ms) of silence into every loop seam.
        assert len(pcm) >= PER_FRAME, 'music piece %d shorter than a mixer block' % len(offsets)   # the chain mixes up to one block of the next piece
        offsets.append((len(blob), len(pcm)))
        blob += pcm
    blob += bytes(PER_FRAME * 4)                  # DMA may read a little past the end
    (OUT / 'music.bin').write_bytes(blob)
    (OUT / 'music.s').write_text('.section .rodata\n.align 4\n.global music_pcm\nmusic_pcm:\n.incbin "build/gen/music.bin"\n')
    h = ['#pragma once', 'extern const signed char music_pcm[];', '#define MUSIC_RATE %d' % OUT_RATE,
         '#define MUSIC_PER_FRAME %d' % PER_FRAME, '#define MUSIC_PIECES %d' % len(PIECES)]
    h.append('static const unsigned int music_piece_start[%d] = {%s};' % (len(PIECES), ','.join(str(o) for o, _ in offsets)))
    h.append('static const unsigned int music_piece_len[%d] = {%s};' % (len(PIECES), ','.join(str(n) for _, n in offsets)))
    (OUT / 'music.h').write_text('\n'.join(h) + '\n')
    report=dict(source=source,bytes=len(blob),seconds=round(len(blob)/OUT_RATE,1),pieces=offsets,
                file_sha256=hashlib.sha256(blob).hexdigest(),source_receipts=CACHE_RECEIPTS)
    if source=='cache':
        import xbox_sound as xs
        report['decoder_revision']=xs.DECODER_REVISION
    (OUT/'music_report.json').write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps(dict(source=source, bytes=len(blob), seconds=round(len(blob) / OUT_RATE, 1), pieces=offsets)))


if __name__ == '__main__':
    main()
