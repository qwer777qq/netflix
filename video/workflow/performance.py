"""Single-take product presentation. Preserve the camera frame and retime only audio."""
from pathlib import Path
from tempfile import TemporaryDirectory
from fractions import Fraction
import json
import os
import subprocess
import sys

from .. import check_spoken_tail
from . import lecture, media, motion_fidelity, performance_sync, pipeline, showhost_render, spec, uhd


def validate(job):
    spec.fields(job, ("take", "visible_speech", "credit", "captions", "source", "origin", "motion_insert",
                      "spoken_tail"), "performance")
    if "spoken_tail" in job:
        tail = spec.text(job["spoken_tail"],"spoken_tail")
        if len(tail)>100 or not check_spoken_tail.check(tail,tail):
            raise ValueError("Specify the last spoken words in the original language")
    if job.get("origin") not in ("camera", "generated"):
        raise ValueError("Declare the origin of this take as camera or generated")
    windows = job.get("visible_speech")
    if not isinstance(windows, list) or not 1 <= len(windows) <= 6:
        raise ValueError("Mark 1..6 visible speech intervals")
    last = 0
    for pair in windows:
        if not isinstance(pair, list) or len(pair) != 2:
            raise ValueError("Mark the visible speech start/end in seconds")
        a = spec.number(pair[0], "start", last, 60)
        last = spec.number(pair[1], "end", a+1.68, min(a+10, 60))
    cues = job.get("captions", [])
    if not isinstance(cues, list) or len(cues) > 24:
        raise ValueError("Allow up to 24 cues")
    last = 0
    for c in cues:
        spec.fields(c, ("text", "start", "end"), "caption")
        start = spec.number(c.get("start"), "start", last, 60)
        last = spec.number(c.get("end"), "end", start+.6, 60)
    for text in [c.get("text") for c in cues]+[job[k] for k in ("credit","source") if k in job]:
        if len(spec.text(text, "printable text")) > 300 or not text.isprintable():
            raise ValueError("Use one short line per field")
    assets = {spec.text(job.get("take"), "take"): "video"}
    if "motion_insert" in job:
        insert = job["motion_insert"]
        spec.fields(insert, ("file", "camera_frames"), "motion_insert")
        name = spec.text(insert.get("file"), "file")
        frames = insert.get("camera_frames")
        if (name in assets or not isinstance(frames,list) or len(frames) != 9
                or any(type(n) is not int or not 0 <= n < 3600 for n in frames)
                or frames != sorted(set(frames))):
            raise ValueError("Use a distinct motion insert with nine ordered camera frame numbers")
        assets[name] = "video"
    return assets


def inspect_take(src, job):
    data = json.loads(media.run(["ffprobe", "-v", "error", "-show_streams", "-of", "json", src]))
    video = [s for s in data["streams"] if s["codec_type"] == "video"]
    sound = [s for s in data["streams"] if s["codec_type"] == "audio"]
    if len(video) != 1 or len(sound) != 1:
        raise ValueError("One uninterrupted camera take with its own speech is required")
    v = video[0]
    size = (v["width"], v["height"])
    if size not in uhd.SIZES.values() or v.get("sample_aspect_ratio", "1:1") not in ("1:1", "N/A"):
        raise ValueError("Use a square-pixel 3840x2160 or 2160x3840 source. No upscaling")
    if any(s.get("rotation", 0) for s in v.get("side_data_list", [])) or v.get("tags", {}).get("rotate"):
        raise ValueError("Normalize camera rotation first")
    for s in (v, sound[0]):
        if abs(float(s["start_time"])) > .001:
            raise ValueError("Start both tracks at time zero")
    fps = Fraction(v["avg_frame_rate"])
    n = int(v["nb_frames"])
    length = float(n / fps)
    if not 23 <= fps <= 60 or not 1.68 <= length <= 60 or abs(float(sound[0]["duration"])-length) > .05:
        raise ValueError("Use a 1.68..60 second 23..60 fps take with matching audio duration")
    if any(c["end"] > length for c in job.get("captions", [])) or job["visible_speech"][-1][1] > length:
        raise ValueError("Cue outside camera take")
    # Average frame rate alone cannot exclude a VFR timeline.
    pts = media.run(["ffprobe","-v","error","-select_streams","v:0","-show_packets",
                     "-show_entries","packet=pts_time","-of","csv=p=0",src])
    times = sorted(float(t.split(",")[0]) for t in pts.splitlines() if t.strip())
    if len(times) != n or any(abs(t-float(i/fps)) > .001 for i, t in enumerate(times)):
        raise ValueError("Use a continuous, constant frame-rate camera take")
    return dict(width=size[0], height=size[1], fps=float(fps)), n, length


def overlay(label, font, width, credit, dest):
    """Render only type at the output pixel density. The camera frame stays untouched."""
    from PIL import Image, ImageDraw, ImageFont
    size = 43 if credit else (90 if width == 3840 else 82)
    face = ImageFont.truetype(str(font), size)
    length = round(face.getlength(label))
    if length > width*.91:
        raise ValueError("Shorten the caption to fit the safe area")
    pad = 22 if credit else 46
    w, h = length+pad*2, int(size*1.66)
    canvas = Image.new("RGBA", (w, h))
    pen = ImageDraw.Draw(canvas)
    pen.rounded_rectangle((0,0,w-1,h-1), radius=12, fill=(14,19,24,155 if credit else 196))
    pen.text((w/2,h*.46), label, font=face, anchor="mm", fill="#FFFFFF")
    canvas.save(dest)


def command(job, src, target, offset, folder, output):
    args = ["ffmpeg", "-v", "error", "-xerror", "-n", "-i", src]
    labels = list(job.get("captions", []))
    if job.get("credit"):
        labels.append({"text":job["credit"], "credit":True})
    graph, stream = [], "0:v:0"
    insert = job.get("motion_insert")
    if insert:
        indices = insert["camera_frames"]
        args.extend(["-i", pipeline.local_file(src.parent,insert["file"])])
        # Place whole frames on the camera clock. Never synthesize intermediate frames.
        pts = "+".join(f"eq(N,{i})*{n}" for i,n in enumerate(indices))
        when = "+".join(f"eq(n,{n})" for n in indices)
        tb = Fraction(output["fps"]).limit_denominator(1001000)
        clock = f"settb={tb.denominator}/{tb.numerator}"
        graph.extend([f"[0:v]{clock},setpts=N[cam]", f"[1:v]{clock},setpts='{pts}'[clip]",
                      f"[cam][clip]overlay=enable='{when}':format=yuv420p10[mixed]"])
        stream = "mixed"
    if labels:
        font = lecture.font_path({"font": None}, folder)
        for num, item in enumerate(labels, 2 if insert else 1):
            credit = item.get("credit", False)
            layer = folder/f"text-{num}.png"
            overlay(item["text"], font, output["width"], credit, layer)
            args.extend(["-i", layer])
            location = "W-w-96:72" if credit else "(W-w)/2:H-h-160"
            enable = "" if credit else f":enable='gte(t,{item['start']})*lt(t,{item['end']})'"
            graph.append(f"[{stream}][{num}:v]overlay={location}:format=yuv420p10{enable}[s{num}]")
            stream = f"s{num}"
    if graph:
        args.extend(["-filter_complex_threads", 2, "-filter_complex", ";".join(graph), "-map", f"[{stream}]"])
    else:
        args.extend(["-map", "0:v:0"])
    # Pad only the edge made empty by the measured shift, never cut a spoken edge.
    af = "aresample=48000"
    if offset < 0:
        af += f",atrim=start_sample={-offset*48},asetpts=PTS-STARTPTS,apad=pad_len={-offset*48}"
    elif offset > 0:
        af += f",adelay={offset}:all=1,atrim=duration={output['length']}"
    args.extend(["-map", "0:a:0", "-af", af, "-c:a", "aac", "-b:a", "256k",
                 "-fps_mode", "passthrough", *uhd.encoder(True), "-map_metadata", -1])
    if job.get("source"):
        args.extend(["-metadata", "comment="+job["source"]])
    return args + ["-movflags", "+faststart", target]


def protect_edge(src, offset, length):
    if not offset:
        return
    import numpy as np
    seconds = abs(offset)/1000
    start = 0 if offset < 0 else length-seconds
    audio = media.run(["ffmpeg","-v","error","-ss",start,"-i",src,"-t",seconds,
                       "-vn","-f","f32le","-"], binary=True)
    a = np.frombuffer(audio,dtype="<f4")
    if not a.size or np.max(np.abs(a)) > .015:
        raise ValueError("Leave a quiet handle at the edge before correcting speech")


def check_ending(movie, expected):
    if not os.environ.get("NETFLIX_ASR_DIR"):
        raise ValueError("Configure a local ASR model to verify the final words")
    with TemporaryDirectory() as temp:
        dest = Path(temp)/"transcript.json"
        cmd = [os.getenv("NETFLIX_ASR_PYTHON",sys.executable), "-m", "video.check_spoken_tail",movie,dest]
        subprocess.run(cmd,cwd=Path(__file__).resolve().parents[2],check=True,timeout=600,
                       capture_output=True,env=dict(os.environ,HF_HUB_OFFLINE="1"))
        result = pipeline.read(dest)
    return dict(passed=check_spoken_tail.check(expected,result["text"]),
                scope="ASR match of the supplied final words",language=result["language"])


def render(path, out):
    path, out = Path(path).resolve(), Path(out).resolve()
    job = pipeline.read(path)
    validate(job)
    src = pipeline.local_file(path.parent, job["take"])
    output, n, duration = inspect_take(src, job)
    out.mkdir(parents=True, exist_ok=False)
    record = dict(kind="performance", output=output, duration=duration, synthetic=job["origin"]=="generated",
                  origin=job["origin"], origin_verification="operator_declared", upscaled=False, published=False,
                  input_sha256=media.sha256(src), status="rendering")
    uhd.record_source(record, src, (output["width"], output["height"]), "performance")
    windows = job["visible_speech"]
    target = out/"final.mp4"
    try:
        if "spoken_tail" in job:
            record["source_tail"] = check_ending(src,job["spoken_tail"])
            if not record["source_tail"]["passed"]:
                raise ValueError("Final words not recognized in source. Check the cut and original speech")
        insert = None
        if "motion_insert" in job:
            item = job["motion_insert"]
            clip = pipeline.local_file(path.parent,item["file"])
            indices = item["camera_frames"]
            insert = (clip,indices)
            record["synthetic"] = True
            record["motion_insert"] = motion_fidelity.inspect_insert(src,clip,indices,output,n,windows)
            uhd.record_source(record,clip,(output["width"],output["height"]),"motion_insert")
        before = record["before"] = performance_sync.measure(src, windows)
        offset = record["audio_adjustment_ms"] = performance_sync.correction(before)
        protect_edge(src, offset, duration)
        pipeline.save(out/"manifest.json", record)
        with TemporaryDirectory(dir=out) as tmp:
            media.run(command(job, src, target, offset, Path(tmp), {**output,"length":duration}), timeout=7200)
        after = record["after"] = performance_sync.measure(target, windows)
        performance_sync.correction(after, final=True)
        qa = media.technical_qa(target, {"output": output, "audio":{"mode":"source"}},
                                {"duration":duration}, out)
        qa.update(source_speech=before, encoded_speech=after, audio_adjustment_ms=offset,
                  upscaled=False, synthetic=record["synthetic"], origin=record["origin"],
                  origin_verification=record["origin_verification"],
                  sync_grid_ms=40, input_sha256=record["input_sha256"])
        qa["audio_windows"] = []
        if "spoken_tail" in job:
            qa["source_tail"] = record["source_tail"]
            qa["encoded_tail"] = check_ending(target,job["spoken_tail"])
            qa["checks"]["spoken_tail"] = qa["encoded_tail"]["passed"]
        for start, end in windows:
            shift = offset/1000
            t0, t1 = max(start, shift), min(end, duration+shift)
            scores = showhost_render.audio_check(src, t0-shift, target, t1-t0, result_offset=t0)
            if not scores:
                raise ValueError("No speech correspondence in marked interval")
            qa["audio_windows"].extend(dict(m, seconds=round(m["seconds"]+t0,3)) for m in scores)
        qa["portrait_retention"] = performance_sync.geometry(before, after)
        qa["picture_retention"] = performance_sync.compare_picture(src,target,n,output["width"]==3840,insert)
        if insert:
            qa["motion_insert"] = record["motion_insert"]
            qa["checks"]["unchanged_insert"] = media.sha256(clip)==record["motion_insert"]["sha256"]
        qa["checks"].update(frame_count=showhost_render._count(target)==n,
                            face_geometry=all(r["passed"] for r in qa["portrait_retention"]),
                            picture_retained=qa["picture_retention"]["passed"],
                            unchanged_input=record["input_sha256"]==media.sha256(src),
                            audible=qa["audio"]["rms"]>.0001,
                            audio_end=abs((qa["media"]["audio_duration"] or 0)-duration)<.05,
                            visible_hands=all(r["hand_frames"] >= .25*r["face_frames"] for r in before+after),
                            measured_lip_offset_zero=all(not r["lag_ms"] for r in after),
                            aligned_audio=all(abs(s["lag_ms"])<=5 and s["correlation"]>=.92
                                              for s in qa["audio_windows"]))
        qa["passed"] = all(qa["checks"].values())
        uhd.finish(record, target, output, qa)
        record["qa"] = qa
        if not qa["passed"]:
            raise ValueError("Performance QA failed. Inspect the private report")
        if job.get("captions"):
            cues = [f"{i}\n{lecture.subtitle_time(c['start'])} --> {lecture.subtitle_time(c['end'])}\n{c['text']}"
                    for i,c in enumerate(job["captions"],1)]
            (out/"subtitles.srt").write_text("\n\n".join(cues)+"\n", encoding="utf8")
        record.update(status="awaiting_review", sha256=media.sha256(target), file="final.mp4")
        pipeline.save(out/"manifest.json", record)
        return target
    except Exception as exc:
        record.update(status="qa_failed", error=str(exc))
        pipeline.save(out/"manifest.json", record)
        raise
