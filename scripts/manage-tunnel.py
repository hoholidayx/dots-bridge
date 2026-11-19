#!/usr/bin/env python3
"""Manage the loopback relay to the deployed Dots Bridge."""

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
from urllib.error import URLError
from urllib.request import ProxyHandler, build_opener

RUNTIME = Path(
    os.environ.get("DOTS_RELAY_DIR", Path(__file__).resolve().parents[2] / "local/dots-bridge")
).resolve()
STATE = RUNTIME / "dots-tunnel.json"
LOG = RUNTIME / "dots-tunnel.log"
PORT = 18765
HOST = "127.0.0.1"
# A macOS framework launcher re-execs this binary, changing the command in ps.
FRAMEWORK_PYTHON = Path(sys.base_prefix) / "Resources/Python.app/Contents/MacOS/Python"
PYTHON = str(FRAMEWORK_PYTHON) if FRAMEWORK_PYTHON.is_file() else sys.executable
HTTP = build_opener(ProxyHandler({}))


def transport_commands():
    config = json.loads((RUNTIME / "tunnel.json").read_text())
    relay = Path(__file__).resolve().with_name("relay.py")
    return {
        "nas": [
            PYTHON,
            str(relay),
            str(PORT),
            config["nas_host"],
            str(config["nas_port"]),
            str(RUNTIME / "dots-nas.crt"),
        ],
        "ssh": [
            "/usr/bin/ssh",
            "-NT",
            "-p",
            str(config["ssh_port"]),
            "-o",
            "BatchMode=yes",
            "-o",
            "ExitOnForwardFailure=yes",
            "-o",
            "ConnectTimeout=8",
            "-o",
            "ServerAliveInterval=30",
            "-o",
            "ServerAliveCountMax=3",
            "-L",
            f"{HOST}:{PORT}:127.0.0.1:8765",
            config["ssh_target"],
        ],
    }


def identity(pid):
    result = subprocess.run(
        ["ps", "-ww", "-p", str(pid), "-o", "lstart=", "-o", "command="],
        env={**os.environ, "LC_ALL": "C"},
        capture_output=True,
        text=True,
        check=False,
    )
    fields = result.stdout.split(maxsplit=5)
    if not fields or len(fields) < 6 or fields[5].strip().startswith(("<defunct>", "(")):
        return None
    return {"started": " ".join(fields[:5]), "command": fields[5].strip()}


def owned():
    if not STATE.exists():
        return None
    record = json.loads(STATE.read_text())
    pid = record["pid"]
    argv = record["argv"]
    if type(pid) is not int or pid <= 1 or argv not in transport_commands().values():
        raise RuntimeError("Unexpected tunnel process record")
    current = identity(pid)
    if current is None:
        return None
    if current != record["identity"] or current["command"] != " ".join(argv):
        raise RuntimeError(f"PID {pid} does not belong to the Dots tunnel")
    return pid


def port_available():
    with socket.socket() as listener:
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            listener.bind((HOST, PORT))
            listener.listen(1)
            return True
        except OSError:
            return False


def healthy(pid):
    result = subprocess.run(
        ["lsof", "-a", "-p", str(pid), f"-iTCP:{PORT}", "-sTCP:LISTEN", "-t"],
        capture_output=True,
        text=True,
        check=False,
    )
    if str(pid) not in result.stdout.split():
        return False
    try:
        with HTTP.open(f"http://{HOST}:{PORT}/health", timeout=2) as response:
            return response.status == 200 and json.load(response).get("status") == "ok"
    except (URLError, OSError, ValueError):
        return False


def status():
    pid = owned()
    if pid is None:
        if not port_available():
            raise RuntimeError(f"Port {PORT} is occupied by an unmanaged process")
        print("Dots tunnel is stopped")
        return 1
    ready = healthy(pid)
    argv = json.loads(STATE.read_text())["argv"]
    transport = next(name for name, command in transport_commands().items() if command == argv)
    health = "healthy" if ready else "running but unhealthy"
    print(f"Dots tunnel via {transport} is {health} (PID {pid}) at {HOST}:{PORT}")
    print(f"Log: {LOG}")
    return 0 if ready else 1


def start(transport):
    if owned() is not None:
        return status()
    if not port_available():
        raise RuntimeError(f"Port {PORT} is occupied by an unmanaged process")
    argv = transport_commands()[transport]
    previous = signal.signal(signal.SIGHUP, signal.SIG_IGN)
    try:
        with LOG.open("ab") as log:
            child = subprocess.Popen(
                argv,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                start_new_session=True,
                cwd=RUNTIME,
            )
    finally:
        signal.signal(signal.SIGHUP, previous)
    try:
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline and child.poll() is None:
            current = identity(child.pid)
            if current and current["command"] == " ".join(argv) and healthy(child.pid):
                pending = STATE.with_suffix(".tmp")
                pending.write_text(
                    json.dumps(
                        {
                            "pid": child.pid,
                            "identity": current,
                            "argv": argv,
                            "port": PORT,
                            "log": str(LOG),
                        },
                        indent=2,
                    )
                    + "\n"
                )
                pending.replace(STATE)
                return status()
            time.sleep(0.25)
        raise RuntimeError(f"Tunnel did not become healthy. See {LOG}")
    except (RuntimeError, OSError, KeyboardInterrupt):
        if child.poll() is None:
            child.terminate()
            child.wait(timeout=8)
        raise


def stop():
    pid = owned()
    if pid is not None:
        os.kill(pid, signal.SIGTERM)
        deadline = time.monotonic() + 10
        while owned() == pid:
            if time.monotonic() >= deadline:
                raise RuntimeError(f"Timed out stopping Dots tunnel PID {pid}")
            time.sleep(0.25)
    if not port_available():
        raise RuntimeError(f"Port {PORT} is occupied by an unmanaged process")
    STATE.unlink(missing_ok=True)
    print("Dots tunnel is stopped")
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("start", "stop", "restart", "status"))
    parser.add_argument("--transport", choices=("nas", "ssh"), default="nas")
    args = parser.parse_args()
    os.umask(0o077)
    RUNTIME.mkdir(parents=True, exist_ok=True)
    with STATE.with_suffix(".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if args.action == "restart":
            stop()
        if args.action in ("start", "restart"):
            return start(args.transport)
        return {"stop": stop, "status": status}[args.action]()


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, KeyError, RuntimeError, subprocess.TimeoutExpired) as error:
        sys.exit(f"Dots tunnel: {error}")
