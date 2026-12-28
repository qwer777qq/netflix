"""Recipe orchestration: local generation jobs -> fixed short/lecture composition.

One output directory per attempt. No app automation, publishing or hidden
provider substitution. Generation assets retain their own reusable receipts.
"""
import copy
from pathlib import Path

from . import job_lock, lecture, pipeline, presenter, shortform, spec, cinema


def template(format="lecture"):
    if format not in ("lecture","shortform"):raise ValueError("Unsupported format")
    return {"version":1,"format":format,"composition":"composition.json",
            "presenters":[],"mastering":None,"motion_required":True,
            "notes":"Optional presenters: [{section: intro, job: presenter.json}]. Static cards plus TTS are not a final video."}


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
    cb=composition.parent
    for key in ("presenter","font","logo"):
        if d.get(key):d[key]=str(pipeline.local_file(cb,d[key]))
    # Resolve paths before writing the derived composition in another directory.
    for s in d["sections"]:
        s["screen"]["file"]=str((cb/s["screen"]["file"]).resolve())
        if s["audio"].get("file"):s["audio"]["file"]=str((cb/s["audio"]["file"]).resolve())
        if s.get("presenter_video"):s["presenter_video"]["file"]=str((cb/s["presenter_video"]["file"]).resolve())
    sections={s["id"]:s for s in d["sections"]};seen=set();jobs=[]
    for item in raw["presenters"]:
        spec.fields(item,("section","job"),"presenter binding")
        sid=item.get("section")
        if sid not in sections or sid in seen:raise ValueError("Unknown or duplicate presenter section")
        seen.add(sid)
        job=pipeline.local_file(base,item["job"])
        # Fail all missing runtime inputs before the first potentially paid voice.
        check=presenter.preflight(job)
        if not check["ready"]:raise ValueError(f"Presenter preflight blocked for section {sid}; run presenter-check")
        jobs.append((sid,job))
    for sid,s in sections.items():
        if s["screen"]["kind"]!="video" and not s.get("presenter_video") and sid not in seen:
            raise ValueError("Static card plus TTS rejected; supply moving video or a generated presenter")
        if raw["format"]=="lecture" or sid not in seen:pipeline.local_file(cb,s["screen"]["file"])
        if sid not in seen and s["audio"]["mode"]=="file":pipeline.local_file(cb,s["audio"]["file"])
    out=Path(out).resolve()
    if out.exists():raise FileExistsError("Use a new studio output; generation stages can be resumed separately")
    with job_lock.exclusive(out):
        record={"status":"running","recipe":raw,"published":False,"generation":[]}
        pipeline.save(out/"studio.json",record)
        try:
            for sid,job in jobs:
                target=out/"generation"/sid
                clip=presenter.run(job,target)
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
            result=engine.render(derived,out/"render")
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
