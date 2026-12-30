"""Neutral multi-shot generation, revision and reuse. No account or vendor-specific input."""
import hashlib
import json
import os
import shutil
from pathlib import Path

from . import direction, job_lock, local_video, media, motion_fidelity, pipeline, presenter, spec, uhd
from .showhost_render import _count, motion


def example():
    """The two-shot public recipe used for local generation and revision checks."""
    return {"format": "landscape", "quality": "native", "shots": [
        {"seed": 23, "frames": 73,
         "prompt": "Snowflakes drift through the frame. Ripples spread across the dark water, "
                   "warm amber reflections shimmer.",
         "direction": {
             "mode": "tracking",
             "subject": "A wide cinematic view of a snowy canal in Hokkaido in winter, "
                        "seen from the middle of the water.",
             "setting": "A row of old Japanese brick warehouses on the right bank, "
                        "snowy rooftops and glowing street lamps at blue hour.",
             "camera": "The camera glides smoothly forward over the water.",
             "lighting": "Soft blue dusk sky contrasted with amber window lights.",
             "avoid": "text, titles, cuts, people"}},
        {"seed": 936, "frames": 49, "continue_previous": True,
         "prompt": "An absolutely still winter evening. Only the water surface ripples. "
                   "Warm golden reflections appear as tiny glints on the moving water. "
                   "The existing skyline remains fixed.",
         "direction": {
             "mode": "locked",
             "camera": "Wide shot. Static skyline, fixed perspective, a locked tripod.",
             "lighting": "Deep blue twilight on the snow.",
             "preserve": "exact snow-covered warehouse silhouettes and all windows.",
             "avoid": "poles, tower, street lights, new structures, cars, unstable camera, "
                      "cuts, people, morph, geometry changes, text"}}
    ]}


def validate(j):
    spec.fields(j, ("format", "style", "shots", "audio", "quality"), "sequence")
    if j.get("quality", "native") not in ("native", "hd", "uhd", "native_4k"):
        raise ValueError("Select native, hd, uhd or native_4k")
    if j["format"] not in ("portrait", "landscape"):
        raise ValueError("Unknown format")
    spec.text(j.get("style", ""), "style", required=False)
    if not isinstance(j["shots"], list) or not 1 <= len(j["shots"]) <= 32:
        raise ValueError("Provide 1..32 shots")
    assets = {}
    if j.get("audio") is not None:
        assets[spec.text(j["audio"], "audio")] = "audio"
    for i, s in enumerate(j["shots"]):
        spec.fields(s, ("prompt", "direction", "seed", "frames", "first", "last", "reference_video",
                        "continue_previous", "restore_reference_frames"), "scene")
        if "restore_reference_frames" in s and (
                type(s["restore_reference_frames"]) is not bool or
                j.get("quality") != "native_4k" or not s.get("reference_video")):
            raise ValueError("Frame restoration requires a native UHD motion reference and a boolean flag")
        spec.text(s["prompt"], "prompt")
        direction.validate(s.get("direction", {}))
        if type(s.get("seed", 0)) is not int or not 0 <= s.get("seed", 0) < 2**32:
            raise ValueError("Invalid seed")
        if j.get("quality") == "native_4k":
            if type(s.get("frames")) is not int or s["frames"] not in (9, 17, 25):
                raise ValueError("Native UHD requires 9, 17 or 25 frames per shot")
            if any(s.get(k) for k in ("last", "continue_previous")):
                raise ValueError("Native UHD accepts text or one native reference")
            if s.get("reference_video") and s["frames"] != 9:
                raise ValueError("Use nine native frames for motion-conditioned UHD inserts")
        elif type(s.get("frames", 49)) is not int or s.get("frames", 49) not in (25, 49, 73, 97):
            raise ValueError("Choose 25, 49, 73 or 97 frames at 24 fps")
        cont = s.get("continue_previous", False)
        if type(cont) is not bool or (cont and (not i or "first" in s or "reference_video" in s)):
            raise ValueError("Cannot continue this shot")
        if "reference_video" in s and ("first" in s or "last" in s):
            raise ValueError("Select either a motion reference or stills")
        for key in ("first", "last", "reference_video"):
            if key in s:
                assets[spec.text(s[key], key)] = "video" if key == "reference_video" else "image"
    return assets


def request(j, shot, inputs, previous=None):
    """Allow only operator-provisioned inference. Never run a submitted Python executable."""
    weights = os.environ.get("NETFLIX_LTX_DIR")
    if not weights:
        raise ValueError("Local LTX weights are not configured on this worker")
    w, h = (448, 768) if j["format"] == "portrait" else (768, 448)
    if j.get("quality") == "native_4k":
        w, h = local_video.UHD_GRIDS[int(j["format"] == "portrait")]
    config = local_video.template()
    config.update(model_dir=str(Path(weights).resolve()), python=os.environ.get("NETFLIX_LTX_PYTHON"),
                  device=os.environ.get("NETFLIX_LTX_DEVICE", "cuda"), width=w, height=h,
                  frames=shot.get("frames", 49), seed=shot.get("seed", 0), fps=24, steps=36,
                  prompt=(shot["prompt"]+" "+j.get("style", "")).strip(),
                  direction=shot.get("direction", {}))
    if shot.get("continue_previous"):
        if previous is None:
            raise ValueError("A previous clip is required")
        config["extend"] = str(previous)
    for key in ("first", "last", "reference_video"):
        if key in shot:
            config[key] = str(inputs[shot[key]])
    if j.get("quality") == "native_4k" and shot.get("first"):
        config["steps"] = 24
    if j.get("quality") == "native_4k" and shot.get("reference_video"):
        config.update(steps=5, reference_strength=.92)
    return local_video.validate(config)


def seam(previous, current):
    """Compare decoded boundary frames. This detects abrupt cuts, not object identity."""
    import numpy as np
    def frame(src, last):
        vf = "scale=160:90:flags=area,format=gray"
        raw = media.run(["ffmpeg", "-v", "error", "-xerror", "-i", src, "-an",
                         "-vf", vf, "-f", "rawvideo", "-"], binary=True)
        return np.frombuffer(raw, np.uint8).reshape(-1, 90, 160)[-1 if last else 0].astype(float)
    difference = np.abs(frame(previous, True)-frame(current, False))
    return {"mean_luma_delta": round(float(difference.mean()), 3),
            "changed_fraction": round(float((difference > 12).mean()), 4)}


def native_picture_check(path, frames):
    """Reject collapsed diffusion output even when noise passes a motion-only check."""
    import numpy as np
    raw = media.run(["ffmpeg", "-v", "error", "-xerror", "-i", path, "-an",
                     "-vf", "scale=256:144:flags=area,format=gray", "-fps_mode", "passthrough",
                     "-f", "rawvideo", "-"], binary=True)
    if len(raw) != frames*256*144:
        raise ValueError("Incomplete UHD detail sample")
    y = np.frombuffer(raw, np.uint8).reshape(frames, 144, 256).astype(np.float32)
    lo, hi = np.percentile(y, [2, 98], axis=(1,2))
    edge = np.maximum(np.abs(np.diff(y,axis=1)[:,:,:-1]), np.abs(np.diff(y,axis=2)[:,:-1,:]))
    contour = np.percentile(edge, 95, axis=(1,2))
    weak = np.flatnonzero((hi-lo < 22) | (contour < 2))
    edge_retention = np.median(contour[-3:])/max(1.,np.median(contour[:3]))
    contrast = hi-lo
    contrast_retention = np.median(contrast[-3:])/max(1.,np.median(contrast[:3]))
    collapse = bool(edge_retention < .55 and contrast_retention < .72)
    return dict(analysis_raster=[256,144], frames=frames, weak_frames=weak.tolist(),
                edge_retention=round(float(edge_retention),3), detail_collapse=collapse,
                contrast_median=round(float(np.median(hi-lo)),2),
                edge_median=round(float(np.median(contour)),2),
                passed=len(weak) <= frames//5 and not collapse)


def render(path, out, cache):
    """Keep generated clips by content. Rerender only changed shots and dependent continuations."""
    path, out, cache = Path(path).resolve(), Path(out).resolve(), Path(cache).resolve()
    j = pipeline.read(path)
    files = validate(j)
    inputs = {k: pipeline.local_file(path.parent, k) for k in files}
    seconds = sum(s.get("frames", 49) for s in j["shots"])/24
    if j.get("audio") and abs(presenter.audio_duration(inputs[j["audio"]])-seconds) > .05:
        raise ValueError("Align the supplied soundtrack to the shot sequence before generation")
    out.mkdir(parents=True, exist_ok=False)
    cache.mkdir(parents=True, exist_ok=True)
    record = {"status": "rendering", "shots": [], "published": False, "synthetic": True,
              "model": local_video.MODEL, "revision": local_video.REV}
    pipeline.save(out/"manifest.json", record)
    previous = None
    count, parts = 0, []
    try:
        for i, shot in enumerate(j["shots"]):
            job = request(j, shot, inputs, previous)
            references = {k: media.sha256(job[k]) for k in ("first", "last", "reference_video", "extend")
                          if job.get(k)}
            signature = {**job, **references, "suffixes": {k: Path(job[k]).suffix.lower() for k in references},
                         "worker": media.sha256(local_video.WORKER),
                         "direction_module": media.sha256(direction.__file__), "revision": local_video.REV}
            key = hashlib.sha256(json.dumps(signature, sort_keys=True).encode()).hexdigest()
            # local_video's own fingerprint includes absolute paths. Stage stable per-key copies
            # so the same media from a new upload has exactly the same inference receipt.
            folder = cache/key
            with job_lock.exclusive(folder):
                for field, digest in references.items():
                    src = Path(job[field])
                    dest = folder/(field+src.suffix.lower())
                    if not dest.exists():
                        shutil.copyfile(src, dest)
                    if media.sha256(dest) != digest:
                        raise ValueError("Reference changed")
                    job[field] = str(dest)
                pipeline.save(folder/"job.json", job)
                hit = (folder/"result"/"scene.mp4").is_file()
                previous = local_video.run(folder/"job.json", folder/"result")
            stats = motion(previous, 0, job["frames"]/24)
            part = out/f"shot-{i+1:03d}.mp4"
            parts.append(part.name)
            record["shots"].append({"index": i+1, "start_frame": count, "frames": job["frames"],
                                    "cache_hit": hit, "sha256": media.sha256(previous), "motion": stats})
            if j.get("quality") == "native_4k":
                detail = native_picture_check(previous, job["frames"])
                record["shots"][-1]["picture"] = detail
                if not detail["passed"]:
                    raise ValueError("Insufficient native detail. Inspect the failed shot before proceeding")
                if shot.get("reference_video"):
                    ref = inputs[shot["reference_video"]]
                    landscape = j["format"] == "landscape"
                    report = record["shots"][-1]
                    report["reference_sha256"] = references["reference_video"]
                    report["reference_check"] = motion_fidelity.assess(ref, previous, landscape)
                    report["restored_source_frames"] = []
                    bad = report["reference_check"]["suspect_frames"]
                    if bad:
                        if not shot.get("restore_reference_frames"):
                            raise ValueError("Motion diverged from the reference. Review before delivery")
                        motion_fidelity.restore(ref, previous, part, bad, (job["width"],job["height"]))
                        report.update(raw_generation_sha256=report["sha256"], sha256=media.sha256(part),
                                      restored_source_frames=bad, motion=motion(part,0,job["frames"]/24))
            if not part.exists():
                shutil.copyfile(previous, part)
            if shot.get("continue_previous"):
                boundary = seam(out/parts[-2], part)
                record["shots"][-1]["seam"] = boundary
                if boundary["mean_luma_delta"] > 32 and boundary["changed_fraction"] > .49:
                    raise ValueError("Large change at continuation boundary. Revise this shot")
            count += job["frames"]
            pipeline.save(out/"manifest.json", record)
        duration = count/24
        (out/"list.txt").write_text("".join(f"file '{name}'\n" for name in parts), encoding="ascii")
        target = out/"final.mp4"
        args = ["ffmpeg", "-n", "-v", "error", "-xerror", "-f", "concat", "-safe", 1, "-i", out/"list.txt"]
        voice = j.get("audio")
        if voice:
            args.extend(["-i", inputs[voice], "-map", "0:v", "-map", "1:a:0", "-c:a", "aac", "-b:a", "192k"])
        else:
            args.extend(["-map", "0:v", "-an"])
        mult = {"native": 48, "hd": 120, "uhd": 240, "native_4k": 240}[j.get("quality", "native")]
        x, y = (9, 16) if j["format"] == "portrait" else (16, 9)
        w, h = x*mult, y*mult
        o = dict(width=w, height=h, fps=24)
        base = 240 if j.get("quality") == "native_4k" else 48
        record.update(output=o, native_crop=[base*x, base*y], upscaled=mult > base,
                      synthesis_grid=[job["width"], job["height"]], quality=j.get("quality", "native"))
        filters = f"crop={base*x}:{base*y},setsar=1"
        if mult > base:
            filters += f",scale={w}:{h}:flags=lanczos:out_color_matrix=bt709:out_range=tv"
        args.extend(["-vf", filters, "-t", duration, *uhd.encoder(uhd.enabled(o)),
                     "-map_metadata", -1, "-movflags", "+faststart", target])
        media.run(args)
        qa = media.technical_qa(target, {"output": o,
                                 "audio": {"mode": "file" if voice else "none"}}, {"duration": duration}, out)
        qa["checks"]["frame_count"] = _count(target) == count
        for item, shot in zip(record["shots"], j["shots"]):
            if "reference_check" in item:
                ref = inputs[shot["reference_video"]]
                item["encoded_reference_check"] = motion_fidelity.assess(
                    ref, target, j["format"]=="landscape", item["start_frame"])
                qa["checks"][f"reference_{item['index']}"] = (
                    item["encoded_reference_check"]["passed"]
                    and item["reference_sha256"] == media.sha256(ref))
        if voice:
            qa["checks"]["voice_end"] = abs((qa["media"]["audio_duration"] or 0)-duration) < .05
            qa["checks"]["audible"] = qa["audio"]["rms"] > .0001
        qa["passed"] = all(qa["checks"].values())
        uhd.finish(record, target, o, qa)
        qa["native_crop"], qa["upscaled"] = record["native_crop"], record["upscaled"]
        qa.update(synthesis_grid=record["synthesis_grid"], quality=record["quality"],
                  synthetic=True, lip_sync_verified=False)
        qa["shots"] = record["shots"]
        record.update(file="final.mp4", duration=duration, sha256=media.sha256(target), qa=qa)
        if not qa["passed"]:
            raise ValueError("Technical QA failed")
        record.update(status="awaiting_review")
        pipeline.save(out/"manifest.json", record)
        return target
    except Exception as exc:
        record.update(status="qa_failed", error=str(exc))
        pipeline.save(out/"manifest.json", record)
        raise
