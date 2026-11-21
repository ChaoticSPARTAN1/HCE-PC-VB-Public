"""Pure-Python sample processing for the GBA sound set (no numpy).

Float samples in [-1, 1). Resampling is a polyphase windowed-sinc FIR
(Blackman window, 48 taps per phase, passband 0.92 of the output Nyquist)
built once per (source rate, target rate) pair; a few seconds of audio per
sound keeps this fast enough in plain Python.
"""
import math
import random
import struct

TAPS = 48
HALF = TAPS // 2
_BANKS = {}


def _bank(source_rate, rate):
    key = (source_rate, rate)
    if key in _BANKS:
        return _BANKS[key]
    divisor = math.gcd(source_rate, rate)
    numerator, denominator = source_rate // divisor, rate // divisor
    cutoff = min(1.0, rate / source_rate) * 0.92   # fraction of the source Nyquist
    kernels = []
    for phase in range(denominator):
        fraction = phase / denominator
        weights = []
        for tap in range(-HALF + 1, HALF + 1):
            x = tap - fraction
            sinc = cutoff if x == 0 else math.sin(math.pi * cutoff * x) / (math.pi * x)
            w = x / HALF
            window = 0.42 + 0.5 * math.cos(math.pi * w) + 0.08 * math.cos(2 * math.pi * w)
            weights.append(sinc * max(0.0, window))
        total = sum(weights)
        kernels.append(tuple(v / total for v in weights))
    _BANKS[key] = (numerator, denominator, kernels)
    return _BANKS[key]


def resample(samples, source_rate, rate):
    """Anti-aliased rate conversion; zero extension keeps the true start/end."""
    if source_rate == rate:
        return list(samples)
    numerator, denominator, kernels = _bank(source_rate, rate)
    n = len(samples)
    pad = [0.0] * HALF
    x = pad + list(samples) + pad           # index i of source is at x[i + HALF]
    count = (n * rate + source_rate - 1) // source_rate
    out = []
    for i in range(count):
        at, phase = divmod(i * numerator, denominator)
        k = kernels[phase]
        base = at + 1                        # taps -HALF+1..HALF around 'at', shifted by HALF padding
        window = x[base:base + TAPS]
        if len(window) < TAPS:
            window = window + [0.0] * (TAPS - len(window))
        out.append(sum(a * b for a, b in zip(window, k)))
    return out


def peak(samples):
    return max((abs(v) for v in samples), default=0.0)


def rms(samples):
    return math.sqrt(sum(v * v for v in samples) / len(samples)) if samples else 0.0


def dbfs(value):
    return -200.0 if value <= 0 else 20 * math.log10(value)


def trim(samples, rate, lead_db=-45.0, tail_db=-50.0, pre_ms=2.0, post_ms=12.0):
    """Drop leading/trailing silence relative to the peak. Returns (samples, lead_cut, tail_cut)."""
    p = peak(samples)
    if p <= 0:
        return list(samples), 0, 0
    lead_level = p * 10 ** (lead_db / 20)
    tail_level = p * 10 ** (tail_db / 20)
    n = len(samples)
    start = next((i for i, v in enumerate(samples) if abs(v) > lead_level), 0)
    end = next((i for i in range(n - 1, -1, -1) if abs(samples[i]) > tail_level), n - 1) + 1
    start = max(0, start - int(rate * pre_ms / 1000))
    end = min(n, end + int(rate * post_ms / 1000))
    return list(samples[start:end]), start, n - end


def fade_in(samples, count):
    count = min(count, len(samples))
    for i in range(count):
        samples[i] *= 0.5 * (1 - math.cos(math.pi * (i + 0.5) / count))
    return samples


def fade_out(samples, count):
    n = len(samples)
    count = min(count, n)
    for i in range(count):
        g = 0.5 * (1 + math.cos(math.pi * (i + 1) / count))
        samples[n - count + i] *= g
    return samples


def cap_length(samples, rate, seconds, fade_seconds):
    """Cut to at most `seconds`, fading the cut tail. Returns (samples, cut?)."""
    limit = int(round(seconds * rate))
    if len(samples) <= limit:
        return samples, False
    out = samples[:limit]
    fade_out(out, int(round(fade_seconds * rate)))
    return out, True


def make_loop(samples, rate, offset, seconds, crossfade):
    """Seamless loop of `seconds` cut from `offset` seconds in: the first
    `crossfade` seconds are blended (equal-power) with the audio that follows
    the cut so the last sample runs back into the first without a click.
    Loop points are the whole result (start 0, end len)."""
    start = int(round(offset * rate))
    n = int(round(seconds * rate))
    x = int(round(crossfade * rate))
    if start + n + x > len(samples):
        raise ValueError('loop window (%d+%d+%d) exceeds source length %d' % (start, n, x, len(samples)))
    seg = list(samples[start:start + n])
    tail = samples[start + n:start + n + x]
    for i in range(x):
        t = (i + 0.5) / x
        a = math.sin(0.5 * math.pi * t)       # rises: the loop body
        b = math.cos(0.5 * math.pi * t)       # falls: what followed the cut
        seg[i] = seg[i] * a + tail[i] * b
    return seg


def mean_step(samples):
    """Mean |s[i+1] - s[i]| of a signal (its typical sample-to-sample slope)."""
    n = len(samples) - 1
    return sum(abs(samples[i + 1] - samples[i]) for i in range(n)) / n if n > 0 else 0.0


def loop_seam(samples):
    """|last - first| of a loop in full-scale units (small = clean seam)."""
    return abs(samples[-1] - samples[0]) if len(samples) > 1 else 0.0


def apply_gain(samples, gain):
    return [v * gain for v in samples]


def quantise8(samples, seed, dither_lsb=0.5):
    """Signed 8-bit with light TPDF dither (two uniforms, +-dither_lsb/2 each)."""
    rng = random.Random(seed)
    half = dither_lsb / 2
    out = bytearray()
    clipped = 0
    for v in samples:
        d = rng.uniform(-half, half) + rng.uniform(-half, half)
        q = int(round(v * 127.0 + d))
        if q > 127:
            q = 127
            clipped += 1
        elif q < -128:
            q = -128
            clipped += 1
        out.append(q & 0xff)
    return bytes(out), clipped


def wav_u8(signed_bytes, rate):
    """RIFF/WAVE, 8-bit PCM. RIFF 8-bit is unsigned, so bytes are offset by 128;
    the ROM side gets the signed samples back with (byte ^ 0x80)."""
    data = bytes((b + 128) & 0xff for b in signed_bytes)
    header = b'RIFF' + struct.pack('<I', 36 + len(data)) + b'WAVE'
    header += b'fmt ' + struct.pack('<IHHIIHH', 16, 1, 1, rate, rate, 1, 8)
    header += b'data' + struct.pack('<I', len(data))
    return header + data
