"""Prepare a single unbroken, authorized webcam performance for a lecture."""
import argparse
import json
import subprocess
from pathlib import Path

from .workflow import job_lock, media, pipeline, spec


def timing(duration, start, gesture, cue):
    """Align a real gesture by slipping the whole take, never stretching its hands."""
    spec.number(duration, "duration", 1.6, 30)
    frames = round(duration * 25)
    if abs(frames / 25 - duration) > 1e-6:
        raise ValueError("Choose a duration on the 25 fps grid")
    if (gesture is None) != (cue is None):
        raise ValueError("Pair --gesture-at with --cue-at")
    if gesture is not None:
        if start is not None:
            raise ValueError("Choose either --start or a pair of anchors")
        spec.number(cue, "cue", 0, duration - .04)
        start = spec.number(gesture, "gesture", 0, 86400) - cue
    return spec.number(start, "start", 0, 86400), frames


def prepare(a):
    if not a.consent:
        raise ValueError("Authorization required for the camera and voice")
    src = a.recording.resolve(strict=True)
    start, frames = timing(a.duration, a.start, a.gesture_at, a.cue_at)
    info = media.probe(src)
    x, y, w, h = a.crop
    if (min(x, y) < 0 or min(w, h) < 128 or max(w, h) > 2160
            or any(k % 2 for k in a.crop)
            or x+w > info["width"] or y+h > info["height"]):
        raise ValueError("Choose an even webcam rectangle inside the recording")
    if start + a.duration > info["duration"] + .001:
        raise ValueError("The camera take is too short. No looping or padding.")
    if a.audio and not all((a.weights, a.module, a.syncnet)):
        raise ValueError("Dubbing requires local MuseTalk and SyncNet files")
    if not a.audio and not info["audio"]:
        raise ValueError("No camera audio. Supply a matching local narration.")
    out = a.out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    with job_lock.exclusive(out):
        state = dict(status="preparing", start=start, frames=frames, fps=25,
                     source_sha256=media.sha256(src), crop=a.crop, published=False,
                     gesture_at=a.gesture_at, cue_at=a.cue_at, human_review="pending",
                     mode="mouth_only" if a.audio else "original", higgsfield_calls=0)
        receipt = out / "take.json"
        pipeline.save(receipt, state)
        try:
            cam = out / "camera.mp4"
            audio = ["-an"] if a.audio else ["-map", "0:a:0", "-c:a", "aac", "-b:a", "192k"]
            media.run(["ffmpeg", "-v", "error", "-xerror", "-n", "-ss", start,
                       "-i", src, "-t", a.duration, "-map", "0:v:0", *audio,
                       "-vf", f"crop={w}:{h}:{x}:{y},fps=25,setsar=1",
                       "-c:v", "libx264", "-qp", "0", "-pix_fmt", "yuv420p",
                       "-map_metadata", "-1", cam])
            track = out / "performance.json"
            subprocess.run([str(a.measure_python.resolve(strict=True)), "-m",
                            "video.lip_tracks", str(cam), str(track), "--performance"],
                           check=True, timeout=900)
            data = pipeline.read(track)
            rows = data["frames"]
            if len(rows) != frames or media.sha256(cam) != data["sha256"]:
                raise ValueError("Camera frames missing or changed")
            state["portrait"] = data["portrait"]
            state["motion"] = summarize(rows, a.cue_at)
            pipeline.save(receipt, state)
            if any(state["portrait"][key] for key in ("head_jump", "proportion_jump", "soft_runs")):
                raise ValueError("Check camera focus or landmark jumps in take.json")
            chosen = cam
            if a.audio:
                if state["motion"]["covered_frames"]:
                    raise ValueError("A hand may cover the mouth. Choose a clearer take.")
                if a.cue_at is not None and not state["motion"]["hand_at_cue"]:
                    raise ValueError("No visible hand at the requested beat")
                from . import lip_auto

                folder = out / "dub"
                options = argparse.Namespace(
                    source=cam, consent=True, out=folder, audio=a.audio.resolve(strict=True),
                    measure_python=a.measure_python.resolve(), module=a.module.resolve(),
                    syncnet=a.syncnet.resolve(), weights=a.weights.resolve(),
                    model_shift=a.model_shift, rest="model", refine_offset=True,
                )
                selection = lip_auto.run(options)
                if not selection:
                    raise ValueError("No suitable dub. Original performance left intact.")
                candidate = (folder / selection).parent
                report = pipeline.read(candidate / "report.json")
                chosen = candidate / "master.mp4"
                if (not report["portrait"]["passed"] or not report["protected_master_match"]
                        or media.sha256(chosen) != report["master_sha256"]):
                    raise ValueError("Dub master failed the portrait check")
                state["protection"] = report["protection"]
                state["dub_check"] = report["portrait"]
            result = media.probe(chosen)
            if (not result["audio"] or result["audio_duration"] is None
                    or abs(result["audio_duration"] - a.duration) > .045):
                raise ValueError("Incomplete voice track")
            state.update(status="awaiting_review", file=chosen.relative_to(out).as_posix(),
                         sha256=media.sha256(chosen))
            pipeline.save(receipt, state)
            return chosen
        except Exception as exc:
            state.update(status="blocked", reason=str(exc))
            pipeline.save(receipt, state)
            raise


def summarize(rows, cue):
    visible = [i for i, r in enumerate(rows) if r["hands"]]
    return {
        "hand_frames": len(visible),
        "hand_at_cue": None if cue is None else any(abs(i/25 - cue) <= .24 for i in visible),
        "covered_frames": [i for i, r in enumerate(rows) if r["mouth_covered"]],
        "eye_opening_range": [min(r["eyes"] for r in rows), max(r["eyes"] for r in rows)],
        "roll_range_deg": [min(r["roll"] for r in rows), max(r["roll"] for r in rows)],
    }


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("recording", type=Path)
    cli.add_argument("--crop", nargs=4, type=int, required=True)
    cli.add_argument("--duration", type=float, required=True)
    cli.add_argument("--start", type=float)
    cli.add_argument("--gesture-at", type=float)
    cli.add_argument("--cue-at", type=float)
    cli.add_argument("--model-shift", type=int, choices=range(-4, 5), default=0)
    cli.add_argument("--measure-python", type=Path, required=True)
    cli.add_argument("--consent", action="store_true", required=True)
    for name in ("audio", "weights", "module", "syncnet", "out"):
        cli.add_argument("--" + name, type=Path, required=name == "out")
    print(prepare(cli.parse_args()))
