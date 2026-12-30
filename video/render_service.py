"""Single-workspace render service. API intake and the media worker are separate processes."""
import argparse
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import tempfile
import time

from .workflow import media, performance, pipeline, sequence, showhost, showhost_render, spec

TYPES = {"video": (".mp4", ".mov"), "image": (".jpg", ".jpeg", ".png"),
         "audio": (".wav", ".m4a"), "subtitle": (".srt",)}
ARTIFACTS = ("final.mp4", "subtitles.srt", "meta-muse.txt", "pickle.txt", "cover.png", "qa.json")


def validate(request):
    spec.fields(request, ("kind", "job"), "request")
    raw = request["job"]
    if request["kind"] == "sequence":
        assets = sequence.validate(raw)
    elif request["kind"] == "performance":
        assets = performance.validate(raw)
    elif request["kind"] == "showhost":
        if raw.get("font") is not None:
            raise ValueError("Fonts are managed by the server")
        j, _ = showhost.compile_plan(raw)
        if j["shots"][-1]["end"] > 900:
            raise ValueError("Use up to 15 minutes per server job")
        assets = {j["host"]: "video"}
        if j.get("spoken_srt"):
            assets[j["spoken_srt"]] = "subtitle"
        for s in raw["shots"]:
            if "insert" in s:
                if "scene_job" in s["insert"]:
                    raise ValueError("Generate using a sequence request, then upload the selected clip")
                assets[s["insert"]["file"]] = "video"
    else:
        raise ValueError("Unknown job type")
    if len(assets) > 40 or len({key.casefold() for key in assets}) != len(assets):
        raise ValueError("Use up to 40 distinct asset names")
    for name, kind in assets.items():
        if not re.fullmatch(r"[\w-]{1,96}\.[a-zA-Z0-9]{2,5}", name) or Path(name).suffix.lower() not in TYPES[kind]:
            raise ValueError("Use simple asset names of the right media type without directory components")
        if re.fullmatch(r"(?i:con|prn|aux|nul|com\d|lpt\d)", Path(name).stem):
            raise ValueError("Reserved name")
    return assets


def _check_type(path):
    with path.open("rb") as stream:
        magic = stream.read(16)
    ext = path.suffix.lower()
    good = {".png": magic.startswith(b"\x89PNG\r\n\x1a\n"), ".wav": magic[:4] == b"RIFF" and magic[8:12] == b"WAVE",
            ".jpg": magic.startswith(b"\xff\xd8"), ".jpeg": magic.startswith(b"\xff\xd8"),
            ".srt": 0 < path.stat().st_size <= 1024*1024}
    if not good.get(ext, magic[4:8] == b"ftyp"):
        raise ValueError("Media header mismatch")


def enqueue(root, req, files):
    expected = validate(req)
    names = [part.filename for part in files]
    if set(names) != set(expected) or len(files) != len(names) or len(names) != len(expected):
        raise ValueError("Supply exactly the referenced assets once")
    root = Path(root).resolve()
    jobs = root/"jobs"
    jobs.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=root) as stage:
        pending = Path(stage)/"request"
        pending.mkdir()
        hashes = {}
        for part in files:
            dest = pending/part.filename
            part.save(dest)
            _check_type(dest)
            hashes[part.filename] = media.sha256(dest)
        identity = [req, hashes]
        # Earlier experimental UHD jobs did not check local motion continuity.
        if req["kind"] == "sequence" and req["job"].get("quality") == "native_4k":
            identity.append("native-uhd-motion-v2")
        data = json.dumps(identity, sort_keys=True, ensure_ascii=False, allow_nan=False)
        uid = hashlib.sha256(data.encode("utf8")).hexdigest()
        pipeline.save(pending/"job.json", req["job"])
        pipeline.save(pending/"status.json", {"kind": req["kind"], "id": uid, "state": "queued",
                                               "submitted": time.time(), "artifacts": []})
        dest = jobs/uid
        try:
            pending.rename(dest)  # same filesystem, fully written before workers can see it
        except OSError:
            if not (dest/"status.json").is_file():
                raise
        return pipeline.read(dest/"status.json")


def create_app(root, token):
    from flask import Flask, abort, jsonify, request, send_from_directory
    if not token or len(token) < 32 or not token.isascii():
        raise ValueError("Set NETFLIX_RENDER_TOKEN to a private random token (32+ ASCII characters)")
    root = Path(root).resolve()
    app = Flask(__name__, static_folder=None)
    app.config.update(MAX_CONTENT_LENGTH=512*1024*1024, MAX_FORM_PARTS=42, MAX_FORM_MEMORY_SIZE=1024*1024)

    @app.before_request
    def authorize():
        expected = ("Bearer "+token).encode()
        if not hmac.compare_digest(request.headers.get("Authorization", "").encode(), expected):
            abort(401)

    @app.after_request
    def private(response):
        response.headers["Cache-Control"] = "private, no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @app.post("/v1/jobs")
    def submit():
        try:
            body = request.get_json() if request.is_json else json.loads(request.form.get("request", ""))
            if not isinstance(body, dict) or not isinstance(body.get("job"), dict):
                raise ValueError("Expected a job object")
            if body.get("kind") == "sequence" and os.environ.get("NETFLIX_ENABLE_LTX") != "1":
                return jsonify(error="generation_disabled"), 409
            if body.get("kind") == "performance" and os.environ.get("NETFLIX_ENABLE_PERFORMANCE") != "1":
                return jsonify(error="performance_disabled"), 409
            if set(request.files)-{"asset"}:
                raise ValueError("Unexpected asset field")
            result = enqueue(root, body, request.files.getlist("asset"))
        except (KeyError, ValueError, TypeError, IndexError, RecursionError):
            return jsonify(error="invalid_job_or_assets"), 400
        return jsonify(result), 202 if result["state"] in ("queued", "running") else 200

    def status(uid):
        if not re.fullmatch("[0-9a-f]{64}", uid):
            abort(404)
        path = root/"jobs"/uid/"status.json"
        if not path.is_file():
            abort(404)
        return pipeline.read(path)

    @app.get("/v1/jobs/<uid>")
    def get_job(uid):
        return jsonify(status(uid))

    @app.get("/v1/jobs/<uid>/files/<name>")
    def get_file(uid, name):
        if name not in ARTIFACTS or name not in status(uid)["artifacts"]:
            abort(404)
        return send_from_directory(root/"jobs"/uid/"result", name, as_attachment=True)
    return app


def worker_once(root):
    root = Path(root).resolve()
    jobs = (root/"jobs").glob("*/status.json")
    for state in sorted(jobs, key=lambda p: p.stat().st_mtime_ns):
        record = pipeline.read(state)
        if record["state"] != "queued":
            continue
        folder = state.parent
        try:
            (folder/"claimed").mkdir()
        except FileExistsError:
            continue
        record.update(state="running", started=time.time())
        pipeline.save(state, record)
        result = folder/"result"
        job = folder/"job.json"
        try:
            validate({"kind": record["kind"], "job": pipeline.read(job)})
            if record["kind"] == "showhost":
                showhost_render.render(job, result)
            elif record["kind"] == "performance":
                performance.render(job, result)
            else:
                if os.environ.get("NETFLIX_ENABLE_LTX") != "1":
                    raise ValueError("Generation disabled on this worker")
                sequence.render(job, result, root/"cache")
            manifest = pipeline.read(result/"manifest.json")
            if not manifest["qa"]["passed"] or media.sha256(result/"final.mp4") != manifest["sha256"]:
                raise ValueError("Media integrity check failed")
            # Expose only portable metrics, not absolute paths or the worker's environment.
            pipeline.save(result/"qa.json", manifest["qa"])
            record.update(state="awaiting_review", sha256=manifest["sha256"], duration=manifest["duration"],
                          artifacts=[name for name in ARTIFACTS if (result/name).is_file()])
        except Exception as exc:
            record.update(state="failed", reason=type(exc).__name__)
            (folder/"worker-error.txt").write_text(str(exc)[-2000:], encoding="utf8")
        record.update(finished=time.time())
        pipeline.save(state, record)
        return True
    return False


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("api", "worker"))
    parser.add_argument("--root", type=Path, default=Path("output/server"))
    parser.add_argument("--bind", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8090)
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    if args.mode == "api":
        from waitress import serve
        serve(create_app(args.root, os.environ.get("NETFLIX_RENDER_TOKEN")),
              host=args.bind, port=args.port, max_request_body_size=512*1024*1024)
    else:
        while True:
            processed = worker_once(args.root)
            if args.once:
                break
            if not processed:
                time.sleep(1)


if __name__ == "__main__":
    main()
