"""Explicit 4K mastering, not a claim of native detail or cinematic quality.

SDR and HDR are separate paths. The composition renderers are currently SDR;
HDR mastering requires a genuine, explicitly color-tagged 10-bit PQ/HLG input.
Never manufacture HDR metadata for an SDR image or invent mastering luminance.
"""
import json
import shutil
from pathlib import Path

from . import media, pipeline, spec, job_lock


def template():
    return {"version":1,"input":"render/final.mp4","format":"lecture",
            "dynamic_range":"sdr","look":"neutral","lut":None,
            "assume_bt709":False,"allow_upscale":False,"crf":18,
            "source_note":"Document original acquisition/generation and intermediate resolution."}


def validate(d):
    spec.fields(d,template(),"cinema")
    if type(d.get("version")) is not int or d["version"]!=1:raise ValueError("Expected cinema version 1")
    if d.get("format") not in ("lecture","shortform"):raise ValueError("Choose lecture or shortform")
    if d.get("dynamic_range") not in ("sdr","hdr_pq","hdr_hlg"):raise ValueError("Unknown dynamic range")
    if d.get("look") not in ("neutral","soft_contrast","lut"):raise ValueError("Unknown look")
    if d["dynamic_range"]!="sdr" and d["look"]!="neutral":
        raise ValueError("SDR grading cannot be applied to HDR; supply a pregraded HDR master")
    if type(d.get("crf")) is not int or not 10<=d["crf"]<=24:raise ValueError("CRF must be 10..24")
    for k in ("assume_bt709","allow_upscale"):
        if type(d.get(k)) is not bool:raise ValueError(k+" must be boolean")
    for k in ("input","source_note"):spec.text(d.get(k),k)
    if (d["look"]=="lut")!=(d.get("lut") is not None):raise ValueError("LUT requires look=lut and a local .cube file")
    return d


def color_probe(path):
    raw=json.loads(media.run(["ffprobe","-v","error","-select_streams","v:0",
         "-show_streams","-of","json",path]))["streams"][0]
    return {k:raw.get(k) for k in ("width","height","pix_fmt","color_primaries","color_transfer","color_space","color_range")}


def plan(d,info):
    validate(d)
    w,h=(3840,2160) if d["format"]=="lecture" else (2160,3840)
    if abs(info["width"]/info["height"]-w/h)>.002:raise ValueError("Mastering preserves aspect; fix composition first")
    upscale=info["width"]<w or info["height"]<h
    if upscale and not d["allow_upscale"]:raise ValueError("Input below 4K; allow_upscale must be explicit")
    transfer={"sdr":"bt709","hdr_pq":"smpte2084","hdr_hlg":"arib-std-b67"}[d["dynamic_range"]]
    primaries="bt709" if d["dynamic_range"]=="sdr" else "bt2020"
    matrix="bt709" if primaries=="bt709" else "bt2020nc"
    expected={"color_primaries":primaries,"color_transfer":transfer,"color_space":matrix}
    for k,v in expected.items():
        actual=info.get(k)
        if actual!=v and not (d["dynamic_range"]=="sdr" and d["assume_bt709"] and actual in (None,"unknown","unspecified")):
            raise ValueError("Color mismatch or missing source metadata: "+k)
    if d["dynamic_range"]!="sdr" and info.get("pix_fmt") not in ("yuv420p10le","yuv422p10le","yuv444p10le","p010le","yuv420p12le","yuv422p12le","yuv444p12le"):
        raise ValueError("HDR requires verified 10/12-bit source; 8-bit SDR cannot be retagged")
    filters=[]
    if d["look"]=="soft_contrast":filters.append("curves=all='0/0 0.20/0.17 0.50/0.50 0.80/0.83 1/1'")
    if d["look"]=="lut":filters.append("lut3d=file=grade.cube:interp=tetrahedral")
    filters += [f"zscale=w={w}:h={h}:filter=lanczos:matrixin={matrix}:transferin={transfer}:primariesin={primaries}:rangein=limited:matrix={matrix}:transfer={transfer}:primaries={primaries}:range=limited:dither=error_diffusion",
                "format=yuv420p10le","setsar=1"]
    if info.get("color_range")=="pc":
        filters=[f.replace("rangein=limited","rangein=full") for f in filters]
    elif info.get("color_range") not in (None,"unknown","unspecified","tv"):
        raise ValueError("Unknown color range")
    if d["dynamic_range"]!="sdr" and info.get("color_range") not in ("tv","pc"):
        raise ValueError("HDR source range must be tagged")
    return {"width":w,"height":h,"filter":','.join(filters),"upscaled":upscale,
            "native_4k_verified":False,"color":expected,"range":"tv"}


def render(path,out):
    d=validate(pipeline.read(path));base=Path(path).resolve().parent
    source=pipeline.local_file(base,d["input"]);info=color_probe(source);p=plan(d,info)
    lut=pipeline.local_file(base,d["lut"]) if d["lut"] else None
    if lut and lut.suffix.lower()!=".cube":raise ValueError("Use a local .cube LUT")
    out=Path(out).resolve()
    if out.exists():raise FileExistsError("Use a new mastering output directory")
    with job_lock.exclusive(out):
        if lut:shutil.copyfile(lut,out/"grade.cube")
        target=out/"master.mp4"
        args=["ffmpeg","-hide_banner","-v","error","-n","-i",source,"-map","0:v:0","-map","0:a?",
              "-vf",p["filter"],"-c:v","libx265","-preset","fast","-crf",str(d["crf"]),"-pix_fmt","yuv420p10le",
              "-x265-params",f"pools=4:frame-threads=2:log-level=error:colorprim={p['color']['color_primaries']}:transfer={p['color']['color_transfer']}:colormatrix={p['color']['color_space']}:range=limited","-tag:v","hvc1",
              "-color_primaries",p["color"]["color_primaries"],"-color_trc",p["color"]["color_transfer"],
              "-colorspace",p["color"]["color_space"],"-color_range","tv","-c:a","copy",
              "-map_metadata","-1","-movflags","+faststart",target]
        record={"status":"rendering","input_sha256":media.sha256(source),"source":info,"source_note":d["source_note"],
                "plan":p,"lut_sha256":media.sha256(lut) if lut else None,"published":False,
                "cinematic_review":"pending","hdr_display_review":"pending" if d["dynamic_range"]!="sdr" else "not_applicable",
                "direct_listening":False,"grade_applied":d["look"]!="neutral",
                "mastering_display_metadata":"not_invented; verify separately for HDR10 delivery"}
        pipeline.save(out/"master.json",record);pipeline.save(out/"ffmpeg-command.json",[str(x) for x in args])
        try:
            media.run(args,cwd=out,timeout=14400)
            media.run(["ffmpeg","-v","error","-xerror","-i",target,"-f","null","-"],timeout=14400)
            actual=color_probe(target);before=media.probe(source);after=media.probe(target)
            checks={"size":actual["width"]==p["width"] and actual["height"]==p["height"],
                    "ten_bit":actual["pix_fmt"]=="yuv420p10le","color":all(actual[k]==v for k,v in p["color"].items()),
                    "duration":abs(before["duration"]-after["duration"])<.1,"audio":before["audio"]==after["audio"],
                    "full_decode":True}
            record.update(status="awaiting_review" if all(checks.values()) else "qa_failed",file=str(target),
                          sha256=media.sha256(target),actual=actual,checks=checks,duration=after["duration"])
            pipeline.save(out/"master.json",record)
            if not all(checks.values()):raise ValueError("Master technical QA failed")
            return target
        except Exception as exc:
            record.update(status="failed",error=type(exc).__name__);pipeline.save(out/"master.json",record);raise
