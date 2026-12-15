#!/usr/bin/python3 -I
"""Manage the VPS OpenAI connector. Install as runtime/openai-service next to service."""

import argparse
import asyncio
import fcntl
import http.client
import json
import os
import pwd
import re
import select
import signal
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
REPO = ROOT.parent / "source"
CONFIG = ROOT / "bridge.toml"
STATE = ROOT / "run" / "openai-process.json"
LOG = ROOT / "logs" / "openai.log"
PORT = 8766
PROXY = "http://127.0.0.1:17892"
COMMAND = [str(ROOT / "venv" / "bin" / "python"), "-I", str(Path(__file__).resolve()), "serve"]
BOOT_ID = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
ACCOUNT = pwd.getpwnam("dots-bridge")


async def serve():
    """Keep Bridge requests on loopback. Only signed R2 transfers use Mihomo."""
    import httpx
    import uvicorn

    from dots_bridge.cli import _configure_connector_logging
    from dots_bridge.config import Settings
    from dots_bridge.connectors import create_openai_connector

    settings = Settings.from_file(CONFIG)
    if settings.host != "127.0.0.1" or settings.port == PORT:
        raise RuntimeError("Unexpected Bridge listen address")
    _configure_connector_logging()
    async with httpx.AsyncHTTPTransport(proxy=PROXY, trust_env=False) as storage:
        app = create_openai_connector(
            f"http://127.0.0.1:{settings.port}",
            api_key=settings.api_key,
            # Shared client endpoint. Never opt other clients into Pi truncation.
            pi_compaction="reject",
            chat_images=True,
            image_generations=True,
            image_edits=True,
            storage_transport=storage,
        )
        config = uvicorn.Config(
            app,
            host="127.0.0.1",
            port=PORT,
            access_log=False,
            ws_max_size=300 * 1024,
            proxy_headers=False,
        )
        await uvicorn.Server(config).serve()


def process_start(pid):
    try:
        fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
    except FileNotFoundError:
        return None
    return None if fields[0] in {"Z", "X"} else fields[19]


def owned_process():
    if not STATE.exists():
        return None
    record = json.loads(STATE.read_text())
    pid = int(record["pid"])
    if pid <= 1:
        raise RuntimeError("Invalid PID in service state")
    if record["boot_id"] != BOOT_ID or (start := process_start(pid)) is None:
        STATE.unlink()
        return None
    proc = Path(f"/proc/{pid}")
    try:
        command = (proc / "cmdline").read_bytes().rstrip(b"\0").split(b"\0")
        uid = proc.stat().st_uid
    except FileNotFoundError:
        STATE.unlink()
        return None
    if (
        start != record["start"]
        or uid != ACCOUNT.pw_uid
        or record["command"] != COMMAND
        or command != [os.fsencode(arg) for arg in COMMAND]
    ):
        raise RuntimeError(f"PID {pid} does not belong to this service")
    return pid


def listeners(port):
    output = subprocess.check_output(["ss", "-H", "-ltnp", f"sport = :{port}"], text=True)
    return output.splitlines()


def owns_listener(pid, rows, port):
    if len(rows) != 1 or rows[0].split()[3] != f"127.0.0.1:{port}":
        return False
    if set(re.findall(r"\bpid=(\d+)", rows[0])) != {str(pid)}:
        return False
    return True


def healthy(pid, port):
    if not owns_listener(pid, listeners(port), port):
        return False
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=1)
    try:
        connection.request("GET", "/health")
        response = connection.getresponse()
        return response.status == 200 and json.loads(response.read(4096)) == {
            "status": "ok",
            "service": "dots-bridge-openai",
        }
    except (OSError, ValueError, http.client.HTTPException):
        return False
    finally:
        connection.close()


def status(port):
    pid = owned_process()
    if pid is not None and healthy(pid, port):
        print(f"dots-bridge-openai healthy (PID {pid}) at http://127.0.0.1:{port}/health")
        print(f"Log: {LOG}")
        return 0
    if pid is not None:
        raise RuntimeError(f"dots-bridge-openai PID {pid} is unhealthy")
    if listeners(port):
        raise RuntimeError(f"Port {port} has an unmanaged listener")
    print("dots-bridge-openai stopped")
    return 1


def start(port):
    if owned_process() is not None:
        return status(port)
    if listeners(port):
        raise RuntimeError(f"Port {port} already has a listener")
    environment = {"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": ACCOUNT.pw_dir}
    previous = signal.signal(signal.SIGHUP, signal.SIG_IGN)
    try:
        with LOG.open("ab") as log:
            child = subprocess.Popen(
                COMMAND,
                cwd=REPO,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=log,
                start_new_session=True,
                user=ACCOUNT.pw_uid,
                group=ACCOUNT.pw_gid,
                extra_groups=[],
                umask=0o077,
                env=environment,
            )
    finally:
        signal.signal(signal.SIGHUP, previous)
    staged = STATE.with_suffix(".tmp")
    try:
        record = {
            "pid": child.pid,
            "boot_id": BOOT_ID,
            "start": process_start(child.pid),
            "command": COMMAND,
            "log": str(LOG),
        }
        staged.write_text(json.dumps(record) + "\n")
        staged.replace(STATE)
        for _ in range(100):
            if child.poll() is not None:
                break
            if healthy(child.pid, port):
                return status(port)
            time.sleep(0.1)
        raise RuntimeError(f"Startup did not reach a healthy listener. See {LOG}")
    except BaseException:
        if child.poll() is None:
            child.terminate()
            try:
                child.wait(timeout=5)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()
        STATE.unlink(missing_ok=True)
        staged.unlink(missing_ok=True)
        raise


def stop(port):
    pid = owned_process()
    if pid is None:
        if listeners(port):
            raise RuntimeError(f"Port {port} has an unmanaged listener")
        print("dots-bridge-openai already stopped")
        return 0
    rows = listeners(port)
    if rows and not owns_listener(pid, rows, port):
        raise RuntimeError(f"Port {port} has an unmanaged listener")
    try:
        pidfd = os.pidfd_open(pid)
    except ProcessLookupError:
        STATE.unlink(missing_ok=True)
        return 0
    try:
        if owned_process() == pid:
            try:
                signal.pidfd_send_signal(pidfd, signal.SIGTERM)
            except ProcessLookupError:
                pass
            if not select.select([pidfd], [], [], 10)[0]:
                raise RuntimeError(f"dots-bridge-openai PID {pid} did not stop after SIGTERM")
    finally:
        os.close(pidfd)
    STATE.unlink(missing_ok=True)
    print(f"dots-bridge-openai stopped (PID {pid})")
    return 0


def main():
    if sys.argv[1:] == ["serve"] and os.getuid() == ACCOUNT.pw_uid:
        asyncio.run(serve())
        return 0
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("start", "stop", "restart", "status"))
    action = parser.parse_args().action
    if os.geteuid() != 0:
        parser.exit(1, "Run the service manager as root.\n")
    os.umask(0o077)
    with (STATE.parent / "openai-service.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            port = PORT
            if action == "restart":
                stop(port)
                return start(port)
            return {"start": start, "stop": stop, "status": status}[action](port)
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
            parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    raise SystemExit(main())
