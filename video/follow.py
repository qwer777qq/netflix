"""Track an operator-marked subject on moving footage and generate a camera guide."""

import argparse
import math
import subprocess
from pathlib import Path

import cv2
import numpy as np

from . import benchmark
from .workflow import local_video, media, pipeline


def anchors(first, rect):
    x, y, w, h = rect
    height, width = first.shape
    if min(x, y) < 0 or min(w, h) < 12 or x + w > width or y + h > height:
        raise ValueError("Mark a textured region inside frame 0")
    mask = np.zeros_like(first)
    mask[y : y + h, x : x + w] = 255
    p = cv2.goodFeaturesToTrack(first, 110, 0.009, 4, mask=mask)
    if p is None or len(p) < 6:
        raise ValueError("Insufficient subject features")
    return p.reshape(-1, 2)


def locate(path, rect):
    cap = cv2.VideoCapture(str(path))
    try:
        ok, frame = cap.read()
        if not ok:
            raise ValueError("No picture")
        prev = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        start = points = anchors(prev, rect)
        initial = len(start)
        x, y, w, h = rect
        center = np.array([x + w / 2, y + h / 2, 1])
        curve = [center[:2]]
        sizes = [1.0]
        kept = [initial]
        while True:
            ok, frame = cap.read()
            if not ok:
                break
            cur = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            opts = {"winSize": (15, 15), "maxLevel": 2}
            moved, good, _ = cv2.calcOpticalFlowPyrLK(prev, cur, points, None, **opts)
            back, valid, _ = cv2.calcOpticalFlowPyrLK(cur, prev, moved, None, **opts)
            idx = (good.ravel() & valid.ravel()).astype(bool)
            idx &= np.linalg.norm(back - points, axis=1) < 1.5
            if idx.sum() < 4:
                raise ValueError(f"Subject lost at frame {len(curve)}")
            a, inliers = cv2.estimateAffinePartial2D(
                points[idx], moved[idx], method=cv2.RANSAC, ransacReprojThreshold=2.5
            )
            if a is None or not 0.84 <= np.linalg.norm(a[:, 0]) <= 1.18:
                raise ValueError(f"Tracking discontinuity at frame {len(curve)}")
            points, start = (
                moved[idx][inliers.ravel() > 0],
                start[idx][inliers.ravel() > 0],
            )
            if len(points) < max(4, initial * 0.25):
                raise ValueError(f"Too few original landmarks at frame {len(curve)}")
            pose, _ = cv2.estimateAffinePartial2D(start, points, method=cv2.LMEDS)
            if pose is None or not np.isfinite(pose).all():
                raise ValueError("Unstable subject pose")
            curve.append(pose @ center)
            sizes.append(float(np.linalg.norm(pose[:, 0])))
            kept.append(len(points))
            prev = cur
        return np.array(curve), np.array(sizes), kept, prev.shape[::-1]
    finally:
        cap.release()


def guide(source, rect, folder, crop=0.72, push=0.06):
    source = Path(source).resolve(strict=True)
    folder = Path(folder)
    if not 0.5 <= crop <= 1 or not 0 <= push <= 0.3:
        raise ValueError("Invalid overscan or push")
    info = media.probe(source)
    if info["duration"] > 11 or not 8 <= info["fps"] <= 60:
        raise ValueError("Use a short constant-rate shot at 8–60 fps")
    centers, sizes, kept, dims = locate(source, rect)
    n = len(centers)
    if n < 9:
        raise ValueError("Need 9+ frames")
    if np.max(np.linalg.norm(centers - centers[0], axis=1)) < 0.015 * math.hypot(*dims):
        raise ValueError("The subject must move in the source")
    # Smooth in time using symmetric weights, without cumulative drift.
    filt = np.array([1, 4, 6, 4, 1]) / 16
    smooth = np.stack(
        [np.convolve(np.pad(x, 2, "edge"), filt, "valid") for x in centers.T], axis=1
    )
    t = np.linspace(0, 1, n)
    view = crop * (1 - push * t * t * (3 - 2 * t))
    extent = view[:, None] * np.array(dims)
    anchor = np.clip(
        (centers.mean(axis=0) - np.array(dims) * 0.5) / np.array(dims) * 0.45 + 0.5,
        0.38,
        0.62,
    )
    offset = np.clip(smooth - anchor * extent, 0, np.array(dims) - extent)
    subject = (centers - offset) / extent
    radius = sizes[:, None] * np.array(rect[2:]) * 0.5 / extent
    if np.any(subject - radius < 0.01) or np.any(subject + radius > 0.99):
        raise ValueError("Subject outside crop, reduce push or increase crop")
    folder.mkdir(parents=True, exist_ok=False)
    file = folder / "guide.mp4"
    w, h = dims
    proc = subprocess.Popen(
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
            f"{w}x{h}",
            "-framerate",
            str(info["fps"]),
            "-i",
            "-",
            "-an",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-crf",
            "13",
            str(file),
        ],
        stdin=subprocess.PIPE,
    )
    cap = cv2.VideoCapture(str(source))
    try:
        for (x, y), s in zip(offset, view):
            ok, frame = cap.read()
            if not ok:
                raise RuntimeError("Truncated source")
            m = np.float64([[s, 0, x], [0, s, y]])
            img = cv2.warpAffine(
                frame,
                m,
                (w, h),
                flags=cv2.WARP_INVERSE_MAP | cv2.INTER_CUBIC,
                borderMode=cv2.BORDER_REPLICATE,
            )
            proc.stdin.write(img.tobytes())
    finally:
        cap.release()
        proc.stdin.close()
        proc.wait()
    if proc.returncode:
        raise RuntimeError("Guide encode error")
    motion = benchmark.inspect(file)
    report = {
        "source_sha256": media.sha256(source),
        "sha256": motion["sha256"],
        "rect": rect,
        "frames": n,
        "surviving_landmarks": kept,
        "centers": centers.tolist(),
        "offsets": offset.tolist(),
        "viewport": view.tolist(),
        "subject": subject.tolist(),
        "half_size": radius.tolist(),
        "motion": motion["summary"],
        "review": "pending",
        "source_audio": info["audio"],
        "guide_audio": False,
        "method": "digital pan on moving footage",
    }
    pipeline.save(folder / "track.json", report)
    return report


def inspect_subject(folder, candidate):
    folder = Path(folder)
    ref = folder / "guide.mp4"
    track = pipeline.read(folder / "track.json")
    if media.sha256(ref) != track["sha256"]:
        raise ValueError("Guide changed")
    m = benchmark.inspect(candidate)
    a, b = media.probe(ref), m["media"]
    if any(a[k] != b[k] for k in ("width", "height", "fps")):
        raise ValueError("Match guide dimensions and frame rate")
    caps = [cv2.VideoCapture(str(f)) for f in (ref, candidate)]
    scores = []
    try:
        for i in range(track["frames"]):
            frames = [c.read()[1] for c in caps]
            if any(f is None for f in frames):
                raise ValueError("Missing frame")
            center = np.array(track["subject"][i])
            pad = np.array(track["half_size"][i])
            W = np.array([a["width"], a["height"]])
            x, y = np.rint((center - pad) * W).astype(int)
            u, v = np.rint((center + pad) * W).astype(int)
            target = frames[0][y:v, x:u]
            margin = max(5, int(min(v - y, u - x) * 0.22))
            xx, yy = max(0, x - margin), max(0, y - margin)
            search = frames[1][yy : v + margin, xx : u + margin]
            corr = cv2.matchTemplate(search, target, cv2.TM_CCOEFF_NORMED)
            _, score, _, (px, py) = cv2.minMaxLoc(corr)
            region = search[py : py + v - y, px : px + u - x]
            color = cv2.absdiff(target, region).mean() / 255
            drift = math.hypot(xx + px - x, yy + py - y) / math.hypot(u - x, v - y)
            scores.append(
                {
                    "frame": i,
                    "similarity": round(score, 4),
                    "drift": round(drift, 4),
                    "color_error": round(float(color), 4),
                }
            )
        if any(c.read()[0] for c in caps):
            raise ValueError("Extra frame")
    finally:
        for c in caps:
            c.release()
    flags = benchmark.review(m, "tracking")
    bad = [
        s["frame"]
        for s in scores
        if s["similarity"] < 0.65 or s["drift"] > 0.14 or s["color_error"] > 0.15
    ]
    if bad:
        flags.append("subject_mismatch")
    return {
        "guide_sha256": track["sha256"],
        "candidate_sha256": m["sha256"],
        "frames": len(scores),
        "lowest_similarity": min(s["similarity"] for s in scores),
        "max_drift": max(s["drift"] for s in scores),
        "failed_frames": bad,
        "flags": flags,
        "guide_motion": track["motion"],
        "candidate_motion": m["summary"],
        "samples": scores,
        "review": "revise" if flags else "human_review_required",
    }


def render(path, folder, source, rect, crop=0.72, push=0.06, strength=0.62):
    folder = Path(folder).resolve()
    d = local_video.prepare(path)
    # Prepare resolves paths but also compiles text. Keep input text unexpanded.
    raw = pipeline.read(path)
    if any(d[k] for k in ("first", "last", "extend", "reference_video")):
        raise ValueError("The tracked source supplies the video condition")
    if not 0.01 <= strength <= 0.99:
        raise ValueError("Invalid reference strength")
    info = media.probe(source)
    if (info["width"], info["height"], info["fps"]) != (
        d["width"],
        d["height"],
        d["fps"],
    ):
        raise ValueError("Match source and job size and fps")
    track = guide(source, rect, folder, crop, push)
    if d["frames"] != track["frames"]:
        raise ValueError("Match frame count to job")
    job = folder / "job.json"
    raw.update(
        model_dir=d["model_dir"],
        python=d["python"],
        reference_video="guide.mp4",
        reference_strength=strength,
    )
    pipeline.save(job, raw)
    clip = local_video.run(job, folder / "render")
    result = inspect_subject(folder, clip)
    pipeline.save(folder / "review.json", result)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("job", type=Path)
    parser.add_argument("source", type=Path)
    parser.add_argument("--rect", nargs=4, type=int, required=True)
    parser.add_argument("--crop", type=float, default=0.72)
    parser.add_argument("--push", type=float, default=0.06)
    parser.add_argument("--strength", type=float, default=0.62)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    result = render(
        args.job, args.out, args.source, args.rect, args.crop, args.push, args.strength
    )
    print(result["review"], result["flags"])
    if result["flags"]:
        raise SystemExit(2)
