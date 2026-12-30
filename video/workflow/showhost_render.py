"""Continuous host clock, cutaway picture only, timed graphics and post-encode QA."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from . import lecture, local_video, media, pipeline, showhost, showhost_layout, uhd, voice_quality


def _crop(rect):
    if rect is None:
        return ""
    x, y, w, h = rect
    return f"crop={w}:{h}:{x}:{y},"


def motion(path, start, length, rect=None):
    """Inspect the visible source before compositing. A moving caption cannot pass this check."""
    import numpy as np
    args = ["ffmpeg", "-v", "error", "-xerror", "-ss", start, "-i", path, "-t", length,
            "-an", "-vf", _crop(rect)+"fps=6,scale=96:54:flags=area,format=gray",
            "-f", "rawvideo", "-"]
    raw = media.run(args, binary=True, timeout=3600)
    frames = np.frombuffer(raw, dtype=np.uint8).reshape((-1, 96*54))
    if len(frames) < 2 or len(frames)+1 < length*6:
        raise ValueError("Incomplete motion source")
    changed = []
    for a, b in zip(frames, frames[1:]):
        delta = np.abs(b.astype(np.int16)-a)
        changed.append(bool((delta > 6).mean() >= .003 or delta.mean() >= .7))
    ratio = sum(changed)/len(changed)
    if ratio < .15:
        raise ValueError(f"Mostly static source at {start:.3f}s in {path.name}. Choose a moving take")
    return {"sample_fps": 6, "pairs": len(changed), "moving_fraction": round(ratio, 4)}


def _box(slot, size, factor, host):
    x, y, width, height = slot
    w, h = size
    scale = min(width*factor/w, height*factor/h)
    if host:
        scale = min(scale, 1.)  # Don't blow up a webcam, sharpen eyes or synthesize fingers.
    sw, sh = int(w*scale/2)*2, int(h*scale/2)*2
    if min(sw, sh) < 2:
        raise ValueError("Invalid fitted dimensions")
    return [round(((2*x+width)*factor-sw)/4)*2, round(((2*y+height)*factor-sh)/4)*2, sw, sh]


def _count(path):
    data = media.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                      "stream=nb_frames", "-of", "json", path])
    return int(json.loads(data)["streams"][0]["nb_frames"])


def _inserts(j, base, out, report, hashes):
    """Validate every binding first. An explicit local scene job runs once per job path."""
    inserts, pending = {}, {}
    for i, shot in enumerate(j["shots"], 1):
        if shot["view"] == "host":
            continue
        asset = shot["insert"]
        end = asset["start"]+shot["frames"]/j["fps"]
        if "file" in asset:
            file = pipeline.local_file(base, asset["file"])
            if media.probe(file)["duration"]+.0001 < end:
                raise ValueError(f"Shot {i}: cutaway too short")
            inserts[i] = file
        else:
            job = pipeline.local_file(base, asset["scene_job"])
            config = local_video.prepare(job)
            if config["frames"]/config["fps"]+.0001 < end:
                raise ValueError(f"Shot {i}: generate a longer local scene")
            if job not in pending:
                local_video.check(config)
                hashes[job] = media.sha256(job)
                pending[job] = []
            pending[job].append(i)
    for job, indices in pending.items():
        dest = out/"scenes"/f"shot-{indices[0]:03d}"
        clip = local_video.run(job, dest)
        receipt = pipeline.read(dest/"scene.json")
        if receipt["status"] != "completed" or media.sha256(clip) != receipt["sha256"]:
            raise ValueError("Unverified local insert")
        report.setdefault("generation", []).append({
            "shots": indices, "receipt": (dest/"scene.json").relative_to(out).as_posix(),
            "model": receipt["model"], "sha256": receipt["sha256"], "job_sha256": hashes[job]})
        inserts.update(dict.fromkeys(indices, clip))
    return inserts


def _shot(j, shot, i, inserts, host, folder, report, font, hashes):
    o = report["output"]
    fps, w, h = o["fps"], o["width"], o["height"]
    k = w/showhost.SIZES[j["format"]][0]
    high = uhd.enabled(o)
    pixels = "yuv420p10le" if high else "yuv420p"
    duration = shot["frames"]/fps
    inputs = []
    bg = j["theme"]["background"][1:]
    graph = [f"color=c=0x{bg}:s={w}x{h}:r={fps},format={pixels}[v0]"]
    idx = 0

    def add_layer(layer, x, y, options):
        nonlocal idx
        graph.append(f"[v{idx}][{layer}]overlay={x}:{y}{options}"
                     + (":format=yuv420p10" if high else "")+f"[v{idx+1}]")
        idx += 1

    for role, slot in showhost_layout.slots(j, shot).items():
        is_host = role == "host"
        if is_host:
            file, start, crop = host, j["start"]+shot["start"], None
        else:
            ins = shot["insert"]
            file = inserts[i]
            start, crop = ins["start"], ins.get("crop")
        if file not in hashes:
            hashes[file] = media.sha256(file)
        info = media.probe(file)
        if info["duration"]+.0001 < start+duration:
            raise ValueError(f"Shot {i}: {role} too short")
        sw, sh = info["width"], info["height"]
        if crop:
            if crop[0]+crop[2] > sw or crop[1]+crop[3] > sh:
                raise ValueError(f"Shot {i}: crop outside source")
            sw, sh = crop[2:]
        x, y, tw, th = _box(slot, (sw, sh), k, is_host)
        uhd.record_source(report, file, [tw, th], role, crop, convert_matrix=True)
        matrix = report["layers"][-1]["source"]["color_space"]
        convert = "in_color_matrix=bt601:" if matrix in ("smpte170m", "bt470bg") else ""
        report["layers"][-1].update(shot=i, start=start, sha256=hashes[file],
                                    visible_box=[x, y, tw, th], motion=motion(file, start, duration, crop))
        inputs.extend(["-ss", start, "-i", file])
        graph.append(f"[{idx}:v:0]setpts=PTS-STARTPTS,fps={fps},"+_crop(crop)
                     + f"scale={tw}:{th}:flags=lanczos:{convert}out_color_matrix=bt709:out_range=tv,"
                       f"setsar=1,format={pixels}[cam{idx}]")
        add_layer(f"cam{idx}", x, y, ":shortest=1")

    for path, x, y, span in showhost_layout.graphics(j, shot, font, folder, i):
        inputs.extend(["-i", path])
        enable = "" if not span else f":enable='between(n,{span[0]},{span[1]-1})'"
        add_layer(f"{idx}:v:0", x, y, ":eof_action=repeat"+enable)
    dest = folder/f"part-{i:04d}.mp4"
    media.run(["ffmpeg", "-v", "error", "-xerror", "-n", "-filter_complex_threads", 3,
               *inputs, "-filter_complex", ";".join(graph), "-map", f"[v{idx}]", "-an",
               "-frames:v", shot["frames"], *uhd.encoder(high), "-video_track_timescale", fps*1000,
               "-color_primaries", "bt709", "-colorspace", "bt709", "-color_trc", "bt709",
               "-map_metadata", -1, dest], timeout=7200)
    if _count(dest) != shot["frames"]:
        raise ValueError(f"Shot {i}: video ended early")
    return dest


def audio_check(original, offset, result, duration, result_offset=0):
    """Measure decoded signal correspondence on the edit clock, not lip shapes."""
    import numpy as np

    def sample(file, t, length):
        data = media.run(["ffmpeg", "-v", "error", "-xerror", "-ss", float(t), "-i", file,
                          "-t", length, "-vn", "-ac", 1, "-ar", 8000, "-f", "f32le", "-"], binary=True)
        return np.frombuffer(data, dtype="<f4")

    windows = []
    length = min(1.2, duration/3)
    for t in (0, (duration-length)/2, duration-length):
        a, b = sample(original, offset+t, length), sample(result, result_offset+t, length)
        n = min(len(a), len(b))
        if n < (length-.04)*8000:
            raise ValueError("Incomplete decoded audio window")
        a, b = a[:n], b[:n]
        if np.linalg.norm(a) < np.sqrt(n)*.0003:
            continue
        ref = a[320:-320]
        scores = np.correlate(b, ref, mode="valid")
        peak = int(np.argmax(scores))
        # For periodic audio, prefer the nearest equally good match.
        if scores[320] >= scores[peak]*.999:
            peak = 320
        norm = np.linalg.norm(ref)*np.linalg.norm(b[peak:peak+n-640])
        confidence = float(scores[peak]/norm) if norm else 0.
        windows.append({"seconds": round(t, 3), "lag_ms": (peak-320)/8,
                        "correlation": round(confidence, 4)})
    return windows


def render(path, out):
    path, out = Path(path).resolve(), Path(out).resolve()
    j, questions = showhost.compile_plan(pipeline.read(path))
    host = pipeline.local_file(path.parent, j["host"])
    info = media.probe(host)
    total = j["shots"][-1]["end"]
    if not info["audio"] or (info["audio_duration"] or info["duration"])+.001 < j["start"]+total:
        raise ValueError("Provide a continuous presenter take with full-length audio")
    font = lecture.font_path(j, path.parent)
    o = showhost_layout.output(j)
    report = {"kind": "showhost", "version": 1, "published": False, "cost": 0,
              "status": "rendering", "output": o, "duration": total, "format": j["format"],
              "config_sha256": media.sha256(path), "audio": "continuous_host_only",
              "host_sha256": media.sha256(host), "questions": questions, "speech_matches_script": "unverified"}
    hashes = {host: report["host_sha256"], path: report["config_sha256"], font: media.sha256(font)}
    if j.get("spoken_srt"):
        transcript = pipeline.local_file(path.parent, j["spoken_srt"])
        hashes[transcript] = media.sha256(transcript)
        showhost.check_dialogue(j, transcript)
        report["supplied_transcript"] = {"matches": True, "sha256": hashes[transcript]}
    elif any(q["resolution"] == "operator_review" for q in questions):
        raise ValueError("Unconfirmed answer: supply spoken_srt for the take using the handoff line")
    out.mkdir(parents=True, exist_ok=False)
    showhost.write_plan(j, questions, out)
    target = out/"final.mp4"
    pipeline.save(out/"manifest.json", report)
    try:
        inserts = _inserts(j, path.parent, out, report, hashes)
        with TemporaryDirectory(dir=out) as tmp:
            folder = Path(tmp)
            parts = [_shot(j, shot, i, inserts, host, folder, report, font, hashes)
                     for i, shot in enumerate(j["shots"], 1)]
            (folder/"edit.txt").write_text("".join(f"file '{p.name}'\n" for p in parts), encoding="ascii")
            media.run(["ffmpeg", "-v", "error", "-xerror", "-n", "-f", "concat", "-safe", 1,
                       "-i", folder/"edit.txt", "-ss", j["start"], "-i", host, "-t", total,
                       "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy", "-c:a", "aac",
                       "-ar", 48000, "-b:a", "192k", "-map_metadata", -1, "-movflags", "+faststart",
                       target], timeout=7200)
        if any(media.sha256(p) != value for p, value in hashes.items()):
            raise ValueError("An input changed while rendering")
        qa = media.technical_qa(target, {"output": o, "audio": {"mode": "source"}}, {"duration": total}, out)
        qa["checks"]["frame_count"] = _count(target) == sum(s["frames"] for s in j["shots"])
        qa["checks"]["audible"] = qa["audio"]["rms"] > .0001
        qa["checks"]["audio_end"] = abs((qa["media"]["audio_duration"] or 0)-total) <= .04
        qa["audio_windows"] = audio_check(host, j["start"], target, total)
        qa["checks"]["host_audio"] = bool(qa["audio_windows"]) and all(
            abs(m["lag_ms"]) <= 20 and m["correlation"] >= .9 for m in qa["audio_windows"])
        qa["passed"] = all(qa["checks"].values())
        uhd.finish(report, target, o, qa)
        pipeline.save(out/"voice.json", voice_quality.audit(target))
        media.run(["ffmpeg", "-v", "error", "-n", "-i", target, "-frames:v", 1, out/"cover.png"])
        report.update(file=target.name, sha256=media.sha256(target), qa=qa,
                      status="awaiting_review" if qa["passed"] else "qa_failed")
        if not qa["passed"]:
            raise ValueError("Technical QA failed. Inspect manifest.json")
        pipeline.save(out/"manifest.json", report)
        return target
    except Exception as error:
        report.update(status="qa_failed", error=str(error))
        pipeline.save(out/"manifest.json", report)
        raise
