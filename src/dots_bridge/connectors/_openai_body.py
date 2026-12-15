"""HTTP input budgets for the OpenAI connector, before any Bridge side effects."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager, suppress

from anyio import CancelScope, to_thread
from starlette.requests import ClientDisconnect, Request

from ._openai_protocol import ProtocolError

MAX_REQUEST_BYTES = 300 * 1024
MAX_PREPARATIONS = 2
MAX_WAITERS = 2
QUEUE_SECONDS = 1.0
BODY_SECONDS = 60.0


def _busy() -> ProtocolError:
    return ProtocolError(
        "Request preparation is busy.", status_code=429, code="rate_limit_exceeded"
    )


async def run_preparation(function, *args):
    """Keep the slot until a CPU worker actually stops, even on task.cancel()."""
    worker = asyncio.create_task(to_thread.run_sync(function, *args))
    try:
        return await asyncio.shield(worker)
    except asyncio.CancelledError:
        # A thread cannot be cancelled. Discard its output and propagate the
        # cancellation before the caller can upload or enqueue anything.
        with CancelScope(shield=True):
            finished = asyncio.gather(worker, return_exceptions=True)
            while not finished.done():
                with suppress(asyncio.CancelledError):
                    await asyncio.shield(finished)
        raise


class PreparationPool:
    """Bound buffered inputs and waiting readers separately on one ASGI loop."""

    def __init__(self):
        self.slots = asyncio.Semaphore(MAX_PREPARATIONS)
        self._waiting = 0

    @asynccontextmanager
    async def admit(self, request: Request, limit: int):
        # Authenticate first. Reject a declared oversize even when all slots are busy.
        length = request.headers.get("content-length")
        if length is not None:
            if not length.isascii() or not length.isdigit() or len(length) > 20:
                raise ProtocolError("Invalid Content-Length.")
            if int(length) > limit:
                raise ProtocolError("Request body too large.", status_code=413)
        if limit <= MAX_REQUEST_BYTES:
            yield
            return

        # An image-capable route cannot trust the client's declared type or
        # size to bypass admission. No await between checking and reserving.
        if self._waiting >= MAX_WAITERS:
            raise _busy()
        self._waiting += 1
        try:
            async with asyncio.timeout(QUEUE_SECONDS):
                await self.slots.acquire()
        except TimeoutError:
            raise _busy() from None
        finally:
            self._waiting -= 1
        try:
            yield
        finally:
            self.slots.release()


async def bounded_body(request: Request, limit: int):
    """Count actual bytes and keep one deadline across chunks, including slow drips."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + BODY_SECONDS
    stream = request.stream()
    size = 0
    while True:
        try:
            # Never leave a cancellation scope open across yield to a parser.
            async with asyncio.timeout_at(deadline):
                chunk = await anext(stream, None)
                if loop.time() >= deadline:
                    raise TimeoutError
        except TimeoutError:
            raise ProtocolError(
                "Request body read timed out.", status_code=408, code="request_timeout"
            ) from None
        except ClientDisconnect:
            raise ProtocolError(
                "Client disconnected during upload.", status_code=499, code="client_disconnected"
            ) from None
        if chunk is None:
            return
        size += len(chunk)
        if size > limit:
            raise ProtocolError("Request body too large.", status_code=413)
        yield chunk
