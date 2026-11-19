import asyncio
import fcntl
import json
import sqlite3
from contextlib import asynccontextmanager

from dots_bridge import BridgeError
from dots_bridge.models import ReceivedAcknowledgement
from pydantic import ValidationError
from starlette.applications import Starlette
from starlette.responses import FileResponse, JSONResponse
from starlette.routing import Route

from .config import settings, upstream
from .runtime import Runtime
from .store import Store, Submission


async def body(request):
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > 256 * 1024:
            raise BridgeError("too_large", "JSON exceeds limit", 413)
        data.extend(chunk)
    return json.loads(data)


def token(request):
    return (
        request.headers.get("authorization", "").removeprefix("Bearer ")
        if request.headers.get("authorization", "").startswith("Bearer ")
        else ""
    )


def create_app(directory, client=None):
    @asynccontextmanager
    async def life(app):
        with (directory / "worker.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            cfg = settings(directory)
            s = Store(directory)
            try:
                r = Runtime(s, client or upstream(directory, cfg), cfg)
                app.state.store = s
                app.state.runtime = r
                r.start()
                try:
                    yield
                finally:
                    await r.stop()
            finally:
                s.db.close()

    async def health(request):
        request.app.state.store.db.execute("SELECT 1")
        return JSONResponse({"status": "ok"})

    async def diagnostics(request):
        s = request.app.state.store
        with s.host(token(request)):
            return JSONResponse(
                {
                    **s.counts(),
                    **request.app.state.runtime.health,
                    "initialized": bool(s.value("ready")),
                }
            )

    async def messages(request):
        s = request.app.state.store
        with s.host(token(request)):
            if request.method == "GET":
                return JSONResponse(s.message(request.path_params["id"]))
        p = Submission.model_validate(await body(request))
        with s.host(token(request)):
            return JSONResponse({"id": s.submit(p)}, status_code=202)

    async def events(request):
        s = request.app.state.store
        t = token(request)
        wait = int(request.query_params.get("wait", "0"))
        if not 0 <= wait <= 30:
            raise ValueError("wait out of range")
        loop = asyncio.get_running_loop()
        end = loop.time() + wait
        while True:
            with s.host(t):
                items = s.batch()
                if items or loop.time() >= end:
                    return JSONResponse({"events": items})
            await asyncio.sleep(0.25)

    async def ack(request):
        s = request.app.state.store
        with s.host(token(request)):
            pass
        p = ReceivedAcknowledgement.model_validate(await body(request))
        with s.host(token(request)):
            return JSONResponse({"cursor": s.acknowledge(p.sequence)})

    async def attachments(request):
        s = request.app.state.store
        files = request.app.state.runtime.files
        t = token(request)
        with s.host(t):
            if request.method != "POST":
                row = files.lookup(request.path_params["id"])
                return FileResponse(
                    files.directory / row["id"],
                    filename=row["name"],
                    media_type="application/octet-stream",
                    headers={"X-Content-SHA256": row["sha"], "Cache-Control": "no-store"},
                )
        ident = await files.accept(
            t,
            request.query_params.get("filename", ""),
            request.headers.get("content-type", "application/octet-stream"),
            request.stream(),
        )
        return JSONResponse({"id": ident}, status_code=201)

    async def error(request, exc):
        if isinstance(exc, BridgeError):
            return JSONResponse({"error": exc.code}, status_code=exc.status_code)
        if isinstance(exc, (sqlite3.Error, OSError)):
            return JSONResponse({"error": "local_storage_error"}, status_code=503)
        return JSONResponse({"error": "invalid_input"}, status_code=422)

    return Starlette(
        lifespan=life,
        routes=[
            Route("/health", health),
            Route("/v1/attachments", attachments, methods=["POST"]),
            Route("/v1/attachments/{id}", attachments),
            Route("/v1/status", diagnostics),
            Route("/v1/messages", messages, methods=["POST"]),
            Route("/v1/messages/{id}", messages),
            Route("/v1/events", events),
            Route("/v1/events/ack", ack, methods=["POST"]),
        ],
        exception_handlers={
            e: error for e in (BridgeError, ValueError, ValidationError, sqlite3.Error, OSError)
        },
    )
