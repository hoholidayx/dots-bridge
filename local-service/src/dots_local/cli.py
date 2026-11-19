import argparse
import os
from pathlib import Path

import uvicorn

from .config import default_directory, initialize, settings


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", type=Path, default=default_directory())
    sub = parser.add_subparsers(dest="action", required=True)
    init = sub.add_parser("init")
    init.add_argument("--relay", type=Path, required=True)
    init.add_argument("--bridge-token-file", type=Path, required=True)
    init.add_argument("--port", type=int, default=18767)
    sub.add_parser("serve")
    a = parser.parse_args()
    d = a.data.resolve()
    if a.action == "init":
        initialize(d, a.relay, a.bridge_token_file, a.port)
    else:
        from .api import create_app

        uvicorn.run(create_app(d), host="127.0.0.1", port=settings(d)["port"], access_log=False)


if __name__ == "__main__":
    main()
