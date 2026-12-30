"""Submit an explicit local bundle and verify downloaded video integrity."""
import argparse
import hashlib
import http.client
import json
import os
from pathlib import Path
import secrets
import time
from urllib.parse import urlsplit

from .render_service import ARTIFACTS, validate


class Client:
    def __init__(self, url, token):
        parsed = urlsplit(url)
        if not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ValueError("Use a server origin")
        if parsed.scheme == "https":
            protocol = http.client.HTTPSConnection
        elif parsed.scheme == "http" and parsed.hostname in ("127.0.0.1", "localhost", "::1"):
            protocol = http.client.HTTPConnection
        else:
            raise ValueError("Use HTTPS for a remote server")
        self.connect = lambda: protocol(parsed.hostname, parsed.port, timeout=300)
        self.base = parsed.path.rstrip("/")+"/v1/jobs"
        self.auth = {"Authorization": "Bearer "+token}

    def request(self, suffix="", body=None, headers=None, dest=None):
        client = self.connect()
        try:
            client.request("GET" if body is None else "POST", self.base+suffix, body,
                           {**self.auth, **(headers or {})})
            response = client.getresponse()
            if response.status not in (200, 202):
                raise ValueError(f"Render server returned HTTP {response.status}")
            if dest is None:
                return json.load(response)
            digest = hashlib.sha256()
            with dest.open("xb") as stream:
                for chunk in iter(lambda: response.read(1024*1024), b""):
                    stream.write(chunk)
                    digest.update(chunk)
            return digest.hexdigest()
        finally:
            client.close()

    def submit(self, kind, job, folder):
        req = {"kind": kind, "job": job}
        folder = Path(folder).resolve()
        boundary = secrets.token_hex(24)
        items = [f'--{boundary}\r\nContent-Disposition: form-data; name="request"\r\n\r\n'.encode(),
                 json.dumps(req).encode(), b"\r\n"]
        for name in sorted(validate(req)):
            file = (folder/name).resolve(strict=True)
            if file.parent != folder or not file.is_file():
                raise ValueError("Stage each asset directly inside the bundle directory")
            items.extend([f'--{boundary}\r\nContent-Disposition: form-data; name="asset"; filename="{name}"\r\n'
                          'Content-Type: application/octet-stream\r\n\r\n'.encode(), file, b"\r\n"])
        items.append(f"--{boundary}--\r\n".encode())

        def chunks():
            for item in items:
                if isinstance(item, bytes):
                    yield item
                else:
                    with item.open("rb") as f:
                        yield from iter(lambda: f.read(1024*1024), b"")

        length = sum(len(s) if isinstance(s, bytes) else s.stat().st_size for s in items)
        return self.request(body=chunks(), headers={"Content-Type": f"multipart/form-data; boundary={boundary}",
                                                   "Content-Length": str(length)})

    def collect(self, job_id, out, timeout=7200):
        if len(job_id) != 64 or not all(c in "0123456789abcdef" for c in job_id):
            raise ValueError("Invalid task ID")
        deadline = time.monotonic()+timeout
        while True:
            state = self.request("/"+job_id)
            if state["state"] == "awaiting_review":
                break
            if state["state"] not in ("queued", "running") or time.monotonic() >= deadline:
                raise RuntimeError(f"{job_id} {state['state']} {state.get('reason', '')}")
            time.sleep(1)
        out = Path(out)
        out.mkdir(parents=True, exist_ok=False)
        if "final.mp4" not in state["artifacts"]:
            raise ValueError("Missing final movie")
        for name in state["artifacts"]:
            if name not in ARTIFACTS:
                raise ValueError("Unexpected output name")
            digest = self.request(f"/{job_id}/files/{name}", dest=out/name)
            if name == "final.mp4" and digest != state["sha256"]:
                (out/name).unlink()
                raise ValueError("Downloaded video checksum mismatch")
        (out/"receipt.json").write_text(json.dumps(state, indent=2), encoding="utf8")
        return state


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("kind", choices=("sequence", "showhost", "performance", "resume"))
    p.add_argument("job", help="Bundle JSON path or existing job ID")
    p.add_argument("--url", default="http://127.0.0.1:8090")
    p.add_argument("--out", required=True, type=Path)
    a = p.parse_args()
    client = Client(a.url, os.environ["NETFLIX_RENDER_TOKEN"])
    if a.kind == "resume":
        uid = a.job
    else:
        path = Path(a.job)
        uid = client.submit(a.kind, json.loads(path.read_text(encoding="utf-8-sig")), path.parent)["id"]
    print(uid, flush=True)
    print(client.collect(uid, a.out)["state"], a.out)
