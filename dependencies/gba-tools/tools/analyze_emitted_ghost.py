"""Audit an uninterrupted post-FIFO Ghost capture against its owned fire cue.

Requires NumPy/SciPy. Input is a native emulator PCM16 WAV, not the internal
224-sample mixer tap. Output stays in ignored project QA folders. Strong
source-correlated attacks establish cadence and detect a 16-sample phase slip;
unrelated mixed background means this is not a proof of every emitted sample.
"""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import sys
import wave

import numpy as np
from scipy import signal

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'tools/bake'))
import sources


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--wav',type=Path,required=True)
    parser.add_argument('--out',type=Path,required=True)
    parser.add_argument('--template',type=Path,default=ROOT/'assets-local/baked/audio/fire_plasma_rifle.wav')
    parser.add_argument('--threshold',type=float,default=.25)
    args=parser.parse_args()
    if not sources.is_output_path(args.out.resolve()):raise ValueError('Emitted-audio proof must stay in ignored outputs')
    args.out.mkdir(parents=True,exist_ok=True)
    with wave.open(str(args.wav)) as wav:
        if wav.getsampwidth()!=2:raise ValueError('Capture must be PCM16')
        rate=wav.getframerate();channels=wav.getnchannels()
        stereo=np.frombuffer(wav.readframes(wav.getnframes()),dtype='<i2').reshape(-1,channels)
        actual=stereo[:,0].astype(float)
    with wave.open(str(args.template)) as wav:
        if wav.getsampwidth()!=1 or wav.getnchannels()!=1:raise ValueError('Owned mixer cue must be mono PCM8')
        mixer_rate=wav.getframerate();cue=np.frombuffer(wav.readframes(wav.getnframes()),dtype=np.uint8).astype(float)-128
    source=np.diff(signal.resample_poly(cue,rate,mixer_rate));observed=np.diff(actual)
    reference=source[:len(signal.resample_poly(cue[:2500],rate,mixer_rate))-1]
    cross=signal.fftconvolve(observed,reference[::-1],mode='valid')
    energy=signal.fftconvolve(observed*observed,np.ones(len(reference)),mode='valid')
    score=cross/np.sqrt(np.maximum(energy*np.dot(reference,reference),1))
    peaks,_=signal.find_peaks(score,height=args.threshold,distance=round(rate*.1))
    times=peaks/rate;intervals=np.diff(times);frame_seconds=280896/16777216
    spacing=np.rint(intervals/frame_seconds).astype(int)
    # Each candidate is checked locally, so a FIFO jump cannot hide behind a
    # global correlation maximum. ±100 captured samples includes a16-mixer-
    # sample jump (~78samples in a65536Hz capture).
    width=round(rate*224/mixer_rate);windows=[]
    search=max(100,round(rate*20/mixer_rate))
    for frame in range(1,8):
        begin=frame*width;end=begin+width;template=source[begin:end]
        template_energy=np.dot(template,template);lags=[];scores=[]
        for onset in peaks:
            if onset+begin<search or onset+end+search>=len(observed):continue
            region=observed[onset+begin-search:onset+end+search]
            corr=signal.correlate(region,template,mode='valid',method='fft')
            local_energy=signal.convolve(region*region,np.ones(len(template)),mode='valid')
            normalized=corr/np.sqrt(np.maximum(local_energy*template_energy,1))
            best=int(np.argmax(normalized));lags.append(best-search);scores.append(float(normalized[best]))
        windows.append(dict(frame=frame,source_rms=float(np.sqrt(np.mean(template*template))),
                            lags_recorded_samples=lags,correlations=scores))
    lags=[lag for row in windows for lag in row['lags_recorded_samples']]
    slip=16*rate/mixer_rate
    output=dict(capture=str(args.wav.resolve()),capture_sha256=hashlib.sha256(args.wav.read_bytes()).hexdigest(),
                template=str(args.template.resolve()),template_sha256=hashlib.sha256(args.template.read_bytes()).hexdigest(),
                sample_rate=rate,channels=channels,pcm_seconds=len(actual)/rate,
                channels_exact=all(np.array_equal(stereo[:,0],stereo[:,i]) for i in range(1,channels)),
                threshold=args.threshold,onsets_seconds=times.tolist(),onset_correlations=score[peaks].tolist(),
                onset_count=len(peaks),observed_rate=float((len(peaks)-1)/(times[-1]-times[0])) if len(peaks)>1 else None,
                source_fullspin_period_seconds=10*frame_seconds,source_fullspin_rate=1/(10*frame_seconds),
                interval_vblank_histogram={str(k):int(v) for k,v in sorted(Counter(spacing).items())},
                interval_grid_max_error_recorded_samples=float(np.max(np.abs(intervals/frame_seconds-spacing))*frame_seconds*rate) if len(intervals) else None,
                strong_attack_windows=len(lags),within_one_recorded_sample=sum(abs(lag)<=1 for lag in lags),
                expected_16_mixer_sample_slip_recorded_samples=slip,
                candidate_16_sample_slips=sum(abs(abs(lag)-slip)<=max(3,rate/mixer_rate) for lag in lags),
                local_windows=windows,
                limits=['Source-correlated attack windows only; unrelated background prevents exact fullmixed-PCM reconstruction',
                        'Quiet tails and intervals outside attack windows remain unproven',
                        'Native emulator capture does not itself prove physical handheld output'])
    (args.out/'analysis.json').write_text(json.dumps(output,indent=2)+'\n')
    np.savez(args.out/'correlation.npz',score=score,peaks=peaks,sample_rate=rate)
    print(json.dumps({k:v for k,v in output.items() if k not in ('local_windows','onsets_seconds','onset_correlations')},indent=2))


if __name__=='__main__':main()
