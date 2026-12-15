"""Exercise admission, body reads and parse budgets through the ASGI endpoints."""

import asyncio
import json
import threading

import pytest
from starlette.requests import ClientDisconnect
from starlette.testclient import TestClient
from test_openai_connector import (
    AUTH,
    KEY,
    FakeBridge,
    UpstreamHTTP,
    assert_completed,
    chat_payload,
    http_connector,
    receive_response,
)
from test_openai_images import CHAT, EDIT, GENERATE, part
from test_openai_pi_compaction import CAPTURES

from dots_bridge.connectors import _openai_body as budgets
from dots_bridge.connectors import openai

TEXT = 300 * 1024
IMAGE = 28 * 1024 * 1024


def assert_rejected(response, status):
    assert response.status_code == status
    assert response.headers["x-should-retry"] == "false"
    assert "x-dots-request-id" not in response.headers
    assert "request_id" not in response.json()["error"]


@pytest.mark.parametrize("config", [{"chat_images": True}, {"pi_compaction": "empty"}])
async def test_large_invalid_json_and_parameter_errors_keep_400(config):
    async with http_connector(**config) as (api, _, upstream):
        for raw in [
            b"{",
            b"[]",
            b'{"messages":1}',
            json.dumps(chat_payload("hi", stream=1)).encode(),
            json.dumps(chat_payload("hi", model=[])).encode(),
            json.dumps(chat_payload("hi", stream_options=[])).encode(),
            json.dumps(chat_payload("hi", stream_options={"include_usage": "false"})).encode(),
            json.dumps(chat_payload("hi", n=2)).encode(),
        ]:
            assert_rejected(await api.post(CHAT, content=raw.ljust(TEXT + 1)), 400)
        valid = json.dumps(chat_payload("合法文本")).encode()
        assert_rejected(await api.post(CHAT, content=valid.ljust(TEXT + 1)), 413)
        assert not upstream.requests


def test_websocket_counts_utf8_bytes_independently_of_http_options():
    client = FakeBridge()
    app = openai.create_openai_connector(
        api_key=KEY, client=client, chat_images=True, pi_compaction="empty"
    )
    event = json.dumps({"type": "response.create", "input": "早"}, ensure_ascii=False)
    size = len(event.encode())
    with TestClient(app) as api, api.websocket_connect("/v1/responses", headers=AUTH) as ws:
        for delta in (1, -1, 0):
            ws.send_text(event + " " * (TEXT + delta - size))
            if delta > 0:
                error = ws.receive_json()
                assert error["type"] == "error" and error["status"] == 413
                assert not client.sent
            else:
                assert_completed(receive_response(ws), "返信: 早")
    assert [text for text, _ in client.sent] == ["早", "早"]


async def test_preflight_and_streamed_limit_precede_json_parsing(monkeypatch):
    def unexpected(*args):
        pytest.fail("a disallowed body must not reach JSON parsing")

    async def chunks():
        yield b"{" + b" " * (TEXT - 1)
        yield b"}"

    monkeypatch.setattr(openai, "_parse_json", unexpected)
    async with http_connector() as (api, _, upstream):
        for headers, status in [
            ({}, 413),
            ({"Content-Length": "2"}, 413),
            ({"Authorization": ""}, 401),
            ({"Origin": "https://other.invalid"}, 403),
        ]:
            assert_rejected(await api.post(CHAT, content=chunks(), headers=headers), status)
        assert not upstream.requests


@pytest.mark.parametrize("delta", [-1, 0, 1])
async def test_chunked_image_budget_with_inline_history_only(delta):
    payload = chat_payload("新消息")
    payload["messages"].insert(0, {"role": "user", "content": [part()]})
    prefix = json.dumps(payload).encode()

    async def chunks():
        yield prefix
        remaining = IMAGE + delta - len(prefix)
        block = b" " * 65536
        while remaining > 0:
            yield block[:remaining]
            remaining -= len(block)

    async with http_connector(chat_images=True) as (api, _, upstream):
        response = await api.post(CHAT, content=chunks())
        if delta > 0:
            assert_rejected(response, 413)
            assert not upstream.requests
        else:
            assert response.status_code == 200
            assert [r["text"] for r in upstream.sent] == ["新消息"]
            assert "artifact_ids" not in upstream.sent[0]


@pytest.mark.parametrize("path", [CHAT, GENERATE, EDIT])
@pytest.mark.parametrize("disconnect", [True, False])
async def test_incomplete_body_never_submits_and_releases_capacity(monkeypatch, path, disconnect):
    monkeypatch.setattr(budgets, "BODY_SECONDS", 0.08)

    async def chunks():
        if path == EDIT:
            yield b'--test\r\nContent-Disposition: form-data; name="image"; filename="x"\r\n\r\n'
        else:
            yield b"{"
        if disconnect:
            raise ClientDisconnect()
        # Individually fast chunks must not extend the overall read deadline.
        for _ in range(4):
            await asyncio.sleep(0.03)
            yield b" "

    headers = {"Content-Type": "multipart/form-data; boundary=test"} if path == EDIT else {}
    async with http_connector(chat_images=True, image_edits=True, image_generations=True) as (
        api,
        _,
        upstream,
    ):
        for _ in range(2):
            response = await api.post(path, headers=headers, content=chunks())
            assert_rejected(response, 499 if disconnect else 408)
        assert not upstream.requests
        assert (await api.post(CHAT, json=chat_payload("ok"))).status_code == 200


@pytest.mark.parametrize(
    "config", [{"chat_images": True, "image_edits": True}, {"pi_compaction": "empty"}]
)
async def test_admission_is_bounded_before_body_read_and_cancellation_returns_slots(
    monkeypatch, config
):
    monkeypatch.setattr(budgets, "QUEUE_SECONDS", 0.2)
    started = asyncio.Queue()

    async def stall():
        started.put_nowait(True)
        await asyncio.Event().wait()
        yield b""

    async def unread():
        pytest.fail("queue rejections and preflight errors must not read any body data")
        yield b""

    async with http_connector(**config) as (api, _, upstream):
        blocked = [asyncio.create_task(api.post(CHAT, content=stall())) for _ in range(2)]
        queued = []
        try:
            async with asyncio.timeout(2):
                await started.get()
                await started.get()
            queued = [asyncio.create_task(api.post(CHAT, content=unread())) for _ in range(2)]
            await asyncio.sleep(0)
            # In an image-enabled instance edits and Chat share one pool.
            target = EDIT if config.get("image_edits") else CHAT
            busy = await api.post(target, content=unread())
            assert_rejected(busy, 429)
            assert busy.json()["error"]["code"] == "rate_limit_exceeded"
            assert not any(task.done() for task in queued)
            for headers, status in [
                ({"Authorization": "", "Content-Length": str(IMAGE + 1)}, 401),
                ({"Origin": "https://other.invalid", "Content-Length": str(IMAGE + 1)}, 403),
                ({"Content-Length": "-1"}, 400),
                ({"Content-Length": str(IMAGE + 1)}, 413),
            ]:
                assert_rejected(await api.post(CHAT, headers=headers, content=unread()), status)
            for response in await asyncio.gather(*queued):
                assert_rejected(response, 429)
            assert not upstream.requests
        finally:
            for task in blocked + queued:
                task.cancel()
            await asyncio.gather(*blocked, *queued, return_exceptions=True)
        assert (await api.post(CHAT, json=chat_payload("ok"))).status_code == 200


@pytest.mark.parametrize("cancel", [False, True])
async def test_two_large_parses_can_run_concurrently_but_four_cannot(monkeypatch, cancel):
    original = openai._parse_chat
    entered = asyncio.Queue()
    release = threading.Event()
    loop = asyncio.get_running_loop()
    main_thread = threading.get_ident()

    def parse(*args):
        assert threading.get_ident() != main_thread
        loop.call_soon_threadsafe(entered.put_nowait, True)
        assert release.wait(3)
        return original(*args)

    monkeypatch.setattr(openai, "_parse_chat", parse)
    body = json.dumps(CAPTURES["initial"]).encode().ljust(TEXT + 1)
    async with http_connector(pi_compaction="empty") as (api, _, upstream):
        tasks = [asyncio.create_task(api.post(CHAT, content=body)) for _ in range(2)]
        try:
            async with asyncio.timeout(2):
                await entered.get()
                await entered.get()
            if cancel:
                tasks[0].cancel()
                await asyncio.sleep(0)
                tasks[0].cancel()
            tasks.extend(asyncio.create_task(api.post(CHAT, content=body)) for _ in range(2))
            await asyncio.sleep(0.04)
            assert entered.empty()
        finally:
            release.set()
            results = await asyncio.gather(*tasks, return_exceptions=True)
        if cancel:
            assert isinstance(results.pop(0), asyncio.CancelledError)
        assert all(response.status_code == 200 for response in results)
        assert entered.qsize() == 2
        assert not upstream.requests


async def test_reply_wait_does_not_hold_input_slots():
    upstream = UpstreamHTTP()
    waiting = asyncio.Queue()
    release = asyncio.Event()

    async def handle(request):
        if request.method == "GET":
            waiting.put_nowait(True)
            await release.wait()
        return await upstream.handle(request)

    async with http_connector(upstream, handler=handle, chat_images=True) as (api, _, _):
        tasks = [asyncio.create_task(api.post(CHAT, json=chat_payload(str(i)))) for i in range(4)]
        try:
            async with asyncio.timeout(2):
                for _ in tasks:
                    await waiting.get()
        finally:
            release.set()
            responses = await asyncio.gather(*tasks)
        assert all(r.status_code == 200 for r in responses)
        assert len({r.headers["x-dots-request-id"] for r in responses}) == 4
