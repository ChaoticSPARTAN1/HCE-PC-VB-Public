"""Read 'snd!' tags from the owned Xbox caches and decode their Xbox ADPCM.

Read-only. Tag layout comes from the Invader field definitions through
halo.Cache; sample data is read straight out of the cache's raw bytes at the
permutation's file offset (Xbox caches keep sound samples inline).

NOTICE: the Xbox IMA ADPCM step/index tables and the 36-byte-per-channel block
walk are adapted from the sibling HaloSNES-SuperFX lane's
tools/extract_presentation.py (same owner, private, no third-party code).
The header predictor is the first PCM sample; the next 63 nibbles produce the
remaining samples. The final padding nibble is not decoded. Integer step
rounding matches the independent FFmpeg adpcm_ima_xbox decoder. Channels are
returned separately as floats, and nothing is written anywhere.
"""
import struct
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import halo  # noqa: E402

INDEX = (-1, -1, -1, -1, 2, 4, 6, 8)
STEP = (7, 8, 9, 10, 11, 12, 13, 14, 16, 17, 19, 21, 23, 25, 28, 31, 34, 37, 41, 45, 50, 55,
        60, 66, 73, 80, 88, 97, 107, 118, 130, 143, 157, 173, 190, 209, 230, 253, 279, 307, 337, 371,
        408, 449, 494, 544, 598, 658, 724, 796, 876, 963, 1060, 1166, 1282, 1411, 1552, 1707, 1878,
        2066, 2272, 2499, 2749, 3024, 3327, 3660, 4026, 4428, 4871, 5358, 5894, 6484, 7132, 7845,
        8630, 9493, 10442, 11487, 12635, 13899, 15289, 16818, 18500, 20350, 22385, 24623, 27086,
        29794, 32767)
BLOCK = 36                 # bytes per channel per block
SAMPLES_PER_BLOCK = 64
DECODER_REVISION = 'xbox-ima-predictor63-mulround-v2'
MAX_SAMPLE_BYTES = 24 << 20


def decode_adpcm(data, channels):
    """Xbox IMA ADPCM -> list of per-channel float lists in [-1, 1).

    Blocks are 36 bytes per channel: a 4-byte header per channel (int16
    predictor, uint8 step index, pad), then 8 interleaved 4-byte words per
    channel (low nibble first). Each channel outputs its predictor followed by
    63 decoded nibbles; the final nibble is padding.
    """
    if channels not in (1, 2) or len(data) % (BLOCK * channels):
        raise ValueError('Xbox ADPCM payload is not whole 36-byte channel blocks')
    out = [[] for _ in range(channels)]
    for start in range(0, len(data), BLOCK * channels):
        for ch in range(channels):
            predictor, index = struct.unpack_from('<hB', data, start + ch * 4)
            if index > 88:
                raise ValueError('Xbox ADPCM step index out of range')
            row = out[ch]
            row.append(predictor / 32768.0)
            for group in range(8):
                off = start + 4 * channels + (group * channels + ch) * 4
                bits = int.from_bytes(data[off:off + 4], 'little')
                for nibble in range(8):
                    if group == 7 and nibble == 7:
                        break
                    n = bits & 15
                    bits >>= 4
                    s = STEP[index]
                    d = ((2 * (n & 7) + 1) * s) >> 3
                    predictor += -d if n & 8 else d
                    if predictor > 32767:
                        predictor = 32767
                    elif predictor < -32768:
                        predictor = -32768
                    index += INDEX[n & 7]
                    if index < 0:
                        index = 0
                    elif index > 88:
                        index = 88
                    row.append(predictor / 32768.0)
    return out


class SoundTag:
    """One 'snd!' tag: rate, channel count and its permutations (undecoded)."""

    def __init__(self, cache, name):
        self.cache = cache
        self.name = name
        self.tag = cache.tag('snd!', name)
        sf = cache.fields('Sound')
        a = self.tag.address
        ratecode, chan, fmt = [struct.unpack('<H', cache.read(a + sf[k], 2))[0]
                               for k in ('sample rate', 'channel count', 'format')]
        if ratecode not in (0, 1) or chan not in (0, 1):
            raise ValueError('unsupported sound rate/channel code in %s' % name)
        if fmt != 1:
            raise ValueError('%s is not Xbox ADPCM (format %d)' % (name, fmt))
        self.rate = (22050, 44100)[ratecode]
        self.channels = chan + 1
        self.sound_class = struct.unpack('<H', cache.read(a + sf['sound class'], 2))[0]
        self.random_gain_modifier = struct.unpack('<f', cache.read(a + sf['random gain modifier'], 4))[0]
        self.permutations = []     # list of (gain, [raw chunk bytes...], parts)
        pf = cache.fields('SoundPitchRange')
        mf = cache.fields('SoundPermutation')
        for pitch in cache.block(a + sf['pitch ranges'], 'SoundPitchRange', 16):
            rows = cache.block(pitch + pf['permutations'], 'SoundPermutation', 1024)
            actual = struct.unpack('<H', cache.read(pitch + pf['actual permutation count'], 2))[0]
            if actual > len(rows):
                raise ValueError('permutation count exceeds block in %s' % name)
            for first in range(actual):
                chunks = []
                seen = set()
                index = first
                gain = struct.unpack('<f', cache.read(rows[first] + mf['gain'], 4))[0]
                pname = cache.string(rows[first])
                total = 0
                while index >= 0:
                    if index >= len(rows) or index in seen:
                        raise ValueError('bad permutation chain in %s' % name)
                    seen.add(index)
                    p = rows[index]
                    count, flags, offset, _, _ = struct.unpack('<iIIII', cache.read(p + mf['samples'], 20))
                    raw = cache.map.data
                    if not hasattr(cache, 'read_sound_samples') and not (0 <= count and 0 <= offset <= offset + count <= len(raw)):
                        raise ValueError('sample data outside the cache file in %s' % name)
                    total += count
                    if total > MAX_SAMPLE_BYTES:
                        raise ValueError('sound data exceeds supported size in %s' % name)
                    chunks.append((offset, count, flags))
                    index = struct.unpack('<h', cache.read(p + mf['next permutation index'], 2))[0]
                self.permutations.append(dict(name=pname, gain=gain, chunks=chunks, parts=len(seen), bytes=total))

    def duration(self, index):
        p = self.permutations[index]
        return p['bytes'] / (BLOCK * self.channels) * SAMPLES_PER_BLOCK / self.rate

    def raw(self, index):
        raw = self.cache.map.data
        if hasattr(self.cache, 'read_sound_samples'):
            return b''.join(self.cache.read_sound_samples(f, o, n) for o, n, f in self.permutations[index]['chunks'])
        return b''.join(bytes(raw[o:o + n]) for o, n, _ in self.permutations[index]['chunks'])

    def decode(self, index=0):
        """Per-channel float samples of one permutation."""
        if not 0 <= index < len(self.permutations):
            raise IndexError('%s has %d permutations, wanted %d' % (self.name, len(self.permutations), index))
        return decode_adpcm(self.raw(index), self.channels)


_CACHES = {}


def cache(name):
    if name not in _CACHES:
        if name.startswith('pc:'):
            import pcmap, sources, re
            map_name=name[3:]
            folder=sources.PC_CAMPAIGN_MAPS if re.fullmatch(r'[abcd][0-9]{2}',map_name) else sources.PC_MAPS
            _CACHES[name] = pcmap.PCCache(map_name, folder=folder)
            _CACHES[name].name = name
        else:
            _CACHES[name] = halo.Cache(name)
    return _CACHES[name]


def fold_mono(channels):
    """Average channels (keeps authored stereo from summing into clipping)."""
    if len(channels) == 1:
        return list(channels[0])
    n = min(len(c) for c in channels)
    k = 1.0 / len(channels)
    return [sum(c[i] for c in channels) * k for i in range(n)]
