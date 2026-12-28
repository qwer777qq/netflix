"""Optional independent SyncNet evaluation. Same valid window at all offsets, no padding."""

import argparse
import hashlib
import importlib.util
import tempfile
from pathlib import Path

import cv2
import numpy as np

from .lipsync import boxes, pcm
from .workflow import media, pipeline

MODEL_SHA = "961e8696f888fce4f3f3a6c3d5b3267cf5b343100b238e79b2659bff2c605442"
MODULE_SHA = "41b85aed0006546cb2d6dc9180c5bc3dac737ab80eff643022e397a349c30c22"


def compare(visual, audio, limit=12):
    n = min(len(visual), len(audio))
    if n < 2 * limit + 10:
        raise ValueError("Need a longer test utterance")
    cuts = visual[limit : n - limit]
    scores = [
        float(np.linalg.norm(cuts - audio[limit + i : n - limit + i], axis=1).mean())
        for i in range(-limit, limit + 1)
    ]
    if not np.all(np.isfinite(scores)):
        raise ValueError("Invalid features")
    best = int(np.argmin(scores)) - limit
    return {
        "best_audio_index_minus_frame": best,
        "ms": 40 * best,
        "distance_at_zero": scores[limit],
        "distance_at_best": min(scores),
        "median_minus_min": float(np.median(scores) - min(scores)),
        "windows": len(cuts),
        "distances": scores,
        "review": "manual_required",
    }


def load(path, weights, device):
    import torch

    source = path.read_bytes().replace(b"\r\n", b"\n")
    if (
        hashlib.sha256(source).hexdigest() != MODULE_SHA
        or media.sha256(weights) != MODEL_SHA
    ):
        raise ValueError("Unrecognized SyncNet files")
    # Isolate the verified source from any adjacent bytecode.
    with tempfile.TemporaryDirectory() as root:
        entry = Path(root) / "SyncNetModel.py"
        entry.write_bytes(source)
        spec = importlib.util.spec_from_file_location("SyncNetModel", entry)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        net = module.S()
    net.load_state_dict(torch.load(weights, map_location="cpu", weights_only=True))
    return net.eval().to(device)


def analyze(net, device, file, track):
    import python_speech_features as psf
    import torch

    rows = pipeline.read(track)
    if rows["sha256"] != media.sha256(file) or media.probe(file)["fps"] != 25:
        raise ValueError("Track is for a different clip or fps")
    crops = []
    cap = cv2.VideoCapture(str(file))
    try:
        for x, y, u, v in boxes(rows["frames"]):
            ok, img = cap.read()
            if not ok:
                raise ValueError("Frame count mismatch")
            half = max(v - y, u - x) * 0.5
            width = round(2.8 * half)
            square = cv2.getRectSubPix(
                img, (width, width), ((x + u) * 0.5, (y + v) * 0.5 + 0.4 * half)
            )
            crops.append(cv2.resize(square, (224, 224)))
    finally:
        cap.release()
    wave = np.clip(pcm(file) * 32768, -32768, 32767).astype(np.int16)
    coef = psf.mfcc(wave, 16000).T.astype("float32")
    n = min(len(crops) - 5, (coef.shape[1] - 20) // 4 + 1)
    if n < 34:
        raise ValueError("Need at least 40 frames")
    va, aa = [], []
    with torch.inference_mode():
        for j in range(0, n, 12):
            steps = range(j, min(n, j + 12))
            im = np.stack([crops[i : i + 5] for i in steps]).transpose(0, 4, 1, 2, 3)
            sound = np.stack([coef[:, i * 4 : i * 4 + 20] for i in steps])[:, None]
            va.append(
                net.forward_lip(torch.from_numpy(im).to(device).float()).cpu().numpy()
            )
            aa.append(net.forward_aud(torch.from_numpy(sound).to(device)).cpu().numpy())
    visual, audio = np.concatenate(va), np.concatenate(aa)
    # Reuse extracted features; a full-take average can hide drift or a bad splice.
    span = min(len(visual), 75)
    last = len(visual) - span
    windows = []
    for start in sorted(set(range(0, last + 1, 25)) | {last}):
        end = start + span
        part = compare(visual[start:end], audio[start:end])
        windows.append(dict(start_s=start / 25, end_s=end / 25,
                            ms=part["ms"], confidence=part["median_minus_min"]))
    return dict(
        sha256=rows["sha256"], segments=windows,
        drift_intervals=[w for w in windows if w["confidence"] >= 1 and abs(w["ms"]) > 40],
        uncertain_intervals=[w for w in windows if w["confidence"] < 1],
        **compare(visual, audio)
    )


if __name__ == "__main__":
    import torch

    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--module", type=Path, required=True)
    cli.add_argument("--weights", type=Path, required=True)
    cli.add_argument(
        "--pair",
        type=Path,
        action="append",
        nargs=2,
        required=True,
        metavar=("VIDEO", "TRACK"),
    )
    cli.add_argument("--out", type=Path, required=True)
    args = cli.parse_args()
    if args.out.exists():
        cli.error("Choose a new audit report path")
    device = "cuda" if torch.cuda.is_available() else "cpu"
    net = load(args.module, args.weights, device)
    rows = []
    for file, track in args.pair:
        result = analyze(net, device, file, track)
        print(
            file.name,
            {
                k: round(result[k], 3)
                for k in (
                    "ms",
                    "distance_at_zero",
                    "distance_at_best",
                    "median_minus_min",
                )
            },
        )
        rows.append(result)
    pipeline.save(args.out, rows)
