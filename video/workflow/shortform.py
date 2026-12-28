"""Multi-cut 9:16 instructor template, with the same local media contracts as lectures."""
from pathlib import Path

from . import lecture, media, pipeline, spec, uhd


def template():
    return {"version":1,"kind":"shortform","hook":["화면으로 먼저 보고","하나씩 따라 해보세요"],
            "brand":"","logo":None,"font":None,
            "output":{"width":1080,"height":1920,"fps":30,"speed":1.0},
            "sections":lecture.template()["sections"]}


def validate(raw):
    spec.fields(raw,template(),"shortform")
    if raw.get("kind")!="shortform" or type(raw.get("version")) is not int or raw["version"]!=1:
        raise ValueError("Expected shortform version 1")
    d=template();d.update(raw)
    if not isinstance(d["hook"],list) or len(d["hook"])!=2:raise ValueError("Hook requires two lines")
    for t in d["hook"]:spec.text(t,"hook")
    spec.text(d["brand"],"brand",required=False)
    for key in ("logo","font"):
        if d[key] is not None:spec.text(d[key],key)
    o=d["output"];spec.fields(o,template()["output"],"output")
    if any(type(o.get(k)) is not int or o[k]%2 or not 180<=o[k]<=3840 for k in ("width","height")):
        raise ValueError("Use even dimensions 180..3840")
    if abs(o["width"]/o["height"]-9/16)>.001:raise ValueError("Shortform must be 9:16")
    check=lecture.template();check["sections"]=d["sections"]
    check["output"].update(fps=o["fps"],speed=o["speed"])
    lecture.validate(check)
    if any(s.get("presenter_video") for s in d["sections"]):
        raise ValueError("Shortform uses one main screen; bind presenter video as screen.file")
    return d


def poster(d,font,logo,target):
    from PIL import Image,ImageDraw,ImageFont,ImageOps
    k=2 if uhd.enabled(d["output"]) else 1
    im=Image.new("RGB",(1080*k,1920*k),"black");draw=ImageDraw.Draw(im)
    for text,y,color in zip(d["hook"],(455,555),("white","#ffda43")):
        f=ImageFont.truetype(str(font),84*k)
        if draw.textlength(text,font=f)>960*k:raise ValueError("Hook too long; shorten it rather than shrinking")
        draw.text((540*k,y*k),text,font=f,fill=color,anchor="mt")
    f=ImageFont.truetype(str(font),68*k);label=d["brand"]
    width=draw.textlength(label,font=f)
    if width+(136*k if logo else 0)>960*k:raise ValueError("Brand too wide")
    left=round((1080*k-width-(136*k if logo else 0))/2)
    if logo:
        mark=ImageOps.contain(Image.open(logo).convert("RGBA"),(112*k,112*k))
        im.paste(mark,(left,1370*k),mark)
    draw.text((left+(136*k if logo else 0),1426*k),label,font=f,fill="white",anchor="lm")
    im.resize((d["output"]["width"],d["output"]["height"]),Image.Resampling.LANCZOS).save(target)


def subtitle_ass(captions,speed,family):
    # The canonical brand zone starts at y1370. Captions occupy y1260..1350.
    head=lecture.ass_text([],speed,family).replace("PlayResX: 1920","PlayResX: 1080").replace("PlayResY: 1080","PlayResY: 1920")
    head=head.replace(",42,",",48,").replace(",2,650,48,14,1",",8,60,60,1260,1")
    for c in captions:
        text=c["text"].replace("\\","＼").replace("{","｛").replace("}","｝").replace("\n",r"\N")
        head+=f"Dialogue: 0,{lecture.subtitle_time(c['start']/speed,True)},{lecture.subtitle_time(c['end']/speed,True)},Default,,0,0,0,,{text}\n"
    return head


def render(path,out,*,head_sizes=None):
    from PIL import ImageFont
    d=validate(pipeline.read(path));base=Path(path).resolve().parent;o=d["output"]
    font=lecture.font_path(d,base);family=ImageFont.truetype(str(font),48).getname()[0]
    logo=pipeline.local_file(base,d["logo"]) if d["logo"] else None
    items,total=lecture.inspect_sections(d,base)
    # Two caption lines maximum; do not intrude on the logo or fake a smaller font.
    f=ImageFont.truetype(str(font),48)
    for s in d["sections"]:
        for c in s["captions"]:
            lines=c["text"].splitlines()
            if len(lines)>2 or any(f.getlength(t)>960 for t in lines):raise ValueError("Short caption exceeds the safe zone; split the cue")
    out=Path(out).resolve();out.mkdir(parents=True,exist_ok=False);work=out/"work";work.mkdir()
    poster(d,font,logo,work/"template.png")
    report={"kind":"shortform","job":d,"status":"rendering","published":False,
            "input_hashes":{str(font):media.sha256(font)},"chapters":[],"qa":{"human_review":"pending","direct_listening":False}}
    pipeline.save(out/"manifest.json",report)
    captions=[];concat=[];scale=o["width"]/1080
    high=uhd.enabled(o)
    x,y,w,h=[round(v*scale/2)*2 for v in (60,695,960,550)]
    try:
        fitted = {}
        if high and head_sizes:
            sources = [dict(item, presenter_video=item["screen"]) for item in items]
            fitted = uhd.match_heads(sources, (x,y,w,h), head_sizes)
            report["matched_presenter_boxes"] = fitted
        for i,item in enumerate(items,1):
            s=item["section"];v=s["screen"];a=s["audio"];prefix=f"{i:03}"
            (work/f"{prefix}.ass").write_text(subtitle_ass(s["captions"],o["speed"],family),encoding="utf-8-sig")
            args=["ffmpeg","-v","error","-n","-loop","1","-framerate",str(o["fps"]),"-i",str(work/"template.png")]
            args+=(["-loop","1","-framerate",str(o["fps"])] if v["kind"]=="image" else ["-ss",str(v.get("start",0))])
            args += ["-i",str(item["screen"])]
            if a["mode"]=="file":args += ["-ss",str(item["audio_start"]),"-i",str(item["audio"])]
            vf=f"[1:v]trim=duration={item['source_duration']},setpts=(PTS-STARTPTS)/{o['speed']},fps={o['fps']},"
            if v.get("crop"):
                cx,cy,cw,ch=v["crop"];vf+=f"crop={cw}:{ch}:{cx}:{cy},"
            is_actor = s["id"] in fitted
            sx,sy,sw,sh = fitted.get(s["id"], (x,y,w,h))
            if high:
                role = "presenter" if is_actor else "screen"
                uhd.record_source(report,item["screen"],(sw,sh),role,v.get("crop"))
            paper="[paper]" if high else "[0:v]"
            vf=uhd.backdrop(high)+vf+uhd.layer(sw,sh,high,is_actor)+f"[screen];{paper}[screen]"
            vf+=uhd.overlay(sx,sy,high)+f",ass={prefix}.ass[v]"
            if a["mode"]=="none":vf+=f";anullsrc=r=48000:cl=stereo,atrim=duration={item['duration']}[a]"
            else:
                idx=2 if a["mode"]=="file" else 1
                vf+=f";[{idx}:a]atrim=duration={item['source_duration']},asetpts=PTS-STARTPTS,atempo={o['speed']},aresample=48000,aformat=channel_layouts=stereo,apad,atrim=duration={item['duration']}[a]"
            args += ["-filter_complex",vf,"-map","[v]","-map","[a]","-frames:v",str(item["frames"]),"-t",str(item["duration"]),*uhd.encoder(high),"-c:a","pcm_f32le",str(work/f"{prefix}.mov")]
            pipeline.save(work/f"{prefix}-command.json",args);media.run(args,cwd=work,timeout=3600)
            report["input_hashes"][str(item["screen"])]=media.sha256(item["screen"])
            if a["mode"]=="file":report["input_hashes"][str(item["audio"])]=media.sha256(item["audio"])
            report["chapters"].append({"id":s["id"],"start":item["start"],"duration":item["duration"]})
            for c in s["captions"]:captions.append({"text":c["text"],"start":item["start"]+c["start"]/o["speed"],"end":item["start"]+c["end"]/o["speed"]})
            concat.append(f"file '{prefix}.mov'")
        if logo:report["input_hashes"][str(logo)]=media.sha256(logo)
        (work/"concat.txt").write_text("\n".join(concat),encoding="utf8")
        target=out/"final.mp4"
        media.run(["ffmpeg","-v","error","-n","-f","concat","-safe","1","-i","concat.txt","-c:v","copy",*(["-tag:v","hvc1"] if high else []),"-c:a","aac","-b:a","192k","-movflags","+faststart",target],cwd=work,timeout=3600)
        (out/"subtitles.srt").write_text("\n\n".join(f"{i}\n{lecture.subtitle_time(c['start'])} --> {lecture.subtitle_time(c['end'])}\n{c['text']}" for i,c in enumerate(captions,1)),encoding="utf8")
        qa=media.technical_qa(target,{"output":o,"audio":{"mode":"source"}},{"duration":total},out)
        uhd.finish(report,target,o,qa)
        report.update(status="awaiting_review" if qa["passed"] else "qa_failed",qa=qa,sha256=media.sha256(target),file="final.mp4",duration=total)
        media.run(["ffmpeg","-v","error","-n","-i",target,"-frames:v","1",out/"cover.png"])
        pipeline.save(out/"manifest.json",report)
        if not qa["passed"]:raise ValueError("Technical QA failed")
        return target
    except Exception as exc:
        if report["status"]=="rendering":report.update(status="failed",error=str(exc))
        pipeline.save(out/"manifest.json",report);raise
