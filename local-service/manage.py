#!/usr/bin/env python3
import argparse
import fcntl
import json
import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path
from urllib.request import ProxyHandler, build_opener

ROOT = Path(__file__).resolve().parent
PYTHON = ROOT / ".venv/bin/python"
HTTP = build_opener(ProxyHandler({}))


class Manager:
    def __init__(self, directory):
        self.directory = directory
        self.record = directory / "process.json"
        self.log = directory / "service.log"
        self.port = int(json.loads((directory / "config.json").read_text())["port"])
        self.args = ["-m", "dots_local.cli", "--data", str(directory), "serve"]

    def identity(self, pid):
        ps = subprocess.run(
            ["ps", "-ww", "-p", str(pid), "-o", "stat=,lstart=,command="],
            env={**os.environ, "LC_ALL": "C"},
            capture_output=True,
            text=True,
        )
        fields = ps.stdout.strip().split(None, 1)
        if len(fields) != 2 or fields[0].startswith("Z"):
            return None
        return fields[1]

    def owned(self):
        if not self.record.exists():
            return None
        r = json.loads(self.record.read_text())
        pid = r["pid"]
        if type(pid) is not int or pid < 2 or r["args"] != self.args:
            raise RuntimeError("Unexpected process record")
        current = self.identity(pid)
        if not current:
            return None
        if current != r["identity"] or not current.endswith(" " + " ".join(self.args)):
            raise RuntimeError("PID ownership mismatch")
        try:
            if os.getpgid(pid) != pid:
                raise RuntimeError("PID process group mismatch")
        except ProcessLookupError:
            return None
        return pid

    def available(self):
        with socket.socket() as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                sock.bind(("127.0.0.1", self.port))
                sock.listen()
            except OSError:
                return False
        return True

    def healthy(self, pid):
        check = subprocess.run(
            ["lsof", "-nP", "-a", "-p", str(pid), f"-iTCP:{self.port}", "-sTCP:LISTEN", "-t"],
            capture_output=True,
            text=True,
        )
        if str(pid) not in check.stdout.split():
            return False
        try:
            with HTTP.open(f"http://127.0.0.1:{self.port}/health", timeout=2) as response:
                return json.load(response).get("status") == "ok"
        except (OSError, ValueError):
            return False

    def status(self):
        pid = self.owned()
        if not pid and not self.available():
            raise RuntimeError("Port occupied by another process")
        print(f"pid={pid} port={self.port} log={self.log}")
        return 0 if pid and self.healthy(pid) else 1

    def stop(self):
        pid = self.owned()
        if pid:
            identity = json.loads(self.record.read_text())["identity"]
            os.kill(pid, signal.SIGTERM)
            deadline = time.monotonic() + 20
            while self.identity(pid) == identity:
                if time.monotonic() > deadline:
                    raise RuntimeError("Stop timed out")
                time.sleep(0.1)
        if not self.available():
            raise RuntimeError("Port occupied by another process")
        self.record.unlink(missing_ok=True)

    def start(self):
        if self.owned():
            return self.status()
        if not self.available():
            raise RuntimeError("Port occupied by another process")
        previous = signal.signal(signal.SIGHUP, signal.SIG_IGN)
        try:
            with self.log.open("ab") as log:
                child = subprocess.Popen(
                    [str(PYTHON), *self.args],
                    cwd=self.directory,
                    stdin=subprocess.DEVNULL,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    start_new_session=True,
                )
        finally:
            signal.signal(signal.SIGHUP, previous)
        try:
            end = time.monotonic() + 25
            while time.monotonic() < end and child.poll() is None:
                identity = self.identity(child.pid)
                if (
                    identity
                    and identity.endswith(" " + " ".join(self.args))
                    and self.healthy(child.pid)
                ):
                    tmp = self.record.with_suffix(".tmp")
                    tmp.write_text(
                        json.dumps(
                            dict(
                                pid=child.pid,
                                identity=identity,
                                args=self.args,
                                port=self.port,
                                log=str(self.log),
                            )
                        )
                    )
                    tmp.replace(self.record)
                    return self.status()
                time.sleep(0.15)
            raise RuntimeError(f"Start failed, see {self.log}")
        except BaseException:
            if child.poll() is None:
                child.terminate()
                child.wait(timeout=15)
            raise


def main():
    os.umask(0o077)
    p = argparse.ArgumentParser()
    p.add_argument(
        "--data",
        type=Path,
        default=os.environ.get("DOTS_LOCAL_DIR", ROOT.parents[1] / "local/dots-local-service"),
    )
    p.add_argument("action", choices=["start", "stop", "restart", "status"])
    a = p.parse_args()
    m = Manager(a.data.resolve())
    with (m.directory / "manager.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if a.action in ("restart", "stop"):
            m.stop()
        if a.action in ("start", "restart"):
            return m.start()
        if a.action == "status":
            return m.status()
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, RuntimeError, KeyError) as exc:
        sys.exit(str(exc))
