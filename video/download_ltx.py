"""Explicit first-time installation only. No account, application key or user media."""
import argparse
import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import time

MODEL = "Lightricks/LTX-Video-0.9.5"
REV = "e58e28c39631af4d1468ee57a853764e11c1d37e"


def verify(file, info):
    if not file.is_file() or file.stat().st_size != info["size"]:
        return False
    if "lfs" in info:
        h = hashlib.sha256()
        expected = info["lfs"]["sha256"]
    else:
        h = hashlib.sha1(("blob %d\0" % info["size"]).encode())
        expected = info["blobId"]
    with file.open("rb") as stream:
        for block in iter(lambda: stream.read(4 << 20), b""):
            h.update(block)
    return h.hexdigest() == expected


def inventory():
    data = json.loads(Path(__file__).with_name("ltx-files.json").read_text(encoding="utf8"))
    if data["revision"] != REV or data["model"] != MODEL:
        raise ValueError("Unexpected revision")
    return data["files"]


def install(folder):
    import requests
    files = inventory()

    def fetch(info):
        name = info["rfilename"]
        target = (folder / name).resolve()
        if folder.resolve() not in target.parents:
            raise ValueError("Invalid path")
        target.parent.mkdir(exist_ok=True, parents=True)
        if target.exists():
            if verify(target, info):
                return
            raise ValueError(f"Refusing to replace {name}")
        temp = target.with_name(target.name + ".partial")
        for attempt in range(5):
            offset = temp.stat().st_size if temp.exists() else 0
            if offset == info["size"]:
                break
            try:
                headers = {"Range": f"bytes={offset}-"} if offset else {}
                with requests.get(f"https://huggingface.co/{MODEL}/resolve/{REV}/{name}",
                                  stream=True, timeout=(15, 90), headers=headers) as r:
                    r.raise_for_status()
                    if r.status_code == 206 and not r.headers.get("Content-Range", "").startswith(f"bytes {offset}-"):
                        raise ValueError("Invalid range")
                    with temp.open("ab" if r.status_code == 206 else "wb") as out:
                        for block in r.iter_content(2 << 20):
                            out.write(block)
            except requests.RequestException:
                if attempt == 4:
                    raise RuntimeError(f"Download interrupted: {name}. Rerun to resume.") from None
                time.sleep(2 ** attempt)
        if not verify(temp, info):
            raise ValueError(f"Invalid download: {name}")
        temp.replace(target)
        print("Verified", name, flush=True)

    with ThreadPoolExecutor(4) as pool:
        list(pool.map(fetch, files))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("folder", type=Path)
    install(p.parse_args().folder)
