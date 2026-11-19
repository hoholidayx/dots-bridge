import json
import os
import secrets
import shutil
import ssl
from pathlib import Path

import httpx
from dots_bridge import AsyncBridgeClient


def initialize(directory: Path, relay: Path, token: Path, port: int):
    if directory.exists() and any(directory.iterdir()):
        raise ValueError("Choose an empty service data directory")
    nas = json.loads((relay / "tunnel.json").read_text())
    key = token.read_text().strip()
    if not key:
        raise ValueError("Empty upstream token")
    ssl.create_default_context(cafile=str(relay / "dots-nas.crt"))
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    directory.chmod(0o700)
    shutil.copyfile(relay / "dots-nas.crt", directory / "nas.crt")
    (directory / "bridge.token").write_text(key + "\n")
    (directory / "host.token").write_text(secrets.token_urlsafe(48) + "\n")
    config = dict(
        mode="nas_https",
        nas_host=nas["nas_host"],
        nas_port=nas["nas_port"],
        port=port,
        channel="default",
        subscription_id=None,
    )
    (directory / "config.json").write_text(json.dumps(config, indent=2) + "\n")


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
    return Path(os.environ.get("DOTS_LOCAL_DIR", Path.cwd() / "local/dots-local-service")).resolve()
