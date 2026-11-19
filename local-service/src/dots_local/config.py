import json
import os
import secrets
import shutil
import ssl
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx
from dots_bridge import AsyncBridgeClient


def initialize(directory: Path, relay: Path, token: Path, port: int):
    if not 1 <= port <= 65535:
        raise ValueError("Invalid local port")
    if directory.exists() and any(directory.iterdir()):
        raise ValueError("Choose an empty service data directory")
    nas = json.loads((relay / "tunnel.json").read_text())
    key = token.read_text().strip()
    if not key:
        raise ValueError("Empty upstream token")
    ssl.create_default_context(cafile=str(relay / "dots-nas.crt"))
    config = dict(
        mode="nas_https",
        nas_host=nas["nas_host"],
        nas_port=nas["nas_port"],
        port=port,
        channel="default",
        subscription_id=None,
    )
    directory.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with TemporaryDirectory(dir=directory.parent) as temp:
        staging = Path(temp)
        shutil.copyfile(relay / "dots-nas.crt", staging / "nas.crt")
        (staging / "bridge.token").write_text(key + "\n")
        (staging / "host.token").write_text(secrets.token_urlsafe(48) + "\n")
        (staging / "config.json").write_text(json.dumps(config, indent=2) + "\n")
        for path in staging.iterdir():
            path.chmod(0o600)
        staging.rename(directory)


def upstream(directory, config):
    if config["mode"] == "nas_https":
        ctx = ssl.create_default_context(cafile=str(directory / "nas.crt"))
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        transport = httpx.AsyncHTTPTransport(verify=ctx, trust_env=False)
        url = f"https://{config['nas_host']}:{int(config['nas_port'])}"
    elif config["mode"] == "ssh_loopback":
        url = "http://127.0.0.1:18765"
        transport = httpx.AsyncHTTPTransport(trust_env=False)
    else:
        raise ValueError("Unknown upstream mode")
    return AsyncBridgeClient(
        url, api_key=(directory / "bridge.token").read_text().strip(), transport=transport
    )


def settings(directory):
    return json.loads((directory / "config.json").read_text())


def default_directory():
    project = Path(sys.prefix).resolve().parent
    workspace = project.parent.parent if (project / "manage.py").is_file() else Path.cwd()
    return Path(os.environ.get("DOTS_LOCAL_DIR", workspace / "local/dots-local-service")).resolve()
