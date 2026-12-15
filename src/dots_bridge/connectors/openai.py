"""OpenAI-compatible endpoints backed by the bridge's public HTTP client.

This is a separate ASGI application. It does not mount or operate the MCP server,
open its database, or call the OpenAI API.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import secrets
import time
import uuid
from contextlib import asynccontextmanager
from typing import Any, Literal
from urllib.parse import urlsplit

import httpx
from anyio import CancelScope
from starlette.applications import Starlette
from starlette.requests import HTTPConnection, Request
from starlette.responses import JSONResponse, StreamingResponse
from starlette.routing import Route, WebSocketRoute
from starlette.websockets import WebSocket, WebSocketDisconnect

from ..client import AsyncBridgeClient, ReplyTimeoutError, RequestCancelledError, _positive
from ..errors import BridgeError
from ..models import MessageInput
from ._image_inputs import (
    IMAGE_BODY_BYTES,
    IMAGE_MODEL,
    InputImage,
    decode_chat_images,
    edit_input,
    has_inline_image,
    image_prompt,
)
from ._image_storage import ImageStorage
from ._openai_body import MAX_REQUEST_BYTES, PreparationPool, bounded_body, run_preparation
from ._openai_protocol import (
    ProtocolError,
    ResponseEventStream,
    chat_chunks,
    chat_completion,
    latest_chat_text,
    latest_response_text,
)
from ._pi_compat import MAX_PI_SUMMARY_BYTES, is_pi_summary
from ._websocket_push import WebSocketPushSession

MAX_QUEUED_RESPONSES = 16
HEARTBEAT_SECONDS = 15.0
logger = logging.getLogger(__name__)


def _log_token(value: Any) -> str:
    """Keep upstream identifiers and error codes out of free-form log messages."""
    if value is None:
        return "-"
    if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_.:-]{1,200}", value):
        return value
    return "invalid"


def _log_lifecycle(
    event: str,
    *,
    protocol: str,
    started: float,
    reply_timeout: float,
    request_id: str | None = None,
    code: str | None = None,
    error_type: str | None = None,
) -> None:
    fields = {
        "event": event,
        "protocol": protocol,
        "request_id": _log_token(request_id),
        "code": _log_token(code),
        "elapsed": round(max(0.0, time.monotonic() - started), 3),
        "reply_timeout": reply_timeout,
        "error_type": _log_token(error_type),
    }
    logger.log(
        logging.WARNING if event == "request_error" else logging.INFO,
        "event=%s protocol=%s request_id=%s code=%s elapsed=%.3fs reply_timeout=%.3fs%s",
        fields["event"],
        fields["protocol"],
        fields["request_id"],
        fields["code"],
        fields["elapsed"],
        fields["reply_timeout"],
        "" if error_type is None else " error_type=" + fields["error_type"],
        extra=fields,
    )


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def _reject_constant(value: str) -> None:
    raise ValueError("Non-finite JSON number")


def _parse_json(raw: str | bytes | bytearray, limit: int = MAX_REQUEST_BYTES) -> dict[str, Any]:
    size = len(raw.encode() if isinstance(raw, str) else raw)
    if size > limit:
        raise ProtocolError("Request body too large.", status_code=413)
    try:
        result = json.loads(raw, parse_constant=_reject_constant)
    except (ValueError, UnicodeError, RecursionError):
        raise ProtocolError("Expected a valid JSON object.") from None
    if not isinstance(result, dict):
        raise ProtocolError("Expected a JSON object.")
    return result


async def _read_body(request: Request, limit: int) -> bytearray:
    body = bytearray()
    async for chunk in bounded_body(request, limit):
        body.extend(chunk)
    return body


def _parse_chat(
    body: bytearray, limit: int, allow_empty_checkpoint: bool, model: str
) -> tuple[str | None, str, bool, bool, list[tuple[str, Any]]]:
    """Validate before applying sub-budgets. Keep large histories off the event loop."""
    payload = _parse_json(body, limit)
    _options(payload)
    requested_model = _model(payload, model)
    if requested_model == IMAGE_MODEL:
        raise ProtocolError("Use the Images API for dots-image.", param="model")
    stream = payload.get("stream", False)
    if not isinstance(stream, bool):
        raise ProtocolError("stream must be a boolean.", param="stream")
    options = payload.get("stream_options")
    if options is not None and not isinstance(options, dict):
        raise ProtocolError("stream_options must be an object.", param="stream_options")
    include_usage = (options or {}).get("include_usage", False)
    if not isinstance(include_usage, bool):
        raise ProtocolError(
            "include_usage must be a boolean.", param="stream_options.include_usage"
        )
    messages = payload.get("messages")
    if is_pi_summary(messages):
        if len(body) > (MAX_PI_SUMMARY_BYTES if allow_empty_checkpoint else MAX_REQUEST_BYTES):
            raise ProtocolError("Request body too large.", status_code=413)
        if not allow_empty_checkpoint:
            raise ProtocolError(
                "Pi compaction is disabled. Handle compaction locally.",
                param="messages",
                code="pi_compaction_disabled",
            )
        return None, requested_model, stream, include_usage, []

    parts = []
    text = latest_chat_text(payload, images=parts if limit == IMAGE_BODY_BYTES else None)
    # Only inline images, including those in ignored history, allow a larger body.
    if len(body) > MAX_REQUEST_BYTES and (
        limit != IMAGE_BODY_BYTES
        or not any(
            has_inline_image(part)
            for message in messages
            if isinstance(message, dict) and isinstance(message.get("content"), list)
            for part in message["content"]
        )
    ):
        raise ProtocolError("Text request exceeds 300 KiB.", status_code=413)
    return text, requested_model, stream, include_usage, parts


def _empty_checkpoint(model: str, stream: bool, include_usage: bool):
    completion_id = "chatcmpl-" + uuid.uuid4().hex
    created = int(time.time())
    if not stream:
        return JSONResponse(
            chat_completion("", completion_id=completion_id, created=created, model=model)
        )
    chunks = chat_chunks("", completion_id=completion_id, created=created, model=model)
    if include_usage:
        chunks.append({**chunks[0], "choices": [], "usage": None})
    body = "".join("data: " + _json(chunk) + "\n\n" for chunk in chunks) + "data: [DONE]\n\n"
    return StreamingResponse(
        iter([body]),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


def _chat_reply(text: str, artifacts: list[str], request_id: str) -> str:
    if text or not artifacts:
        return text
    return (
        f"Dots returned {len(artifacts)} attachment(s) without text. "
        f"Retrieve reply_artifact_ids via GET /api/messages/{request_id} on the bridge."
    )


def _authorize(connection: HTTPConnection, api_key: str) -> None:
    if not api_key:
        return
    scheme, _, token = connection.headers.get("authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not secrets.compare_digest(token.encode(), api_key.encode()):
        raise ProtocolError("Invalid API key.", status_code=401, code="invalid_api_key")
    origin = connection.headers.get("origin")
    if origin is not None:
        expected_scheme = "https" if connection.url.scheme in {"https", "wss"} else "http"
        expected = f"{expected_scheme}://{connection.url.netloc}"
        if origin.rstrip("/") != expected:
            raise ProtocolError("Cross-origin requests are not allowed.", status_code=403)


def _model(payload: dict[str, Any], default: str) -> str:
    model = payload.get("model", default)
    if not isinstance(model, str) or not model.strip() or len(model) > 128:
        raise ProtocolError(
            "model must be a nonempty string of up to 128 characters.", param="model"
        )
    try:
        model.encode("utf-8")
    except UnicodeError:
        raise ProtocolError("model must contain valid Unicode text.", param="model") from None
    return model


def _options(payload: dict[str, Any], *, websocket: bool = False) -> None:
    if "n" in payload and (type(payload["n"]) is not int or payload["n"] != 1):
        raise ProtocolError("Only n=1 is supported.", param="n")
    # Chat clients may attach tools to every turn. Only latest_chat_text selects
    # input for Dot. Keep the existing Responses WebSocket validation separate.
    if websocket:
        for key in ("tools", "functions"):
            if payload.get(key) not in (None, []):
                raise ProtocolError("Client-supplied tools are not supported.", param=key)
        for key in ("tool_choice", "function_call"):
            if payload.get(key) not in (None, "none", "auto"):
                raise ProtocolError("Client-side tool calling is not supported.", param=key)
    if payload.get("modalities") not in (None, ["text"]):
        raise ProtocolError("Only text output is supported.", param="modalities")
    if payload.get("audio") is not None:
        raise ProtocolError("Audio output is not supported.", param="audio")
    output_format = payload.get("response_format")
    if output_format not in (None, {"type": "text"}):
        raise ProtocolError("Structured output is not supported.", param="response_format")
    text_options = payload.get("text")
    if text_options is not None:
        if not isinstance(text_options, dict):
            raise ProtocolError("text must be an object.", param="text")
        if text_options.get("format") not in (None, {"type": "text"}):
            raise ProtocolError("Structured output is not supported.", param="text.format")
    if websocket and payload.get("background") not in (None, False):
        raise ProtocolError("background responses are not supported.", param="background")
    if websocket and payload.get("generate") not in (None, True):
        raise ProtocolError("Warmup without generation is not supported.", param="generate")


def _idempotency_key(connection: HTTPConnection) -> str | None:
    key = connection.headers.get("idempotency-key")
    if key is None:
        return None
    if not key.strip() or len(key) > 128:
        raise ProtocolError("Idempotency-Key must contain 1 to 128 characters.")
    return "openai:" + hashlib.sha256(key.encode()).hexdigest()


def _error(error: Exception, request_id: str | None = None) -> tuple[int, dict[str, Any]]:
    if isinstance(error, ProtocolError):
        result = error.as_dict()
        status = error.status_code
        if status == 401:
            result["type"] = "authentication_error"
    elif isinstance(error, ReplyTimeoutError):
        status = 504
        request_id = error.request_id
        result = {
            "message": "Timed out waiting for dots. The request remains queued or running; "
            "use request_id to inspect it before sending again.",
            "type": "server_error",
            "param": None,
            "code": "bridge_reply_timeout",
        }
    elif isinstance(error, BridgeError):
        # Authentication here belongs to the upstream bridge, not this API caller.
        status = (
            error.status_code if error.status_code in {400, 404, 409, 410, 413, 422, 429} else 502
        )
        if status == 422:
            status = 400
        result = {
            "message": error.message,
            "type": "invalid_request_error" if status < 500 else "server_error",
            "param": None,
            "code": error.code,
        }
    else:
        status = 502
        result = {
            "message": "The bridge could not be reached. Inspect its status before retrying.",
            "type": "server_error",
            "param": None,
            "code": "bridge_unavailable",
        }
    if request_id is not None:
        result["request_id"] = request_id
    return status, {"error": result}


def _error_response(error: Exception, request_id: str | None = None) -> JSONResponse:
    status, body = _error(error, request_id)
    # The upstream may already have persisted the request. Official SDKs honor
    # this header instead of retrying a timeout and enqueueing a second job.
    headers = {"x-should-retry": "false"}
    if status == 401:
        headers["WWW-Authenticate"] = "Bearer"
    if body["error"].get("request_id"):
        headers["X-Dots-Request-ID"] = body["error"]["request_id"]
    return JSONResponse(body, status_code=status, headers=headers)


def _log_failure(
    error: Exception,
    *,
    protocol: str,
    started: float,
    reply_timeout: float,
    request_id: str | None = None,
) -> tuple[int, dict[str, Any]]:
    status, body = _error(error, request_id)
    _log_lifecycle(
        "request_error",
        protocol=protocol,
        started=started,
        reply_timeout=reply_timeout,
        request_id=body["error"].get("request_id"),
        code=body["error"]["code"],
        error_type=type(error).__name__,
    )
    return status, body


async def _cancel(task: asyncio.Task) -> None:
    if not task.done():
        task.cancel()
    await asyncio.gather(task, return_exceptions=True)


def create_openai_connector(
    bridge_url: str = "http://127.0.0.1:8765",
    *,
    api_key: str = "",
    channel: str = "default",
    subscription_id: str | None = None,
    reply_timeout: float = 600,
    model: str = "dots",
    client: AsyncBridgeClient | None = None,
    chat_images: bool = False,
    pi_compaction: Literal["reject", "empty"] = "reject",
    image_generations: bool = False,
    image_edits: bool = False,
    storage_transport: httpx.AsyncBaseTransport | None = None,
) -> Starlette:
    """Create a separately served OpenAI-compatible bridge client.

    A nonempty ``api_key`` authenticates this connector and upstream requests.
    With no key, keep the connector private. Caller credentials are ignored.
    A supplied client remains owned by its caller. Replies are read by request
    ID. Opt-in WebSocket push uses a separate, explicitly acknowledged consumer.
    Image features are independently opt-in. A supplied storage transport
    remains caller-owned and receives only signed R2 requests.
    Only opt into empty Pi checkpoints on a dedicated instance where the
    caller accepts losing earlier context from the active conversation.
    """
    if pi_compaction not in ("reject", "empty"):
        raise ValueError("pi_compaction must be 'reject' or 'empty'")
    allow_empty_checkpoint = pi_compaction == "empty"
    chat_limit = MAX_PI_SUMMARY_BYTES if allow_empty_checkpoint else MAX_REQUEST_BYTES
    if chat_images:
        chat_limit = IMAGE_BODY_BYTES
    if not isinstance(api_key, str) or (api_key and not api_key.strip()):
        raise ValueError("api_key must be empty or a nonblank string")
    parsed_url = urlsplit(bridge_url)
    if parsed_url.scheme not in {"http", "https"} or not parsed_url.hostname:
        raise ValueError("bridge_url must be an HTTP or HTTPS URL")
    if parsed_url.username or parsed_url.password or parsed_url.query or parsed_url.fragment:
        raise ValueError("bridge_url must not contain credentials, a query, or a fragment")
    reply_timeout = _positive(reply_timeout, "reply_timeout")
    MessageInput(text="validate", channel=channel, subscription_id=subscription_id)
    _model({"model": model}, "dots")
    if model == IMAGE_MODEL:
        raise ValueError("dots-image is reserved for Images")
    bridge_client = client if client is not None else AsyncBridgeClient(bridge_url, api_key=api_key)
    push_consumers: set[str] = set()
    # Bound peak memory during large JSON parsing, uploads and result retrieval. Never
    # hold a slot while waiting for Dot: a later request can supersede this one.
    image_pool = PreparationPool()
    chat_pool = image_pool if chat_images else PreparationPool()
    images_enabled = image_generations or image_edits
    storage = None
    if chat_images or images_enabled:
        storage = ImageStorage(bridge_client, storage_transport or httpx.AsyncHTTPTransport())

    @asynccontextmanager
    async def lifespan(app):
        try:
            yield
        finally:
            if storage is not None and storage_transport is None:
                await storage.transport.aclose()
            if client is None:
                await bridge_client.aclose()

    async def health(request: Request):
        return JSONResponse({"status": "ok", "service": "dots-bridge-openai"})

    async def models(request: Request):
        _authorize(request, api_key)
        names = [model, IMAGE_MODEL] if images_enabled else [model]
        return JSONResponse(
            {
                "object": "list",
                "data": [
                    {"id": name, "object": "model", "created": 0, "owned_by": "dots-bridge"}
                    for name in names
                ],
            }
        )

    async def enqueue(
        text: str,
        requested_model: str,
        protocol: str,
        key: str | None = None,
        artifact_ids: list[str] | None = None,
    ):
        result = await bridge_client.send_message(
            text,
            channel=channel,
            subscription_id=subscription_id,
            metadata={"connector": "openai", "protocol": protocol, "model": requested_model},
            idempotency_key=key,
            **({"artifact_ids": artifact_ids} if artifact_ids else {}),
        )
        request_id = result.get("request_id")
        if not isinstance(request_id, str) or not request_id:
            raise BridgeError("invalid_response", "Bridge did not return a request ID.", 502)
        return request_id

    async def upload(images: list[InputImage], key: str | None) -> tuple[str | None, list[str]]:
        if not images:
            return key, []
        assert storage is not None
        key = key or "openai:" + uuid.uuid4().hex
        return key, await storage.upload(images, key)

    async def wait_connected(request: Request, awaitable):
        task = asyncio.create_task(awaitable)
        try:
            while not task.done():
                await asyncio.wait({task}, timeout=0.5)
                if await request.is_disconnected():
                    return None
            return await task
        finally:
            await _cancel(task)

    async def prepare_chat(request: Request):
        body = await _read_body(request, chat_limit)
        if len(body) > MAX_REQUEST_BYTES:
            parsed = await run_preparation(
                _parse_chat, body, chat_limit, allow_empty_checkpoint, model
            )
        else:
            parsed = _parse_chat(body, chat_limit, allow_empty_checkpoint, model)
        del body
        text, requested_model, stream, include_usage, parts = parsed
        images = await run_preparation(decode_chat_images, parts) if parts else []
        return text, requested_model, stream, include_usage, images

    async def image_result(request_id: str, input_ids: list[str]):
        assert storage is not None
        try:
            async with asyncio.timeout(reply_timeout):
                result = await bridge_client.wait_for_reply(request_id, timeout=reply_timeout)
                if result.get("request_id") != request_id:
                    raise BridgeError("invalid_response", "Reply request ID mismatch.", 502)
                async with image_pool.slots:
                    encoded = await storage.result(result, input_ids)
                    response = await run_preparation(
                        JSONResponse, {"created": int(time.time()), "data": [{"b64_json": encoded}]}
                    )
                    response.headers["X-Dots-Request-ID"] = request_id
                    return response
        except TimeoutError:
            raise ReplyTimeoutError(request_id) from None

    async def images(request: Request):
        edit = request.url.path.endswith("/edits")
        protocol = "images.edits" if edit else "images.generations"
        started = time.monotonic()
        request_id = None
        try:
            _authorize(request, api_key)
            key = _idempotency_key(request)
            input_ids = []
            if edit:
                async with image_pool.admit(request, IMAGE_BODY_BYTES):
                    prompt, references = await edit_input(request)
                    key, input_ids = await upload(references, key)
                    del references
            else:
                async with image_pool.admit(request, MAX_REQUEST_BYTES):
                    prompt = image_prompt(_parse_json(await _read_body(request, MAX_REQUEST_BYTES)))
            request_id = await enqueue(prompt, IMAGE_MODEL, protocol, key, input_ids)
            _log_lifecycle(
                "request_accepted",
                protocol=protocol,
                started=started,
                reply_timeout=reply_timeout,
                request_id=request_id,
            )
            result = await wait_connected(request, image_result(request_id, input_ids))
            if result is None:
                return JSONResponse({}, status_code=499)
            _log_lifecycle(
                "final_received",
                protocol=protocol,
                started=started,
                reply_timeout=reply_timeout,
                request_id=request_id,
            )
            return result
        except (ProtocolError, BridgeError, ReplyTimeoutError, httpx.HTTPError) as error:
            _log_failure(
                error,
                protocol=protocol,
                started=started,
                reply_timeout=reply_timeout,
                request_id=request_id,
            )
            return _error_response(error, request_id)

    async def completions(request: Request):
        request_id = None
        started = time.monotonic()
        created = int(time.time())
        protocol = "chat.completions"
        try:
            _authorize(request, api_key)
            key = _idempotency_key(request)
            async with chat_pool.admit(request, chat_limit):
                text, requested_model, stream, include_usage, references = await prepare_chat(
                    request
                )
                if text is None:
                    _log_lifecycle(
                        "pi_compaction_empty",
                        protocol=protocol,
                        started=started,
                        reply_timeout=reply_timeout,
                    )
                    return _empty_checkpoint(requested_model, stream, include_usage)
                key, input_ids = await upload(references, key)
                del references
            if stream:
                protocol = "chat.completions.stream"
            request_id = await enqueue(text, requested_model, "chat.completions", key, input_ids)
            _log_lifecycle(
                "request_accepted",
                protocol=protocol,
                started=started,
                reply_timeout=reply_timeout,
                request_id=request_id,
            )
            completion_id = "chatcmpl-" + request_id
            created = int(time.time())
            if stream:
                return StreamingResponse(
                    completion_stream(
                        request_id,
                        completion_id,
                        created,
                        requested_model,
                        include_usage,
                        started,
                    ),
                    media_type="text/event-stream",
                    headers={
                        "Cache-Control": "no-cache",
                        "X-Accel-Buffering": "no",
                        "X-Dots-Request-ID": request_id,
                    },
                )
            result = await wait_connected(
                request, bridge_client.wait_for_reply(request_id, timeout=reply_timeout)
            )
            if result is None:
                return JSONResponse({}, status_code=499)
            if not isinstance(result.get("reply"), str):
                raise BridgeError("invalid_response", "Bridge did not return a text reply.", 502)
            answer = _chat_reply(result["reply"], result.get("reply_artifact_ids", []), request_id)
            _log_lifecycle(
                "final_received",
                protocol=protocol,
                started=started,
                reply_timeout=reply_timeout,
                request_id=request_id,
            )
            return JSONResponse(
                chat_completion(
                    answer, completion_id=completion_id, created=created, model=requested_model
                ),
                headers={"X-Dots-Request-ID": request_id},
            )
        except RequestCancelledError as error:
            _log_lifecycle(
                "request_cancelled",
                protocol=protocol,
                started=started,
                reply_timeout=reply_timeout,
                request_id=error.request_id,
                code=error.code,
            )
            result = chat_completion(
                "",
                completion_id="chatcmpl-" + error.request_id,
                created=created,
                model=requested_model,
            )
            result["dots_bridge"] = {
                "kind": "cancel",
                "request_id": error.request_id,
                "superseded_by": error.superseded_by,
            }
            return JSONResponse(result, headers={"X-Dots-Request-ID": error.request_id})
        except (ProtocolError, BridgeError, ReplyTimeoutError, httpx.HTTPError) as error:
            _log_failure(
                error,
                protocol=protocol,
                started=started,
                reply_timeout=reply_timeout,
                request_id=request_id,
            )
            return _error_response(error, request_id)

    async def completion_stream(
        request_id, completion_id, created, requested_model, include_usage, started
    ):
        messages = bridge_client.iter_responses(request_id, timeout=reply_timeout)
        task = asyncio.create_task(anext(messages))
        try:
            opening = chat_chunks(
                "", completion_id=completion_id, created=created, model=requested_model
            )[0]
            yield "data: " + _json(opening) + "\n\n"
            while True:
                await asyncio.wait({task}, timeout=HEARTBEAT_SECONDS)
                if not task.done():
                    yield ": keep-alive\n\n"
                    continue
                try:
                    message = await task
                except StopAsyncIteration:
                    raise BridgeError(
                        "invalid_response", "Response ended before a final reply.", 502
                    ) from None
                _log_lifecycle(
                    "request_cancelled"
                    if message.kind == "cancel"
                    else "final_received"
                    if message.kind == "reply"
                    else "progress_received",
                    protocol="chat.completions.stream",
                    started=started,
                    reply_timeout=reply_timeout,
                    request_id=request_id,
                    code="request_cancelled" if message.kind == "cancel" else None,
                )
                text = message.text
                if message.kind == "reply":
                    text = _chat_reply(text, message.artifact_ids, request_id)
                elif message.kind == "progress":
                    text += "\n\n"
                chunks = chat_chunks(
                    text, completion_id=completion_id, created=created, model=requested_model
                )
                chunk = chunks[1]
                chunk["dots_bridge"] = {
                    "kind": message.kind,
                    "request_id": message.request_id,
                    "message_id": message.id,
                    "sequence": message.sequence,
                    **(
                        {"superseded_by": message.superseded_by} if message.kind == "cancel" else {}
                    ),
                }
                yield "data: " + _json(chunk) + "\n\n"
                if message.kind in {"reply", "cancel"}:
                    yield "data: " + _json(chunks[2]) + "\n\n"
                    break
                task = asyncio.create_task(anext(messages))
            if include_usage:
                yield "data: " + _json({**opening, "choices": [], "usage": None}) + "\n\n"
        except (BridgeError, ReplyTimeoutError, httpx.HTTPError) as error:
            _, body = _log_failure(
                error,
                protocol="chat.completions.stream",
                started=started,
                reply_timeout=reply_timeout,
                request_id=request_id,
            )
            yield "data: " + _json(body) + "\n\n"
        finally:
            with CancelScope(shield=True):
                await _cancel(task)
                await messages.aclose()
        yield "data: [DONE]\n\n"

    async def responses(socket: WebSocket):
        connected = time.monotonic()
        try:
            _authorize(socket, api_key)
        except ProtocolError as error:
            _log_failure(
                error,
                protocol="responses.websocket",
                started=connected,
                reply_timeout=reply_timeout,
            )
            if "websocket.http.response" in socket.scope.get("extensions", {}):
                await socket.send_denial_response(_error_response(error))
            else:
                await socket.close(code=1008)
            return
        await socket.accept()
        queue: asyncio.Queue = asyncio.Queue(maxsize=MAX_QUEUED_RESPONSES)
        send_lock = asyncio.Lock()

        async def send_event(event):
            async with send_lock:
                await socket.send_text(_json(event))

        push_session = WebSocketPushSession(
            bridge_client,
            channel=channel,
            send_event=send_event,
            consumer_registry=push_consumers,
        )

        async def run_response(job):
            started = job["started"]
            requested_model = job["model"]
            request_id = job["request_id"]
            response_id = "resp_" + uuid.uuid4().hex
            created = job["created"]
            stream_id = job["stream_id"]
            event_stream = ResponseEventStream(
                **{
                    "response_id": response_id,
                    "created": created,
                    "model": requested_model,
                    "stream_id": stream_id,
                }
            )
            for event in event_stream.start():
                await send_event(event)
            try:
                remaining = started + reply_timeout - time.monotonic()
                if remaining <= 0:
                    raise ReplyTimeoutError(request_id)
                messages = bridge_client.iter_responses(request_id, timeout=remaining)
                try:
                    terminal_received = False
                    async for message in messages:
                        terminal_received = message.kind in {"reply", "cancel"}
                        _log_lifecycle(
                            "request_cancelled"
                            if message.kind == "cancel"
                            else "final_received"
                            if message.kind == "reply"
                            else "progress_received",
                            protocol="responses.websocket",
                            started=started,
                            reply_timeout=reply_timeout,
                            request_id=request_id,
                            code="request_cancelled" if message.kind == "cancel" else None,
                        )
                        if message.kind == "cancel":
                            events = event_stream.cancel(
                                metadata={
                                    "dots_bridge_kind": "cancel",
                                    "dots_bridge_request_id": request_id,
                                    **(
                                        {"dots_bridge_superseded_by": message.superseded_by}
                                        if message.superseded_by is not None
                                        else {}
                                    ),
                                }
                            )
                        else:
                            events = event_stream.message(
                                message.text,
                                final=message.kind == "reply",
                                metadata={"dots_bridge_request_id": request_id},
                            )
                        for event in events:
                            await send_event(event)
                    if not terminal_received:
                        raise BridgeError(
                            "invalid_response", "Response ended before a terminal response.", 502
                        )
                finally:
                    with CancelScope(shield=True):
                        await messages.aclose()
            except (BridgeError, ReplyTimeoutError, httpx.HTTPError) as error:
                _, body = _log_failure(
                    error,
                    protocol="responses.websocket",
                    started=started,
                    reply_timeout=reply_timeout,
                    request_id=request_id,
                )
                for event in event_stream.fail(
                    error={"code": "server_error", "message": body["error"]["message"]},
                    metadata={
                        "dots_bridge_error_code": body["error"]["code"],
                        **({"dots_bridge_request_id": request_id} if request_id else {}),
                    },
                ):
                    await send_event(event)

        async def worker():
            while True:
                job = await queue.get()
                await run_response(job)

        worker_task = asyncio.create_task(worker(), name="dots-bridge-openai-websocket")
        receive_task = None
        try:
            while True:
                receive_task = asyncio.create_task(socket.receive())
                done, _ = await asyncio.wait(
                    {receive_task, worker_task}, return_when=asyncio.FIRST_COMPLETED
                )
                if worker_task in done:
                    await worker_task
                message = await receive_task
                if message["type"] == "websocket.disconnect":
                    break
                payload = None
                started = time.monotonic()
                try:
                    if message.get("text") is None:
                        raise ProtocolError("Send JSON as a text WebSocket message.")
                    payload = _parse_json(message["text"])
                    event_type = payload.get("type")
                    if event_type == "dots.subscribe":
                        await push_session.subscribe(payload.get("consumer_id"))
                        continue
                    if event_type == "dots.push.ack":
                        await push_session.acknowledge(payload.get("message_id"))
                        continue
                    if event_type != "response.create":
                        raise ProtocolError(
                            "Supported events are response.create, dots.subscribe, "
                            "and dots.push.ack.",
                            param="type",
                        )
                    _options(payload, websocket=True)
                    requested_model = _model(payload, model)
                    text = latest_response_text(payload)
                    stream_id = payload.get("stream_id")
                    if stream_id is not None and (
                        not isinstance(stream_id, str)
                        or re.fullmatch(r"[A-Za-z0-9_.-]{1,256}", stream_id) is None
                    ):
                        raise ProtocolError(
                            "stream_id must contain 1 to 256 letters, digits, underscores, "
                            "hyphens, or periods.",
                            param="stream_id",
                        )
                    if queue.full():
                        raise ProtocolError(
                            "Too many queued responses on this connection.",
                            status_code=429,
                            code="rate_limit_exceeded",
                        )
                    # A new request must reach dots while an older response is
                    # still running, so dots can supersede it. Only output is FIFO.
                    request_id = await enqueue(text, requested_model, "responses.websocket")
                    _log_lifecycle(
                        "request_accepted",
                        protocol="responses.websocket",
                        started=started,
                        reply_timeout=reply_timeout,
                        request_id=request_id,
                    )
                    queue.put_nowait(
                        {
                            "request_id": request_id,
                            "model": requested_model,
                            "started": started,
                            "created": int(time.time()),
                            "stream_id": stream_id,
                        }
                    )
                except (ProtocolError, BridgeError, httpx.HTTPError) as error:
                    status, body = _log_failure(
                        error,
                        protocol="responses.websocket",
                        started=started,
                        reply_timeout=reply_timeout,
                    )
                    event = {"type": "error", "status": status, **body}
                    if isinstance(payload, dict):
                        failed_stream = payload.get("stream_id")
                        if isinstance(failed_stream, str) and re.fullmatch(
                            r"[A-Za-z0-9_.-]{1,256}", failed_stream
                        ):
                            event["stream_id"] = failed_stream
                    await send_event(event)
        except (WebSocketDisconnect, OSError):
            pass
        finally:
            tasks = [worker_task]
            if receive_task is not None:
                tasks.append(receive_task)
            # Cancel every child before awaiting: ASGI disconnect may cancel
            # this scope repeatedly, otherwise one wait can leave work alive.
            for task in tasks:
                task.cancel()
            with CancelScope(shield=True):
                await push_session.close()
                await asyncio.gather(*tasks, return_exceptions=True)

    async def protocol_error(request, error):
        return _error_response(error)

    routes = [
        Route("/health", health),
        Route("/v1/models", models),
        Route("/v1/chat/completions", completions, methods=["POST"]),
        WebSocketRoute("/v1/responses", responses),
    ]
    if image_generations:
        routes.append(Route("/v1/images/generations", images, methods=["POST"]))
    if image_edits:
        routes.append(Route("/v1/images/edits", images, methods=["POST"]))
    app = Starlette(
        routes=routes,
        lifespan=lifespan,
        exception_handlers={ProtocolError: protocol_error},
    )
    app.state.bridge_client = bridge_client
    return app
