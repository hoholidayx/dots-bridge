#!/usr/bin/env python3
"""Run Bridge cleanup as the service account when installed as runtime/cleanup."""

import json
import os
import runpy
import stat
import subprocess
import sys
from pathlib import Path


def main() -> int:
    runtime = Path(__file__).resolve().parent
    if os.geteuid() != 0:
        sys.exit("Run the cleanup launcher as root, like the service manager.")
    service = runpy.run_path(str(runtime / "service"))
    account = service["ACCOUNT"]
    env = {"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": account.pw_dir}
    credentials = runtime / "r2-credentials.json"
    if credentials.exists():
        info = credentials.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o077:
            sys.exit("R2 credentials must be a private root-owned file.")
        values = json.loads(credentials.read_text())
        for name in ("DOTS_BRIDGE_R2_ACCESS_KEY_ID", "DOTS_BRIDGE_R2_SECRET_ACCESS_KEY"):
            value = values.get(name)
            if not isinstance(value, str) or not value:
                sys.exit("R2 credential settings are incomplete.")
            env[name] = value
        env["HTTPS_PROXY"] = "http://127.0.0.1:17892"
    args = [
        str(runtime / "venv/bin/python"),
        "-m",
        "dots_bridge",
        "--config",
        str(runtime / "bridge.toml"),
        "cleanup",
        *sys.argv[1:],
    ]
    return subprocess.run(
        args,
        cwd=service["REPO"],
        env=env,
        stdin=subprocess.DEVNULL,
        user=account.pw_uid,
        group=account.pw_gid,
        extra_groups=[],
        umask=0o077,
        check=False,
    ).returncode


if __name__ == "__main__":
    raise SystemExit(main())
