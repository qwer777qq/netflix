"""Compare authorized local speaking takes; never infer quality from a model name."""
import argparse
from pathlib import Path
from .workflow import media, performance, performance_sync, pipeline


def inspect(path):
    path = path.resolve()
    job = pipeline.read(path)
    performance.validate(job)
    take = pipeline.local_file(path.parent, job["take"])
    info = media.probe(take)
    if not info["audio"] or job["visible_speech"][-1][1] > info["duration"]:
        raise ValueError("Select visible speech with recorded audio")
    report = dict(sha256=media.sha256(take), media=info, declared=job["origin"],
                  eligible=False, human_review="required", sync_grid_ms=40)
    try:
        windows = performance_sync.measure(take, job["visible_speech"])
        report["windows"] = windows
        performance_sync.correction(windows, final=True)
        if not all(w["hand_frames"] >= .25*w["face_frames"] for w in windows):
            raise ValueError("Too few frames with a hand")
        if any(w["portrait"][k] for w in windows for k in ("head_jump","proportion_jump","soft_runs")):
            raise ValueError("Face shape or detail needs review")
        report["eligible"] = True
    except ValueError as error:
        report["reason"] = str(error)
    return report


def compare(paths):
    if not 2 <= len(paths) <= 8:
        raise ValueError("Provide 2..8 independent job files")
    rows = [inspect(p) for p in paths]
    if len(set(row["sha256"] for row in rows)) != len(rows):
        raise ValueError("Duplicate movie supplied")
    return dict(takes=rows, passing=[i+1 for i,r in enumerate(rows) if r["eligible"]],
                scope="Marked face-visible speech only. Product accuracy and naturalness need review.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("jobs", nargs="+", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    options = parser.parse_args()
    if options.out.exists():
        parser.error("Choose an unused report filename")
    result = compare(options.jobs)
    pipeline.save(options.out, result)
    print("Eligible for visual review (1-based):", result["passing"])
