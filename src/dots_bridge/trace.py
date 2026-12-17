"""Opt-in timings for the native bridge. Only pass generated IDs and numeric measurements."""

import asyncio
import json
import os
import re
import time
from collections import deque
from pathlib import Path
from threading import Condition, Thread

from .rotation import append


class Trace:
    def __init__(self):
        self.directory = os.getenv("DOTS_TRACE_DIR")
        self.queue: deque[dict] = deque(maxlen=256)
        self._wake = Condition()
        self._closing = False
        self.thread: Thread | None = None
        self.dropped = 0

    def emit(
        self,
        event: str,
        request_id: str | None,
        *,
        ref: str = "",
        receipt: str = "",
        start: float | None = None,
        **metrics: int | None,
    ):
        if not self.directory:
            return
        row = {"at": time.time_ns() // 1_000_000, "event": event, **metrics}
        if request_id and re.fullmatch(r"req_[0-9a-f]{32}", request_id):
            row["request_id"] = request_id
        if re.fullmatch(r"D[0-9a-f]{12}", ref):
            row["ref"] = ref
        if receipt:
            row["receipt"] = receipt
        if start is not None:
            row["ms"] = round((time.monotonic() - start) * 1000)
        with self._wake:
            if len(self.queue) == self.queue.maxlen:
                self.dropped += 1
                return
            if self.thread is None:
                try:
                    writer = Thread(target=self._write, args=(Path(self.directory),), daemon=True)
                    writer.start()
                except (RuntimeError, OSError):
                    self.dropped += 1
                    return
                self.thread = writer
            # An emit during a timed-out close reuses the writer still draining this queue.
            self._closing = False
            self.queue.append(row)
            self._wake.notify()

    def _write(self, directory: Path):
        while True:
            with self._wake:
                self._wake.wait_for(lambda: self.queue or self._closing)
                if not self.queue:
                    self.thread = None
                    return
                row = self.queue.popleft()
                lost, self.dropped = self.dropped, 0
            if lost:
                row["dropped"] = lost
            try:
                directory.mkdir(mode=0o700, parents=True, exist_ok=True)
                line = json.dumps(row, separators=(",", ":")).encode() + b"\n"
                if len(line) > 4096:
                    raise ValueError("Trace record too large")
                append(directory / "trace.jsonl", line, files=2, jsonl=True)
            except (ImportError, OSError, ValueError, TypeError):
                with self._wake:
                    self.dropped += lost + 1

    async def close(self):
        with self._wake:
            writer = self.thread
            if writer is None:
                return
            self._closing = True
            self._wake.notify()
        await asyncio.to_thread(writer.join, 2)
