"""Extract movement timing from a local clip and stage original, silent diagram inserts.

No provider API calls. No UI, text, logos, reference pixels or audio are copied.
"""
import argparse
import json
import math
from pathlib import Path
import subprocess
import tempfile

import numpy as np
from PIL import Image, ImageDraw

from .workflow import lecture_sdr, media, pipeline, uhd
from . import paper_fold

MODES = ("fan", "split", "inspect", "unfold")
BLUE, BLACK, WHITE = "#145de8", "#172238", "#ffffff"


def measure(file, fps=25):
    """Convert change above the compression noise floor to a monotone motion clock."""
    file = Path(file).resolve(strict=True)
    info = media.probe(file)
    if not 0.4 <= info["duration"] <= 30 or not 8 <= fps <= 60:
        raise ValueError("Choose a 0.4 to 30 second reference and 8 to 60 samples per second")
    w, h = 288, 162
    raw = media.run(["ffmpeg", "-v", "error", "-xerror", "-i", file, "-map", "0:v:0",
                     "-t", "30", "-vf", f"fps={fps},scale={w}:{h}:flags=area,format=rgb24",
                     "-an", "-f", "rawvideo", "-"], binary=True)
    frames = np.frombuffer(raw, np.uint8).reshape(-1, h, w, 3)
    if len(frames) < 4 or abs(len(frames) - fps * info["duration"]) > 2:
        raise ValueError("Incomplete reference clock")
    changes, centers, white, cuts = [0.0], [], [], []
    for i, pic in enumerate(frames):
        white.append(float(np.mean(pic.min(axis=2) >= 242)))
        if not i:
            continue
        delta = np.abs(pic.astype(np.int16) - frames[i-1]).max(axis=2)
        moving = delta > 18
        # Coverage is a heuristic, not optical camera tracking or an app action.
        yy, xx = np.nonzero(moving)
        if len(xx) < 12:
            changes.append(0.)
            centers.append(None)
        else:
            changes.append(float(np.where(moving, delta, 0).mean() / 255))
            centers.append([round(float(xx.mean()/w), 4), round(float(yy.mean()/h), 4)])
        if moving.mean() > .65:
            cuts.append(i)
    mass = np.array(changes)
    activity = np.flatnonzero(mass > max(.0002, mass.max()*.025))
    usable = bool(len(activity) >= 3 and not cuts and mass.sum() >= .005)
    clock = None
    if usable:
        smooth = np.convolve(mass, [.08, .22, .4, .22, .08], mode="full")[2:len(mass)+2]
        smooth[0] = 0
        cumulative = smooth.cumsum()
        clock = (cumulative/cumulative[-1]).round(7).tolist()
    return dict(reference_sha256=media.sha256(file), source=info, sample_fps=fps,
                frames=len(frames), movement_clock=clock, changed_mass=mass.round(7).tolist(),
                first_active_frame=int(activity[0]) if len(activity) else None,
                last_active_frame=int(activity[-1]) if len(activity) else None,
                changed_centers=centers, possible_cuts=cuts, median_white_share=round(float(np.median(white)), 5),
                timing_usable=usable, scope="Visual change timing only. Subject, camera, model and prompt are not inferred.")


def smooth(t):
    x = min(1., max(0., t))
    return x*x*x*(10+x*(-15+6*x))


def phase(t, reference=None):
    if reference is None:
        return smooth((t-.12)/.72)
    if not reference.get("timing_usable"):
        raise ValueError("Static or multi-shot reference. Select a moving single shot.")
    clock = reference["movement_clock"]
    return float(np.interp(t, np.linspace(0., 1., len(clock)), clock))


def poses(mode, v):
    """Continuous paths in a 1920x1080 design space. The center sheet stays upright."""
    if mode not in ("fan", "split", "inspect"):
        raise ValueError("Unknown diagram")
    if mode == "inspect":
        return [(0, 965-310*v, 540-14*math.sin(math.pi*v), -4*math.sin(math.pi*v), 1.)]
    cards = []
    for i in (-1, 1, 0):
        p = smooth((v-(.09 if i == 1 else 0.))/.91)
        x = 960 + i*(16+475*p)
        y = 540 + abs(i)*(12+28*p-110*math.sin(math.pi*p))
        angle = i*((2+6*p if mode == "fan" else 2*(1-p))+5*math.sin(math.pi*p))
        cards.append((i, x, y, angle, .98-.08*abs(i)*(1-p)))
    return cards


def _sheet(size, kind):
    k = size/1920
    im = Image.new("RGBA", (round(510*k), round(620*k)), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    def rect(box, radius, color, edge=None, weight=6):
        d.rounded_rectangle(tuple(round(a*k) for a in box), round(radius*k),
                            fill=color, outline=edge, width=max(1,round(weight*k)))
    rect([67,71,467,573], 28, "#dce6f6")
    rect([53,55,453,557], 28, WHITE, BLACK)
    rect([101,111,197,124], 6, BLUE)
    if kind == "page":
        for y, end in [(209,364),(258,400),(307,334),(356,387),(405,285)]:
            rect([103,y,end,y+12], 6, BLUE if y==209 else BLACK)
    elif kind == "picture":
        rect([104,189,403,421], 15, "#f3f7ff", BLUE)
        d.ellipse(tuple(round(a*k) for a in [291,224,341,274]), fill=BLUE)
        d.line([(round(x*k),round(y*k)) for x,y in [(112,400),(202,286),(275,360),(316,325),(395,401)]],
               fill=BLACK, width=max(1,round(9*k)), joint="curve")
    elif kind == "film":
        rect([104,189,403,421], 15, BLACK)
        d.polygon([(round(x*k),round(y*k)) for x,y in [(224,240),(224,370),(320,305)]],fill=WHITE)
    return im


def _put(scene, item, x, y, angle, scale):
    k = scene.width/1920
    if scale != 1.:
        item = item.resize(tuple(round(dim*scale) for dim in item.size), Image.Resampling.LANCZOS)
    if angle:
        item = item.rotate(-angle, resample=Image.Resampling.BICUBIC, expand=True)
    scene.paste(item, (round(x*k-item.width/2),round(y*k-item.height/2)), item)


def frame(mode, v, width, sheets):
    if mode == "unfold":
        return paper_fold.frame(v,width)
    im = Image.new("RGB", (width, width*9//16), WHITE)
    k = width/1920
    if mode == "inspect":
        d = ImageDraw.Draw(im)
        p = smooth((v-.15)/.80)
        if p:
            h = 260*p
            d.rounded_rectangle(tuple(round(a*k) for a in (990,540-h,1484,540+h)),
                                radius=round(30*k), fill="#eff5ff", outline=BLUE, width=max(1,round(5*k)))
        for i,y in enumerate([404,540,676]):
            q = smooth((v-.68-.08*i)/.16)
            if q:
                size=round(55*k*q)
                left, top=round(1070*k),round(y*k)-size//2
                d.rounded_rectangle((left,top,left+size,top+size),radius=round(8*k*q),fill=WHITE,
                                    outline=BLACK,width=max(1,round(5*k)))
                d.line((round(1180*k),round(y*k),round((1180+200*q)*k),round(y*k)),
                       fill=BLUE,width=max(1,round(10*k)))
    for i,x,y,angle,scale in poses(mode,v):
        if mode == "fan":
            # Start with one readable document silhouette. Additional cards
            # emerge behind it as its abstract linework clears.
            if i and v <= .015:
                continue
            item = sheets["blank"]
            if i == 0 and v < .46:
                item = Image.blend(sheets["page"], item, smooth((v-.06)/.4))
        else:
            item = sheets[{0:"page",-1:"picture",1:"film"}[i]]
        _put(im,item,x,y,angle,scale)
    return im


def render(mode, out, *, reference=None, seconds=5, fps=25, width=1920):
    if mode not in MODES or width not in (960,1920,3840) or not 1<=seconds<=15 or not 12<=fps<=60:
        raise ValueError("Invalid diagram, frame width, duration or frame rate")
    clock = measure(reference,fps) if reference else None
    phases = [phase(float(t),clock) for t in np.linspace(0,1,round(seconds*fps))]
    out=Path(out).resolve()
    out.mkdir(parents=True, exist_ok=False)
    f=out/"diagram.mp4"
    high=width==3840
    vf=("scale=out_color_matrix=bt709:out_range=tv,format=yuv420p10le,"
        "setparams=range=limited:color_primaries=bt709:color_trc=bt709:colorspace=bt709"
        if high else "scale="+lecture_sdr.CONVERSION)
    encoder=uhd.encoder(high) + ([] if high else lecture_sdr.ENCODER_TAGS)
    cmd=["ffmpeg","-n","-v","error","-f","rawvideo","-pix_fmt","rgb24","-s",f"{width}x{width*9//16}",
         "-r",str(fps),"-i","-","-an","-vf",vf,*encoder,"-movflags","+faststart",str(f)]
    sheets={s:_sheet(width,s) for s in ("blank","film","picture","page")}
    with tempfile.TemporaryFile() as log, subprocess.Popen(cmd,stdin=subprocess.PIPE,stderr=log) as proc:
        try:
            for v in phases:
                proc.stdin.write(frame(mode,v,width,sheets).tobytes())
        finally:
            proc.stdin.close()
        if proc.wait():
            log.seek(0)
            raise RuntimeError(log.read().decode("utf-8","replace")[-1000:])
    media.run(["ffmpeg","-v","error","-xerror","-i",f,"-f","null","-"])
    probe=media.probe(f)
    actual=json.loads(media.run(["ffprobe","-v","error","-select_streams","v:0","-show_entries",
                                 "stream=nb_frames","-of","json",f]))["streams"][0]
    passed=(not probe["audio"] and int(actual["nb_frames"])==len(phases)
            and (probe["width"],probe["height"])==(width,width*9//16)
            and abs(probe["fps"]-fps)<.01)
    report=dict(mode=mode, timing_source="measured" if clock else "designed",
                reference=clock, output=probe, sha256=media.sha256(f), phases=phases,
                hosted_generation=False, visual_kind="illustration", full_decode=True)
    if high:
        qa=dict(passed=passed,checks={})
        uhd.finish(report,f,probe,qa)
        passed=qa["passed"]
    else:
        report["sdr"]=lecture_sdr.check(f)
        passed=passed and report["sdr"]["passed"]
    report["technical_pass"]=passed
    pipeline.save(out/"motion.json",report)
    if not passed:
        raise ValueError("Diagram failed technical QA")
    return f


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode",choices=(*MODES,"measure"))
    parser.add_argument("--reference",type=Path)
    parser.add_argument("--out",type=Path,required=True)
    parser.add_argument("--width",type=int,default=1920)
    parser.add_argument("--fps",type=int,default=25)
    parser.add_argument("--seconds",type=float,default=5.)
    args=parser.parse_args()
    if args.mode=="measure":
        if args.reference is None:
            parser.error("measure needs --reference")
        result=measure(args.reference,args.fps)
        args.out.mkdir(parents=True,exist_ok=False)
        pipeline.save(args.out/"measurement.json",result)
    else:
        print(render(args.mode,args.out,reference=args.reference,width=args.width,
                     fps=args.fps,seconds=args.seconds))


if __name__=="__main__":
    main()
