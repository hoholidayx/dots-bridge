"""Byte-bounded files. Also runs standalone as the VPS service's stdout reader."""

import os
import sys
import time
from pathlib import Path

LIMIT = 50_000_000


def append(path: Path, data: bytes, *, files: int, limit: int = LIMIT, jsonl: bool = False):
    """One writer per stream. Rename under lock so an old pipe draining can't race a restart."""
    import fcntl

    with path.with_name("." + path.name + ".lock").open("ab") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        with path.open("a+b") as out:
            size = out.tell()
            if size and jsonl:
                # An interrupted trace write can only leave a partial final record (<= 4 KiB).
                out.seek(max(0, size - 4096))
                tail = out.read()
                if not tail.endswith(b"\n"):
                    size -= len(tail) - 1 - tail.rfind(b"\n")
                    out.truncate(size)
            if size + len(data) <= limit:
                out.write(data)
                return
        if len(data) > limit:
            raise ValueError("Record too large")
        for i in range(files - 1, 0, -1):
            source = path if i == 1 else path.with_name(f"{path.name}.{i - 1}")
            if source.exists():
                source.replace(path.with_name(f"{path.name}.{i}"))
        with path.open("ab") as out:
            out.write(data)


def drain(path: Path):
    # Read bounded chunks, even for a process which never emits a newline.
    retry = 0.0
    while chunk := os.read(0, 65536):
        if time.monotonic() < retry:
            continue
        try:
            append(path, chunk, files=5)
        except OSError:
            # Keep draining the pipe if the filesystem is full.
            retry = time.monotonic() + 1


if __name__ == "__main__":
    os.umask(0o077)
    drain(Path(sys.argv[1]))
