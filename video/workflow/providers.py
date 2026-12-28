"""Public API interoperability, not proprietary model internals.

Cloud calls are optional. The local presenter/lecture path never imports this
module. Sources and verification limits live in PROVIDER_ARCHITECTURE.md.
"""
import hashlib
import json
import os
from pathlib import Path
import urllib.error
import urllib.parse
import urllib.request
import uuid

from . import pipeline, job_lock


CAPABILITIES = {
    "ltx_video_0_9_5": {"kind":"local", "text_video":True, "video_conditioning":True, "implemented":True},
    "modelark_seedance_2_6": {"kind":"cloud","implemented":"request_lifecycle","live_verified":False},
    "kling_4_5": {"kind":"benchmark","implemented":False},
    "nano_banana_3": {"kind":"image_benchmark","implemented":False},
    "sadtalker": {"kind":"local", "portrait_audio":True, "implemented":True},
    "higgsfield_seedance_2_5": {"kind":"cloud", "portrait_audio":True, "implemented":"request_lifecycle", "live_verified":False},
    "musetalk": {"kind":"local", "lip_sync":True, "implemented":False},
    "liveportrait": {"kind":"local", "driving_video":True, "audio_alone":False, "implemented":False},
    "higgsfield_muse_video_2": {"kind":"cloud", "implemented":False, "blocker":"model schema not verified"},
    "meta_muse_app": {"kind":"application", "implemented":False, "blocker":"no verified public automation API"},
}


def seedance_reference(prompt, images, audio, duration=8, resolution="720p", ratio="16:9"):
    """Contract observed in official higgsfield-ai/app-templates; no call here."""
    if not isinstance(prompt,str) or not prompt.strip(): raise ValueError("prompt is required")
    if not isinstance(images,list) or not 1<=len(images)<=4: raise ValueError("Supply 1..4 image URLs")
    if type(duration) is not int or not 4<=duration<=30: raise ValueError("duration must be an integer 4..30")
    if resolution not in ("480p","720p"): raise ValueError("Unverified resolution")
    if ratio not in ("16:9","9:16","1:1"): raise ValueError("Unverified aspect ratio")
    for url in images+[audio]:
        p=urllib.parse.urlsplit(url)
        if p.scheme!="https" or not p.netloc or p.username or p.password: raise ValueError("Use HTTPS asset URLs")
    return {"endpoint":"bytedance/seedance-2.5/reference-to-video",
            "body":{"prompt":prompt,"image_urls":images,"audio_urls":[audio],"duration":duration,
                    "resolution":resolution,"aspect_ratio":ratio,"generate_audio":True,"bitrate_mode":"standard"}}


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None  # Never forward provider credentials to an asset/CDN host.


def request(method, path, body=None, idem=None):
    if not path.startswith(("bytedance/seedance-2.5/", "requests/")) or ".." in path or "?" in path:
        raise ValueError("Unsupported API path")
    key=os.environ.get("HF_API_KEY")
    if not key:
        kid=os.environ.get("HF_API_KEY_ID");secret=os.environ.get("HF_API_KEY_SECRET")
        if not kid or not secret: raise ValueError("Higgsfield API credentials not configured; web credits are separate")
        key=kid+":"+secret
    headers={"Authorization":"Key "+key,"Content-Type":"application/json"}
    if idem: headers["Idempotency-Key"]=idem
    req=urllib.request.Request("https://api.higgsfield.ai/"+path,
        data=json.dumps(body).encode() if body is not None else None,headers=headers,method=method)
    try:
        with urllib.request.build_opener(NoRedirect()).open(req,timeout=120) as r:return json.load(r)
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"Higgsfield HTTP {exc.code}; response content omitted to protect credentials") from None
    except (urllib.error.URLError,TimeoutError):
        raise RuntimeError("Higgsfield connection uncertain; keep the existing idempotency key") from None


def submit(contract, folder, *, allow_paid=False, transport=request):
    """One persisted logical request. Repeat uses the same key and payload.

    Caller must verify the current price/account before explicitly opting in.
    A completed submission is not an output or a perceptual quality pass.
    """
    if not allow_paid: raise ValueError("Explicit paid API opt-in required; browser subscription is not API credit")
    with job_lock.exclusive(folder):
        return _submit(contract,folder,transport)


def _submit(contract,folder,transport):
    if contract.get("endpoint")!="bytedance/seedance-2.5/reference-to-video":
        raise ValueError("Unverified model contract")
    folder=Path(folder);folder.mkdir(parents=True,exist_ok=True)
    statefile=folder/"request-state.json"
    fingerprint=hashlib.sha256(json.dumps(contract,sort_keys=True).encode()).hexdigest()
    if statefile.exists():
        state=pipeline.read(statefile)
        if state["fingerprint"]!=fingerprint: raise ValueError("Payload changed; cannot reuse request identity")
        if state.get("request_id"):return state
    else:
        state={"fingerprint":fingerprint,"idempotency_key":str(uuid.uuid4()),"status":"prepared"}
    state["status"]="submitted_or_uncertain";pipeline.save(statefile,state)
    result=transport("POST",contract["endpoint"],contract["body"],state["idempotency_key"])
    rid=result.get("request_id","")
    try:uuid.UUID(rid)
    except (ValueError,TypeError):raise RuntimeError("Invalid request ID; retain state and reconcile manually") from None
    state.update(request_id=rid,status=result.get("status","unknown"))
    pipeline.save(statefile,state)
    return state


def poll(folder, *, transport=request):
    p=Path(folder)/"request-state.json";state=pipeline.read(p)
    rid=str(uuid.UUID(state["request_id"]))
    result=transport("GET",f"requests/{rid}/status")
    status=result.get("status")
    if status not in ("queued","in_progress","completed","failed","nsfw","canceled"):
        raise RuntimeError("Unknown provider status; not treated as completed")
    state.update(status=status)
    # Raw signed download URLs stay only in a private local result, never logs.
    if status=="completed":pipeline.save(Path(folder)/"private-result.json",result)
    pipeline.save(p,state)
    return state
