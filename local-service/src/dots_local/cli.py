import argparse
import json
import os
import sys
from pathlib import Path

import httpx
import uvicorn

from .config import default_directory, initialize, settings
from .store import Store


def parser():
    p = argparse.ArgumentParser()
    p.add_argument("--data", type=Path, default=default_directory())
    p.add_argument("--token-file", type=Path)
    p.add_argument("--port", type=int, help="Local API port for a standalone host")
    sub = p.add_subparsers(dest="action", required=True)
    init = sub.add_parser("init")
    init.add_argument("--relay", type=Path, required=True)
    init.add_argument("--bridge-token-file", type=Path, required=True)
    init.add_argument("--port", type=int, default=18767)
    sub.add_parser("serve")
    sub.add_parser("host").add_subparsers(dest="operation", required=True).add_parser(
        "takeover"
    ).add_argument("--output", type=Path, required=True)
    send = sub.add_parser("send")
    send.add_argument("text", nargs="?", default="")
    send.add_argument("--key", required=True)
    send.add_argument("--correlation-id")
    send.add_argument("--attachment", action="append", default=[])
    sub.add_parser("status").add_argument("message", nargs="?")
    sub.add_parser("inbox").add_argument("--wait", type=int, default=0)
    sub.add_parser("ack").add_argument("sequence", type=int)
    sub.add_parser("upload").add_argument("file", type=Path)
    dl = sub.add_parser("download")
    dl.add_argument("id")
    dl.add_argument("output", type=Path)
    return p


def host_command(a, d):
    token = (a.token_file or d / "host.token").read_text().strip()
    port = a.port or settings(d)["port"]
    with httpx.Client(
        base_url=f"http://127.0.0.1:{port}/v1/",
        headers={"Authorization": "Bearer " + token},
        trust_env=False,
        timeout=40,
    ) as c:
        if a.action == "send":
            res = c.post(
                "messages",
                json=dict(
                    text=a.text,
                    artifact_ids=a.attachment,
                    idempotency_key=a.key,
                    correlation_id=a.correlation_id,
                ),
            )
        elif a.action == "status":
            res = c.get("messages/" + a.message if a.message else "status")
        elif a.action == "inbox":
            res = c.get("events", params={"wait": a.wait})
        elif a.action == "ack":
            res = c.post("events/ack", json={"sequence": a.sequence})
        elif a.action == "upload":
            with a.file.open("rb") as f:
                res = c.post("attachments", params={"filename": a.file.name}, content=f)
        else:
            res = c.get("attachments/" + a.id)
            if res.is_success:
                with a.output.open("xb") as f:
                    f.write(res.content)
                return
        print(json.dumps(res.json(), ensure_ascii=False))
        if not res.is_success:
            raise SystemExit(1)


def main():
    os.umask(0o077)
    a = parser().parse_args()
    d = a.data.resolve()
    if a.action == "init":
        initialize(d, a.relay, a.bridge_token_file, a.port)
    elif a.action == "serve":
        from .api import create_app

        uvicorn.run(
            create_app(d),
            host="127.0.0.1",
            port=settings(d)["port"],
            access_log=False,
            timeout_graceful_shutdown=5,
        )
    elif a.action == "host":
        s = Store(d)
        try:
            s.takeover(a.output)
        finally:
            s.db.close()
    else:
        host_command(a, d)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, httpx.RequestError) as error:
        sys.exit(type(error).__name__ + ": " + str(error))
