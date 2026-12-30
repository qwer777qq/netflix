"""Fail closed on uncertain lip timing. Work on private analysis copies only."""
import os
import math
from pathlib import Path
import subprocess
import tempfile

from . import media, pipeline


def config():
    paths = {}
    for key in ("FACE_PYTHON", "SYNC_PYTHON", "SYNC_ROOT"):
        name = "NETFLIX_" + key
        if not os.getenv(name):
            raise ValueError("Provision the local analysis worker: " + name)
        paths[key] = Path(os.environ[name]).resolve()
    root = paths["SYNC_ROOT"]
    paths.update(module=root/"syncnet"/"SyncNetModel.py", weights=root/"syncnet_v2.model")
    if not all(p.is_file() for k, p in paths.items() if k != "SYNC_ROOT"):
        raise ValueError("Incomplete local lip analysis installation")
    return paths


def _run(cmd):
    env = dict(os.environ, CUDA_VISIBLE_DEVICES="-1", OMP_NUM_THREADS="4")
    res = subprocess.run([str(x) for x in cmd], capture_output=True, timeout=600, env=env,
                         cwd=Path(__file__).resolve().parents[2])
    if res.returncode:
        raise ValueError("Lip analysis failed: " + res.stderr.decode("utf8", "replace")[-350:])


def measure(path, windows):
    """The 25fps proxy is for SyncNet only. Never route these pixels into the movie."""
    cfg = config()
    results = []
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        report = folder/"scores.json"
        command = [cfg["SYNC_PYTHON"], "-m", "video.lip_audit", "--module", cfg["module"],
                   "--weights", cfg["weights"], "--out", report]
        for i, (start, end) in enumerate(windows):
            clip, track = folder/f"{i}.mkv", folder/f"{i}.json"
            media.run(["ffmpeg", "-v", "error", "-xerror", "-ss", start, "-i", path,
                       "-t", end-start, "-map", "0:v:0", "-map", "0:a:0", "-vf",
                       "fps=25,scale=1280:1280:force_original_aspect_ratio=decrease:"
                       "force_divisible_by=2:flags=area", "-ar", 16000, "-ac", 1,
                       "-c:a", "pcm_s16le", "-c:v", "libx264", "-crf", 11, clip])
            _run([cfg["FACE_PYTHON"], "-m", "video.lip_tracks", clip, track, "--performance"])
            tracks = pipeline.read(track)
            rows = tracks["frames"]
            openness = [r["opening"] for r in rows]
            results.append(dict(start=start, end=end, face_frames=len(rows), portrait=tracks["portrait"],
                                hand_frames=sum(r["hands"] > 0 for r in rows),
                                obscured=sum(r["mouth_covered"] for r in rows),
                                lip_range=round(max(openness)-min(openness), 4)))
            command.extend(["--pair", clip, track])
        _run(command)
        scores = pipeline.read(report)
        if len(scores) != len(results):
            raise ValueError("Missing speech window")
        for row, score in zip(results, scores):
            row.update(lag_ms=score["ms"], confidence=round(score["median_minus_min"], 3),
                       segments=score["segments"])
    return results


def correction(results, *, final=False):
    """Never average opposing offsets, warp the mouth or stretch a sentence."""
    offsets = set()
    if not results:
        raise ValueError("No visible speech to measure")
    for r in results:
        if (r["face_frames"] < 40 or not .035 <= r["lip_range"] <= 2 or r["obscured"]
                or not r["segments"] or not math.isfinite(r["confidence"]) or r["confidence"] < 1):
            raise ValueError("Inconclusive lip measurement or covered mouth")
        offsets.add(r["lag_ms"])
        for part in r["segments"]:
            if not math.isfinite(part["confidence"]) or part["confidence"] < 1:
                raise ValueError("Uncertain speech segment")
            offsets.add(part["ms"])
    if len(offsets) != 1:
        raise ValueError("Inconsistent lip offsets. Split and inspect the take")
    lag = offsets.pop()
    if lag not in (-80,-40,0,40,80) or (final and lag != 0):
        raise ValueError("Unresolved mouth/voice offset")
    return -lag if lag else 0


def geometry(before, after):
    """Gate on measured head and eye changes. A stable result still needs visual review."""
    if not before or len(before) != len(after):
        raise ValueError("Incomplete visual checks")
    results = []
    for src, dst in zip(before, after):
        a, b = src["portrait"], dst["portrait"]
        head = b["head_median_px"] / max(.01, a["head_median_px"])
        detail = b["detail_median"] / max(.01, a["detail_median"])
        results.append(dict(head_ratio=round(head,4), detail_ratio=round(detail,4),
                            passed=(.96 <= head <= 1.04 and detail >= .85
                                    and src["face_frames"] == dst["face_frames"]
                                    and not any(p[k] for p in (a,b) for k in
                                                ("head_jump","proportion_jump","soft_runs")))))
    return results


def compare_picture(src, final, count, landscape, insert=None):
    """Check the central camera area on every frame, excluding title-safe margins."""
    import numpy as np
    w, h = (160,90) if landscape else (90,160)
    def pixels(path, size=count):
        data = media.run(["ffmpeg","-v","error","-xerror","-i",path,"-an",
                          "-vf",f"scale={w}:{h}:flags=area,format=gray","-fps_mode","passthrough",
                          "-f","rawvideo","-"], binary=True, timeout=1800)
        if len(data) != size*w*h:
            raise ValueError("Missing camera frames in visual comparison")
        return np.frombuffer(data, dtype=np.uint8).reshape(size,h,w)[:,h//10:-h//6,:]
    a, b = pixels(src), pixels(final)
    if insert:
        path, indices = insert
        a = a.copy()
        a[indices] = pixels(path, len(indices))
    worst, changed = 0., 0
    for i in range(count):
        delta = np.abs(a[i].astype(np.int16)-b[i])
        worst = max(worst, float(delta.mean()))
        changed += int((delta>12).mean() > .006)
    return dict(frames=count, max_frame_mean_delta=round(worst,3), suspect_frames=changed,
                area="central 73% height at analysis resolution", passed=worst < 2 and not changed)
