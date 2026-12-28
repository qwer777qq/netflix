"""Generate local takes and shortlist by motion constraints. Does not select a final master."""

import argparse
from pathlib import Path

from . import benchmark
from .workflow import job_lock, local_video, pipeline


def run(path, out, takes=1, reference=None, render=local_video.run):
    if type(takes) != int or not 1 <= takes <= 6:
        raise ValueError("Choose one to six local takes")
    out = Path(out).resolve()
    d = local_video.validate(pipeline.read(path))
    prepared = local_video.prepare(path)
    for key in ("model_dir", "first", "last", "extend", "reference_video", "python"):
        d[key] = prepared[key]
    mode = d["direction"].get("mode", "natural")
    ref = benchmark.inspect(reference) if reference else None
    if ref and ref["sample_hz"] != 8:
        raise ValueError("Use comparison footage with at least 8 fps")
    signature = dict(
        job=d, takes=takes, reference_sha256=ref["sha256"] if ref else None
    )
    with job_lock.exclusive(out):
        config = out / "request.json"
        if config.exists() and pipeline.read(config) != signature:
            raise ValueError("Changed inputs, select a fresh folder")
        pipeline.save(config, signature)
        report = dict(takes=[], review="pending", published=False, shortlist=None)
        log = out / "audition.json"
        pipeline.save(log, report)
        for i in range(takes):
            job = {**d, "seed": (d["seed"] + i) % (2**32)}
            name = f"take-{i + 1:02d}"
            shot = out / (name + ".json")
            pipeline.save(shot, job)
            clip = render(shot, out / name)
            stats = benchmark.inspect(clip)
            flags = benchmark.review(stats, mode)
            gap = None
            if ref:
                diff = benchmark.compare(stats, ref)
                stats["candidate_minus_reference"] = diff
                # Compare the same features across takes, even when camera tracking fails.
                gap = round(abs(diff["changed_area"]) + abs(diff["still_share"]), 5)
            pipeline.save(out / name / "motion.json", stats)
            report["takes"].append(
                dict(
                    file=str(clip.relative_to(out).as_posix()),
                    sha256=stats["sha256"],
                    seed=job["seed"],
                    flags=flags,
                    motion_gap=gap,
                    summary=stats["summary"],
                )
            )
            pipeline.save(log, report)
        eligible = [row for row in report["takes"] if not row["flags"]]
        if eligible:
            report["shortlist"] = min(eligible, key=lambda t: t["motion_gap"] or 0)[
                "file"
            ]
        report["review"] = "human_review_required" if eligible else "revise_motion"
        pipeline.save(log, report)
        return report


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("job", type=Path)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--takes", type=int, default=1)
    p.add_argument("--reference", type=Path)
    args = p.parse_args()
    result = run(args.job, args.out, args.takes, args.reference)
    print(result["review"], result["shortlist"])
    if result["shortlist"] is None:
        raise SystemExit(2)
