"""Single-writer guard for generation state. Stale locks require explicit inspection."""
from contextlib import contextmanager
import os
from pathlib import Path


@contextmanager
def exclusive(folder):
    folder=Path(folder);folder.mkdir(parents=True,exist_ok=True)
    lock=folder/".generation.lock"
    try: fd=os.open(lock,os.O_CREAT|os.O_EXCL|os.O_WRONLY)
    except FileExistsError:
        raise ValueError("Generation folder is locked. Inspect the existing process; do not submit twice.") from None
    try:
        os.write(fd,str(os.getpid()).encode());os.close(fd)
        yield
    finally:
        lock.unlink()
