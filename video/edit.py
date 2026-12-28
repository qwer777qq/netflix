"""Generate a replacement for a region and verify the protected part losslessly."""

import argparse
import json
from pathlib import Path

from .workflow import job_lock, local_video, media, pipeline, spec


def template():
    return dict(
        source="media/original.mp4",
        start=0.0,
        end=2.0,
        box=None,
        feather=8,
        prompt="Warm lights glow behind the window as snow falls.",
        strength=0.58,
        model_dir="weights/ltx",
        device="cuda",
        seed=42,
        steps=30,
        size=512,
        direction={},
    )


def digest(file, vf=None):
    cmd = ["ffmpeg", "-v", "error", "-xerror", "-i", file]
    if vf:
        cmd += [
            "-map",
            "0:v:0",
            "-vf",
            vf,
            "-fps_mode",
            "passthrough",
            "-c:v",
            "rawvideo",
        ]
    else:
        cmd += ["-map", "0:a", "-c:a", "copy"]
    return media.run(cmd + ["-f", "hash", "-hash", "sha256", "-"], timeout=7200).strip()


def run(path, out, patch=None):
    path = Path(path).resolve()
    raw = pipeline.read(path)
    spec.fields(raw, template(), "edit")
    d = {**template(), **raw}
    src = pipeline.local_file(path.parent, spec.text(raw.get("source"), "source"))
    v = media.probe(src)
    details = json.loads(
        media.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-select_streams",
                "v:0",
                "-show_streams",
                "-of",
                "json",
                src,
            ]
        )
    )["streams"][0]
    if (
        details["pix_fmt"] != "yuv420p"
        or details.get("color_transfer") in ("smpte2084", "arib-std-b67")
        or any(row.get("rotation") for row in details.get("side_data_list", []))
        or abs(float(details.get("start_time", 0))) > 0.001
    ):
        raise ValueError("Use upright SDR yuv420p footage starting at zero")
    W, H = v["width"], v["height"]
    start = spec.number(d["start"], "start", 0, v["duration"])
    end = spec.number(d["end"], "end", start, min(start + 10, v["duration"]))
    if end - start < 0.4:
        raise ValueError("Select at least 0.4 seconds")
    box = d["box"] if d["box"] is not None else [0, 0, W, H]
    if (
        not isinstance(box, list)
        or len(box) != 4
        or any(type(k) != int or k % 2 or k < 0 for k in box)
    ):
        raise ValueError(
            "Use four nonnegative even pixel coordinates [x,y,width,height]"
        )
    x, y, w, h = box
    if min(w, h) < 32 or x + w > W or y + h > H:
        raise ValueError("Box outside source")
    f = d["feather"]
    if type(f) != int or f < 0 or f > min(w, h) // 2:
        raise ValueError("Invalid feather")
    if type(d["size"]) != int or d["size"] not in (320, 512, 768, 1024):
        raise ValueError("Choose long edge 320/512/768/1024")
    size = d["size"]
    frames = 8 * round(((end - start) * 24 - 1) / 8) + 1
    ratio = frames / (24 * (end - start))
    request = local_video.template()
    request.update(
        reference_video="reference.mp4",
        reference_strength=d["strength"],
        width=max(128, 32 * round(size * w / max(w, h) / 32)),
        height=max(128, 32 * round(size * h / max(w, h) / 32)),
        frames=frames,
        seed=d["seed"],
        steps=d["steps"],
        device=d["device"],
        direction=d["direction"],
        prompt=spec.text(raw.get("prompt"), "prompt"),
        model_dir=str((path.parent / d["model_dir"]).resolve()),
    )
    local_video.validate(request)
    out = Path(out).resolve()
    if out.exists():
        raise FileExistsError("Use a new edit output directory")
    with job_lock.exclusive(out):
        if patch is None:
            # Normalize time only in the inference clip. Original timing drives the final edit.
            media.run(
                [
                    "ffmpeg",
                    "-v",
                    "error",
                    "-xerror",
                    "-i",
                    src,
                    "-an",
                    "-vf",
                    f"trim=start={start}:end={end},setpts=(PTS-STARTPTS)*{ratio},crop={w}:{h}:{x}:{y},"
                    f"fps=24,tpad=stop_mode=clone:stop_duration=0.15",
                    "-frames:v",
                    str(frames),
                    "-c:v",
                    "libx264",
                    "-crf",
                    "0",
                    out / "reference.mp4",
                ],
                timeout=3600,
            )
            pipeline.save(out / "scene-job.json", request)
            generated = local_video.run(out / "scene-job.json", out / "generation")
        else:
            generated = Path(patch).resolve(strict=True)
        duration = media.probe(generated)["duration"]
        speed = (end - start) / duration
        filt = f"[1:v]scale={w}:{h}:flags=lanczos,format=yuva420p"
        if f:
            filt += f",geq=lum='lum(X,Y)':cb='cb(X,Y)':cr='cr(X,Y)':a='255*min(1,min(min(X,W-1-X),min(Y,H-1-Y))/{f})'"
        filt += f",settb=AVTB,setpts=(PTS-STARTPTS)*{speed}+{start}/TB[p];"
        filt += f"[0:v][p]overlay={x}:{y}:enable='gte(t,{start})*lt(t,{end})':repeatlast=1:format=yuv420[v]"
        target = out / "edited.mp4"
        media.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-xerror",
                "-i",
                src,
                "-i",
                generated,
                "-filter_complex",
                filt,
                "-map",
                "[v]",
                "-map",
                "0:a?",
                "-c:a",
                "copy",
                "-fps_mode",
                "passthrough",
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
                "-crf",
                "0",
                "-movflags",
                "+faststart",
                target,
            ],
            timeout=7200,
        )
        cover = f"drawbox=x={x}:y={y}:w={w}:h={h}:color=black:t=fill:enable='gte(t,{start})*lt(t,{end})'"
        checks = {
            "outside_equal": digest(src, cover) == digest(target, cover),
            "audio_equal": digest(src) == digest(target)
            if v["audio"]
            else not media.probe(target)["audio"],
            "duration_equal": abs(v["duration"] - media.probe(target)["duration"])
            < 0.01,
            "changed": digest(src, "null") != digest(target, "null"),
        }
        report = dict(
            job=d,
            source_sha256=media.sha256(src),
            patch_sha256=media.sha256(generated),
            generated_here=patch is None,
            sha256=media.sha256(target),
            checks=checks,
            visual_review="pending",
            published=False,
        )
        pipeline.save(out / "edit.json", report)
        if not all(checks.values()):
            raise ValueError("Edit failed preservation or change checks. See edit.json")
        return target


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("job", type=Path)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument(
        "--patch",
        type=Path,
        help="Fit an existing generated clip instead of running inference",
    )
    a = p.parse_args()
    print(run(a.job, a.out, a.patch))
