"""Recipe orchestration: local generation jobs -> fixed short/lecture composition.

One output directory per attempt. No app automation, publishing or hidden
provider substitution. Generation assets retain their own reusable receipts.
"""
import copy
import os
import subprocess
import sys
from pathlib import Path

from . import job_lock, lecture, pipeline, presenter, shortform, spec, cinema, local_video, uhd, media


def template(format="lecture"):
    if format not in ("lecture","shortform"):raise ValueError("Unsupported format")
    return {"version":1,"format":format,"composition":"composition.json",
            "presenters":[],"performances":[],"scenes":[],"mastering":None,"motion_required":True,
            "quality":"composition",
            "notes":"Optional presenters: [{section: intro, job: presenter.json}]. Static cards plus TTS are not a final video."}


def bind_performance(section, receipt):
    """Use one continuous performance, including its matching dialogue."""
    take = pipeline.read(receipt)
    if take.get("status") != "awaiting_review" or take.get("fps") != 25:
        raise ValueError("Incomplete live take")
    clip = pipeline.local_file(receipt.parent, take["file"])
    if not clip.is_relative_to(receipt.parent) or media.sha256(clip) != take["sha256"]:
        raise ValueError("Unexpected or changed camera take")
    portrait = take.get("portrait", {})
    if any(portrait.get(key) for key in ("head_jump", "proportion_jump", "soft_runs")):
        raise ValueError("Select a stable, in-focus performance")
    duration = take["frames"] / 25
    if section.get("presenter_video") or section["audio"]["mode"] != "none":
        raise ValueError("Leave presenter_video empty and audio.mode=none for a live take")
    if section.get("duration") is not None and abs(section["duration"] - duration) > .001:
        raise ValueError("Match the section to the whole take")
    section.update(duration=duration, presenter_video={"file":str(clip), "start":0},
                   audio={"mode":"file","file":str(clip),"start":0,"end":None})
    return portrait.get("head_median_px")


def measure_runtime():
    # Use the isolated face runtime when configured. Do not install software or
    # silently substitute a different model for a missing dependency.
    python = os.environ.get("NETFLIX_FACE_PYTHON") or sys.executable
    media.run([python, "-c", "import cv2, mediapipe as mp; mp.solutions.face_mesh.FaceMesh"])
    return python


def check_portrait(python, job, clip, target):
    cfg = pipeline.read(job)
    image = pipeline.local_file(job.parent, cfg["image"])
    audit = target / "portrait.json"
    subprocess.run([python, "-m", "video.lip_tracks", str(clip), str(audit),
                    "--reference", str(image)], check=True, timeout=1800)
    metrics = pipeline.read(audit)
    signed = pipeline.read(target / "manifest.json")
    if (signed["image_sha256"] != metrics["reference_sha256"]
            or signed["sha256"] != metrics["sha256"]
            or not metrics["comparison"]["passed"]):
        raise ValueError("Portrait geometry or texture changed. Inspect portrait.json")
    return metrics["portrait"]["head_median_px"]


def run(path,out):
    raw=pipeline.read(path);spec.fields(raw,template(),"studio")
    raw={**template(raw.get("format","lecture")),**raw}
    if raw["motion_required"] is not True:raise ValueError("Studio requires moving footage or an animated presenter")
    master=None
    if raw["mastering"] is not None:
        master=cinema.validate(raw["mastering"])
        if master["dynamic_range"]!="sdr":raise ValueError("Current template compositor is SDR. Use cinema-render with a separately graded HDR source.")
        if master["format"]!=raw["format"]:raise ValueError("Mastering format differs from composition")
    if type(raw.get("version")) is not int or raw["version"]!=1 or raw.get("format") not in ("lecture","shortform"):
        raise ValueError("Expected studio version 1 and lecture/shortform format")
    if not isinstance(raw.get("presenters"),list):raise ValueError("presenters must be a list")
    base=Path(path).resolve().parent
    composition=pipeline.local_file(base,raw["composition"])
    engine=lecture if raw["format"]=="lecture" else shortform
    d=copy.deepcopy(engine.validate(pipeline.read(composition)))
    if raw["quality"] not in ("composition", "cinematic_4k"):
        raise ValueError("Unknown studio quality")
    if raw["quality"] == "cinematic_4k" or raw["performances"]:
        w, h = uhd.SIZES[raw["format"]]
        d["output"].update(width=w, height=h)
    if raw["performances"]:
        # Preserve 25 Hz take boundaries across cuts without periodic duplicated frames.
        d["output"]["fps"] = 25
    cb=composition.parent
    for key in ("presenter","font","logo"):
        if d.get(key):d[key]=str(pipeline.local_file(cb,d[key]))
    # Resolve paths before writing the derived composition in another directory.
    for s in d["sections"]:
        s["screen"]["file"]=str((cb/s["screen"]["file"]).resolve())
        if s["audio"].get("file"):s["audio"]["file"]=str((cb/s["audio"]["file"]).resolve())
        if s.get("presenter_video"):s["presenter_video"]["file"]=str((cb/s["presenter_video"]["file"]).resolve())
    sections={s["id"]:s for s in d["sections"]};seen=set();jobs=[]
    head_sizes = {}
    if not isinstance(raw["performances"], list):
        raise ValueError("performances must be a list")
    for item in raw["performances"]:
        spec.fields(item, ("section", "receipt"), "performance binding")
        sid = item.get("section")
        if raw["format"] != "lecture" or sid not in sections or sid in seen:
            raise ValueError("Use a unique lecture section for each live take")
        if d["output"]["speed"] != 1:
            raise ValueError("Keep the live performance at its recorded speed")
        receipt = pipeline.local_file(base, spec.text(item.get("receipt"), "receipt"))
        size = bind_performance(sections[sid], receipt)
        if size is not None:
            head_sizes[sid] = size
        seen.add(sid)
    face_runtime = None
    for item in raw["presenters"]:
        spec.fields(item,("section","job"),"presenter binding")
        sid=item.get("section")
        if sid not in sections or sid in seen:raise ValueError("Unknown or duplicate presenter section")
        seen.add(sid)
        job=pipeline.local_file(base,item["job"])
        if uhd.enabled(d["output"]):
            if pipeline.read(job)["engine"]["size"] < 512:
                raise ValueError("UHD animated portraits require the 512 checkpoint or a recorded take")
            if face_runtime is None:
                face_runtime = measure_runtime()
        # Fail all missing runtime inputs before the first potentially paid voice.
        check=presenter.preflight(job)
        if not check["ready"]:raise ValueError(f"Presenter preflight blocked for section {sid}; run presenter-check")
        jobs.append((sid,job))
    if not isinstance(raw["scenes"],list):
        raise ValueError("scenes must be a list")
    scenes={}
    for binding in raw["scenes"]:
        spec.fields(binding, ("section","job","continue_previous"), "scene binding")
        sid=binding.get("section")
        if sid not in sections or sid in scenes or (sid in seen and raw["format"]=="shortform"):
            raise ValueError("Unknown, duplicate or conflicting scene binding")
        s=sections[sid]
        if s["audio"]["mode"]=="source" and sid not in seen:
            raise ValueError("Local scenes are silent. Use file or none for audio")
        cont=binding.get("continue_previous",False)
        if type(cont) is not bool:
            raise ValueError("continue_previous must be boolean")
        spec.text(binding.get("job"), "scene.job")
        job=pipeline.local_file(base,binding["job"])
        request=local_video.prepare(job)
        if cont and (request["first"] or request["extend"] or request["reference_video"]):
            raise ValueError("Previous clip conflicts with first/extend")
        scenes[sid]=(job,cont,request)
    previous=None
    for sid,s in sections.items():
        if sid in scenes:
            job,cont,request=scenes[sid]
            if cont and (previous not in scenes or sections[previous].get("duration") is not None
                         or previous in seen or sections[previous]["audio"]["mode"]!="none"):
                raise ValueError("Continue only from an untrimmed generated section")
            v=s["screen"]
            if v["kind"]!="video" or v.get("crop") or v.get("start") or v.get("end") is not None:
                raise ValueError("Generated screens require an untrimmed video slot")
            if s.get("duration") and s["duration"] > request["frames"]/request["fps"]+.01:
                raise ValueError("Generate more frames to cover the section duration")
            local_video.check(request)
        previous=sid
        if s["screen"]["kind"]!="video" and not s.get("presenter_video") and sid not in seen:
            raise ValueError("Static card plus TTS rejected; supply moving video or a generated presenter")
        if sid not in scenes and (raw["format"]=="lecture" or sid not in seen):pipeline.local_file(cb,s["screen"]["file"])
        if sid not in seen and s["audio"]["mode"]=="file":pipeline.local_file(cb,s["audio"]["file"])
    out=Path(out).resolve()
    if out.exists():raise FileExistsError("Use a new studio output; generation stages can be resumed separately")
    with job_lock.exclusive(out):
        record={"status":"running","recipe":raw,"published":False,"generation":[]}
        pipeline.save(out/"studio.json",record)
        try:
            previous_clip=None
            for sid,s in sections.items():
                if sid in scenes:
                    job,cont,_=scenes[sid]
                    source=previous_clip if cont else None
                    target=out/"scenes"/sid
                    previous_clip=local_video.run(job,target,source)
                    s["screen"]["file"]=str(previous_clip)
                    record["generation"].append({"section":sid,"manifest":str(target/"scene.json")})
                    pipeline.save(out/"studio.json",record)
            for sid,job in jobs:
                target=out/"generation"/sid
                clip=presenter.run(job,target)
                if face_runtime:
                    measured = check_portrait(face_runtime, job, clip, target)
                    head_sizes[sid] = measured
                voice=pipeline.read(target/"voice-state.json")
                s=sections[sid];s["duration"]=voice["duration"]
                s["audio"]={"mode":"file","file":str(target/voice["file"]),"start":0,"end":None}
                if raw["format"]=="lecture":s["presenter_video"]={"file":str(clip),"start":0}
                else:s["screen"]={"kind":"video","file":str(clip),"start":0,"end":None,"crop":None}
                alignment=target/"alignment.json"
                if not s["captions"] and alignment.is_file() and pipeline.read(alignment):
                    s["captions"]=presenter.alignment_cues(pipeline.read(alignment),18 if raw["format"]=="shortform" else 28,voice["duration"])
                record["generation"].append({"section":sid,"manifest":str(target/"manifest.json")})
                pipeline.save(out/"studio.json",record)
            derived=out/"composition.json";pipeline.save(derived,d)
            extras = {"head_sizes":head_sizes} if head_sizes else {}
            result=engine.render(derived,out/"render",**extras)
            final=pipeline.read(result.parent/"manifest.json")
            if master:
                master=copy.deepcopy(master);master["input"]=str(result)
                if master.get("lut"):master["lut"]=str(pipeline.local_file(base,master["lut"]))
                master_path=out/"master-job.json";pipeline.save(master_path,master)
                result=cinema.render(master_path,out/"master")
                final=pipeline.read(result.parent/"master.json")
            record.update(status="awaiting_review",file=str(result),sha256=final["sha256"],duration=final["duration"])
            pipeline.save(out/"studio.json",record)
            return result
        except Exception as exc:
            record.update(status="failed",error=type(exc).__name__)
            pipeline.save(out/"studio.json",record);raise
