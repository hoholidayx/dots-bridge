"""Call the optional dots image endpoints with the official OpenAI Python SDK."""

import argparse
import base64
import os
import sys
from pathlib import Path
from uuid import uuid4

from openai import APIStatusError, OpenAI

TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}


def reference(path: Path) -> tuple[str, bytes, str]:
    mime = TYPES.get(path.suffix.lower())
    if not mime:
        raise ValueError(f"Expected a PNG, JPEG or WebP file: {path}")
    return path.name, path.read_bytes(), mime


def run(client: OpenAI, args: argparse.Namespace) -> None:
    files = [reference(path) for path in args.images]
    key = args.key or uuid4().hex
    print(f"Idempotency-Key: {key}", file=sys.stderr, flush=True)
    headers = {"Idempotency-Key": key}
    if args.action == "chat":
        parts = [{"type": "text", "text": args.prompt}] if args.prompt else []
        for _, data, mime in files:
            url = f"data:{mime};base64," + base64.b64encode(data).decode("ascii")
            parts.append({"type": "image_url", "image_url": {"url": url}})
        result = client.chat.completions.create(
            model="dots",
            messages=[{"role": "user", "content": parts}],
            stream=args.stream,
            extra_headers=headers,
        )
        if args.stream:
            for chunk in result:
                if chunk.choices:
                    print(chunk.choices[0].delta.content or "", end="", flush=True)
            print()
        else:
            print(result.choices[0].message.content)
        return

    options = dict(model="dots-image", prompt=args.prompt, extra_headers=headers)
    if args.action == "generate":
        response = client.images.with_raw_response.generate(**options)
    else:
        response = client.images.with_raw_response.edit(image=files, **options)
    print("X-Dots-Request-ID:", response.headers["x-dots-request-id"], file=sys.stderr)
    png = base64.b64decode(response.parse().data[0].b64_json, validate=True)
    with args.output.open("xb") as output:
        output.write(png)
    print(args.output)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["chat", "generate", "edit"])
    parser.add_argument("images", nargs="*", type=Path)
    parser.add_argument("--base-url", default="http://127.0.0.1:8766/v1")
    parser.add_argument("--key", help="Reuse the original Idempotency-Key for a retry")
    parser.add_argument("--prompt", help="Omit for image-only chat")
    parser.add_argument("--stream", action="store_true", help="Stream Chat progress and reply")
    parser.add_argument("--output", type=Path, default=Path("result.png"))
    args = parser.parse_args()
    if args.action == "generate" and args.images:
        parser.error("Use edit for reference images")
    if args.action != "generate" and not 1 <= len(args.images) <= 4:
        parser.error("Supply one to four reference images")
    if args.action != "chat":
        if not args.prompt or args.stream:
            parser.error("Images requires --prompt and does not support --stream")
        if args.output.exists():
            parser.error("Choose a new --output path")
    if not os.environ.get("DOTS_BRIDGE_API_KEY"):
        parser.error("Set DOTS_BRIDGE_API_KEY to the Bridge key")

    with OpenAI(
        base_url=args.base_url,
        api_key=os.environ["DOTS_BRIDGE_API_KEY"],
        max_retries=0,
        timeout=660,
    ) as client:
        try:
            run(client, args)
        except APIStatusError as error:
            request_id = error.response.headers.get("x-dots-request-id", "unknown")
            summary = f"HTTP {error.status_code}, {error.code}, request {request_id}"
            if isinstance(error.body, dict) and error.body.get("message"):
                summary += f"\n{error.body['message']}"
            raise SystemExit(summary) from None


if __name__ == "__main__":
    main()
