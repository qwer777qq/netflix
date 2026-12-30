"""Plan an illustrative shot, generate it locally and replace a lecture placeholder.

This offline tool accepts local files only. The host application's public export,
if supplied, controls timing. Its imagery and audio do not enter the edit.
"""
import argparse
import json
from pathlib import Path

from . import cue_motion as cues
from .workflow import lecture_sdr, media, pipeline, uhd

BRIEFS = {
    "unfold": "A single card grows and unfolds on two hinges into three upright blank panels.",
    "fan": "A document opens into three blank cards in a gentle fan.",
    "split": "A document separates into picture, document and film symbols.",
    "inspect": "A document glides left and three empty checkboxes appear on the right.",
}
LOOK = ("Locked frontal view, pure white paper, ink outlines with cobalt accents. "
        "No text, user interface, logos, people, speech, music or camera cuts.")


def local_movie(path):
    path = Path(path).resolve(strict=True)
    if not path.is_file() or path.suffix.lower() not in (".mov", ".mp4", ".mkv", ".webm"):
        raise ValueError("Expected a local video export")
    return path


def plan(mode, seconds, fps, width):
    if mode not in BRIEFS or width not in (960, 1920, 3840):
        raise ValueError("Choose an existing 16:9 preset")
    if not 1 <= seconds <= 15 or not 12 <= fps <= 60 or int(fps) != fps:
        raise ValueError("Expected 1 to 15 seconds and an integer 12 to 60 fps")
    frames = round(fps*seconds)
    return dict(preset=mode, brief=BRIEFS[mode]+" "+LOOK, aspect="16:9",
                seconds=frames/fps, width=width, height=width*9//16,
                fps=fps, frames=frames, audio=False, renderer="local_drawing",
                hosted_submissions=0, credits_spent=0)


def audio_digest(path):
    return media.run(["ffmpeg", "-v", "error", "-xerror", "-i", path, "-map", "0:a:0",
                      "-c:a", "copy", "-f", "hash", "-hash", "sha256", "-"]).strip()


def video_track(path):
    data = json.loads(media.run(["ffprobe", "-v", "error", "-select_streams", "v:0",
                                 "-show_entries", "stream=nb_frames,r_frame_rate,avg_frame_rate,start_time",
                                 "-of", "json", path]))["streams"][0]
    if (data["r_frame_rate"] != data["avg_frame_rate"] or
            abs(float(data.get("start_time", 0))) > .001 or not data.get("nb_frames")):
        raise ValueError("Use a zero-based constant-rate video with an indexed frame count")
    return int(data["nb_frames"])


def replace_intro(body, diagram, target, keep_bottom=0):
    """Overwrite only [0, N) above an optional baked-in subtitle strip."""
    body, diagram = local_movie(body), local_movie(diagram)
    target = Path(target).resolve()
    if target.exists():
        raise FileExistsError(target)
    if target.suffix.lower() != ".mp4":
        raise ValueError("An MP4 output is required")
    a, b = media.probe(body), media.probe(diagram)
    n, m = video_track(body), video_track(diagram)
    width, height, fps = a["width"], a["height"], a["fps"]
    if (a["audio"] is False or b["audio"] or not 0 < m < n or
            any(a[k] != b[k] for k in ("width", "height", "fps"))):
        raise ValueError("Require a shorter silent insert matching the narrated body's dimensions and fps")
    plan("fan", m/fps, fps, width)
    if height != width*9//16 or keep_bottom % 2 or not 0 <= keep_bottom <= height//3:
        raise ValueError("Expected 16:9 and an even caption strip up to a third of frame height")
    high = width == 3840
    fmt = "yuv420p10le" if high else "yuv420p"
    for path in (body, diagram):
        tag = lecture_sdr.stream(path)
        if (tag["pix_fmt"] != fmt or tag["color_range"] != "tv" or
                any(tag[k] != "bt709" for k in ("color_space", "color_transfer", "color_primaries"))):
            raise ValueError("Use limited-range Rec.709 SDR inputs in the matching 4:2:0 format")
    original_audio = audio_digest(body)
    # Spatial stacking avoids an overlay filter silently downgrading 10-bit frames.
    if keep_bottom:
        start = (f"[0:v]split[cap][body];[cap]trim=end_frame={m},"
                 f"crop=iw:{keep_bottom}:0:ih-{keep_bottom},setpts=PTS-STARTPTS[lower];"
                 f"[1:v]crop=iw:ih-{keep_bottom}:0:0,setpts=PTS-STARTPTS[upper];"
                 "[upper][lower]vstack=inputs=2:shortest=1[intro];[body]")
    else:
        start = "[1:v]setpts=PTS-STARTPTS[intro];[0:v]"
    vf = (start+f"trim=start_frame={m},setpts=PTS-STARTPTS[remaining];"
          f"[intro][remaining]concat=n=2:v=1:a=0,setsar=1,format={fmt},"
          "setparams=range=limited:color_primaries=bt709:color_trc=bt709:colorspace=bt709[v]")
    enc = uhd.encoder(high) + ([] if high else lecture_sdr.ENCODER_TAGS)
    # Preserve the verified SDR values in both the container and the in-band VUI.
    if not high:
        enc += ["-bsf:v", "h264_metadata=colour_primaries=1:transfer_characteristics=1:"
                "matrix_coefficients=1:video_full_range_flag=0"]
    media.run(["ffmpeg", "-v", "error", "-n", "-xerror", "-i", body, "-i", diagram,
               "-filter_complex", vf, "-map", "[v]", "-map", "0:a:0", "-map_metadata", "-1",
               *enc, "-r", str(int(fps)), "-c:a", "copy", "-movflags", "+faststart", target],
              timeout=3600)
    media.run(["ffmpeg", "-v", "error", "-xerror", "-i", target, "-f", "null", "-"], timeout=3600)
    result = media.probe(target)
    qa = {"checks": {"all_frames": video_track(target) == n,
                     "same_audio": audio_digest(target) == original_audio,
                     "same_duration": abs(result["duration"]-a["duration"]) < 1/fps,
                     "same_picture_format": all(result[k] == a[k] for k in ("width", "height", "fps"))}}
    qa["passed"] = all(qa["checks"].values())
    report = dict(input_sha256=media.sha256(body), diagram_sha256=media.sha256(diagram),
                  output_sha256=media.sha256(target), original_audio=original_audio,
                  output=result, replaced_frames=m, total_frames=n, keep_bottom=keep_bottom,
                  full_decode=True, technical_qa=qa, direct_review="pending")
    if high:
        uhd.finish(report, target, result, qa)
    else:
        lecture_sdr.finish(report, target, qa)
    if not qa["passed"]:
        raise ValueError("Edited delivery failed QA: "+str(qa))
    return report


def run(out, mode, *, seconds=6, fps=30, width=1920, reference=None, body=None, keep_bottom=0):
    out = Path(out).resolve()
    spec = plan(mode, seconds, fps, width)
    if keep_bottom and not body:
        raise ValueError("A caption strip needs an existing lecture")
    if reference:
        reference = local_movie(reference)
    if body:
        body = local_movie(body)
    out.mkdir(parents=True, exist_ok=False)
    record = dict(request=spec, status="planned", timing="reference" if reference else "designed")
    receipt = out/"receipt.json"
    pipeline.save(receipt, record)
    try:
        insert = cues.render(mode, out/"insert", seconds=seconds, fps=fps, width=width, reference=reference)
        record.update(status="rendered", insert_sha256=media.sha256(insert))
        pipeline.save(receipt, record)
        if body:
            record["edit"] = replace_intro(body, insert, out/"lecture.mp4", keep_bottom)
            record["status"] = "edited"
        pipeline.save(receipt, record)
    except Exception as exc:
        record.update(status="failed", error_type=type(exc).__name__)
        pipeline.save(receipt, record)
        raise
    return record


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("mode", choices=cues.MODES)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--reference", type=Path)
    p.add_argument("--body", type=Path)
    p.add_argument("--keep-bottom", type=int, default=0)
    p.add_argument("--width", type=int, default=1920)
    p.add_argument("--fps", type=int, default=30)
    p.add_argument("--seconds", type=float, default=6.)
    print(json.dumps(run(**vars(p.parse_args())), indent=2))


if __name__ == "__main__":
    main()
