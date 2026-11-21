"""Exercise the actual engine mixer with authored PCM and fractional cursors.

Pass --cc <native C compiler> --out <ignored output directory>. No retail PCM
is embedded. This checks the C mixer against a separate sample-position
reference, including start-to-loop, full loops, end, and phase-specific pitch.
Hardware cycle cost is separately measured by dbg_audio_cyc in an actual ROM.
"""
import argparse
import json
import os
import re
import struct
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cc', required=True)
    parser.add_argument('--out', required=True)
    args = parser.parse_args()
    import sources
    out = Path(args.out).resolve()
    if not sources.is_output_path(out):
        raise ValueError('Native mixer test files must stay in ignored outputs')
    out.mkdir(parents=True, exist_ok=True)
    root = Path(__file__).resolve().parents[3]
    source = (root / 'src/audio.c').read_text()
    body = re.search(r'static void mix_engine\(Voice \*v, int slot\) \{.*?\n\}', source, re.S).group(0)
    pcm = [(i * 19 + i * i // 7) % 255 - 127 for i in range(1200)]
    cases = [(phase, step, fraction) for phase in range(3) for step in (4096, 5734, 8192) for fraction in (0, 2047)]
    prelude = '''#include <stdint.h>
#include <stdio.h>
#ifdef _WIN32
#include <io.h>
#include <fcntl.h>
#endif
typedef int8_t s8;typedef int32_t s32;typedef uint8_t u8;typedef uint16_t u16;
typedef struct {const s8 *pos,*end,*loop;s32 vol;u8 prio,owner;u16 event;s32 cvol;} Voice;
#define N 224
static int16_t acc[N];static s8 sfx_pcm[1200];static unsigned sfx_len[2]={80,512};
static int16_t engine_event[2]={1,1};static u16 engine_pitch[2][3];
'''
    harness = prelude + body + '\nint main(void){\n#ifdef _WIN32\n_setmode(_fileno(stdout),_O_BINARY);\n#endif\n'
    harness += 'for(int i=0;i<1200;i++)sfx_pcm[i]=(i*19+i*i/7)%255-127;\n'
    for phase, step, fraction in cases:
        begin, end = ((0, 80), (256, 768), (1024, 1115))[phase]
        harness += '{Voice v={sfx_pcm+%d,sfx_pcm+%d,%s,51,%d,0,0,%d};' % (begin, end, '0' if phase == 2 else 'sfx_pcm+256', phase, fraction)
        harness += 'engine_pitch[0][0]=%d;engine_pitch[0][1]=%d;engine_pitch[0][2]=%d;' % (step, min(step + 197, 8192), step)
        harness += 'for(int block=0;block<5;block++){for(int i=0;i<N;i++)acc[i]=0;if(v.pos)mix_engine(&v,0);'
        harness += 'int state[4]={v.pos?(int)(v.pos-sfx_pcm):-1,v.prio,v.cvol,v.event};fwrite(state,4,4,stdout);fwrite(acc,2,N,stdout);}}\n'
    harness += 'return 0;}\n'
    cfile = out / 'engine_mixer.c'; exe = out / 'engine_mixer.exe'
    cfile.write_text(harness)
    environment = dict(os.environ)
    environment['PATH'] = str(Path(args.cc).resolve().parent) + os.pathsep + environment.get('PATH', '')
    subprocess.run([args.cc, '-O2', '-std=c11', str(cfile), '-o', str(exe)], check=True, env=environment)
    raw = subprocess.check_output([str(exe)], env=environment)
    offset = 0; comparisons = 0
    for phase, step, fraction in cases:
        pos, end = ((0, 80), (256, 768), (1024, 1115))[phase]
        current = phase; event = 0; live = True; stored_fraction = fraction
        for block in range(5):
            expected = []
            for i in range(224):
                if not live:
                    expected.append(0); continue
                if pos >= end:
                    if phase == 2:
                        live = False; expected.append(0); continue
                    pos = 256 + pos - end; end = 768; current = 1; event = 1
                a = pcm[pos]
                b = pcm[pos + 1] if pos + 1 < end else pcm[256] if phase != 2 else a
                expected.append(((a + ((b - a) * fraction // 4096)) * 51) // 64)
                pitch = min(step + 197, 8192) if current == 1 else step
                fraction += pitch; pos += fraction // 4096; fraction %= 4096
            if live:
                stored_fraction = fraction
            state = struct.unpack_from('<4i', raw, offset); offset += 16
            samples = struct.unpack_from('<224h', raw, offset); offset += 448
            if tuple(expected) != samples or state != (pos if live else -1, current, stored_fraction, event):
                raise ValueError('Native engine cursor/PCM mismatch: ' + str((phase, step, block, state, (pos if live else -1, current, stored_fraction, event), next(((i,a,b) for i,(a,b) in enumerate(zip(expected,samples)) if a!=b),None))))
            comparisons += 224
    assert offset == len(raw)
    report = dict(native_c_mixer_exact=True, authored_cases=len(cases), blocks_per_case=5,
                  compared_output_samples=comparisons, phases=['start', 'loop', 'end'],
                  pitch_q12=[4096, 5734, 8192], interpolation='linear', source_phase_steps=True,
                  voice_struct_growth=0, actual_hardware_cycles='requires ROM dbg_audio_cyc observation')
    (out / 'proof.json').write_text(json.dumps(report, indent=2) + '\n')
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
