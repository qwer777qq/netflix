"""Explicit installation of fixed, hash-checked model assets. No input media."""

import argparse
import json
import shutil
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .download_ltx import verify


def inventory():
    return json.loads(
        Path(__file__).with_name("musetalk-files.json").read_text(encoding="utf8")
    )


def files(root):
    root = Path(root).resolve()
    for key, pack in inventory().items():
        for item in pack["files"]:
            path = (root / key / item["rfilename"]).resolve()
            if root not in path.parents:
                raise ValueError("Invalid model path")
            yield path, pack, item


def check(root):
    for path, _, item in files(root):
        if not verify(path, item):
            raise ValueError(f"Missing or damaged model asset: {path.name}")


def fetch(path, pack, item, workers):
    import requests

    if path.exists():
        if verify(path, item):
            return
        raise ValueError(f"Refusing to replace {path.name}")
    path.parent.mkdir(exist_ok=True, parents=True)
    url = f"https://huggingface.co/{pack['model']}/resolve/{pack['revision']}/{item['rfilename']}"
    size = item["size"]
    part = path.with_name(path.name + ".partial")
    base = part.stat().st_size if part.exists() else 0
    step = 32 << 20

    def chunk(pos):
        end = min(size, pos + step)
        target = part.with_name(f"{part.name}.{pos}-{end}")
        if target.exists() and target.stat().st_size == end - pos:
            return target
        for i in range(5):
            try:
                headers = (
                    {"Range": f"bytes={pos}-{end - 1}"} if size > step or pos else {}
                )
                with requests.get(
                    url, headers=headers, timeout=(15, 45), stream=True
                ) as r:
                    r.raise_for_status()
                    if (
                        headers
                        and r.headers.get("Content-Range")
                        != f"bytes {pos}-{end - 1}/{size}"
                    ):
                        raise ValueError("Server did not honor range")
                    with target.open("wb") as fp:
                        for block in r.iter_content(1 << 20):
                            fp.write(block)
                if target.stat().st_size == end - pos:
                    return target
            except requests.RequestException:
                pass
            time.sleep(2**i)
        raise RuntimeError(f"Failed to download {path.name} at {pos}")

    with ThreadPoolExecutor(workers) as pool:
        for target in pool.map(chunk, range(base, size, step)):
            with part.open("ab") as dest, target.open("rb") as data:
                shutil.copyfileobj(data, dest)
            target.unlink()
            print(path.name, part.stat().st_size, "/", size, flush=True)
    if not verify(part, item):
        raise ValueError(f"Download verification failed: {path.name}")
    part.replace(path)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("folder", type=Path)
    cli.add_argument("--workers", type=int, choices=range(1, 9), default=4)
    args = cli.parse_args()
    for entry in files(args.folder):
        fetch(*entry, args.workers)
