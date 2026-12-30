"""Cut a silent motion insert to a real screen recording with timed local speech."""
import argparse
import json
import math
from pathlib import Path
import shutil

from .intro_workflow import local_movie, video_track
from .workflow import lecture_sdr, media, pipeline, uhd


def audio_seconds(path):
    info = json.loads(media.run(["ffprobe", "-v", "error", "-select_streams", "a:0",
                                 "-show_entries", "stream=duration", "-of", "json", path]))
    if not info["streams"]:
        raise ValueError("Expected a local speech recording")
    return float(info["streams"][0]["duration"])


def speech_plan(voices, duration):
    end, result = 0, []
    for path, start in voices:
        path = Path(path).resolve(strict=True)
        if not path.is_file() or path.suffix.lower() not in {".wav",".mp3",".m4a",".flac",".aac"}:
            raise ValueError("Expected a local audio file")
        seconds = audio_seconds(path)
        if not math.isfinite(start+seconds) or start < end or seconds <= 0 or start+seconds > duration:
            raise ValueError("Speech must fit without overlap or truncation")
        end = start+seconds
        result.append(dict(sha256=media.sha256(path), start=start, end=end))
    return result


def assemble(intro, demo, out, *, cut=4.5, voices=(), captions=None):
    """Trim the head shot, retain every demo frame, and place speech on a sample clock.

    Both video inputs must already be conformed silent landscape H.264 SDR
    assets. Background audio is never ingested or mixed by this function.
    """
    intro, demo = local_movie(intro), local_movie(demo)
    out = Path(out).resolve()
    a, b = media.probe(intro), media.probe(demo)
    fps = a["fps"]
    if (a["audio"] or b["audio"] or not 12 <= fps <= 60 or int(fps) != fps or
            a["width"] not in (960, 1920) or a["width"]*9 != a["height"]*16 or
            any(a[k] != b[k] for k in ("width", "height", "fps"))):
        raise ValueError("Use matching silent 16:9 video inputs at integer fps")
    if not all(lecture_sdr.check(p)["passed"] for p in (intro, demo)):
        raise ValueError("Both video sources must pass the Rec.709 lecture contract")
    intro_n = round(cut*fps)
    if intro_n < 1 or intro_n > video_track(intro):
        raise ValueError("Intro ends outside the available frames")
    demo_n = video_track(demo)
    total_n = intro_n+demo_n
    seconds = total_n/fps
    voices = list(voices)
    cues = speech_plan(voices, seconds)
    out.mkdir(parents=True, exist_ok=False)
    target = out/"cut.mp4"
    args = ["ffmpeg","-n","-v","error","-xerror","-i",intro,"-i",demo]
    filters = [f"[0:v]trim=end_frame={intro_n},setsar=1,setpts=PTS-STARTPTS[head]",
               "[1:v]setsar=1,setpts=PTS-STARTPTS[body]"]
    burn = ""
    if captions:
        captions = Path(captions).resolve(strict=True)
        if captions.suffix.lower() != ".srt" or not captions.is_file():
            raise ValueError("Expected an SRT file")
        shutil.copyfile(captions, out/"speech.srt")
        burn = ("subtitles=speech.srt:force_style='FontName=Noto Sans CJK KR,FontSize=20,"
                "OutlineColour=&H00151515,BorderStyle=3,Outline=3,Shadow=0,MarginV=12',")
    filters.append("[head][body]concat=n=2:v=1:a=0,"+burn+"format=yuv420p,"
                   "setparams=range=limited:color_primaries=bt709:color_trc=bt709:colorspace=bt709[v]")
    for i, (path, start) in enumerate(voices):
        args += ["-i",Path(path).resolve()]
        filters.append(f"[{i+2}:a:0]aresample=48000,asetpts=PTS-STARTPTS,"
                       f"adelay={round(48000*start)}S:all=1[voice{i}]")
    if cues:
        joined = "".join(f"[voice{i}]" for i in range(len(cues)))
        filters.append(joined+f"amix=inputs={len(cues)}:normalize=0,apad,atrim=end_sample={round(seconds*48000)},"
                       "alimiter=limit=0.9:level=false:latency=1[a]")
    args += ["-filter_complex",";".join(filters),"-map","[v]"]
    args += ["-map","[a]","-c:a","aac","-b:a","192k","-ar","48000","-ac","2"] if cues else ["-an"]
    media.run([*args,*uhd.encoder(False),*lecture_sdr.ENCODER_TAGS,
               "-bsf:v","h264_metadata=colour_primaries=1:transfer_characteristics=1:"
                        "matrix_coefficients=1:video_full_range_flag=0",
               "-r",str(int(fps)),"-map_metadata","-1","-movflags","+faststart",target],cwd=out)
    media.run(["ffmpeg","-v","error","-xerror","-i",target,"-f","null","-"])
    result = media.probe(target)
    report = dict(shot_sha256=media.sha256(intro), recording_sha256=media.sha256(demo),
                  first_demo_frame=intro_n, demo_frames=demo_n, seconds=seconds, speech=cues,
                  captions=media.sha256(captions) if captions else None, full_decode=True,
                  output=result, sha256=media.sha256(target), sdr=lecture_sdr.check(target),
                  provider_calls=0, direct_review="pending")
    report["passed"] = bool(report["sdr"]["passed"] and result["audio"] == bool(cues)
                             and abs(seconds-result["duration"]) <= 1/fps
                             and result["fps"] == fps and video_track(target) == total_n
                             and (not cues or abs(result["audio_duration"]-seconds) <= 1/fps))
    pipeline.save(out/"cut.json",report)
    if not report["passed"]:
        raise ValueError("Cut failed duration, audio, color or frame count verification")
    return target


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--intro", type=Path, required=True)
    p.add_argument("--demo", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--cut", type=float, default=4.5)
    p.add_argument("--voice", nargs=2, action="append", metavar=("FILE","START_SECONDS"), default=[])
    p.add_argument("--captions", type=Path)
    args = p.parse_args()
    print(assemble(args.intro, args.demo, args.out, cut=args.cut, captions=args.captions,
                   voices=[(path,float(start)) for path,start in args.voice]))


if __name__ == "__main__":
    main()
