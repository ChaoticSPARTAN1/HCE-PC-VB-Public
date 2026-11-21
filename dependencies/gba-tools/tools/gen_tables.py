"""Generate small math tables into build/gen."""
import math
from pathlib import Path

OUT = Path(__file__).resolve().parents[1] / 'build' / 'gen'
OUT.mkdir(parents=True, exist_ok=True)
sin = [int(round(math.sin(i / 1024 * 2 * math.pi) * 16384)) for i in range(1024)]
(OUT / 'sin_lut.inc').write_text(','.join(str(min(16383, max(-16384, v))) for v in sin) + '\n')
atan = [int(round(math.atan(i / 256) / (math.pi / 4) * 8192)) for i in range(257)]
(OUT / 'atan_lut.inc').write_text(','.join(map(str, atan)) + '\n')
recip = [1 << 24] + [(1 << 24) // i for i in range(1, 4096)]   # 2^24 / n (render.arm.c recip_tab, ROM)
(OUT / 'recip_lut.inc').write_text(','.join(map(str, recip)) + '\n')
