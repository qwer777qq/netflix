"""Optional direct BytePlus ModelArk connector. No dependency on broker services."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import time
import urllib.parse
import urllib.request

from .workflow import media, pipeline, job_lock, spec, providers, direction

BASE = "https://ark.ap-southeast.bytepluses.com/api/v3/contents/generations/tasks"
MODEL = "dreamina-seedance-2-6-261215"


def https(value):
    u = urllib.parse.urlsplit(spec.text(value, "asset URL"))
    if u.scheme != "https" or not u.hostname or u.username or u.password or u.fragment:
        raise ValueError("Use an HTTPS reference without embedded credentials")
    return value


def body(job):
    spec.fields(
        job,
        (
            "prompt",
            "duration",
            "resolution",
            "ratio",
            "first",
            "last",
            "images",
            "videos",
            "audio",
            "direction",
        ),
        "request",
    )
    duration = job.get("duration", 5)
    resolution = job.get("resolution", "720p")
    if (
        type(duration) != int
        or not 4 <= duration <= 15
        or resolution not in ("720p", "1080p", "4k")
    ):
        raise ValueError("Choose 4..15 seconds and 720p/1080p/4k")
    prompt, avoid = direction.compile_prompt(
        job.get("prompt"), job.get("direction", {})
    )
    content = [
        {"type": "text", "text": prompt + ((" Avoid " + avoid) if avoid else "")}
    ]

    def add(kind, role, url):
        field = kind + "_url"
        content.append({"type": field, field: {"url": https(url)}, "role": role})

    first = job.get("first")
    if first or job.get("last"):
        if not first or any(job.get(key) for key in ("images", "videos", "audio")):
            raise ValueError("Use first/last frames separately from references")
        add("image", "first_frame", first)
        if job.get("last"):
            add("image", "last_frame", job["last"])
    else:
        for key, kind, limit in (
            ("images", "image", 4),
            ("videos", "video", 1),
            ("audio", "audio", 1),
        ):
            refs = job.get(key, [])
            if not isinstance(refs, list) or len(refs) > limit:
                raise ValueError(
                    f"Expected a list with up to {limit} {kind} references"
                )
            for url in refs:
                add(kind, "reference_" + kind, url)
    adaptive = bool(first or job.get("videos"))
    ratio = job.get("ratio", "adaptive" if adaptive else "16:9")
    if ratio not in ("16:9", "9:16", "adaptive", "1:1") or (
        adaptive and ratio != "adaptive"
    ):
        raise ValueError(
            "Keyframes and video references require adaptive ratio in this adapter"
        )
    return dict(
        model=MODEL,
        content=content,
        duration=duration,
        resolution=resolution,
        ratio=ratio,
        generate_audio=False,
    )


def request(task=None, payload=None):
    key = os.environ.get("ARK_API_KEY")
    if not key:
        raise ValueError("Set ARK_API_KEY for direct ModelArk access")
    url = BASE if not task else BASE + "/" + task
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode() if payload else None,
        headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"},
    )
    with urllib.request.build_opener(providers.NoRedirect()).open(req, timeout=90) as r:
        return json.load(r)


def download(url, target):
    with urllib.request.build_opener(providers.NoRedirect()).open(
        https(url), timeout=180
    ) as r:
        with target.open("wb") as stream:
            shutil.copyfileobj(r, stream)


def run(job, out, *, allow_paid=False, transport=request, fetch=download, polls=120):
    payload = body(job)
    key = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
    out = Path(out).resolve()
    with job_lock.exclusive(out):
        statefile = out / "receipt.json"
        target = out / "scene.mp4"
        if statefile.exists():
            record = pipeline.read(statefile)
            if key != record["fingerprint"]:
                raise ValueError("Changed request, select a new folder")
            if record["status"] == "completed":
                if media.sha256(target) != record["sha256"]:
                    raise ValueError("Result changed")
                return target
            if not record.get("task"):
                raise RuntimeError(
                    "Submission uncertain. Reconcile with ModelArk. No resubmission."
                )
        else:
            if not allow_paid or not os.environ.get("ARK_API_KEY"):
                raise ValueError("Submission requires --allow-paid and ARK_API_KEY")
            if target.exists():
                raise FileExistsError("Choose an empty output folder")
            record = dict(
                model=MODEL, status="submission_uncertain", fingerprint=key, charge=None
            )
            pipeline.save(statefile, record)
            result = transport(payload=payload)
            task = result.get("id", "")
            if not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", task):
                raise RuntimeError("Invalid task ID. Reconcile with ModelArk.")
            record.update(task=task, status="queued")
            pipeline.save(statefile, record)
        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", record["task"]):
            raise ValueError("Invalid stored task ID")
        for attempt in range(polls):
            if attempt:
                time.sleep(5)
            result = transport(task=record["task"])
            status = result.get("status")
            if status in ("running", "queued"):
                continue
            if status != "succeeded":
                record.update(status="provider_stopped")
                pipeline.save(statefile, record)
                raise RuntimeError(
                    "Check the current task in ModelArk. No resubmission."
                )
            temp = out / "scene.partial.mp4"
            fetch(result["content"]["video_url"], temp)
            info = media.probe(temp)
            media.run(
                ["ffmpeg", "-v", "error", "-xerror", "-i", temp, "-f", "null", "-"]
            )
            temp.replace(target)
            record.update(
                status="completed",
                sha256=media.sha256(target),
                media=info,
                decode_pass=True,
                visual_review="pending",
            )
            pipeline.save(statefile, record)
            return target
        raise TimeoutError("Resume polling with the same job and folder")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("job", type=Path)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--allow-paid", action="store_true")
    p.add_argument("--check", action="store_true")
    args = p.parse_args()
    job = pipeline.read(args.job)
    if args.check:
        print(body(job)["model"], "validated locally, no submission")
    else:
        try:
            print(run(job, args.out, allow_paid=args.allow_paid))
        except (OSError, RuntimeError, ValueError, KeyError) as exc:
            p.exit(
                2,
                f"{type(exc).__name__}: check request, account and receipt. Never retry in a fresh folder after an uncertain submission.\n",
            )
