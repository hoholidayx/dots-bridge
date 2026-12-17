import asyncio
import json
import runpy
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event, current_thread

import pytest

from dots_bridge import rotation
from dots_bridge.trace import Trace

ROOT = Path(__file__).resolve().parents[1]


def test_log_size_boundary_and_torn_utf8(tmp_path):
    path = tmp_path / "trace.jsonl"
    line = '{"t":"图"}\n'.encode()
    path.write_bytes(line + line[:-3])
    rotation.append(path, line, files=2, limit=len(line) * 2, jsonl=True)
    assert path.read_bytes() == line * 2
    for _ in range(5):
        rotation.append(path, line, files=2, limit=len(line) * 2, jsonl=True)
    assert sorted(p.stat().st_size for p in tmp_path.glob("trace*")) == [len(line), len(line) * 2]
    with pytest.raises(ValueError):
        rotation.append(path, line, files=2, limit=1)


def test_concurrent_writers_and_reader_exit_on_eof(tmp_path):
    path = tmp_path / "service.log"

    def write(i):
        rotation.append(path, f"{i:06d}\n".encode(), files=5, limit=70)

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(write, range(100)))
    files = list(tmp_path.glob("service.log*"))
    assert len(files) == 5
    assert all(f.stat().st_size == 70 for f in files)
    assert len({int(line) for f in files for line in f.read_bytes().splitlines()}) == 50
    data = b"a" * 100000
    subprocess.run(
        [sys.executable, "-I", rotation.__file__, str(path)], input=data, check=True, timeout=5
    )
    assert path.read_bytes().endswith(data)


def test_update_can_be_repeated_or_removed():
    module = runpy.run_path(str(ROOT / "scripts/vps-logs.py"))
    transform = module["transform"]
    source = (ROOT / "scripts/vps-openai-service.py").read_text()
    for native in (True, False):
        installed = transform(source, "/tmp/rotate.py", native, False)
        compile(installed, "launcher", "exec")
        assert ("DOTS_TRACE_DIR" in installed) == native
        assert transform(installed, "/tmp/rotate.py", native, False) == installed
        assert transform(installed, "/tmp/rotate.py", native, True) == source


async def test_disabled_trace_and_io_failure_do_not_block(monkeypatch, tmp_path):
    monkeypatch.delenv("DOTS_TRACE_DIR", raising=False)
    trace = Trace()
    trace.emit("ignored", None)
    assert trace.thread is None
    directory = tmp_path / "blocked"
    directory.touch()
    trace.directory = str(directory)
    trace.emit("failed", None)
    await trace.close()
    directory.unlink()
    trace.emit("resumed", None, ref="untrusted value", request_size=500)
    await trace.close()
    row = json.loads((directory / "trace.jsonl").read_text())
    assert row["dropped"] == 1 and "ref" not in row


async def test_trace_close_timeout_reuses_writer_and_drains_full_queue(monkeypatch, tmp_path):
    monkeypatch.setenv("DOTS_TRACE_DIR", str(tmp_path))
    entered, release = Event(), Event()
    writes = []

    def blocked_append(path, line, **kwargs):
        entered.set()
        assert release.wait(5)
        writes.append((current_thread(), json.loads(line)))

    monkeypatch.setattr("dots_bridge.trace.append", blocked_append)
    trace = Trace()
    trace.emit("first", None)
    writer = trace.thread
    try:
        assert await asyncio.to_thread(entered.wait, 2)
        with monkeypatch.context() as patch:
            patch.setattr(writer, "join", lambda timeout: None)
            await trace.close()
            for sequence in range(257):
                trace.emit("next", None, sequence=sequence)
            assert trace.thread is writer
            assert trace.dropped == 1
            await asyncio.wait_for(trace.close(), timeout=1)
    finally:
        release.set()
        await trace.close()
    assert trace.thread is None
    assert {thread for thread, _ in writes} == {writer}
    assert [row["sequence"] for _, row in writes[1:]] == list(range(256))
    assert writes[1][1]["dropped"] == 1
