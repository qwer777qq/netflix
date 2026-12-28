"""Local voice-driven mouth refinement for a single approved presenter shot."""

import argparse
import hashlib
import math
import os
import subprocess
from pathlib import Path

import cv2
import numpy as np

from .download_musetalk import check
from . import portrait_guard
from .workflow import media, pipeline


def pcm(file):
    raw = media.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-i",
            file,
            "-map",
            "0:a:0",
            "-ac",
            "1",
            "-ar",
            "16000",
            "-f",
            "f32le",
            "-",
        ],
        binary=True,
    )
    return np.frombuffer(raw, dtype="<f4").copy()


def audio_windows(length, shift=0):
    # 50 Hz speech features, 25 fps picture. Clamp context outside this shot to silence.
    return np.arange(length)[:, None] * 2 + np.arange(-4, 6)[None, :] + 2 * shift


def features(torch, weights, audio, frames, device, shift):
    from transformers import WhisperFeatureExtractor, WhisperModel

    root = str(weights / "speech")
    mel = WhisperFeatureExtractor.from_pretrained(root, local_files_only=True)(
        audio, sampling_rate=16000, return_tensors="pt"
    ).input_features
    encoder = (
        WhisperModel.from_pretrained(root, local_files_only=True, use_safetensors=True)
        .encoder.eval()
        .to(device)
    )
    hidden = torch.stack(
        encoder(mel.to(device), output_hidden_states=True).hidden_states, dim=2
    )[0]
    n = min(hidden.shape[0], len(audio) // 320)
    index = audio_windows(frames, shift)
    seq = hidden[np.clip(index, 0, n - 1)].clone()
    seq[(index < 0) | (index >= n)] = 0
    seq = seq.reshape(frames, -1, 384)
    angles = torch.arange(seq.shape[1], device=device)[:, None] * torch.exp(
        torch.arange(0, 384, 2, device=device) * (-math.log(10000) / 384)
    )
    seq[:, :, 0::2] += angles.sin()
    seq[:, :, 1::2] += angles.cos()
    return seq


def pause_weights(audio, count):
    # Keep plosives, inhalations and other brief closures under model control.
    energy = np.array(
        [np.sqrt(np.mean(audio[i * 640 : (i + 1) * 640] ** 2)) for i in range(count)]
    )
    low = energy < max(0.002, float(np.percentile(energy, 95)) * 0.04)
    edges = np.flatnonzero(np.diff(np.r_[0, low, 0]))
    weight = np.zeros(count)
    for a, b in edges.reshape(-1, 2):
        if b - a >= 5:
            weight[a:b] = np.minimum(
                1, np.minimum(np.arange(1, b - a + 1), np.arange(b - a, 0, -1)) / 3
            )
    return weight


def neutral_indices(rows):
    # Choose the closest real closed-mouth pose for this speaker only.
    candidates = [i for i, r in enumerate(rows) if r["opening"] < 0.023]
    if not candidates:
        raise ValueError("No neutral closure in this shot. Use --rest model")

    def features(r):
        l, t, x, y = r["box"]
        cx, cy = r["center"]
        return [(cx - l) / (x - l), (cy - t) / (y - t), r["span"] / (x - l)]

    v = np.array([features(r) for r in rows])
    return [
        min(
            candidates, key=lambda j: np.linalg.norm(v[j] - v[i]) + 0.00035 * abs(j - i)
        )
        for i in range(len(rows))
    ]


def predict(weights, crops, audio, shift, batch, rest, neutral):
    os.environ.update(
        HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1"
    )
    import torch
    from diffusers import AutoencoderKL, UNet2DConditionModel

    device = "cuda" if torch.cuda.is_available() else "cpu"
    dtype = torch.float16 if device == "cuda" else torch.float32
    print("MuseTalk 1.5", device, len(crops), "frames", flush=True)
    with torch.inference_mode():
        speech = features(torch, weights, audio, len(crops), device, shift).to(dtype)
        vae = (
            AutoencoderKL.from_pretrained(
                str(weights / "vae"), local_files_only=True, use_safetensors=True
            )
            .eval()
            .to(device)
        )
        root = weights / "lip/musetalkV15"
        config = pipeline.read(root / "musetalk.json")
        model = UNet2DConditionModel.from_config(config)
        state = torch.load(
            root / "unet.pth", map_location="cpu", weights_only=True, mmap=True
        )
        model.load_state_dict(state, strict=True)
        del state
        model.eval().to(dtype=dtype, device=device)
        factor = vae.config.scaling_factor
        for i in range(0, len(crops), batch):
            raw = np.stack(crops[i : i + batch])
            ref = raw.copy()
            for k in range(len(raw)):
                if rest[i + k] > 0:
                    ref[k] = crops[neutral[i + k]]
            face = (
                torch.from_numpy(raw).permute(0, 3, 1, 2).to(device).float() / 127.5
                - 1.0
            )
            ref = (
                torch.from_numpy(ref).permute(0, 3, 1, 2).to(device).float() / 127.5
                - 1.0
            )
            hidden = face.clone()
            hidden[:, :, 128:, :] = -1
            # Posterior means avoid random grain between adjacent video frames.
            z = vae.encode(torch.cat((hidden, ref))).latent_dist.mode() * factor
            condition = torch.cat(z.chunk(2), dim=1).to(dtype)
            prediction = model(
                condition, 0, encoder_hidden_states=speech[i : i + batch]
            ).sample
            rgb = vae.decode(prediction.float() / factor).sample
            if not torch.isfinite(rgb).all():
                raise ValueError("Non-finite mouth prediction")
            yield from (
                ((rgb.permute(0, 2, 3, 1) + 1) * 127.5)
                .round()
                .clamp(0, 255)
                .byte()
                .cpu()
                .numpy()
            )


def boxes(rows):
    data = np.array([r["box"] for r in rows])
    return np.rint(
        np.stack(
            [
                np.convolve(
                    np.pad(x, 2, mode="edge"),
                    [1 / 16, 4 / 16, 6 / 16, 4 / 16, 1 / 16],
                    mode="valid",
                )
                for x in data.T
            ],
            axis=1,
        )
    ).astype(int)


def square_boxes(rows, width, height):
    # A fixed square sampling grid avoids resizing the face differently on
    # each axis when the jaw moves. This crop never becomes the output frame.
    tracked = boxes(rows)
    sizes = tracked[:, 2:] - tracked[:, :2]
    side = min(width, height, int(np.ceil(np.percentile(sizes.max(axis=1), 95) * 1.04)))
    origins = np.rint((tracked[:, :2] + tracked[:, 2:] - side) / 2).astype(int)
    origins = np.clip(origins, 0, [width-side, height-side])
    return np.column_stack((origins, origins + side))


def register(crop, src, src_box, dst, dst_box):
    """Align a real nearby mouth in model coordinates before a timing shift."""
    def points(row, box):
        return (np.asarray(row["corners"]) - box[:2]) * (256 / (box[2] - box[0]))

    a, b = points(src, src_box), points(dst, dst_box)
    p, q = a[1]-a[0], b[1]-b[0]
    denom = max(float(p @ p), 1e-6)
    c = float(p @ q) / denom
    s = float(p[0]*q[1] - p[1]*q[0]) / denom
    if not .75 <= np.hypot(c, s) <= 1.33 or abs(np.arctan2(s, c)) > .25:
        return None
    rot = np.array([[c, -s], [s, c]])
    warp = np.column_stack((rot, b.mean(axis=0) - rot @ a.mean(axis=0)))
    return cv2.warpAffine(crop, warp, (256, 256), flags=cv2.INTER_CUBIC,
                          borderMode=cv2.BORDER_REFLECT_101)


def blend(frame, candidate, row, box, color_state=None):
    x, y, u, v = box
    old = frame[y:v, x:u]
    mask = portrait_guard.lip_mask(row, box)
    alpha = mask[:, :, None]
    new = cv2.resize(
        candidate[:, :, ::-1], (u - x, v - y), interpolation=cv2.INTER_CUBIC
    )
    border = (mask > 0) & (mask < .65)
    if not border.any():
        raise ValueError("No blending border")
    bias = np.clip(np.median(old[border].astype(float) - new[border], axis=0), -20, 20)
    # Smooth only the seam colour. Blending successive mouths smears consonants.
    if color_state is not None:
        previous = color_state.get("bias")
        if previous is not None and np.max(np.abs(previous - bias)) < 12:
            bias = previous * 0.65 + bias * 0.35
        color_state["bias"] = bias
    old[:] = np.clip(np.rint(old * (1 - alpha) + (new + bias) * alpha), 0, 255).astype(
        np.uint8
    )
    return frame


def digest(h, frame, row, box=None):
    # Use identical source geometry for both sides of the lossless comparison.
    if box is None:
        box = (0, 0, frame.shape[1], frame.shape[0])
    x, y, u, v = box
    sample = frame.copy()
    region = sample[y:v, x:u]
    region[portrait_guard.lip_mask(row, box) > 0] = 0
    h.update(sample.tobytes())


def score(rows, audio):
    curve = np.array([r["opening"] for r in rows])
    energy = np.array(
        [
            np.sqrt(np.mean(np.square(audio[i * 640 : (i + 1) * 640])))
            for i in range(len(rows))
        ]
    )
    if not np.isfinite(energy).all() or float(energy.max()) < 0.001:
        raise ValueError("Silent or truncated audio")
    quiet = energy < max(0.002, float(np.percentile(energy, 95)) * 0.05)
    sustained = quiet & np.r_[False, quiet[:-1]] & np.r_[quiet[1:], False]

    def median(mask):
        return round(float(np.median(curve[mask])), 4) if mask.any() else None

    return {
        "quiet_frames": int(sustained.sum()),
        "quiet_gap": median(sustained),
        "voiced_gap": median(~quiet),
        "opening_range": round(float(np.ptp(curve)), 4),
        "motion_warning": bool(np.ptp(curve) < 0.025),
        "unit": "inner lip gap / mouth width",
    }


def track(exe, src, dest):
    subprocess.run(
        [str(exe), "-m", "video.lip_tracks", str(src), str(dest)],
        check=True,
        timeout=600,
    )
    data = pipeline.read(dest)
    if media.sha256(src) != data["sha256"]:
        raise RuntimeError("Source changed during tracking")
    return data["frames"]


def audio_packets(path):
    return media.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-i",
            path,
            "-map",
            "0:a:0",
            "-c:a",
            "copy",
            "-f",
            "hash",
            "-hash",
            "sha256",
            "-",
        ]
    ).strip()


def retime(crops, shift):
    for i in range(len(crops)):
        yield crops[max(0, min(i + shift, len(crops) - 1))]


def run(
    src,
    out,
    weights,
    measure_python,
    consent=False,
    audio_file=None,
    shift=0,
    batch=2,
    rest_mode="model",
    engine="musetalk",
):
    if consent is not True:
        raise ValueError("Confirm authorization for the picture and voice")
    if not -4 <= shift <= 4 or not 1 <= batch <= 8:
        raise ValueError("Expected shift within four frames and batch 1..8")
    if engine not in ("musetalk", "timing") or rest_mode not in ("model", "neutral"):
        raise ValueError("Unknown lip or rest mode")
    if engine == "timing" and audio_file is not None:
        raise ValueError("Timing refinement only supports the original dialogue")
    if engine == "musetalk" and weights is None:
        raise ValueError("MuseTalk needs verified local weights")
    src = Path(src).resolve(strict=True)
    audio_file = Path(audio_file or src).resolve(strict=True)
    info = media.probe(src)
    if (
        info["fps"] != 25
        or not 0.4 <= info["duration"] <= 30
        or max(info["width"], info["height"]) > 2160
    ):
        raise ValueError(
            "Use one 25 fps presenter shot, 0.4–30 s and at most 2160 pixels per side"
        )
    if info["width"] % 2 or info["height"] % 2:
        raise ValueError("Use even frame dimensions")
    probe = media.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "a:0",
            "-show_entries",
            "stream=duration,codec_name,start_time",
            "-of",
            "json",
            audio_file,
        ]
    )
    import json

    streams = json.loads(probe)["streams"]
    if (
        not streams
        or abs(float(streams[0]["duration"]) - info["duration"]) > 0.045
        or abs(float(streams[0].get("start_time", 0))) > 0.02
    ):
        raise ValueError("Use matching audio aligned at zero")
    times = media.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_frames",
            "-show_entries",
            "frame=best_effort_timestamp_time",
            "-of",
            "json",
            src,
        ]
    )
    dates = json.loads(times)["frames"]
    if not dates or any(
        abs(float(r["best_effort_timestamp_time"]) - i / 25) > 0.001
        for i, r in enumerate(dates)
    ):
        raise ValueError("Expected constant 25 fps from zero")
    if engine == "musetalk":
        check(weights)
    out.mkdir(exist_ok=False, parents=True)
    rows = track(measure_python, src, out / "input.json")
    audio = pcm(audio_file)
    if len(rows) != len(dates) or abs(len(audio) - 640 * len(rows)) >= 640:
        raise ValueError("Check frame count and audio length")
    before = score(rows, audio)
    rest = (
        pause_weights(audio, len(rows))
        if rest_mode == "neutral"
        else np.zeros(len(rows))
    )
    neutral = neutral_indices(rows) if rest.any() else list(range(len(rows)))
    coords = square_boxes(rows, info["width"], info["height"])
    cap = cv2.VideoCapture(str(src))
    crops = []
    protected = hashlib.sha256()
    try:
        for box, row in zip(coords, rows):
            ok, frame = cap.read()
            if not ok:
                raise RuntimeError("Missing input frame")
            digest(protected, frame, row, box)
            x, y, u, v = box
            crops.append(
                cv2.resize(
                    frame[y:v, x:u, ::-1], (256, 256), interpolation=cv2.INTER_LANCZOS4
                )
            )
    finally:
        cap.release()
    master = out / "master.mp4"
    exact = streams[0]["codec_name"] == "aac"
    audio_args = ["-c:a", "copy"] if exact else ["-c:a", "aac", "-b:a", "192k"]
    dest = subprocess.Popen(
        [
            "ffmpeg",
            "-v",
            "error",
            "-xerror",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "bgr24",
            "-s",
            f"{info['width']}x{info['height']}",
            "-framerate",
            "25",
            "-i",
            "-",
            "-i",
            str(audio_file),
            "-map",
            "0:v",
            "-map",
            "1:a:0",
            "-map_metadata",
            "-1",
            "-c:v",
            "libx264rgb",
            "-preset",
            "veryfast",
            "-crf",
            "0",
            *audio_args,
            str(master),
        ],
        stdin=subprocess.PIPE,
    )
    cap = cv2.VideoCapture(str(src))
    try:
        predictions = (
            predict(weights, crops, audio, shift, batch, rest, neutral)
            if engine == "musetalk"
            else retime(crops, shift)
        )
        color_state = {}
        for i, new in enumerate(predictions):
            ok, frame = cap.read()
            if not ok:
                raise ValueError("Unexpected end of input")
            if engine == "timing":
                j = min(len(rows)-1, max(0, i+shift))
                new = register(new, rows[j], coords[j], rows[i], coords[i]) if i != j else None
            if rest[i] > 0:
                j = neutral[i]
                closed = register(crops[j], rows[j], coords[j], rows[i], coords[i])
                if closed is not None:
                    new = cv2.addWeighted(crops[i] if new is None else new,
                                          1-rest[i], closed, rest[i], 0)
            if new is not None:
                blend(frame, new, rows[i], coords[i], color_state)
            dest.stdin.write(frame.tobytes())
    finally:
        cap.release()
        dest.stdin.close()
        dest.wait()
    if dest.returncode:
        raise RuntimeError("Failed to mux presenter")
    cap = cv2.VideoCapture(str(master))
    actual = hashlib.sha256()
    try:
        for row, box in zip(rows, coords):
            ok, frame = cap.read()
            if not ok:
                raise RuntimeError("Missing output frame")
            digest(actual, frame, row, box)
    finally:
        cap.release()
    if actual.digest() != protected.digest():
        raise ValueError("Protected region changed")
    result = out / "synced.mp4"
    media.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-xerror",
            "-i",
            master,
            "-c:v",
            "libx264",
            "-preset",
            "fast",
            "-crf",
            "14",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "copy",
            "-movflags",
            "+faststart",
            result,
        ]
    )
    media.run(["ffmpeg", "-v", "error", "-xerror", "-i", result, "-f", "null", "-"])
    after = track(measure_python, result, out / "output.json")
    if len(after) != len(rows) or (
        exact and audio_packets(audio_file) != audio_packets(result)
    ):
        raise ValueError("Output media mismatch")
    report = {
        "engine": "MuseTalk 1.5" if engine == "musetalk" else "source timing",
        "source_sha256": media.sha256(src),
        "voice_sha256": media.sha256(audio_file),
        "sha256": media.sha256(result),
        "master_sha256": media.sha256(master),
        "shift_frames": shift,
        "fps": 25,
        "frames": len(rows),
        "protected_master_match": True,
        "protection": "outside_tracked_lip_mask",
        "portrait": portrait_guard.compare(rows, after),
        "decode": True,
        "pause_mode": rest_mode,
        "neutral_frames": int(np.count_nonzero(rest)),
        "audio_packets_preserved": exact,
        "before": before,
        "after": score(after, audio),
        "phoneme_review": "pending",
        "human_review": "pending",
        "higgsfield_calls": 0,
    }
    pipeline.save(out / "report.json", report)
    return result


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("source", type=Path)
    cli.add_argument("--audio", type=Path)
    cli.add_argument("--weights", type=Path)
    cli.add_argument("--engine", choices=("musetalk", "timing"), default="musetalk")
    cli.add_argument("--measure-python", type=Path, required=True)
    cli.add_argument("--out", type=Path, required=True)
    cli.add_argument("--shift", type=int, default=0)
    cli.add_argument("--batch", type=int, default=2)
    cli.add_argument("--rest", choices=("model", "neutral"), default="model")
    cli.add_argument("--consent", action="store_true", required=True)
    a = cli.parse_args()
    print(
        run(
            a.source,
            a.out,
            a.weights,
            a.measure_python,
            a.consent,
            a.audio,
            a.shift,
            a.batch,
            a.rest,
            a.engine,
        )
    )
