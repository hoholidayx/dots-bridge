"""Bounded Chat data URLs and Images multipart inputs. No external image fetching."""

from __future__ import annotations

import base64
import binascii
import hashlib
import io
import re
import struct
import zlib
from dataclasses import dataclass
from typing import Any

from anyio import to_thread
from PIL import Image
from starlette.datastructures import UploadFile
from starlette.formparsers import MultiPartException, MultiPartParser
from starlette.requests import Request

from ..artifacts import MAX_ARTIFACT_BYTES, OBJECT_CONTENT_TYPE
from ._openai_protocol import ProtocolError

IMAGE_MODEL = "dots-image"
IMAGE_BODY_BYTES = 28 * 1024 * 1024
MAX_PIXELS = 25_000_000
_FORMATS = {"PNG": "image/png", "JPEG": "image/jpeg", "WEBP": "image/webp"}
_DATA_URL = re.compile(r"data:(image/(?:png|jpeg|webp));base64,", re.ASCII | re.IGNORECASE)


@dataclass(frozen=True)
class InputImage:
    data: bytes
    mime: str
    md5: str
    sha256: str


async def bounded_body(request: Request, limit: int):
    length = request.headers.get("content-length")
    if length is not None:
        if not length.isascii() or not length.isdigit() or len(length) > 20:
            raise ProtocolError("Invalid Content-Length.")
        if int(length) > limit:
            raise ProtocolError("Request body too large.", status_code=413)
    size = 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > limit:
            raise ProtocolError("Request body too large.", status_code=413)
        yield chunk


def has_inline_image(part: Any) -> bool:
    """Check for inline data without decoding or uploading earlier messages."""
    if not isinstance(part, dict) or part.get("type") != "image_url":
        return False
    image = part.get("image_url")
    url = image.get("url") if isinstance(image, dict) else None
    match = _DATA_URL.match(url) if isinstance(url, str) else None
    return match is not None and match.end() < len(url)


def check_image(data: bytes, declared: str, param: str) -> str:
    """Check headers before allocating pixels. Verify PNG checksums and force a full decode."""
    try:
        with Image.open(io.BytesIO(data), formats=tuple(_FORMATS)) as image:
            # Pillow can identify an MPO container through its JPEG decoder.
            mime = _FORMATS.get(image.format)
            if mime is None:
                raise ProtocolError("Expected a static PNG, JPEG or WebP.", param=param)
            if declared not in (mime, OBJECT_CONTENT_TYPE):
                raise ProtocolError("Image type does not match its bytes.", param=param)
            if image.width * image.height > MAX_PIXELS:
                raise ProtocolError("Image exceeds the pixel limit.", param=param, status_code=413)
            if getattr(image, "is_animated", False) or getattr(image, "n_frames", 1) != 1:
                raise ProtocolError("Animated images are unsupported.", param=param)
            # Pillow's PNG verify stops at the IEND header, before its checksum.
            if mime == "image/png" and not data.endswith(b"\0\0\0\0IEND\xaeB\x60\x82"):
                raise ProtocolError("Invalid PNG ending.", param=param)
            image.verify()
        with Image.open(io.BytesIO(data), formats=tuple(_FORMATS)) as image:
            image.load()
        return mime
    except ProtocolError:
        raise
    except Image.DecompressionBombError:
        raise ProtocolError(
            "Image exceeds the pixel limit.", param=param, status_code=413
        ) from None
    except (
        OSError,
        ValueError,
        SyntaxError,
        EOFError,
        struct.error,
        IndexError,
        OverflowError,
        zlib.error,
    ):
        raise ProtocolError("Expected a valid static PNG, JPEG or WebP.", param=param) from None


def _input_image(data: bytes, declared: str, param: str) -> InputImage:
    mime = check_image(data, declared, param)
    digest = hashlib.md5(data, usedforsecurity=False).digest()
    return InputImage(
        data, mime, base64.b64encode(digest).decode(), hashlib.sha256(data).hexdigest()
    )


def decode_chat_images(parts: list[tuple[str, Any]]) -> list[InputImage]:
    """Budget the full batch before decoding any image."""
    encoded = []
    total = 0
    for param, part in parts:
        if not isinstance(part, dict) or part.get("detail", "auto") not in ("auto", "low", "high"):
            raise ProtocolError("Invalid image_url or detail.", param=param)
        url = part.get("url")
        match = _DATA_URL.match(url) if isinstance(url, str) else None
        if not match:
            raise ProtocolError(
                "Only base64 PNG, JPEG or WebP data URLs are supported.", param=param
            )
        length = len(url) - match.end()
        if not length or length % 4:
            raise ProtocolError("Invalid image base64.", param=param)
        total += length // 4 * 3 - int(url.endswith("=")) - int(url.endswith("=="))
        if total > MAX_ARTIFACT_BYTES:
            raise ProtocolError("Images exceed 20 MiB in total.", param=param, status_code=413)
        encoded.append((param, match.group(1).lower(), url, match.end()))

    images = []
    for param, mime, url, start in encoded:
        try:
            data = base64.b64decode(url[start:], validate=True)
        except (ValueError, binascii.Error):
            raise ProtocolError("Invalid image base64.", param=param) from None
        images.append(_input_image(data, mime, param))
    return images


def _field_name(name: str) -> str | None:
    return name if len(name) <= 64 and name.isidentifier() else None


def image_prompt(payload: dict[str, Any], *, multipart: bool = False) -> str:
    expected = {
        "model": IMAGE_MODEL,
        "n": "1" if multipart else 1,
        "stream": "false" if multipart else False,
        "quality": "auto",
        "size": "auto",
        "output_format": "png",
        "response_format": "b64_json",
    }
    for field, value in payload.items():
        if field == "prompt":
            continue
        if field not in expected:
            raise ProtocolError(
                "Unsupported image option.",
                param=_field_name(field),
            )
        if type(value) is not type(expected[field]) or value != expected[field]:
            raise ProtocolError(f"Only {field}={expected[field]} is supported.", param=field)
    prompt = payload.get("prompt")
    if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 16000:
        raise ProtocolError(
            "Expected a nonblank prompt of at most 16000 characters.", param="prompt"
        )
    try:
        prompt.encode()
    except UnicodeError:
        raise ProtocolError("Invalid prompt text.", param="prompt") from None
    return prompt


class _EditParser(MultiPartParser):
    # A truncated final part can otherwise look like a successful edit with fewer inputs.
    complete = False

    def on_end(self) -> None:
        self.complete = True


async def edit_input(request: Request) -> tuple[str, list[InputImage]]:
    if (
        request.headers.get("content-type", "").split(";")[0].strip().lower()
        != "multipart/form-data"
    ):
        raise ProtocolError("Expected multipart/form-data.", param="image")
    parser = _EditParser(
        request.headers,
        bounded_body(request, IMAGE_BODY_BYTES),
        max_files=4,
        max_fields=12,
        max_part_size=64 * 1024,
    )
    try:
        form = await parser.parse()
    except ProtocolError:
        raise
    except (MultiPartException, ValueError, LookupError):
        raise ProtocolError("Invalid multipart edit request.", param="image") from None
    try:
        if not parser.complete:
            raise ProtocolError("Incomplete multipart request.", param="image")
        fields = {}
        files = []
        for name, value in form.multi_items():
            if name in ("image", "image[]"):
                if not isinstance(value, UploadFile) or ("image" in form and "image[]" in form):
                    raise ProtocolError("Use image or image[] files.", param="image")
                files.append(value)
            elif isinstance(value, UploadFile) or name in fields:
                raise ProtocolError("Unexpected file or duplicate option.", param=_field_name(name))
            else:
                fields[name] = value
        prompt = image_prompt(fields, multipart=True)
        if not files:
            raise ProtocolError("Reference image required.", param="image")
        if sum(file.size or 0 for file in files) > MAX_ARTIFACT_BYTES:
            raise ProtocolError("Images exceed 20 MiB in total.", param="image", status_code=413)
        images = []
        for index, file in enumerate(files):
            declared = (file.content_type or OBJECT_CONTENT_TYPE).partition(";")[0].strip().lower()
            images.append(
                await to_thread.run_sync(
                    _input_image, await file.read(), declared, f"image[{index}]"
                )
            )
        return prompt, images
    finally:
        await form.close()
