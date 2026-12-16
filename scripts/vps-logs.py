"""Install or remove byte-limited stdout pipes on the four existing VPS launchers.

Run as root before restarting the services. No changes to how the actual servers are
spawned, identified or stopped. The reader lives only until the service closes its pipe.
"""

import argparse
import shutil
from pathlib import Path

BRIDGE = "dots-bridge/runtime/service"
LAUNCHERS = [BRIDGE, "dots-bridge/runtime/openai-service", "cloudflared/service", "mihomo/service"]
READER = "dots-bridge/runtime/bin/rotate.py"
PIPE = """        reader = subprocess.Popen(
            ["/usr/bin/python3", "-I", "{reader}", str(LOG)],
            stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            cwd=ROOT, start_new_session=True, umask=0o077,
        )
        with reader.stdin as log:"""
STATE = """        record["reader"] = {
            "pid": reader.pid, "command": reader.args, "start": process_start(reader.pid)
        }
"""
STATUS = """        reader = json.loads(STATE.read_text()).get("reader")
        if reader:
            start = process_start(reader["pid"])
            if not start or start != reader["start"]:
                raise RuntimeError("Output reader stopped. Restart this service.")
            print(f"Output reader PID {reader['pid']}")
"""
TRACE = """    if (ROOT / "trace-enabled").exists():
        environment["DOTS_TRACE_DIR"] = str(ROOT / "data" / "trace")
"""


def transform(script, reader, bridge, remove):
    replacements = [
        ('        with LOG.open("ab") as log:', PIPE.format(reader=reader)),
        ("        staged.write_text(", STATE + "        staged.write_text("),
        ('        print(f"Log: {LOG}")', STATUS + '        print(f"Log: {LOG}")'),
        (
            "if child.poll() is not None:",
            "if reader.poll() is not None or child.poll() is not None:",
        ),
    ]
    if bridge:
        before = "    previous = signal.signal(signal.SIGHUP, signal.SIG_IGN)"
        replacements.append((before, TRACE + before))
    for old, new in replacements:
        if remove:
            old, new = new, old
        if new in script and not (remove and old in script):
            continue
        if script.count(old) != 1:
            raise ValueError(f"Unexpected launcher: {old!r}")
        script = script.replace(old, new)
    return script


def install(workspace, remove=False):
    reader = workspace / READER
    changes = {}
    for name in LAUNCHERS:
        launcher = workspace / name
        script = launcher.read_text()
        result = transform(script, reader, name == BRIDGE, remove)
        compile(result, name, "exec")
        if result != script:
            changes[launcher] = result
    if not remove:
        source = Path(__file__).resolve().parents[1] / "src/dots_bridge/rotation.py"
        tmp = reader.with_suffix(".new")
        shutil.copyfile(source, tmp)
        tmp.chmod(0o700)
        tmp.replace(reader)
    for launcher, result in changes.items():
        tmp = launcher.with_suffix(".new")
        tmp.write_text(result)
        shutil.copymode(launcher, tmp)
        tmp.replace(launcher)
        print("Updated", launcher)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--remove", action="store_true")
    install(Path("/root/workspace"), parser.parse_args().remove)
