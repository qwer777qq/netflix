"""Optional talking-presenter stages. No Higgsfield dependency or implicit provider fallback.

Local SadTalker executes in a separate, user-installed environment. A supplied
voice file needs no cloud account. Optional ElevenLabs uses an existing voice ID.
Never installs models, clones voices, publishes, or claims perceptual QA implicitly.
"""
import base64
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import urllib.error
import urllib.request

from . import media, pipeline, spec, job_lock, local_voice


def template():
    return {"version": 1, "consent": False, "image": "media/presenter.png",
            "voice": {"mode": "file", "file": "media/voice.wav", "text": "",
                      "model": "eleven_v3", "language": "ko", "expected_name": None},
            "engine": {"name": "sadtalker", "repo": "engines/SadTalker", "python": "engines/SadTalker/.venv/Scripts/python.exe",
                       "size": 256, "batch_size": 1, "cpu": False,
                       "motion_reference": None, "expression_scale": 1.0}}


def validate(d):
    spec.fields(d, template(), "presenter")
    if type(d.get("version")) is not int or d["version"] != 1 or d.get("consent") is not True:
        raise ValueError("Set consent=true only for an authorized portrait and voice")
    spec.text(d.get("image"), "image")
    v, e = d["voice"], d["engine"]
    spec.fields(v, (*template()["voice"],"local"), "voice")
    spec.fields(e, template()["engine"], "engine")
    if v.get("mode") not in ("file", "elevenlabs", "f5", "chatterbox"):
        raise ValueError("Supported voice modes: file, elevenlabs, f5, chatterbox")
    if v["mode"] == "file": spec.text(v.get("file"), "voice.file")
    else:
        for k in ("text", "model", "language"): spec.text(v.get(k), "voice." + k)
        if len(v["text"]) > 2000: raise ValueError("Split narration into blocks of at most 2000 characters")
    if v["mode"] in ("f5","chatterbox"):local_voice.validate(v)
    if e.get("name") != "sadtalker": raise ValueError("Only sadtalker is executable locally in this adapter")
    for k in ("repo", "python"): spec.text(e.get(k), "engine." + k)
    if e.get("size") not in (256, 512) or type(e.get("batch_size")) is not int or not 1 <= e["batch_size"] <= 8:
        raise ValueError("Use size 256/512 and batch_size 1..8")
    if type(e.get("cpu")) is not bool: raise ValueError("engine.cpu must be boolean")
    spec.number(e.get("expression_scale", 1.0), "engine.expression_scale", 0.1, 2)
    if e.get("motion_reference") is not None:
        spec.text(e["motion_reference"], "engine.motion_reference")
    return d


def audio_duration(path):
    d=json.loads(media.run(["ffprobe","-v","error","-show_streams","-show_format","-of","json",path]))
    if not any(s.get("codec_type")=="audio" for s in d["streams"]): raise ValueError("No audio stream")
    return float(d["format"]["duration"])


def alignment_cues(alignment, max_chars=18, duration=None):
    """Use returned character times, never guessed evenly spaced narration times."""
    chars=alignment["characters"];starts=alignment["character_start_times_seconds"];ends=alignment["character_end_times_seconds"]
    if not (len(chars)==len(starts)==len(ends)) or not chars:raise ValueError("Invalid character alignment")
    previous=0
    for a,b in zip(starts,ends):
        spec.number(a,"alignment start",0,1800);spec.number(b,"alignment end",0,1800)
        if a<previous or b<a:raise ValueError("Unordered character alignment")
        previous=b
    if duration is not None and ends[-1]>duration+.15:
        raise ValueError("Alignment exceeds measured audio duration")
    cues=[];i=0
    while i<len(chars):
        while i<len(chars) and chars[i].isspace():i+=1
        if i==len(chars):break
        j=min(len(chars),i+max_chars)
        punctuation=next((k+1 for k in range(i,j) if chars[k] in '.?!。！？'),None)
        if punctuation:j=punctuation
        elif j<len(chars):
            spaces=[k for k in range(i+max_chars//2,j) if chars[k].isspace()]
            if spaces:j=spaces[-1]
        text=''.join(chars[i:j]).strip()
        end=min(ends[j-1],duration) if duration is not None else ends[j-1]
        if text and end>starts[i]:cues.append({"start":starts[i],"end":end,"text":text})
        i=j
    return cues


def preflight(path):
    d=validate(pipeline.read(path)); base=Path(path).resolve().parent
    e=d["engine"]; repo=(base/e["repo"]).resolve(); py=(base/e["python"]).resolve()
    required=[repo/"inference.py", repo/"checkpoints"/f"SadTalker_V0.0.2_{e['size']}.safetensors",
              repo/"checkpoints/mapping_00109-model.pth.tar", repo/"gfpgan/weights/alignment_WFLW_4HG.pth",
              repo/"gfpgan/weights/detection_Resnet50_Final.pth",py,base/d["image"]]
    if d["voice"]["mode"]=="file": required.append(base/d["voice"]["file"])
    if e.get("motion_reference"): required.append(base/e["motion_reference"])
    missing=[str(p) for p in required if not p.is_file() or not p.stat().st_size]
    env={k:bool(os.environ.get(k)) for k in ("ELEVENLABS_API_KEY","ELEVENLABS_VOICE_ID")}
    dependency=None
    if py.is_file():
        r=subprocess.run([str(py),"-c","import torch, safetensors, cv2, gfpgan, librosa; import json; print(json.dumps({'cuda':torch.cuda.is_available(),'torch':torch.__version__}))"],cwd=repo,capture_output=True,timeout=120)
        if r.returncode==0:
            try: dependency=json.loads(r.stdout.decode().strip().splitlines()[-1])
            except (ValueError,IndexError): dependency={"error":"invalid runtime report"}
        else: dependency={"error":"runtime import failed; inspect isolated engine environment"}
    ready=not missing and dependency is not None and "error" not in dependency
    if ready and not e["cpu"] and not dependency["cuda"]: ready=False
    if d["voice"]["mode"]=="elevenlabs" and not all(env.values()): ready=False
    voice_runtime=None
    if d["voice"]["mode"] in ("f5","chatterbox"):
        voice_runtime=local_voice.preflight(d["voice"],base);ready=ready and voice_runtime["ready"]
    return {"ready":ready,"engine":"sadtalker","missing":missing,"runtime":dependency,"voice_runtime":voice_runtime,
            "voice_credentials_present":env,"higgsfield_required":False,"generation_started":False}


def eleven_request(method, endpoint, body=None):
    key=os.environ.get("ELEVENLABS_API_KEY")
    if not key: raise ValueError("ELEVENLABS_API_KEY is not configured")
    req=urllib.request.Request("https://api.elevenlabs.io/v1/"+endpoint,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"xi-api-key":key,"Content-Type":"application/json"},method=method)
    try:
        with urllib.request.urlopen(req,timeout=180) as r: return json.load(r)
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"ElevenLabs HTTP {exc.code}; no automatic retry or voice/model substitution") from None
    except (urllib.error.URLError,TimeoutError):
        raise RuntimeError("ElevenLabs connection uncertain; inspect request before retrying") from None


def voice(d, base, out):
    """Persist a voice stage before a billable request; ambiguous requests never auto-retry."""
    v=d["voice"]; stamp=out/"voice-state.json"
    identity=dict(v)
    if v["mode"]=="file": identity["source_sha256"]=media.sha256(pipeline.local_file(base,v["file"]))
    if v["mode"] in ("f5","chatterbox"):
        identity["reference_sha256"]=media.sha256(pipeline.local_file(base,v["local"]["reference"]))
    fingerprint=hashlib.sha256(json.dumps(identity,sort_keys=True).encode()).hexdigest()
    if stamp.exists():
        state=pipeline.read(stamp)
        if state.get("fingerprint")!=fingerprint: raise ValueError("Voice job changed; use a new output folder")
        if state.get("status")=="completed":
            p=out/state["file"]
            if media.sha256(p)!=state["sha256"]: raise ValueError("Voice artifact changed")
            return p
        raise ValueError("Earlier voice request is not completed; reconcile it instead of automatic resubmission")
    if v["mode"]=="file":
        source=pipeline.local_file(base,v["file"])
        target=out/("voice"+source.suffix.lower()); shutil.copyfile(source,target)
    elif v["mode"] in ("f5","chatterbox"):
        pipeline.save(stamp,{"status":"running","fingerprint":fingerprint})
        target=local_voice.synthesize(v,base,out)
    else:
        vid=os.environ.get("ELEVENLABS_VOICE_ID","")
        if not vid or not vid.isalnum(): raise ValueError("Set an existing ELEVENLABS_VOICE_ID in the environment")
        actual=eleven_request("GET","voices/"+vid)
        if v.get("expected_name") and actual.get("name")!=v["expected_name"]:
            raise ValueError("Existing voice name does not match; refusing substitution")
        pipeline.save(stamp,{"status":"submitted_or_uncertain","fingerprint":fingerprint})
        data=eleven_request("POST","text-to-dialogue/with-timestamps?output_format=mp3_44100_128",
            {"model_id":v["model"],"language_code":v["language"],"inputs":[{"text":v["text"],"voice_id":vid}]})
        target=out/"voice.mp3"
        target.write_bytes(base64.b64decode(data["audio_base64"],validate=True))
        alignment=data.get("normalized_alignment") or data.get("alignment")
        pipeline.save(out/"alignment.json",alignment)
    duration=audio_duration(target)
    pipeline.save(stamp,{"status":"completed","fingerprint":fingerprint,"file":target.name,
                        "sha256":media.sha256(target),"duration":duration,"direct_listening":False,
                        "provider_charge":"not_measured" if v["mode"]=="elevenlabs" else 0,
                        "provider":v["mode"],"model":("chatterbox_multilingual_"+v["local"]["model_version"] if v["mode"]=="chatterbox" else v.get("model") if v["mode"]!="file" else None)})
    return target


def run(path, out, voice_only=False):
    with job_lock.exclusive(out):
        return _run(path,out,voice_only)


def _run(path, out, voice_only=False):
    d=validate(pipeline.read(path));base=Path(path).resolve().parent
    out=Path(out).resolve();out.mkdir(parents=True,exist_ok=True)
    jobfile=out/"job.json"
    if jobfile.exists() and pipeline.read(jobfile)!=d: raise ValueError("Job changed; choose a new output directory")
    pipeline.save(jobfile,d)
    portrait=pipeline.local_file(base,d["image"])
    image_hash=media.sha256(portrait)
    ref=d["engine"].get("motion_reference")
    motion=pipeline.local_file(base, ref) if ref else None
    ref_hash=media.sha256(motion) if motion else None
    manifest=out/"manifest.json"
    if manifest.exists():
        old=pipeline.read(manifest)
        if old.get("image_sha256")!=image_hash: raise ValueError("Portrait changed; choose a new output directory")
        if old.get("motion_sha256") != ref_hash: raise ValueError("Motion reference changed; use a new output")
        if old.get("status")=="completed":
            voice(d, base, out)
            result=out/old["file"]
            if media.sha256(result)!=old["sha256"]: raise ValueError("Presenter artifact changed")
            return result
    if not voice_only:
        check=preflight(path);pipeline.save(out/"preflight.json",check)
        if not check["ready"]: raise ValueError("Local presenter runtime is not ready; see preflight.json")
    sound=voice(d,base,out)
    if voice_only: return sound
    state={"status":"running","engine":"sadtalker","image_sha256":image_hash,"motion_sha256":ref_hash,
           "audio_sha256":media.sha256(sound),"higgsfield_calls":0,"higgsfield_credits":0,"local_inference_charge":0,
           "voice_charge":pipeline.read(out/"voice-state.json").get("provider_charge","not_measured"),
           "visual_review":"pending","direct_listening":False,"lip_sync_review":"pending"}
    pipeline.save(manifest,state)
    e=d["engine"];repo=(base/e["repo"]).resolve();py=(base/e["python"]).resolve()
    # ASCII staged names avoid third-party OpenCV Windows Unicode path failures.
    runtime=tempfile.TemporaryDirectory(prefix="lecture-presenter-")
    runtime_root=Path(runtime.name)
    staged=runtime_root/"input.png"
    from PIL import Image, ImageOps
    ImageOps.exif_transpose(Image.open(portrait)).convert("RGB").save(staged)
    staged_sound=runtime_root/("voice"+sound.suffix)
    shutil.copyfile(sound,staged_sound)
    attempts=out/"engine-results";attempts.mkdir(exist_ok=True)
    work=attempts/("attempt-"+str(len(list(attempts.iterdir()))+1));work.mkdir()
    result_dir=runtime_root/"result"; result_dir.mkdir()
    cmd=[str(py),str(repo/"inference.py"),"--source_image",str(staged),"--driven_audio",str(staged_sound),
         "--result_dir",str(result_dir),"--checkpoint_dir",str(repo/"checkpoints"),"--preprocess","full",
         "--size",str(e["size"]),"--batch_size",str(e["batch_size"])]
    if e["cpu"]: cmd.append("--cpu")
    cmd.extend(["--expression_scale", str(e.get("expression_scale", 1.0))])
    try:
        if motion:
            duration=audio_duration(sound)
            if media.probe(motion)["duration"] + .04 < duration:
                raise ValueError("Motion reference is shorter than narration")
            driver=runtime_root/"driver.mp4"
            media.run(["ffmpeg","-v","error","-xerror","-i",motion,"-t",str(duration),
                       "-an","-vf","fps=25","-c:v","libx264","-crf","16",driver])
            cmd.extend(["--ref_pose", str(driver), "--ref_eyeblink", str(driver)])
        pipeline.save(out/"engine-command.json",cmd)
        with (work/"inference.log").open("wb") as log:
            r=subprocess.run(cmd,cwd=repo,stdout=log,stderr=subprocess.STDOUT,timeout=1800)
        if r.returncode: raise RuntimeError("Local inference failed; see engine-results inference.log")
        candidates=list(result_dir.glob("*.mp4"))
        if len(candidates)!=1: raise RuntimeError("Expected exactly one completed presenter MP4")
        result=out/"presenter.mp4";shutil.copyfile(candidates[0],result)
        info=media.probe(result)
        if abs(info["duration"]-audio_duration(sound))>.15: raise ValueError("Presenter duration does not match voice")
        media.run(["ffmpeg","-v","error","-i",result,"-f","null","-"],timeout=1800)
        state.update(status="completed",file=result.name,sha256=media.sha256(result),duration=info["duration"],
                     dimensions=[info["width"],info["height"]],decode_pass=True)
        pipeline.save(manifest,state)
        return result
    except Exception as exc:
        state.update(status="failed",error=type(exc).__name__)
        pipeline.save(manifest,state)
        raise
    finally:
        runtime.cleanup()
