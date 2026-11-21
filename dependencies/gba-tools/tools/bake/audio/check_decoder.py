"""Check Xbox IMA block framing and optionally compare owned PCM with FFmpeg.

Authored mono/stereo vectors always run. --owned checks every unique sound
permutation in the audio contract and the source title music; retail samples
are only read and passed through pipes, never embedded in this script.
"""
import argparse
import hashlib
import json
import struct
import subprocess

import xbox_sound as xs


def known_answers():
    def block(predictors, fills):
        return b''.join(struct.pack('<hBB', p, 0, 0) for p in predictors) + b''.join(bytes([v])*4 for _ in range(8) for v in fills)
    for channels in (1, 2):
        data=block([100,-100][:channels], [0x11,0x99][:channels])
        expected=[[100+2*n for n in range(64)]]
        if channels==2:expected += [[-100-2*n for n in range(64)]]
        actual=xs.decode_adpcm(data,channels)
        if [[round(v*32768) for v in row] for row in actual]!=expected:
            raise ValueError('IMA predictor/nibble known answer failed')
        altered=bytearray(data)
        for ch in range(channels):altered[4*channels+(7*channels+ch)*4+3] ^= 0xf0
        if xs.decode_adpcm(altered,channels)!=actual:raise ValueError('IMA padding nibble was decoded')
    try:xs.decode_adpcm(struct.pack('<hBB',0,89,0)+bytes(32),1)
    except ValueError:pass
    else:raise ValueError('IMA invalid step index accepted')
    return dict(mono=True, stereo=True, predictor_included=True, padding_ignored=True, invalid_index_rejected=True)


def wave_adpcm(raw, channels, rate):
    def chunk(key,data):return key+struct.pack('<I',len(data))+data+(b'\0' if len(data)&1 else b'')
    samples=len(raw)//(36*channels)*64
    fmt=struct.pack('<HHIIHHHH',0x69,channels,rate,rate*36*channels//64,36*channels,4,2,64)
    body=b'WAVE'+chunk(b'fmt ',fmt)+chunk(b'fact',struct.pack('<I',samples))+chunk(b'data',raw)
    return b'RIFF'+struct.pack('<I',len(body))+body


def compare(ffmpeg, cache_name, tag, permutation):
    sound=xs.SoundTag(xs.cache(cache_name),tag);raw=sound.raw(permutation)
    result=subprocess.run([str(ffmpeg),'-hide_banner','-loglevel','error','-c:a','adpcm_ima_xbox','-i','pipe:0',
                           '-f','s16le','-acodec','pcm_s16le','pipe:1'],
                          input=wave_adpcm(raw,sound.channels,sound.rate),stdout=subprocess.PIPE,stderr=subprocess.PIPE,check=True)
    ours=sound.decode(permutation)
    pcm=b''.join(struct.pack('<h',round(ours[ch][i]*32768)) for i in range(len(ours[0])) for ch in range(sound.channels))
    if pcm!=result.stdout:raise ValueError('Independent decoder mismatch: '+cache_name+' '+tag+' #'+str(permutation))
    return dict(cache=cache_name,tag=tag,permutation=permutation,format='Xbox IMA ADPCM',channels=sound.channels,
                rate=sound.rate,samples_per_channel=len(ours[0]),source_sha256=hashlib.sha256(raw).hexdigest(),
                pcm_sha256=hashlib.sha256(pcm).hexdigest(),ffmpeg_exact=True)


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--ffmpeg');parser.add_argument('--owned',action='store_true')
    parser.add_argument('--out');args=parser.parse_args()
    report=dict(decoder_revision=xs.DECODER_REVISION,known_answers=known_answers(),owned=[])
    if args.owned:
        if not args.ffmpeg:parser.error('--owned requires --ffmpeg for independent PCM comparison')
        import bindings,events
        rows,_=bindings.resolve(events.EVENTS)
        requested={(r[1],r[2],r[3]) for r in rows}|{('ui',tag,perm) for tag,perm in [(p[1],p[2]) for p in events.TITLE_MUSIC]}
        for cache,tag,permutation in sorted(requested):report['owned'].append(compare(args.ffmpeg,cache,tag,permutation))
    if args.out:
        from pathlib import Path
        import sources
        path=Path(args.out).resolve()
        if not sources.is_output_path(path):raise ValueError('Decoder receipt must stay in ignored project outputs')
        path.parent.mkdir(parents=True,exist_ok=True);path.write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps(dict(decoder_revision=report['decoder_revision'],known_answers=report['known_answers'],
                          independent_owned_permutations=len(report['owned']),
                          pc_permutations=sum(r['cache'].startswith('pc:') for r in report['owned']),
                          stereo_permutations=sum(r['channels']==2 for r in report['owned'])),indent=2))


if __name__=='__main__':main()
