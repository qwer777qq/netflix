"""One approved shot. Compare the existing articulation to local correction candidates."""

import argparse
from pathlib import Path

from . import lip_audit, lipsync
from .workflow import media, pipeline


def select(baseline, candidates):
    eligible = []
    for row in candidates:
        stats = row["sync"]
        tech = row["report"]
        if (
            not tech["decode"]
            or not tech["protected_master_match"]
            or ("portrait" in tech and not tech["portrait"]["passed"])
            or tech["after"]["motion_warning"]
            or stats["median_minus_min"] < 1
            or abs(stats["ms"]) > 40
            or stats.get("drift_intervals")
        ):
            continue
        if baseline:
            if abs(stats["ms"]) > abs(baseline["ms"]):
                continue
            if stats["distance_at_zero"] >= baseline["distance_at_zero"]:
                continue
            if stats["median_minus_min"] < baseline["median_minus_min"] * 0.65:
                continue
            old, new = tech["before"]["quiet_gap"], tech["after"]["quiet_gap"]
            if old is not None and new is not None and new > old + 0.02:
                continue
        eligible.append(row)
    if not eligible:
        return None
    return min(eligible, key=lambda r: r["sync"]["distance_at_zero"])["path"]


def run(args):
    if not args.consent:
        raise ValueError("Authorization required")
    import torch

    src = args.source.resolve(strict=True)
    out = args.out.resolve()
    if args.audio and not args.weights:
        raise ValueError("A new voice track needs --weights")
    info = media.probe(src)
    if info["fps"] != 25 or not 1.6 <= info["duration"] <= 30:
        raise ValueError("Choose 1.6–30 s at 25 fps")
    device = "cuda" if torch.cuda.is_available() else "cpu"
    net = lip_audit.load(args.module, args.syncnet, device)
    out.mkdir(parents=True, exist_ok=False)
    baseline = None
    jobs = []
    if not args.audio:
        track = out / "original.json"
        rows = lipsync.track(args.measure_python, src, track)
        baseline = lip_audit.analyze(net, device, src, track)
        shift = -baseline["best_audio_index_minus_frame"]
        if abs(shift) <= 4 and baseline["median_minus_min"] >= 1:
            jobs.append(
                (
                    "timing",
                    shift,
                    "neutral" if any(r["opening"] < 0.023 for r in rows) else "model",
                )
            )
    if args.weights:
        jobs.append(
            ("musetalk", args.model_shift, "model" if args.audio else args.rest)
        )
    candidates = []
    initial_count = len(jobs)
    for index, (engine, shift, rest) in enumerate(jobs):
        folder = out / (engine if index < initial_count else "musetalk_refined")
        final = lipsync.run(
            src,
            folder,
            args.weights,
            args.measure_python,
            True,
            args.audio,
            shift,
            2,
            rest,
            engine,
        )
        audit = lip_audit.analyze(net, device, final, folder / "output.json")
        report = pipeline.read(folder / "report.json")
        if report["sha256"] != audit["sha256"]:
            raise ValueError("Candidate changed")
        # A positive offset means matching audio occurs later. Sample earlier
        # speech features to delay the lips. Never retime the head, hands or voice.
        if (index < initial_count and getattr(args, "refine_offset", False)
                and engine == "musetalk" and audit["median_minus_min"] >= 1
                and 0 < abs(audit["ms"]) <= 120):
            corrected = shift - audit["best_audio_index_minus_frame"]
            if abs(corrected) <= 4:
                jobs.append((engine, corrected, rest))
        candidates.append(
            {"path": final.relative_to(out).as_posix(), "report": report, "sync": audit}
        )
    decision = select(baseline, candidates)
    pipeline.save(
        out / "selection.json",
        {
            "baseline": baseline,
            "candidates": candidates,
            "recommendation": decision,
            "review": "human_review_required" if decision else "no_clear_improvement",
            "voice_change": bool(args.audio),
            "published": False,
        },
    )
    return decision


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("source", type=Path)
    cli.add_argument("--audio", type=Path)
    cli.add_argument("--module", type=Path, required=True)
    cli.add_argument("--syncnet", type=Path, required=True)
    cli.add_argument("--weights", type=Path)
    cli.add_argument("--rest", choices=("neutral", "model"), default="model")
    cli.add_argument("--model-shift", type=int, default=0)
    cli.add_argument("--refine-offset", action="store_true", help="Try one measured local correction")
    cli.add_argument("--measure-python", type=Path, required=True)
    cli.add_argument("--out", type=Path, required=True)
    cli.add_argument("--consent", action="store_true", required=True)
    decision = run(cli.parse_args())
    if not decision:
        print("No clear improvement. Check selection.json")
        raise SystemExit(2)
    print("Review:", decision)
