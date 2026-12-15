"""Transfer verified images through native Bridge grants, never through the OpenAI API."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import re
from contextlib import asynccontextmanager
from typing import Any

import httpx

from ..artifacts import MAX_ARTIFACT_BYTES, OBJECT_CONTENT_TYPE
from ..client import AsyncBridgeClient
from ..errors import BridgeError
from ._image_inputs import InputImage, check_image
from ._openai_body import run_preparation
from ._openai_protocol import ProtocolError


def _invalid() -> BridgeError:
    return BridgeError(
        "image_invalid",
        "The Dot returned an invalid or unsupported attachment. Expected one new static PNG.",
        502,
    )


def _missing(reply: dict) -> BridgeError:
    # Describe the outcome without copying private text or links into SDK exceptions.
    if reply.get("reply_artifact_ids"):
        reason = "The Dot's final reply contained only non-image attachments."
    elif reply.get("reply"):
        reason = "The Dot returned text only, without an image attachment."
    else:
        reason = "The Dot's final reply was empty."
    return BridgeError(
        "image_missing",
        f"{reason} The Images API requires one PNG attachment. "
        f"Read the original reply via GET /api/messages/{reply['request_id']} on the Bridge.",
        502,
    )


def _transfer_error(upload: bool) -> BridgeError:
    if upload:
        return BridgeError("image_upload_failed", "Could not upload the reference image.", 502)
    return BridgeError("image_download_failed", "Could not retrieve the result image.", 502)


def _valid_id(value: Any) -> bool:
    return isinstance(value, str) and re.fullmatch(r"art_[0-9a-f]{32}", value) is not None


class ImageStorage:
    def __init__(self, bridge: AsyncBridgeClient, transport: httpx.AsyncBaseTransport):
        self.bridge = bridge
        self.transport = transport

    @asynccontextmanager
    async def _transfer(self, grant: dict, data: bytes | None = None):
        # Use an isolated transport directly: no client auth, cookies, redirects
        # or HTTPX request logs containing signed query parameters.
        upload = data is not None
        try:
            url = httpx.URL(grant["upload_url" if upload else "download_url"])
            if (
                url.scheme != "https"
                or url.userinfo
                or url.port is not None
                or not re.fullmatch(r"[0-9a-f]{32}\.r2\.cloudflarestorage\.com", url.host)
            ):
                raise _transfer_error(upload)
            headers = httpx.Headers(grant["required_headers"] if upload else {})
            if any(
                key in headers for key in ("authorization", "cookie", "proxy-authorization", "host")
            ):
                raise _transfer_error(upload)
            request = httpx.Request("PUT" if upload else "GET", url, headers=headers, content=data)
            async with asyncio.timeout(60):
                response = await self.transport.handle_async_request(request)
                try:
                    yield response
                finally:
                    await response.aclose()
        except (httpx.TransportError, TimeoutError):
            if upload:
                raise
            raise _transfer_error(False) from None
        except (KeyError, ValueError, TypeError, httpx.InvalidURL, httpx.HTTPError):
            raise _transfer_error(upload) from None

    async def upload(self, images: list[InputImage], key: str) -> list[str]:
        ids = []
        for index, image in enumerate(images):
            # Keep the slot key stable on replacement so Bridge detects a conflict.
            slot = hashlib.sha256(f"{key}:{index}".encode()).hexdigest()
            fields = dict(
                filename=f"{image.sha256}.{image.mime.split('/')[1]}",
                size_bytes=len(image.data),
                content_md5=image.md5,
                content_type=image.mime,
                idempotency_key="openai-image:" + slot,
            )
            original_id = None
            for attempt in range(2):
                grant = await self.bridge.request_artifact_upload(**fields)
                artifact_id = grant.get("artifact_id")
                if not _valid_id(artifact_id) or artifact_id in ids:
                    raise _transfer_error(True)
                if original_id is not None and original_id != artifact_id:
                    raise _transfer_error(True)
                original_id = artifact_id
                if grant.get("status") == "ready":
                    break
                if grant.get("status") != "pending":
                    raise _transfer_error(True)
                try:
                    async with self._transfer(grant, image.data) as response:
                        if response.is_success or response.status_code == 412:
                            break  # Bridge verifies the object before accepting the message.
                        if not attempt and response.status_code in (401, 403):
                            continue
                except (httpx.TransportError, TimeoutError):
                    if not attempt:
                        continue  # Lost PUT response. Regrant and retry with If-None-Match.
                raise _transfer_error(True)
            ids.append(artifact_id)
        return ids

    async def _download(self, artifact_id: str) -> tuple[bytes, str]:
        for attempt in range(2):
            try:
                grant = await self.bridge.get_artifact_download(artifact_id)
            except (BridgeError, httpx.HTTPError):
                raise _transfer_error(False) from None
            size = grant.get("size_bytes")
            mime = grant.get("content_type")
            if (
                grant.get("artifact_id") != artifact_id
                or type(size) is not int
                or not 0 <= size <= MAX_ARTIFACT_BYTES
                or not isinstance(mime, str)
            ):
                raise _invalid()
            async with self._transfer(grant) as response:
                if not attempt and response.status_code in (401, 403):
                    continue
                if response.status_code != 200:
                    raise _transfer_error(False)
                if response.headers.get("content-encoding", "identity") != "identity":
                    raise _invalid()
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    if len(body) + len(chunk) > size:
                        raise _invalid()
                    body.extend(chunk)
                if len(body) != size:
                    raise _invalid()
                return bytes(body), mime.partition(";")[0].strip().lower()
        raise _transfer_error(False)

    async def result(self, reply: dict, input_ids: list[str]) -> str:
        ids = reply.get("reply_artifact_ids", [])
        if (
            not isinstance(ids, list)
            or len(ids) > 4
            or any(not _valid_id(item) or item in input_ids for item in ids)
            or len(set(ids)) != len(ids)
        ):
            raise _invalid()
        encoded = None
        for artifact_id in ids:
            data, mime = await self._download(artifact_id)
            image = await run_preparation(_result_png, data, mime)
            del data
            if image is None:
                continue
            if encoded is not None:
                raise BridgeError(
                    "image_count_mismatch",
                    "The Dot returned multiple images. The Images API requires exactly one PNG.",
                    502,
                )
            encoded = image
        if encoded is None:
            raise _missing(reply)
        return encoded


def _result_png(data: bytes, mime: str) -> str | None:
    # Ignore only recognizable non-image sidecars. Unknown bytes must not
    # silently turn an ambiguous multi-attachment reply into a successful edit.
    if mime in ("application/pdf", OBJECT_CONTENT_TYPE) and data.startswith(b"%PDF-"):
        return None
    if mime.startswith("text/") or mime == "application/json":
        try:
            data.decode("utf-8")
        except UnicodeError:
            raise _invalid() from None
        return None
    if mime not in ("image/png", OBJECT_CONTENT_TYPE):
        raise _invalid()
    try:
        if check_image(data, mime, "image") != "image/png":
            raise _invalid()
    except ProtocolError:
        raise _invalid() from None
    return base64.b64encode(data).decode("ascii")
