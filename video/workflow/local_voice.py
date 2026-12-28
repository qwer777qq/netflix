"""Optional isolated F5-TTS / Chatterbox engines, with preinstalled local weights.

No model downloads, dependency installation, fallback voices or shell commands.
Public model APIs are used; closed commercial TTS models are not reconstructed.
"""
import os
import subprocess
from pathlib import Path
from . import media, pipeline, spec


def template():
    return {"python":"engines/voice/.venv/Scripts/python.exe","reference":"media/authorized-voice.wav",
            "reference_text":"Exact transcript of the authorized reference.","device":"cuda",
            "checkpoint":"engines/voice/weights/model.safetensors","vocab":"engines/voice/weights/vocab.txt",
            "vocoder":"engines/voice/weights/vocos","model_dir":"engines/voice/weights",
            "model_version":"v3","languages":["ko"],"exaggeration":0.5,"cfg_weight":0.5,"seed":42}


def validate(voice):
    d=voice.get("local")
    if not isinstance(d,dict):raise ValueError("Local TTS requires voice.local configuration")
    spec.fields(d,template(),"voice.local")
    for k in ("python","reference","device"):spec.text(d.get(k),k)
    if d["device"] not in ("cpu","cuda","mps"):raise ValueError("Unknown voice device")
    if type(d.get("seed")) is not int:raise ValueError("Local voice seed required")
    if voice["mode"]=="f5":
        for k in ("reference_text","checkpoint","vocab","vocoder"):spec.text(d.get(k),k)
        if voice["language"] not in d.get("languages",[]):raise ValueError("Language not declared by this F5 checkpoint")
    else:
        spec.text(d.get("model_dir"),"model_dir")
        if d.get("model_version") not in ("v2","v3"):raise ValueError("Select the installed Chatterbox v2 or v3 weights")
        for k in ("exaggeration","cfg_weight"):spec.number(d.get(k),k,0,1)
    return d


def preflight(voice,base):
    d=validate(voice);base=Path(base)
    required=["python","reference"]+(["checkpoint","vocab","vocoder"] if voice["mode"]=="f5" else ["model_dir"])
    missing=[str(base/d[k]) for k in required if not (base/d[k]).exists()]
    imported=False
    if not missing:
        module="f5_tts.api" if voice["mode"]=="f5" else "chatterbox.mtl_tts"
        r=subprocess.run([str((base/d["python"]).resolve()),"-c",f"import {module}"],capture_output=True,timeout=120)
        imported=r.returncode==0
    return {"ready":not missing and imported,"missing":missing,"imports":imported,"live_inference_verified":False}


def synthesize(voice,base,out):
    d=validate(voice);base=Path(base);out=Path(out)
    check=preflight(voice,base)
    if not check["ready"]:raise ValueError("Local voice runtime/weights missing; no cloud fallback")
    config=dict(d)
    for k in ("python","reference","checkpoint","vocab","vocoder","model_dir"):
        if k in config:config[k]=str((base/config[k]).resolve())
    config.update(engine=voice["mode"],text=voice["text"],language=voice["language"],model=voice["model"],output=str(out/"voice.wav"))
    request=out/"local-voice-request.json";pipeline.save(request,config)
    # Force HuggingFace offline, including library-internal auxiliary downloads.
    env=os.environ.copy();env.update(HF_HUB_OFFLINE="1",TRANSFORMERS_OFFLINE="1",HF_HUB_DISABLE_TELEMETRY="1")
    with (out/"local-voice.log").open("wb") as log:
        r=subprocess.run([config["python"],str(Path(__file__).with_name("voice_worker.py")),str(request)],
                         stdout=log,stderr=subprocess.STDOUT,env=env,timeout=1800)
    if r.returncode:raise RuntimeError("Local TTS failed; inspect local-voice.log. No automatic retry.")
    result=out/"voice.wav"
    if not result.is_file():raise RuntimeError("Local TTS produced no audio")
    media.run(["ffmpeg","-v","error","-xerror","-i",result,"-f","null","-"])
    return result
