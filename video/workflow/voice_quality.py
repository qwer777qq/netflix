"""Measured voice audition reports; never infer naturalness from LUFS or ASR."""
import json
import re
import subprocess
from pathlib import Path
from . import media,pipeline,presenter,spec


def audit(path):
    duration=presenter.audio_duration(path)
    levels=media.audio_levels(path)
    cmd=['ffmpeg','-hide_banner','-nostats','-i',str(path),'-vn','-af',
         'loudnorm=I=-16:TP=-1.5:LRA=11:print_format=json','-f','null','-']
    r=subprocess.run(cmd,capture_output=True,timeout=3600)
    log=r.stderr.decode('utf8','replace')
    if r.returncode:raise RuntimeError('Voice loudness measurement failed')
    matches=re.findall(r'\{\s*"input_i".*?\}',log,re.S)
    if not matches:raise RuntimeError('No loudness measurement')
    loudness=json.loads(matches[-1])
    # Silence boundaries are a review aid, not a claim that a word is complete.
    r=subprocess.run(['ffmpeg','-hide_banner','-nostats','-i',str(path),'-vn','-af',
                      'silencedetect=noise=-45dB:d=0.15','-f','null','-'],capture_output=True,timeout=3600)
    if r.returncode:raise RuntimeError('Silence measurement failed')
    log=r.stderr.decode('utf8','replace')
    events=[{'kind':m.group(1),'seconds':float(m.group(2))} for m in re.finditer(r'silence_(start|end): ([0-9.]+)',log)]
    return {'file':str(Path(path).resolve()),'sha256':media.sha256(path),'duration':duration,'levels':levels,
            'loudness':{k:loudness[k] for k in ('input_i','input_tp','input_lra','input_thresh')},
            'silence_events':events,'waveform_modified':False,'direct_listening':False,
            'review':{k:'pending' for k in ('pronunciation','identity','emphasis','pacing','breaths','word_endings','asr_match')},
            'status':'awaiting_listening','technical_clipping':levels['sample_peak']>=1}


def audition(path,out):
    """Same text/identity across explicitly configured engines; no automatic winner."""
    d=pipeline.read(path);spec.fields(d,('version','jobs'),'audition')
    if d.get('version')!=1 or not isinstance(d.get('jobs'),list) or not 1<=len(d['jobs'])<=6:raise ValueError('Use 1..6 explicit voice jobs')
    base=Path(path).resolve().parent;out=Path(out).resolve();jobs=[];text=None
    for p in d['jobs']:
        job=pipeline.local_file(base,p);config=presenter.validate(pipeline.read(job))
        if not config['voice']['text']:raise ValueError('Audition requires an exact reference text, including file mode')
        if text is not None and text!=config['voice']['text']:raise ValueError('Compare the same text across engines')
        text=config['voice']['text'];jobs.append(job)
    if out.exists():raise FileExistsError('Use a new audition folder; inspect uncertain calls before retry')
    out.mkdir(parents=True);record={'text':text,'results':[],'winner':None,'status':'running'}
    pipeline.save(out/'audition.json',record)
    for i,job in enumerate(jobs):
        voice=presenter.run(job,out/f'voice-{i+1}',voice_only=True)
        result=audit(voice);record['results'].append(result);pipeline.save(out/'audition.json',record)
    record['status']='awaiting_listening';pipeline.save(out/'audition.json',record)
    return out/'audition.json'
