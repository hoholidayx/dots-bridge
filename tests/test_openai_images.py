"""OpenAI SDK -> ASGI connector -> native HTTP -> SQLite -> fake webhook and R2."""

import asyncio
import base64
import io
import logging
from contextlib import asynccontextmanager

import httpx
import pytest
from openai import AsyncOpenAI, InternalServerError
from PIL import Image
from test_app import API_KEY, BASE, login, running_app, subscribe
from test_artifacts import LocalObjects, call_tool, upload_fields
from test_openai_connector import http_connector

from dots_bridge import AsyncBridgeClient
from dots_bridge.connectors import _image_inputs as inputs
from dots_bridge.connectors import create_openai_connector

CHAT = "/v1/chat/completions"
GENERATE = "/v1/images/generations"
EDIT = "/v1/images/edits"
AUTH = {"Authorization": "Bearer " + API_KEY}
FEATURES = {"chat_images": True, "image_generations": True, "image_edits": True}


def picture(color, fmt="PNG", **options):
    stream = io.BytesIO()
    Image.new("RGB", (20, 12), color).save(stream, fmt, **options)
    return stream.getvalue()


RED = picture("red")
BLUE = picture("blue", "JPEG")
GREEN = picture("green", "WEBP")
OUTPUT = picture("yellow")


def part(data=RED, mime="image/png"):
    url = f"data:{mime};base64," + base64.b64encode(data).decode()
    return {"type": "image_url", "image_url": {"url": url, "detail": "auto"}}


def chat(*parts, **options):
    return {"messages": [{"role": "user", "content": list(parts)}], **options}


class Storage(LocalObjects):
    def __init__(self):
        super().__init__()
        self.puts = []
        self.gets = []
        self.fail_put = None
        self.fail_get = None
        self.lost_ack = False

    def upload_url(self, artifact):
        return (
            "https://"
            + "a" * 32
            + ".r2.cloudflarestorage.com/"
            + artifact["object_key"]
            + "?signature=hidden"
        )

    download_url = upload_url

    async def transfer(self, request):
        assert "authorization" not in request.headers
        assert "cookie" not in request.headers
        if request.method == "PUT":
            self.puts.append(request.content)
            if self.fail_put and len(self.puts) == self.fail_put[0]:
                return httpx.Response(self.fail_put[1])
            code = self.put(
                {"upload_url": str(request.url), "required_headers": request.headers},
                request.content,
            )
            if self.lost_ack:
                self.lost_ack = False
                raise httpx.ReadError("lost response to signed PUT")
            return httpx.Response(code)
        assert request.method == "GET"
        self.gets.append(request.url.path)
        if self.fail_get and len(self.gets) == 1:
            return httpx.Response(self.fail_get, headers={"location": "https://external.test"})
        return httpx.Response(200, content=self.get({"download_url": str(request.url)}))


@asynccontextmanager
async def connector(tmp_path, *, storage=True, reply_timeout=5):
    objects = Storage() if storage else None
    async with running_app(tmp_path, artifact_storage=objects, start_worker=True) as (
        http,
        app,
        bridge,
        webhook,
    ):
        token = (await login(http))["access_token"]
        sub = await subscribe(http, token)
        async with AsyncBridgeClient(
            BASE, api_key=API_KEY, transport=httpx.ASGITransport(app=app)
        ) as native:
            service = create_openai_connector(
                api_key=API_KEY,
                channel="chat",
                subscription_id=sub,
                client=native,
                storage_transport=httpx.MockTransport(objects.transfer) if objects else None,
                reply_timeout=reply_timeout,
                **FEATURES,
            )
            async with (
                service.router.lifespan_context(service),
                httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=service), base_url="http://test", headers=AUTH
                ) as api,
            ):
                yield api, objects, bridge, webhook, http, token


async def event(webhook, index=0):
    async with asyncio.timeout(3):
        while len(webhook.events) <= index:
            await webhook.received.wait()
            webhook.received.clear()
    return webhook.events[index][0]["data"]


async def finish(bridge, objects, rid, files=(), text="final"):
    ids = []
    for i, (data, mime) in enumerate(files):
        grant = await bridge.request_artifact_upload(
            upload_fields(f"reply-{rid}-{i}", "result", data, mime)
        )
        assert objects.put(grant, data) == 200
        ids.append(grant["artifact_id"])
    await bridge.send_to_app(text, kind="reply", request_id=rid, artifact_ids=ids)


@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize(
    "options",
    [
        {},
        {
            "tools": [{"type": "function", "function": {"name": "unused"}}],
            "tool_choice": "required",
        },
    ],
)
async def test_sdk_chat_sends_only_ordered_latest_images_and_text(
    tmp_path, stream, caplog, options
):
    caplog.set_level(logging.INFO, logger="httpx")
    async with connector(tmp_path) as (api, objects, bridge, webhook, http, token):
        sdk = AsyncOpenAI(
            api_key=API_KEY, base_url="http://test/v1", http_client=api, max_retries=0
        )
        assert [m.id for m in (await sdk.models.list()).data] == ["dots", "dots-image"]
        messages = [
            {"role": "user", "content": [part(b"ignored")]},
            {"role": "system", "content": "not forwarded"},
            {
                "role": "user",
                "content": [
                    part(),
                    {"type": "text", "text": " first"},
                    part(BLUE, "image/jpeg"),
                    {"type": "text", "text": "second "},
                    part(GREEN, "image/webp"),
                    part(),
                ],
            },
        ]
        request = asyncio.create_task(
            sdk.chat.completions.create(model="dots", messages=messages, stream=stream, **options)
        )
        data = await event(webhook)
        assert data["text"] == " first\nsecond "
        assert data["metadata"] == {
            "connector": "openai",
            "model": "dots",
            "protocol": "chat.completions",
        }
        assert objects.puts == [RED, BLUE, GREEN, RED]
        assert len(set(data["artifact_ids"])) == 4
        for artifact_id, expected in zip(data["artifact_ids"], objects.puts, strict=True):
            grant = await call_tool(http, token, "get_artifact_download", artifact_id=artifact_id)
            assert objects.get(grant) == expected
        rid = data["request_id"]
        await bridge.report_progress(rid, "busy", idempotency_key="p")
        await call_tool(http, token, "send_to_app", kind="reply", request_id=rid, text="final")
        result = await request
        if stream:
            chunks = [c async for c in result]
            assert [c.choices[0].delta.content for c in chunks] == ["", "busy\n\n", "final", None]
            assert chunks[-1].choices[0].finish_reason == "stop"
        else:
            assert result.choices[0].message.content == "final"
        assert "signature=hidden" not in caplog.text


@pytest.mark.parametrize("count", [0, 1, 2])
async def test_sdk_images_filter_text_and_return_only_final_png(tmp_path, count):
    async with connector(tmp_path) as (api, objects, bridge, webhook, http, token):
        sdk = AsyncOpenAI(
            api_key=API_KEY, base_url="http://test/v1", http_client=api, max_retries=0
        )
        common = dict(
            model="dots-image",
            prompt="  draw 星  ",
            n=1,
            size="auto",
            quality="auto",
            response_format="b64_json",
            output_format="png",
            stream=False,
        )
        if count:
            files = [("r.png", RED, "image/png"), ("b.jpg", BLUE, "image/jpeg")]
            call = sdk.images.with_raw_response.edit(
                image=files if count == 2 else files[0], **common
            )
        else:
            call = sdk.images.with_raw_response.generate(**common)
        task = asyncio.create_task(call)
        data = await event(webhook)
        assert objects.puts == [RED, BLUE][:count]
        assert data["text"] == common["prompt"]
        assert data["metadata"]["protocol"] == ("images.edits" if count else "images.generations")
        rid = data["request_id"]
        await bridge.report_progress(rid, "working", idempotency_key="first")
        await bridge.send_to_app("ignore push", kind="push", channel="chat", idempotency_key="push")
        grant = await call_tool(
            http,
            token,
            "request_artifact_upload",
            **upload_fields("img", "result.png", OUTPUT, "image/png"),
        )
        objects.put(grant, OUTPUT)
        await call_tool(
            http,
            token,
            "send_to_app",
            kind="reply",
            request_id=rid,
            text="private commentary",
            artifact_ids=[grant["artifact_id"]],
        )
        response = await task
        assert response.headers["x-dots-request-id"] == rid
        result = response.parse()
        assert result.created > 0
        assert base64.b64decode(result.data[0].b64_json, validate=True) == OUTPUT
        assert set(response.http_response.json()) == {"created", "data"}
        assert set(response.http_response.json()["data"][0]) == {"b64_json"}
        assert len(objects.gets) == 1


@pytest.mark.parametrize("path", [GENERATE, EDIT])
async def test_images_ignore_reply_text_and_non_image_files_around_png(tmp_path, path):
    async with connector(tmp_path) as (api, objects, bridge, webhook, *_):
        options = (
            {"json": {"prompt": "draw"}}
            if path == GENERATE
            else {"data": {"prompt": "edit"}, "files": {"image": ("input.png", RED)}}
        )
        task = asyncio.create_task(api.post(path, **options))
        rid = (await event(webhook))["request_id"]
        text = "说明和预览 ![preview](https://example.test/preview.png)"
        files = [
            (b"private note", "Text/Markdown; charset=UTF-8"),
            (OUTPUT, "image/png; name=output.png"),
            (b"private,column", "text/csv"),
            (b'{"caption":"private"}', "application/json; charset=utf-8"),
        ]
        await finish(bridge, objects, rid, files, text=text)
        result = await task
        assert result.status_code == 200
        assert result.json()["data"] == [{"b64_json": base64.b64encode(OUTPUT).decode()}]
        assert "private" not in result.text and "preview" not in result.text
        original = await bridge.get_message(rid)
        assert original["reply"] == text
        assert len(original["reply_artifact_ids"]) == len(files)


@pytest.mark.parametrize(
    ("text", "files", "reason"),
    [
        ("请说明要如何处理这张图？", [], "text only"),
        ("![private](https://example.test/fake.png)", [], "text only"),
        ("", [(b"private", "text/plain; charset=utf-8")], "non-image"),
        ("private", [(b"%PDF-1.4", "application/pdf")], "non-image"),
        ("private", [(b"%PDF-1.7", "application/octet-stream")], "non-image"),
    ],
)
async def test_images_missing_explains_reply_without_exposing_it(tmp_path, text, files, reason):
    async with connector(tmp_path) as (api, objects, bridge, webhook, *_):
        task = asyncio.create_task(
            api.post(EDIT, data={"prompt": "edit"}, files={"image": ("input.png", RED)})
        )
        rid = (await event(webhook))["request_id"]
        await finish(bridge, objects, rid, files, text=text)
        result = await task
        assert result.status_code == 502
        error = result.json()["error"]
        assert error["type"] == "server_error"
        assert error["code"] == "image_missing"
        assert reason in error["message"] and "PNG" in error["message"]
        assert f"/api/messages/{rid}" in error["message"]
        assert error["request_id"] == result.headers["x-dots-request-id"] == rid
        assert result.headers["x-should-retry"] == "false"
        assert "private" not in result.text and "请说明" not in result.text
        assert "data" not in result.json()
        assert len(objects.gets) == len(files)
        assert len(webhook.events) == 1


async def test_sdk_generation_text_only_explains_failure_without_retry(tmp_path):
    async with connector(tmp_path) as (api, objects, bridge, webhook, *_):
        sdk = AsyncOpenAI(api_key=API_KEY, base_url="http://test/v1", http_client=api)
        task = asyncio.create_task(sdk.images.generate(model="dots-image", prompt="draw"))
        rid = (await event(webhook))["request_id"]
        await finish(bridge, objects, rid, text="private clarification?")
        with pytest.raises(InternalServerError) as caught:
            await task
        error = caught.value
        assert error.status_code == 502 and error.code == "image_missing"
        assert "text only" in error.body["message"]
        assert error.body["request_id"] == rid
        assert "private" not in str(error)
        assert not objects.gets and len(webhook.events) == 1


@pytest.mark.parametrize("stream", [False, True])
async def test_pure_image_request_and_attachment_only_chat_answer(tmp_path, stream):
    async with connector(tmp_path) as (api, objects, bridge, webhook, *_):
        task = asyncio.create_task(api.post(CHAT, json=chat(part(), stream=stream)))
        data = await event(webhook)
        assert data["text"] == ""
        await finish(bridge, objects, data["request_id"], [(OUTPUT, "image/png")], text="")
        response = await task
        assert "1 attachment" in response.text and "reply_artifact_ids" in response.text
        assert not objects.gets


async def test_routes_are_independent_and_guarded():
    for flag in (*FEATURES, None):
        async with http_connector(**({flag: True} if flag else {})) as (api, _, upstream):
            models = (await api.get("/v1/models")).json()["data"]
            assert len(models) == (2 if flag in ("image_generations", "image_edits") else 1)
            for path, option in [(GENERATE, "image_generations"), (EDIT, "image_edits")]:
                denied = await api.post(path, headers={"authorization": ""})
                assert denied.status_code == (401 if flag == option else 404)
                cross = await api.post(path, headers={"origin": "https://other.test"})
                assert cross.status_code == (403 if flag == option else 404)
            assert (await api.post(CHAT, json=chat(part(), model="dots-image"))).status_code == 400
            if flag != "chat_images":
                assert (await api.post(CHAT, json=chat(part()))).status_code == 400
            assert upstream.requests == []


@pytest.mark.parametrize("stream", [False, True])
async def test_chat_continuation_cannot_upload_an_earlier_user_image(stream):
    async with http_connector(chat_images=True) as (api, _, upstream):
        payload = chat(part(), stream=stream)
        payload["messages"].append({"role": "tool", "content": "result"})
        response = await api.post(CHAT, json=payload)
        assert response.status_code == 400
        assert response.json()["error"]["param"] == "messages[1]"
        assert "x-dots-request-id" not in response.headers
        assert not upstream.requests


async def test_invalid_chat_rejected_before_any_upload(monkeypatch):
    animated = picture("red", save_all=True, append_images=[Image.new("RGB", (20, 12), "blue")])
    async with http_connector(chat_images=True, image_edits=True) as (api, _, upstream):
        for bad in [
            part(b"not a png"),
            part(RED, "image/jpeg"),
            part(animated),
            part(RED[:-12]),
            part(RED[:-1]),
            {"type": "image_url", "image_url": {"url": "data:image/png;base64,@@@@"}},
            {"type": "image_url", "image_url": {"url": "data:image/svg+xml;base64,AAAA"}},
            {"type": "image_url", "image_url": {"url": "file:///local.png"}},
            {"type": "image_url", "image_url": {"url": "https://host/b.png"}},
            {"type": "image_url", "image_url": {"url": "anything", "detail": "other"}},
        ]:
            response = await api.post(CHAT, json=chat(part(), bad))
            assert response.status_code == 400
            assert "content[1]" in response.json()["error"]["param"]
        for payload in (
            chat(*[part()] * 5),
            chat(part(), stream="yes"),
            chat(part(), {"type": "text", "text": "   "}),
            chat(part(), n=2),
        ):
            assert (await api.post(CHAT, json=payload)).status_code == 400
        monkeypatch.setattr(inputs, "MAX_PIXELS", 239)
        assert (await api.post(CHAT, json=chat(part()))).status_code == 413
        monkeypatch.setattr(inputs, "MAX_PIXELS", 240)
        monkeypatch.setattr(inputs, "MAX_ARTIFACT_BYTES", len(RED) * 2 - 1)
        assert (await api.post(CHAT, json=chat(part(), part()))).status_code == 413
        edit = await api.post(
            EDIT, data={"prompt": "edit"}, files=[("image[]", ("r.png", RED))] * 2
        )
        assert edit.status_code == 413
        assert upstream.requests == []


async def test_body_limits_enforced_even_when_chunked_and_without_images():
    async def chunks():
        for _ in range(29):
            yield b" " * 1024**2

    async with http_connector(chat_images=True, image_edits=True) as (api, _, upstream):
        assert (await api.post(CHAT, content=chunks())).status_code == 413
        payload = chat({"type": "text", "text": "short"}, unused="a" * 310000)
        assert (await api.post(CHAT, json=payload)).status_code == 413
        for path in [CHAT, EDIT]:
            result = await api.post(
                path,
                headers={
                    "content-length": str(30 * 1024**2),
                    "content-type": "multipart/form-data; boundary=Test",
                },
                content=b"x",
            )
            assert result.status_code == 413
        assert not upstream.requests


async def test_large_chat_budget_requires_inline_image_data_even_in_history():
    async with http_connector(chat_images=True) as (api, _, upstream):
        payload = chat({"type": "text", "text": "latest"})
        history = {"role": "user", "content": [{"type": "image_url"}]}
        payload["messages"].insert(0, history)
        payload["unused"] = "x" * 310000
        assert (await api.post(CHAT, json=payload)).status_code == 413
        assert not upstream.requests

        del payload["unused"]
        history["content"] = [part(b"ignored" * 40000)]
        assert (await api.post(CHAT, json=payload)).status_code == 200
        assert len(upstream.sent) == 1
        assert upstream.sent[0]["text"] == "latest"
        assert not upstream.sent[0].get("artifact_ids")


async def test_reject_multi_picture_jpeg_before_upload():
    mpo = picture("red", "MPO", save_all=True, append_images=[Image.new("RGB", (20, 12), "blue")])
    async with http_connector(chat_images=True, image_edits=True) as (api, _, upstream):
        result = await api.post(CHAT, json=chat(part(mpo, "image/jpeg")))
        assert result.status_code == 400
        result = await api.post(
            EDIT, data={"prompt": "edit"}, files={"image": ("multi.jpg", mpo, "image/jpeg")}
        )
        assert result.status_code == 400
        assert not upstream.requests


async def test_edit_handles_mime_parameters_without_relaxing_byte_checks(tmp_path):
    async with connector(tmp_path) as (api, objects, bridge, webhook, *_):
        mime = 'Image/PNG; name="input.png"'
        bad = await api.post(
            EDIT, data={"prompt": "edit"}, files={"image": ("input.png", BLUE, mime)}
        )
        assert bad.status_code == 400 and not objects.puts
        task = asyncio.create_task(
            api.post(EDIT, data={"prompt": "edit"}, files={"image": ("input.png", RED, mime)})
        )
        rid = (await event(webhook))["request_id"]
        assert objects.puts == [RED]
        await finish(bridge, objects, rid, [(OUTPUT, "image/png")])
        assert (await task).status_code == 200


async def test_unsupported_options_are_rejected_before_sending():
    async with http_connector(**FEATURES) as (api, _, upstream):
        for field, value in [
            ("prompt", ""),
            ("prompt", "a" * 16001),
            ("n", True),
            ("n", 2),
            ("model", "dots"),
            ("stream", True),
            ("size", "256x256"),
            ("quality", "high"),
            ("output_format", "jpeg"),
            ("background", "transparent"),
            ("response_format", "url"),
            ("mask", "ignored"),
            ("partial_images", 1),
        ]:
            result = await api.post(GENERATE, json={"prompt": "draw", field: value})
            assert result.status_code == 400
            assert result.json()["error"]["param"] == field
        ref = ("ref.png", RED, "image/png")
        for files in [
            [("mask", ref)],
            [("image", ref), ("image[]", ref)],
            [("image[]", ref)] * 5,
            [("image", ref), ("image", ("bad.png", BLUE, "image/png"))],
            [("image", ref), ("prompt", (None, "duplicate"))],
            [("image", ref), ("n", (None, "2"))],
        ]:
            result = await api.post(EDIT, data={"prompt": "edit"}, files=files)
            assert result.status_code == 400
        req = api.build_request("POST", EDIT, data={"prompt": "edit"}, files={"image": ref})
        raw = await req.aread()
        result = await api.post(
            EDIT, content=raw[:-10], headers={"content-type": req.headers["content-type"]}
        )
        assert result.status_code == 400
        assert (await api.post(EDIT, json={"image": "url"})).status_code == 400
        assert upstream.requests == []


async def test_disabled_storage_and_second_upload_failure_create_no_message(tmp_path):
    async with connector(tmp_path / "off", storage=False) as (api, _, _, webhook, *_):
        response = await api.post(CHAT, json=chat(part()))
        assert response.json()["error"]["code"] == "artifacts_disabled"
        assert not webhook.events
    async with connector(tmp_path / "on") as (api, objects, bridge, webhook, *_):
        objects.fail_put = (2, 500)
        response = await api.post(CHAT, json=chat(part(), part()))
        assert response.status_code == 502
        assert response.json()["error"]["code"] == "image_upload_failed"
        assert not webhook.events
        assert not await bridge.process_next()
        assert len(objects.objects) == 1


@pytest.mark.parametrize("failure", ["expired", "lost"])
async def test_conditional_reupload_reuses_original_request_and_detects_conflicts(
    tmp_path, failure
):
    async with connector(tmp_path) as (api, objects, bridge, webhook, *_):
        if failure == "expired":
            objects.fail_put = (1, 403)
        else:
            objects.lost_ack = True
        headers = {"Idempotency-Key": "stable"}
        payload = chat(part(), part(BLUE, "image/jpeg"))
        task = asyncio.create_task(api.post(CHAT, json=payload, headers=headers))
        data = await event(webhook)
        rid = data["request_id"]
        assert objects.puts == [RED, RED, BLUE]
        await finish(bridge, objects, rid)
        assert (await task).status_code == 200
        replay = await api.post(CHAT, json=payload, headers=headers)
        assert replay.headers["x-dots-request-id"] == rid
        assert len(objects.puts) == 3
        for changed in [
            chat(part(OUTPUT), part(BLUE, "image/jpeg")),
            chat(part(BLUE, "image/jpeg"), part()),
            chat(*payload["messages"][0]["content"], {"type": "text", "text": "new"}),
        ]:
            conflict = await api.post(CHAT, json=changed, headers=headers)
            assert conflict.status_code == 409
            assert conflict.json()["error"]["code"] == "idempotency_conflict"
        assert len(webhook.events) == 1


async def test_concurrent_edits_share_delivery_and_cancel_without_consuming_successor(tmp_path):
    async with connector(tmp_path) as (api, objects, bridge, webhook, *_):

        async def edit():
            return await api.post(
                EDIT,
                files={"image": ("r.png", RED)},
                data={"prompt": "edit"},
                headers={"Idempotency-Key": "retry"},
            )

        first, retry = asyncio.create_task(edit()), asyncio.create_task(edit())
        old = (await event(webhook))["request_id"]
        later = asyncio.create_task(api.post(GENERATE, json={"prompt": "new"}))
        new = (await event(webhook, 1))["request_id"]
        await bridge.cancel_request(old, superseded_by=new)
        objects.fail_get = 403
        await finish(
            bridge, objects, new, [(b"note", "text/plain"), (OUTPUT, "image/png")], text=""
        )
        for response in await asyncio.gather(first, retry):
            assert response.status_code == 409
            assert response.json()["error"]["code"] == "request_cancelled"
            assert response.headers["x-dots-request-id"] == old
        result = await later
        assert result.status_code == 200 and result.headers["x-dots-request-id"] == new
        assert base64.b64decode(result.json()["data"][0]["b64_json"]) == OUTPUT
        assert objects.gets[0] == objects.gets[1]
        assert len(webhook.events) == 2


@pytest.mark.parametrize("failure", ["lost_post", "disconnect"])
async def test_recover_edit_after_submission(tmp_path, monkeypatch, failure):
    async with connector(tmp_path) as (api, objects, bridge, webhook, *_):
        options = {
            "files": {"image": ("input.png", RED)},
            "data": {"prompt": "edit"},
            "headers": {"Idempotency-Key": "retry-edit"},
        }
        if failure == "lost_post":
            send = AsyncBridgeClient.send_message

            async def drop_response(*args, **kwargs):
                await send(*args, **kwargs)
                raise httpx.ReadError("lost POST response")

            with monkeypatch.context() as patch:
                patch.setattr(AsyncBridgeClient, "send_message", drop_response)
                lost = await api.post(EDIT, **options)
            assert lost.status_code == 502
            assert lost.headers["x-should-retry"] == "false"
            assert "x-dots-request-id" not in lost.headers
        else:
            task = asyncio.create_task(api.post(EDIT, **options))
            await event(webhook)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        rid = (await event(webhook))["request_id"]
        await finish(bridge, objects, rid, [(OUTPUT, "image/png")])
        recovered = await api.post(EDIT, **options)
        assert recovered.status_code == 200
        assert recovered.headers["x-dots-request-id"] == rid
        assert base64.b64decode(recovered.json()["data"][0]["b64_json"]) == OUTPUT
        assert objects.puts == [RED]
        assert len(webhook.events) == 1


async def test_reject_untrusted_signed_url_before_transfer(tmp_path, monkeypatch):
    async with connector(tmp_path) as (api, objects, _, webhook, *_):
        monkeypatch.setattr(objects, "upload_url", lambda _: "https://other.test/?secret=token")
        result = await api.post(CHAT, json=chat(part()))
        assert result.status_code == 502
        assert "secret" not in result.text
        assert not objects.puts and not webhook.events


async def test_reject_download_with_more_bytes_than_authorized(tmp_path, monkeypatch):
    async with connector(tmp_path) as (api, objects, bridge, webhook, *_):
        task = asyncio.create_task(api.post(GENERATE, json={"prompt": "test"}))
        rid = (await event(webhook))["request_id"]
        monkeypatch.setattr(objects, "get", lambda _: OUTPUT + b"extra")
        await finish(bridge, objects, rid, [(OUTPUT, "image/png")])
        response = await task
        assert response.status_code == 502
        assert response.json()["error"]["code"] == "image_invalid"
        assert response.headers["x-dots-request-id"] == rid


@pytest.mark.parametrize(
    ("files", "code"),
    [
        ([], "image_missing"),
        ([(RED, "image/png"), (OUTPUT, "image/png")], "image_count_mismatch"),
        ([(b"damaged", "image/png")], "image_invalid"),
        ([(BLUE, "image/jpeg")], "image_invalid"),
        ([(OUTPUT, "image/jpeg")], "image_invalid"),
        ([(OUTPUT, "image/png"), (RED, "text/plain; charset=utf-8")], "image_invalid"),
        ([(OUTPUT, "image/png")], "image_download_failed"),
    ],
)
async def test_invalid_results_never_return_text_or_retry(tmp_path, files, code):
    async with connector(tmp_path) as (api, objects, bridge, webhook, *_):
        task = asyncio.create_task(api.post(GENERATE, json={"prompt": "test"}))
        rid = (await event(webhook))["request_id"]
        if code == "image_download_failed":
            objects.fail_get = 302
        await finish(bridge, objects, rid, files, text="private explanation")
        result = await task
        assert result.status_code == 502 and result.json()["error"]["code"] == code
        assert result.headers["x-dots-request-id"] == rid
        assert result.headers["x-should-retry"] == "false"
        assert "private explanation" not in result.text
        assert "signature=hidden" not in result.text
        assert len(webhook.events) == 1


async def test_edit_cannot_return_input_artifact(tmp_path):
    async with connector(tmp_path) as (api, objects, bridge, webhook, *_):
        task = asyncio.create_task(
            api.post(EDIT, data={"prompt": "edit"}, files={"image": ("x.png", RED)})
        )
        data = await event(webhook)
        await bridge.send_to_app(
            kind="reply", request_id=data["request_id"], artifact_ids=data["artifact_ids"]
        )
        assert (await task).json()["error"]["code"] == "image_invalid"
        assert not objects.gets


async def test_recover_generation_after_timeout(tmp_path):
    async with connector(tmp_path, reply_timeout=0.25) as (api, objects, bridge, webhook, *_):
        opts = {"json": {"prompt": "test"}, "headers": {"Idempotency-Key": "stable"}}
        result = await api.post(GENERATE, **opts)
        assert result.status_code == 504
        rid = result.headers["x-dots-request-id"]
        await finish(bridge, objects, rid, [(OUTPUT, "image/png")])
        retried = await api.post(GENERATE, **opts)
        assert retried.status_code == 200
        assert retried.headers["x-dots-request-id"] == rid
        assert len(webhook.events) == 1
