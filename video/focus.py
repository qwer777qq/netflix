"""Timed lesson focus stage. Keep a real demonstration in the center and reveal cues on speech."""

import argparse
from functools import lru_cache
from pathlib import Path
import subprocess
import math

from PIL import Image, ImageDraw, ImageFont
import numpy as np

from .workflow import lecture, media, pipeline, spec


def template():
    return dict(
        video="demo.mp4",
        audio="narration.wav",
        font=None,
        brand="FIELD NOTES",
        label="01    /    TRAVEL",
        title=["Before you", "book"],
        source="Travel footage",
        duration=8,
        offset=0,
        evidence=None,
        cues=[[0.6, "Room type"], [2.5, "Guests"], [5, "Final price"]],
        captions=[
            [0, 3, "Start with the room."],
            [3, 8, "Check the full price for your dates."],
        ],
    )


def validate(job):
    spec.fields(job, template(), "focus")
    d = {**template(), **job}
    length = spec.number(d["duration"], "duration", 0.5, 120)
    spec.number(d["offset"], "offset", 0, 86400)
    if not isinstance(d["title"], list) or len(d["title"]) != 2:
        raise ValueError("Two title lines required")
    for s in [*d["title"], d["brand"], d["label"], d["source"]]:
        spec.text(s, "label")
    if not 1 <= len(d["cues"]) <= 4:
        raise ValueError("One to four cues")
    if d["evidence"] is not None:
        spec.fields(d["evidence"], ("file", "credit"), "evidence")
        for key in ("file", "credit"):
            spec.text(d["evidence"].get(key), key)
        if d["cues"][0][0] < 1.6:
            raise ValueError("Allow time for the evidence before revealing cues")
    previous = -1
    for start, text in d["cues"]:
        if spec.number(start, "cue", 0, length - 0.35) <= previous:
            raise ValueError("Cues must increase")
        previous = start
        spec.text(text, "cue text")
    previous = 0
    for start, end, text in d["captions"]:
        spec.number(start, "start", previous, length)
        previous = spec.number(end, "end", start + 0.01, length)
        spec.text(text, "caption")
    return d


def ease(t):
    x = min(1, max(0, t))
    return x * x * (3 - 2 * x)


def backdrop():
    y, x = np.ogrid[:1080, :1920]
    light = np.exp(-(((x - 870) / 740) ** 2) - ((y - 470) / 600) ** 2)
    grain = np.random.default_rng(42).normal(0, 1.2, light.shape)
    return Image.fromarray(
        np.clip(
            np.stack(
                [
                    base + light * gain + grain
                    for base, gain in ((6, 18), (13, 45), (22, 52))
                ],
                axis=2,
            ),
            0,
            255,
        ).astype("uint8")
    )


def run(path, out):
    path = Path(path).resolve()
    base = path.parent
    d = validate(pipeline.read(path))
    video, audio = [pipeline.local_file(base, d[k]) for k in ("video", "audio")]
    font = lecture.font_path(d, base)
    duration = d["duration"]
    info = media.probe(video)
    if info["duration"] + 1 / 30 < duration + d["offset"]:
        raise ValueError("Demo too short")
    out = Path(out).resolve()
    out.mkdir(parents=True, exist_ok=False)
    result = out / "focus.mp4"
    # Prepare the complete mirror without cropping any source controls.
    count = math.ceil(duration * 30)
    bg = backdrop()
    proof = None
    if d["evidence"]:
        with Image.open(pipeline.local_file(base, d["evidence"]["file"])) as source:
            proof = source.convert("RGBA")
        proof.thumbnail((528, 572), Image.Resampling.LANCZOS)
    gold = "#ffcf63"
    white = "#f4f8f9"
    gray = "#a1bac6"

    @lru_cache(maxsize=96)
    def face(size):
        return ImageFont.truetype(str(font), size)

    @lru_cache(maxsize=256)
    def label(text, size, limit, color):
        while size >= 22:
            f = face(size)
            x0, y0, x1, y1 = f.getbbox(text)
            if x1 - x0 <= limit:
                tile = Image.new("RGBA", (x1 - x0 + 4, y1 - y0 + 4))
                ImageDraw.Draw(tile).text((2 - x0, 2 - y0), text, font=f, fill=color)
                return tile
            size -= 2
        raise ValueError("Shorten this cue or title: " + text)

    def frame(t, mirror):
        im = bg.copy()
        pen = ImageDraw.Draw(im)

        def text(x, y, s, px, width, color=white, progress=1, center=False):
            tile = label(s, px, width, color)
            if center:
                x -= tile.width // 2
            if progress < 1:
                if progress <= 0:
                    return
                tile = tile.copy()
                tile.putalpha(tile.getchannel("A").point(lambda a: a * progress))
            im.paste(tile, (int(x), round(y + 20 * (1 - progress))), tile)

        pen.line((94, 108, 1826, 108), fill="#385159", width=2)
        pen.line((94, 108, 94 + round(1732 * t / duration), 108), fill=gold, width=3)
        text(94, 51, d["brand"], 28, 820)
        text(1450, 51, d["label"], 26, 370, gold)
        pen.rounded_rectangle(
            (728, 134, 1192, 940), radius=33, fill="#081015", outline="#758889", width=2
        )
        im.paste(mirror, (744, 153))
        text(97, 334, d["title"][0], 68, 570)
        text(97, 430, d["title"][1], 78, 570, gold, ease(t / 0.42))
        pen.rectangle((99, 573, 99 + round(73 * ease(t / 0.48)), 578), fill=gold)
        text(96, 611, d["source"], 27, 560, gray)
        if proof and t < d["cues"][0][0]:
            enter = ease((t - 0.25) / 0.55)
            opacity = enter * ease((d["cues"][0][0] - t) / 0.48)
            top = round(534 - proof.height / 2 + 34 * (1 - enter))
            text(1276, top - 70, d["evidence"]["credit"], 28, 540, gold, opacity)
            layer = proof.copy()
            layer.putalpha(layer.getchannel("A").point(lambda a: a * opacity))
            im.paste(layer, (1540 - proof.width // 2, top), layer)
        active = sum(t >= cue[0] for cue in d["cues"]) - 1
        for i, (start, content) in enumerate(d["cues"]):
            f = ease((t - start) / 0.32)
            top = 510 - 70 * (len(d["cues"]) - 1) + i * 140
            if f:
                on = i == active
                text(1260, top + 6, "%02d" % (i + 1), 32, 80, gold if on else gray, f)
                text(1340, top, content, 46, 470, white if on else gray, f)
                pen.line(
                    (1260, top + 82, 1260 + round(550 * f), top + 82),
                    fill=gold if on else "#48616b",
                    width=3 if on else 1,
                )
        for start, end, caption in d["captions"]:
            if start <= t < end:
                text(960, 978, caption, 44, 1680, center=True)
        return im

    read = [
        "ffmpeg",
        "-nostdin",
        "-v",
        "error",
        "-xerror",
        "-ss",
        str(d["offset"]),
        "-i",
        str(video),
        "-an",
        "-vf",
        "fps=30,scale=432:768:force_original_aspect_ratio=decrease,pad=432:768:(ow-iw)/2:(oh-ih)/2,format=rgb24",
        "-frames:v",
        str(count),
        "-f",
        "rawvideo",
        "-",
    ]
    write = [
        "ffmpeg",
        "-v",
        "error",
        "-xerror",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "-s",
        "1920x1080",
        "-r",
        "30",
        "-i",
        "-",
        "-i",
        str(audio),
        "-map",
        "0:v",
        "-map",
        "1:a:0",
        "-t",
        str(duration),
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        "16",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-b:a",
        "192k",
        "-movflags",
        "+faststart",
        str(result),
    ]
    with (
        subprocess.Popen(read, stdout=subprocess.PIPE) as src,
        subprocess.Popen(write, stdin=subprocess.PIPE) as dest,
    ):
        try:
            for i in range(count):
                mirror = Image.frombytes(
                    "RGB", (432, 768), src.stdout.read(432 * 768 * 3)
                )
                dest.stdin.write(frame(i / 30, mirror).tobytes())
        finally:
            src.stdout.close()
            dest.stdin.close()
        if src.wait() or dest.wait():
            raise RuntimeError("Focus render failed")
    info = media.probe(result)
    if (
        not info["audio"]
        or abs(info["duration"] - duration) > 0.05
        or abs((info["audio_duration"] or 0) - duration) > 0.1
    ):
        raise ValueError("Audio or picture length mismatch")
    media.run(["ffmpeg", "-v", "error", "-xerror", "-i", result, "-f", "null", "-"])
    pipeline.save(
        out / "focus.json",
        dict(
            sha256=media.sha256(result),
            media=info,
            job=d,
            source=media.sha256(video),
            voice=media.sha256(audio),
            evidence_sha256=media.sha256(
                pipeline.local_file(base, d["evidence"]["file"])
            )
            if proof
            else None,
            visual_review="pending",
            listening="pending",
        ),
    )
    return result


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("job", type=Path)
    p.add_argument("--out", type=Path, required=True)
    a = p.parse_args()
    print(run(a.job, a.out))
