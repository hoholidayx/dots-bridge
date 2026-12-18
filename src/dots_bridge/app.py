"""ASGI composition: FastMCP owns MCP/OAuth; Starlette adds the application API."""

import json
import secrets
import time
from contextlib import AsyncExitStack, asynccontextmanager
from urllib.parse import urlsplit

from pydantic import ValidationError
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Mount, Route

from .auth import PersonalOAuth
from .bridge import DotsBridge
from .config import Settings
from .errors import BridgeError
from .host_mcp import create_host_mcp
from .mcp import create_mcp
from .models import MessageInput, ReceivedAcknowledgement, ReceivedQuery

MAX_REQUEST_BYTES = 300 * 1024


class RequestGuard:
    """Keep keyless routes private and bound request bodies on both interfaces."""

    def __init__(
        self, app, *, settings: Settings, allowed_hosts: list[str], allowed_origins: set[str]
    ):
        self.app = app
        self.checked = TrustedHostMiddleware(app, allowed_hosts=allowed_hosts)
        self.allowed_origins = allowed_origins
        public = urlsplit(settings.public_base_url)
        self.public_host = public.hostname if public.scheme == "https" else None
        self.keyless_api = not settings.api_key
        self.keyless_host = settings.host_mcp_token_sha256 == ""

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.checked(scope, receive, send)
            return
        headers = dict(scope["headers"])
        path = scope["path"]
        api = path.startswith("/api/")
        keyless = (api and self.keyless_api) or (self.keyless_host and path.startswith("/host/"))
        if keyless:
            # The public tunnel and the private proxy share a loopback listener.
            host = headers.get(b"host", b"").decode("latin-1").partition(":")[0].lower().rstrip(".")
            if host == self.public_host or b"cf-ray" in headers or b"cf-connecting-ip" in headers:
                await JSONResponse({"code": "not_found"}, 404)(scope, receive, send)
                return
        origin = headers.get(b"origin", b"").decode("latin-1")
        if api and not keyless and origin and origin not in self.allowed_origins:
            await JSONResponse({"code": "origin_rejected", "message": "Origin not allowed."}, 403)(
                scope, receive, send
            )
            return
        try:
            declared_length = int(headers.get(b"content-length", b"0"))
        except ValueError:
            declared_length = MAX_REQUEST_BYTES + 1
        if declared_length > MAX_REQUEST_BYTES or declared_length < 0:
            await JSONResponse(
                {"code": "body_too_large", "message": "Request body is too large."}, 413
            )(scope, receive, send)
            return
        # Read before routing so chunked requests cannot bypass the body cap or
        # make a protocol handler partially mutate state before an overflow.
        body = bytearray()
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            body.extend(message.get("body", b""))
            if len(body) > MAX_REQUEST_BYTES:
                await JSONResponse(
                    {"code": "body_too_large", "message": "Request body is too large."}, 413
                )(scope, receive, send)
                return
            if not message.get("more_body", False):
                break
        consumed = False

        async def replay():
            nonlocal consumed
            if not consumed:
                consumed = True
                return {"type": "http.request", "body": bytes(body), "more_body": False}
            return await receive()

        async def secured_send(message):
            if message["type"] == "http.response.start":
                message["headers"] = [
                    *message.get("headers", []),
                    (b"cache-control", b"no-store"),
                    (b"x-content-type-options", b"nosniff"),
                ]
            await send(message)

        dispatch = self.app if keyless else self.checked
        await dispatch(scope, replay, secured_send)


def create_app(
    settings: Settings, *, bridge: DotsBridge | None = None, start_worker: bool = True
) -> Starlette:
    """Create a standalone ASGI server, suitable for uvicorn or in-process use.

    The lifespan must run to start durable delivery. Run one uvicorn worker;
    SQLite leases recover an interrupted delivery after at most 30 seconds.
    """
    bridge = bridge or DotsBridge(settings)
    auth = PersonalOAuth(
        db_path=settings.db_path,
        public_base_url=settings.public_base_url,
        owner_key=settings.owner_key,
        redirect_uri=settings.redirect_uri,
        client_id=settings.client_id,
        owner_user_id=settings.owner_user_id,
    )
    auth.on_revoke = bridge.revoke_subscriptions
    mcp = create_mcp(bridge, auth)
    public = urlsplit(settings.public_base_url)
    local_origins = {
        f"http://127.0.0.1:{settings.port}",
        f"http://localhost:{settings.port}",
        f"http://[::1]:{settings.port}",
    }
    allowed_hosts = list({public.hostname, "127.0.0.1", "localhost", "::1"})
    mcp_app = mcp.http_app(
        path="/mcp",
        json_response=True,
        stateless_http=True,
        allowed_hosts=allowed_hosts,
        allowed_origins=[settings.public_base_url, *local_origins],
    )
    host_app = None
    if settings.host_mcp_token_sha256 is not None:
        keyed = bool(settings.host_mcp_token_sha256)
        host_app = create_host_mcp(bridge, settings.host_mcp_token_sha256).http_app(
            path="/mcp",
            json_response=True,
            stateless_http=True,
            host_origin_protection=None if keyed else False,
            allowed_hosts=allowed_hosts if keyed else None,
            allowed_origins=sorted(local_origins) if keyed else None,
        )

    def authorize(request: Request):
        if not settings.api_key:
            return
        scheme, _, token = request.headers.get("authorization", "").partition(" ")
        if scheme.lower() != "bearer" or not secrets.compare_digest(
            token.encode(), settings.api_key.encode()
        ):
            raise BridgeError(
                "unauthorized", "Invalid or missing application API credentials.", 401
            )

    async def health(request):
        return JSONResponse({"status": "ok"})

    async def subscriptions(request: Request):
        authorize(request)
        return JSONResponse({"subscriptions": await bridge.list_subscriptions()})

    async def submit(request: Request):
        started = time.monotonic()
        authorize(request)
        payload = await parse_json(request)
        try:
            message = MessageInput.model_validate(payload)
        except ValidationError:
            raise BridgeError(
                "invalid_message", "Invalid message fields or attachment references.", 422
            ) from None
        ref = request.headers.get("x-pi-dots-trace", "")
        try:
            result = await bridge.submit(message)
        except Exception:
            bridge.trace.emit("submit_failed", None, ref=ref, start=started)
            raise
        bridge.trace.emit("accepted", result["request_id"], ref=ref, start=started)
        return JSONResponse(result, status_code=202)

    async def parse_json(request: Request):
        media_type = request.headers.get("content-type", "").partition(";")[0]
        if media_type.strip().lower() != "application/json":
            raise BridgeError("invalid_content_type", "Expected application/json.", 415)
        try:
            return json.loads(await request.body(), parse_constant=lambda value: _invalid_json())
        except (ValueError, UnicodeError, RecursionError):
            raise BridgeError("invalid_json", "Expected a valid JSON request body.", 400) from None

    async def get_message(request: Request):
        authorize(request)
        return JSONResponse(await bridge.get_message(request.path_params["request_id"]))

    async def request_artifact_upload(request: Request):
        authorize(request)
        return JSONResponse(await bridge.request_artifact_upload(await parse_json(request)))

    async def get_artifact_download(request: Request):
        authorize(request)
        return JSONResponse(await bridge.get_artifact_download(request.path_params["artifact_id"]))

    def query_parameters(request, allowed):
        query = dict(request.query_params)
        if set(query) - allowed or len(query) != len(request.query_params.multi_items()):
            raise BridgeError(
                "invalid_received_query", "Invalid or repeated query parameters.", 422
            )
        return query

    async def response_messages(request: Request):
        authorize(request)
        query = query_parameters(request, {"after", "limit"})
        try:
            validated = ReceivedQuery(
                after=int(query.get("after", 0)), limit=int(query.get("limit", 100))
            )
        except (ValueError, ValidationError):
            raise BridgeError("invalid_received_query", "Invalid after or limit.", 422) from None
        return JSONResponse(
            {
                "messages": await bridge.list_response_messages(
                    request.path_params["request_id"], after=validated.after, limit=validated.limit
                )
            }
        )

    async def received(request: Request):
        authorize(request)
        query = query_parameters(request, {"after", "limit", "channel"})
        try:
            after = int(query.get("after", 0))
            limit = int(query.get("limit", 100))
        except ValueError:
            raise BridgeError(
                "invalid_received_query", "after and limit must be integers.", 422
            ) from None
        return JSONResponse(
            {
                "messages": await bridge.list_received(
                    after=after,
                    limit=limit,
                    channel=query.get("channel"),
                )
            }
        )

    async def consumer_cursor(request: Request):
        authorize(request)
        query = query_parameters(request, {"channel"})
        cursor = await bridge.get_consumer_cursor(
            request.path_params["consumer_id"],
            channel=query.get("channel"),
        )
        return JSONResponse({"cursor": cursor})

    async def acknowledge(request: Request):
        authorize(request)
        payload = await parse_json(request)
        try:
            acknowledgement = ReceivedAcknowledgement.model_validate(payload)
        except ValidationError:
            raise BridgeError(
                "invalid_received_cursor", "Invalid sequence or channel.", 422
            ) from None
        cursor = await bridge.acknowledge_received(
            request.path_params["consumer_id"],
            **acknowledgement.model_dump(),
        )
        return JSONResponse({"cursor": cursor})

    async def delete_subscription(request: Request):
        authorize(request)
        await bridge.initialize()
        await bridge.store.delete_subscription(
            request.path_params["subscription_id"], bridge.owner_user_id
        )
        return JSONResponse({})

    async def bridge_error(request, exc: BridgeError):
        headers = {"WWW-Authenticate": "Bearer"} if exc.status_code == 401 else None
        return JSONResponse(
            {"code": exc.code, "message": exc.message}, exc.status_code, headers=headers
        )

    @asynccontextmanager
    async def lifespan(app):
        await bridge.initialize()
        async with AsyncExitStack() as stack:
            await stack.enter_async_context(mcp_app.router.lifespan_context(mcp_app))
            if host_app is not None:
                await stack.enter_async_context(host_app.router.lifespan_context(host_app))
            try:
                if start_worker:
                    await bridge.start()
                yield
            finally:
                await bridge.close()

    app = Starlette(
        routes=[
            Route("/health", health),
            Route("/api/subscriptions", subscriptions),
            Route("/api/subscriptions/{subscription_id}", delete_subscription, methods=["DELETE"]),
            Route("/api/messages", submit, methods=["POST"]),
            Route("/api/messages/{request_id}", get_message),
            Route("/api/messages/{request_id}/responses", response_messages),
            Route("/api/artifacts/uploads", request_artifact_upload, methods=["POST"]),
            Route("/api/artifacts/{artifact_id}/download", get_artifact_download),
            Route("/api/received", received),
            Route("/api/consumers/{consumer_id}", consumer_cursor),
            Route("/api/consumers/{consumer_id}/ack", acknowledge, methods=["POST"]),
            *([Mount("/host", app=host_app)] if host_app is not None else []),
            Mount("/", app=mcp_app),
        ],
        lifespan=lifespan,
        exception_handlers={BridgeError: bridge_error},
        middleware=[
            Middleware(
                RequestGuard,
                settings=settings,
                allowed_hosts=allowed_hosts,
                allowed_origins={settings.public_base_url, *local_origins},
            ),
        ],
    )
    app.state.bridge = bridge
    app.state.auth = auth
    app.state.mcp = mcp
    return app


def _invalid_json():
    raise ValueError("Non-finite JSON number")
