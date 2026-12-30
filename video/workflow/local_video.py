"""Offline text, still or final-frame conditioned video shots for either studio format."""
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from video.download_ltx import MODEL, REV, inventory, verify
from . import job_lock, media, pipeline, spec, direction

WORKER = Path(__file__).with_name("ltx_worker.py")
UHD_GRIDS = ((3840, 2176), (2176, 3840))


def template():
    return {"version": 1, "model_dir": "weights/ltx", "python": None, "device": "cuda",
            "prompt": "Snow falls across a quiet canal at blue hour. Golden reflections ripple on the dark water. Slow forward tracking shot.",
            "negative": "static frame, text, watermark, distortion, low quality, flicker",
            "first": None, "last": None, "extend": None,
            "reference_video": None, "reference_strength": 0.65, "direction": {},
            "width": 512, "height": 288, "frames": 49, "fps": 24,
            "steps": 30, "guidance": 3.0, "seed": 42}


def validate(raw):
    spec.fields(raw, template(), "local video")
    d = {**template(), **raw}
    if type(raw.get("version")) is not int or raw["version"] != 1 or d["device"] not in ("cpu", "cuda"):
        raise ValueError("Expected version 1 and device cpu or cuda")
    spec.text(raw.get("prompt"), "prompt")
    direction.validate(d["direction"])
    spec.text(d["negative"], "negative", required=False)
    for key in ("python", "first", "last", "extend", "model_dir", "reference_video"):
        if key == "model_dir" or d[key] is not None:
            spec.text(d[key], key)
            if "://" in d[key]:
                raise ValueError("Only local files are supported")
    if d["first"] and d["extend"]:
        raise ValueError("Choose a first frame or extend an existing clip")
    if d["reference_video"] and any(d[k] for k in ("first","last","extend")):
        raise ValueError("Use either full video conditioning or keyframes")
    spec.number(d["reference_strength"], "reference_strength", 0.01, 0.99)
    native = (d["width"], d["height"]) in UHD_GRIDS
    if native and any(d[k] for k in ("last", "extend")):
        raise ValueError("Native UHD accepts text or a matching UHD reference")
    if native and d["reference_video"] and d["frames"] != 9:
        raise ValueError("Use nine native frames for motion-conditioned UHD inserts")
    limit = 3840 if native else 1280
    for key, low, high in (("width",128,limit),("height",128,limit),("frames",9,25 if native else 257),
                           ("steps",4,100),("fps",8,60),("seed",0,2**32-1)):
        if type(d[key]) is not int or not low <= d[key] <= high:
            raise ValueError(f"{key} must be an integer in {low}..{high}")
    if d["width"] % 32 or d["height"] % 32 or (d["frames"]-1) % 8:
        raise ValueError("LTX requires dimensions divisible by 32 and 8n+1 frames")
    spec.number(d["guidance"], "guidance", 1, 12)
    return d


def prepare(path, previous=None):
    path = Path(path).resolve()
    d = validate(pipeline.read(path))
    d["prompt"], d["negative"] = direction.compile_prompt(d["prompt"], d["direction"], d["negative"])
    if previous:
        if d["first"] or d["extend"] or d["reference_video"]:
            raise ValueError("Previous clip conflicts with first/extend")
        d["extend"] = str(previous)
    for key in ("first", "last", "extend", "python", "reference_video"):
        if d[key]:
            d[key] = str(pipeline.local_file(path.parent, d[key]))
    d["python"] = d["python"] or sys.executable
    if d["first"] and (d["width"], d["height"]) in UHD_GRIDS:
        from PIL import Image, ImageOps
        required = (3840,2160) if d["width"] == 3840 else (2160,3840)
        with Image.open(d["first"]) as source:
            if max(source.size) != 3840 or ImageOps.exif_transpose(source).size != required:
                raise ValueError("Opening frame must already match the UHD camera raster")
    d["model_dir"] = str((path.parent / d["model_dir"]).resolve())
    return d


def check(d, deep=False):
    root = Path(d["model_dir"])
    bad = []
    for f in inventory():
        p = root / f["rfilename"]
        if not p.is_file() or p.stat().st_size != f["size"] or (deep and not verify(p, f)):
            bad.append(f["rfilename"])
    if bad:
        raise ValueError("Install model with video/download_ltx.py. Missing or corrupt: " + ", ".join(bad))
    if not all(shutil.which(name) for name in ("ffmpeg", "ffprobe")):
        raise ValueError("Install FFmpeg and ffprobe")
    if deep:
        report = json.loads(media.run([d["python"], WORKER, "--check"], timeout=300))
        if d["device"] == "cuda" and not report["cuda_bf16"]:
            raise ValueError("CUDA BF16 unavailable. Select cpu explicitly.")
    return {"model": MODEL, "revision": REV, "ready": True, "hashes_verified": deep}


def infer(d, out, temp):
    job = {**d, "dest": str(temp)}
    if d["reference_video"]:
        w,h=d["width"],d["height"]
        if (w,h) in UHD_GRIDS:
            ref = media.probe(d["reference_video"])
            expected = (3840,2160) if w > h else (2160,3840)
            if (ref["width"],ref["height"]) != expected or abs(ref["fps"]-d["fps"]) > .001:
                raise ValueError("Reference must match the native UHD size and frame rate")
            filt = f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2"
        else:
            filt = f"fps={d['fps']},scale={w}:{h}:flags=lanczos"
        media.run(["ffmpeg","-v","error","-xerror","-i",d["reference_video"],"-an",
                   "-vf",filt,"-fps_mode","passthrough",
                   "-frames:v",str(d["frames"]),"-start_number","0",temp/"ref-%04d.png"])
        if not (temp/f"ref-{d['frames']-1:04d}.png").exists():
            raise ValueError("Reference video is shorter than the requested scene")
    if d["extend"]:
        # Decode to EOF, keeping only the final video frame even with a long audio tail.
        job["first"] = str(temp / "previous.png")
        media.run(["ffmpeg", "-v", "error", "-xerror", "-i", d["extend"], "-map", "0:v:0",
                   "-an", "-fps_mode", "passthrough", "-update", "1", job["first"]], timeout=3600)
    request = temp / "request.json"
    pipeline.save(request, job)
    with (out / "inference.log").open("wb") as log:
        result = subprocess.run([d["python"], "-u", str(WORKER), str(request)],
                                stdout=log, stderr=subprocess.STDOUT, timeout=7200)
    if result.returncode:
        raise RuntimeError("Local LTX inference failed. See inference.log")
    target = temp / "scene.mp4"
    media.run(["ffmpeg", "-v", "error", "-xerror", "-framerate", str(d["fps"]), "-i",
               temp / "%04d.png", "-an", "-c:v", "libx264", "-crf", "16", "-pix_fmt", "yuv420p",
               "-movflags", "+faststart", target])
    return target


def run(path, out, previous=None):
    d = prepare(path, previous)
    out = Path(out).resolve()
    inputs = {k: media.sha256(d[k]) for k in ("first","last","extend","reference_video") if d[k]}
    fingerprint = hashlib.sha256(json.dumps([d, inputs, REV, media.sha256(WORKER)],
                                            sort_keys=True).encode()).hexdigest()
    with job_lock.exclusive(out):
        manifest = out / "scene.json"
        target = out / "scene.mp4"
        if manifest.exists():
            old = pipeline.read(manifest)
            if old["fingerprint"] != fingerprint:
                raise ValueError("Scene inputs changed. Choose a new output directory")
            if old["status"] == "completed":
                if media.sha256(target) != old["sha256"]:
                    raise ValueError("Generated scene changed")
                return target
        if target.exists():
            raise FileExistsError("Unverified scene exists. Use a new folder")
        check(d)
        report = {"status": "running", "model": MODEL, "revision": REV, "job": d,
                  "inputs": inputs, "fingerprint": fingerprint, "higgsfield_calls": 0,
                  "visual_review": "pending", "published": False}
        pipeline.save(manifest, report)
        try:
            with tempfile.TemporaryDirectory(dir=out) as temp:
                stage = infer(d, out, Path(temp))
                info = media.probe(stage)
                if (info["width"], info["height"]) != (d["width"], d["height"]) or info["audio"]:
                    raise ValueError("Unexpected geometry or audio")
                count = media.run(["ffprobe","-v","error","-count_frames","-select_streams","v:0",
                                   "-show_entries","stream=nb_read_frames","-of","csv=p=0",stage])
                if int(count) != d["frames"] or abs(info["fps"]-d["fps"]) > .001:
                    raise ValueError("Unexpected frame count or rate")
                media.run(["ffmpeg","-v","error","-xerror","-i",stage,"-f","null","-"])
                stage.replace(target)
            report.update(status="completed", file=target.name, sha256=media.sha256(target),
                          media=info, frames=int(count), decode_pass=True)
            pipeline.save(manifest, report)
            return target
        except Exception as exc:
            report.update(status="failed", error=type(exc).__name__)
            pipeline.save(manifest, report)
            raise
