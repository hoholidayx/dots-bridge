"""End-to-end HTTP/OAuth/MCP coverage without a live dots account."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
from contextlib import asynccontextmanager
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from cryptography.fernet import Fernet

from dots_bridge import AsyncBridgeClient, DotsBridge, ReceivedMessage, Settings, create_app
from dots_bridge.app import MAX_REQUEST_BYTES
from dots_bridge.errors import BridgeError
from dots_bridge.mcp import PROTOCOL_VERSION

BASE = "https://bridge.example"
CALLBACK = "https://chatgpt.example/callback"
OWNER_KEY = "test-owner-key-" + "a" * 40
API_KEY = "test-application-key-" + "b" * 40
HOST_TOKEN = "test-host-token-" + "d" * 40
VERIFIER = "test-verifier-" + "c" * 48
CHALLENGE = (
    base64.urlsafe_b64encode(hashlib.sha256(VERIFIER.encode()).digest()).decode().rstrip("=")
)
WEBHOOK_KEY = b"test-webhook-key-for-integration!"
WEBHOOK_SECRET = "whsec_" + base64.b64encode(WEBHOOK_KEY).decode()


class Webhook:
    """A public receiver that verifies the exact delivered Standard Webhooks bytes."""

    def __init__(self):
        self.verifications = []
        self.events = []
        self.received = asyncio.Event()

    async def __call__(self, url, body, headers):
        assert url == "https://hooks.example/ingress"
        message = (
            headers["webhook-id"].encode()
            + b"."
            + headers["webhook-timestamp"].encode()
            + b"."
            + body
        )
        expected = "v1," + base64.b64encode(hmac.digest(WEBHOOK_KEY, message, "sha256")).decode()
        assert hmac.compare_digest(headers["webhook-signature"], expected)
        payload = json.loads(body)
        if payload.get("type") == "verification":
            self.verifications.append(payload)
            return httpx.Response(200, json={"challenge": payload["challenge"]})
        self.events.append((payload, headers))
        self.received.set()
        return httpx.Response(202)


@asynccontextmanager
async def running_app(tmp_path, *, start_worker=False, artifact_storage=None, host_mcp=False):
    settings = Settings(
        public_base_url=BASE,
        redirect_uri=CALLBACK,
        owner_key=OWNER_KEY,
        api_key=API_KEY,
        host_mcp_token_sha256=hashlib.sha256(HOST_TOKEN.encode()).hexdigest() if host_mcp else None,
        storage_key=Fernet.generate_key().decode(),
        db_path=tmp_path / "data" / "bridge.db",
        worker_interval_seconds=0.01,
    )
    webhook = Webhook()
    bridge = DotsBridge(settings, webhook_post=webhook, artifact_storage=artifact_storage)
    app = create_app(settings, bridge=bridge, start_worker=start_worker)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url=BASE,
            follow_redirects=False,
        ) as client:
            yield client, app, bridge, webhook


async def login(client, *, scope="events:read messages:reply"):
    response = await client.get(
        "/authorize",
        params={
            "client_id": "dots-bridge",
            "redirect_uri": CALLBACK,
            "response_type": "code",
            "resource": BASE + "/mcp",
            "scope": scope,
            "code_challenge": CHALLENGE,
            "code_challenge_method": "S256",
            "state": "test-state",
        },
    )
    assert response.status_code == 302, response.text
    location = response.headers["location"]
    request_id = parse_qs(urlsplit(location).query)["request_id"][0]
    assert (await client.get(location)).status_code == 200
    response = await client.post(
        "/consent",
        data={"request_id": request_id, "owner_key": OWNER_KEY},
        headers={"Origin": BASE},
    )
    assert response.status_code == 302, response.text
    params = parse_qs(urlsplit(response.headers["location"]).query)
    assert params["state"] == ["test-state"]
    response = await client.post(
        "/token",
        data={
            "client_id": "dots-bridge",
            "grant_type": "authorization_code",
            "code": params["code"][0],
            "code_verifier": VERIFIER,
            "redirect_uri": CALLBACK,
            "resource": BASE + "/mcp",
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def bearer(token):
    return {"Authorization": "Bearer " + token}


async def rpc(client, token, method, params=None, *, path="/mcp"):
    params = {
        **(params or {}),
        "_meta": {
            "io.modelcontextprotocol/protocolVersion": PROTOCOL_VERSION,
            "io.modelcontextprotocol/clientCapabilities": {},
        },
    }
    headers = {
        **(bearer(token) if token is not None else {}),
        "Accept": "application/json, text/event-stream",
        "MCP-Protocol-Version": PROTOCOL_VERSION,
        "Mcp-Method": method,
    }
    if "name" in params:
        headers["Mcp-Name"] = params["name"]
    return await client.post(
        path,
        headers=headers,
        json={"jsonrpc": "2.0", "id": "integration", "method": method, "params": params},
    )


async def host_tool(client, name, args=None):
    result = await rpc(
        client, HOST_TOKEN, "tools/call", {"name": name, "arguments": args or {}}, path="/host/mcp"
    )
    assert result.status_code == 200, result.text
    return result.json()["result"]


async def test_private_routes_ignore_credentials_without_opening_public_mcp(tmp_path):
    settings = Settings(
        public_base_url=BASE,
        owner_key=OWNER_KEY,
        storage_key=Fernet.generate_key().decode(),
        db_path=tmp_path / "private.db",
        host_mcp_token_sha256="",
    )
    app = create_app(settings, start_worker=False)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="https://nas.internal:18766",
            headers={"Origin": "https://client.internal"},
        ) as client,
    ):
        for token in (None, "", "unused"):
            headers = {} if token is None else bearer(token)
            response = await client.get("/api/subscriptions", headers=headers)
            assert response.json() == {"subscriptions": []}
            response = await rpc(client, token, "tools/list", path="/host/mcp")
            assert "send_message" in {t["name"] for t in response.json()["result"]["tools"]}
        response = await client.post("/api/messages", content=b"a" * (MAX_REQUEST_BYTES + 1))
        assert response.status_code == 413
        for path in ("/api/subscriptions", "/host/mcp"):
            assert (await client.get(BASE + path)).status_code == 404
            assert (await client.get(path, headers={"CF-Ray": "test"})).status_code == 404
        client.headers.pop("Origin")
        assert (await rpc(client, None, "tools/list", path=BASE + "/mcp")).status_code == 401
        assert (await client.get("/.well-known/oauth-authorization-server")).status_code == 400


async def test_host_mcp_auth_and_legacy_initialization(tmp_path):
    async with running_app(tmp_path / "disabled") as (client, *_):
        assert (await rpc(client, HOST_TOKEN, "tools/list", path="/host/mcp")).status_code == 404

    async with running_app(tmp_path / "enabled", host_mcp=True) as (client, *_):
        token = (await login(client))["access_token"]
        for rejected in (token, OWNER_KEY, API_KEY, "bogus-token"):
            assert (await rpc(client, rejected, "tools/list", path="/host/mcp")).status_code == 401
        assert (await rpc(client, HOST_TOKEN, "tools/list")).status_code == 401
        http_result = await client.get("/api/subscriptions", headers=bearer(HOST_TOKEN))
        assert http_result.status_code == 401
        assert (await client.post("/host/mcp", json={})).status_code == 401
        headers = {**bearer(HOST_TOKEN), "Accept": "application/json, text/event-stream"}
        response = await client.post(
            "/host/mcp",
            json={
                "jsonrpc": "2.0",
                "id": "init",
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-11-25",
                    "capabilities": {},
                    "clientInfo": {"name": "host-test", "version": "1"},
                },
            },
            headers=headers,
        )
        assert response.status_code == 200, response.text
        assert "events" not in response.json()["result"]["capabilities"]
        tools = await rpc(client, HOST_TOKEN, "tools/list", path="/host/mcp")
        assert {tool["name"] for tool in tools.json()["result"]["tools"]} == {
            "send_message",
            "get_message",
            "list_subscriptions",
            "list_inbox",
            "acknowledge_received",
            "list_history",
            "request_artifact_upload",
            "get_artifact_download",
            "list_artifact_metadata",
            "preview_management",
            "apply_management",
        }
        assert (await rpc(client, token, "tools/list")).status_code == 200


async def test_host_mcp_queue_receipts_and_resume_after_restart(tmp_path):
    consumer = {"consumer_id": "novia-test", "channel": "chat"}
    async with running_app(tmp_path, host_mcp=True) as (client, _, bridge, webhook):
        assert (await host_tool(client, "list_inbox", consumer))["structuredContent"] == {
            "cursor": 0,
            "messages": [],
        }
        token = (await login(client))["access_token"]
        await subscribe(client, token)
        message = {"text": "hello", "channel": "chat", "idempotency_key": "host-send-1"}
        sent = (await host_tool(client, "send_message", {"message": message}))["structuredContent"]
        request_id = sent["request_id"]
        retry = (await host_tool(client, "send_message", {"message": message}))["structuredContent"]
        assert retry["request_id"] == request_id
        assert (
            await host_tool(client, "send_message", {"message": {**message, "text": "changed"}})
        )["isError"]
        assert (await host_tool(client, "send_message", {"message": {"text": "no key"}}))["isError"]
        assert await bridge.process_next()
        assert not await bridge.process_next()
        assert len(webhook.events) == 1
        await bridge.report_progress(request_id, "working", idempotency_key="host-progress")
        await bridge.send_to_app("done", kind="reply", request_id=request_id)
        await bridge.send_to_app("notice", kind="push", channel="chat", idempotency_key="host-push")

    app = create_app(bridge.settings, start_worker=False)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=BASE) as client,
    ):
        page = (await host_tool(client, "list_inbox", consumer))["structuredContent"]
        assert [m["kind"] for m in page["messages"]] == ["progress", "reply", "push"]
        assert (await host_tool(client, "list_inbox", consumer))["structuredContent"] == page
        sequence = page["messages"][1]["sequence"]
        for _ in range(2):
            ack = await host_tool(
                client, "acknowledge_received", {**consumer, "sequence": sequence}
            )
            assert ack["structuredContent"] == {"cursor": sequence}
        unread = (await host_tool(client, "list_inbox", consumer))["structuredContent"]
        assert unread["messages"] == [page["messages"][2]]
        history = await host_tool(client, "list_history", {"query": {"request_id": request_id}})
        assert [m["kind"] for m in history["structuredContent"]["entries"]] == [
            "reply",
            "progress",
            "request",
        ]
        status = await host_tool(client, "get_message", {"request_id": request_id})
        assert status["structuredContent"]["reply_status"] == "replied"


async def subscribe(client, token):
    response = await rpc(
        client,
        token,
        "events/subscribe",
        {
            "name": "app.message.created",
            "arguments": {"channel": "chat"},
            "delivery": {
                "mode": "webhook",
                "url": "https://hooks.example/ingress",
                "secret": WEBHOOK_SECRET,
            },
        },
    )
    assert response.status_code == 200, response.text
    assert "error" not in response.json(), response.text
    return response.json()["result"]["id"]


@pytest.mark.asyncio
async def test_oauth_events_delivery_and_mcp_reply_through_real_http_app(tmp_path):
    async with running_app(tmp_path) as (client, app, bridge, webhook):
        tokens = await login(client)
        token = tokens["access_token"]
        discovery = await rpc(client, token, "server/discover")
        assert discovery.json()["result"]["capabilities"]["events"] == {}
        subscription_id = await subscribe(client, token)
        assert len(webhook.verifications) == 1
        response = await client.post(
            "/api/messages",
            headers=bearer(API_KEY),
            json={
                "text": "日本語のメッセージ",
                "channel": "chat",
                "metadata": {"source": "integration"},
                "idempotency_key": "one-request",
            },
        )
        assert response.status_code == 202, response.text
        message = response.json()
        assert message["subscription_id"] == subscription_id
        assert message["delivery_status"] == "queued"
        assert await bridge.process_next() is True
        assert await bridge.process_next() is False
        event, headers = webhook.events[0]
        assert event["eventId"] == message["event_id"] == headers["webhook-id"]
        assert event["data"] == {
            "request_id": message["request_id"],
            "text": "日本語のメッセージ",
            "channel": "chat",
            "metadata": {"source": "integration"},
        }
        response = await rpc(
            client,
            token,
            "tools/call",
            {
                "name": "respond_sync",
                "arguments": {
                    "request_id": message["request_id"],
                    "text": "dotsからの応答です。",
                },
            },
        )
        assert response.status_code == 200, response.text
        result = response.json()["result"]
        assert result.get("isError") is not True, response.text
        assert result["structuredContent"]["text"] == "dotsからの応答です。"
        response = await client.get(
            "/api/messages/" + message["request_id"], headers=bearer(API_KEY)
        )
        assert response.status_code == 200
        assert response.json()["reply"] == "dotsからの応答です。"
        assert response.json()["reply_status"] == "replied"
        assert response.json()["delivery_status"] == "accepted"
        assert response.json()["attempts"] == 1
        assert bridge._worker is None
        assert app.state.auth is not None


@pytest.mark.asyncio
async def test_application_owner_and_oauth_credentials_have_separate_roles(tmp_path):
    async with running_app(tmp_path) as (client, app, bridge, webhook):
        token = (await login(client))["access_token"]
        for wrong in (OWNER_KEY, token, "invalid"):
            response = await client.get("/api/subscriptions", headers=bearer(wrong))
            assert response.status_code == 401
            assert response.headers["www-authenticate"] == "Bearer"
        assert (await client.get("/api/subscriptions", headers=bearer(API_KEY))).status_code == 200
        for wrong in (OWNER_KEY, API_KEY, "invalid"):
            assert (await rpc(client, wrong, "events/list")).status_code == 401
        assert (await rpc(client, token, "events/list")).status_code == 200
        assert app.state.auth.check_owner_key(OWNER_KEY)
        assert not app.state.auth.check_owner_key(API_KEY)
        assert not app.state.auth.check_owner_key(token)
        assert not webhook.events


@pytest.mark.asyncio
async def test_application_guards_origin_host_body_and_finite_json(tmp_path):
    async with running_app(tmp_path) as (client, app, bridge, webhook):
        headers = bearer(API_KEY)
        response = await client.get("/api/subscriptions", headers={**headers, "Origin": "null"})
        assert response.status_code == 403 and response.json()["code"] == "origin_rejected"
        response = await client.get(
            "/api/subscriptions",
            headers={**headers, "Origin": "https://evil.example"},
        )
        assert response.status_code == 403
        assert (
            await client.get("/api/subscriptions", headers={**headers, "Origin": BASE})
        ).status_code == 200
        assert (await client.get("/health", headers={"Host": "evil.example"})).status_code == 400
        response = await client.post("/api/messages", headers=headers, content="text")
        assert response.status_code == 415
        json_headers = {**headers, "Content-Type": "application/json"}
        for invalid in (
            '{"text":"hello","metadata":{"x":NaN}}',
            '{"text":"hello","metadata":{"x":Infinity}}',
        ):
            response = await client.post("/api/messages", headers=json_headers, content=invalid)
            assert response.status_code == 400 and response.json()["code"] == "invalid_json"
        response = await client.post(
            "/api/messages", headers=json_headers, content='{"text":"x","metadata":{"x":1e999}}'
        )
        assert response.status_code in (400, 422)
        response = await client.post("/api/messages", headers=json_headers, content='{"text":')
        assert response.status_code == 400
        response = await client.post("/api/messages", headers=headers, json={"text": " "})
        assert response.status_code == 422
        response = await client.post(
            "/api/messages",
            headers={**json_headers, "Content-Length": str(MAX_REQUEST_BYTES + 1)},
            content="{}",
        )
        assert response.status_code == 413 and response.json()["code"] == "body_too_large"

        async def chunks():
            yield b"x" * (MAX_REQUEST_BYTES // 2)
            yield b"x" * (MAX_REQUEST_BYTES // 2 + 1)

        response = await client.post("/api/messages", headers=json_headers, content=chunks())
        assert response.status_code == 413
        assert not webhook.events


@pytest.mark.asyncio
async def test_sdk_revocation_deletes_subscriptions_and_cancels_queued_delivery(tmp_path):
    async with running_app(tmp_path) as (client, app, bridge, webhook):
        tokens = await login(client)
        await subscribe(client, tokens["access_token"])
        response = await client.post(
            "/api/messages",
            headers=bearer(API_KEY),
            json={"text": "waiting", "channel": "chat"},
        )
        assert response.status_code == 202
        request_id = response.json()["request_id"]
        response = await client.post(
            "/revoke",
            data={
                "client_id": "dots-bridge",
                "token": tokens["refresh_token"],
                "token_type_hint": "refresh_token",
            },
        )
        assert response.status_code == 200, response.text
        assert (await rpc(client, tokens["access_token"], "events/list")).status_code == 401
        subscriptions = await client.get("/api/subscriptions", headers=bearer(API_KEY))
        assert subscriptions.json() == {"subscriptions": []}
        message = await client.get("/api/messages/" + request_id, headers=bearer(API_KEY))
        assert message.json()["delivery_status"] == "cancelled"
        assert message.json()["error"] == "authorization_revoked"
        assert await bridge.process_next() is False
        assert not webhook.events


async def test_callback_receiver_handles_reply_and_unsolicited_push_over_http(tmp_path):
    async with running_app(tmp_path) as (http, app, bridge, webhook):
        token = (await login(http))["access_token"]
        await subscribe(http, token)
        seen = []
        delivered = asyncio.Event()
        async with AsyncBridgeClient(
            BASE,
            api_key=API_KEY,
            transport=httpx.ASGITransport(app=app),
        ) as client:

            @client.on_received
            async def receive(message: ReceivedMessage):
                seen.append(message)
                if len(seen) == 2:
                    delivered.set()

            await client.start_receiving(
                consumer_id="callback-app", channel="chat", poll_interval=0.01
            )
            request = await client.send_message("返答してください", channel="chat")
            assert request["reply"] is None
            assert not seen
            await bridge.process_next()
            result = await rpc(
                http,
                token,
                "tools/call",
                {
                    "name": "respond_sync",
                    "arguments": {
                        "request_id": request["request_id"],
                        "text": "返信です",
                    },
                },
            )
            assert not result.json()["result"].get("isError")
            # Unsolicited messages work even with no active application subscription.
            await bridge.revoke_subscriptions()
            bridge.settings.inbox_channel = "chat"
            http.headers["Idempotency-Key"] = "notification-1"
            arguments = {"text": "dotsからのお知らせ"}
            for _ in range(2):
                result = await rpc(
                    http,
                    token,
                    "tools/call",
                    {
                        "name": "reply",
                        "arguments": arguments,
                    },
                )
                assert not result.json()["result"].get("isError"), result.text
            await asyncio.wait_for(delivered.wait(), 2)
            assert [(m.kind, m.text) for m in seen] == [
                ("reply", "返信です"),
                ("push", "dotsからのお知らせ"),
            ]
            assert seen[0].request_id == request["request_id"]
            assert seen[1].request_id is None
            assert seen[1].metadata == {}
            async with asyncio.timeout(2):
                # Callback completion precedes the durable acknowledgement.
                while True:  # noqa: ASYNC110 - Poll persisted state.
                    if (
                        await client.get_consumer_cursor("callback-app", "chat")
                        >= seen[-1].sequence
                    ):
                        break
                    await asyncio.sleep(0.01)
            await client.stop_receiving()
            assert not client.receiving

        # A new client resumes its consumer checkpoint and receives only new messages.
        await bridge.send_to_app(
            "再開後の通知", kind="push", idempotency_key="notification-2", channel="chat"
        )
        resumed = []
        done = asyncio.Event()
        async with AsyncBridgeClient(
            BASE,
            api_key=API_KEY,
            transport=httpx.ASGITransport(app=app),
        ) as client:

            @client.on_received
            async def receive_after_restart(message):
                resumed.append(message.text)
                done.set()

            await client.start_receiving(
                consumer_id="callback-app", channel="chat", poll_interval=0.01
            )
            await asyncio.wait_for(done.wait(), 2)
            assert resumed == ["再開後の通知"]


@pytest.mark.parametrize(
    "query",
    [
        "after=-1",
        "after=abc",
        "after=9223372036854775808",
        "limit=0",
        "limit=101",
        "limit=1&limit=2",
        "channel=bad/channel",
        "unknown=value",
    ],
)
async def test_received_api_rejects_invalid_queries(tmp_path, query):
    async with running_app(tmp_path) as (client, app, bridge, webhook):
        response = await client.get("/api/received?" + query, headers=bearer(API_KEY))
        assert response.status_code == 422


async def test_received_api_and_checkpoint_require_application_auth_and_validate_ack(tmp_path):
    async with running_app(tmp_path) as (client, app, bridge, webhook):
        token = (await login(client))["access_token"]
        for path in ("/api/received", "/api/consumers/my-app"):
            for key in (OWNER_KEY, token, "wrong"):
                assert (await client.get(path, headers=bearer(key))).status_code == 401
        assert (
            await client.post("/api/consumers/my-app/ack", json={"sequence": 0})
        ).status_code == 401
        headers = bearer(API_KEY)
        for value in (-1, True, 1.5, "1", 9223372036854775808):
            response = await client.post(
                "/api/consumers/my-app/ack", headers=headers, json={"sequence": value}
            )
            assert response.status_code == 422
        response = await client.post(
            "/api/consumers/my-app/ack", headers=headers, json={"sequence": 500}
        )
        assert response.status_code == 400
        message = await bridge.send_to_app(
            "通知", kind="push", idempotency_key="push", channel="chat"
        )
        response = await client.post(
            "/api/consumers/my-app/ack",
            headers=headers,
            json={"sequence": message["sequence"], "channel": "chat"},
        )
        assert response.json() == {"cursor": message["sequence"]}
        assert (
            await client.get("/api/consumers/my-app?channel=other", headers=headers)
        ).status_code == 409


@pytest.mark.asyncio
async def test_lifespan_worker_delivers_without_manual_processing(tmp_path):
    async with running_app(tmp_path, start_worker=True) as (client, app, bridge, webhook):
        token = (await login(client))["access_token"]
        await subscribe(client, token)
        response = await client.post(
            "/api/messages",
            headers=bearer(API_KEY),
            json={"text": "automatic", "channel": "chat"},
        )
        assert response.status_code == 202
        await asyncio.wait_for(webhook.received.wait(), timeout=2)
        assert webhook.events[0][0]["data"]["text"] == "automatic"
        assert bridge._worker is not None
    assert bridge._worker is None


@pytest.mark.asyncio
async def test_real_oauth_narrowed_tokens_enforce_each_mcp_action_scope(tmp_path):
    async with running_app(tmp_path) as (client, app, bridge, webhook):
        full_token = (await login(client))["access_token"]
        await subscribe(client, full_token)
        response = await client.post(
            "/api/messages",
            headers=bearer(API_KEY),
            json={"text": "Scoped permissions", "channel": "chat"},
        )
        request_id = response.json()["request_id"]
        assert await bridge.process_next() is True
        read_token = (await login(client, scope="events:read"))["access_token"]
        assert (await rpc(client, read_token, "events/list")).json()["result"]["events"]
        response = await rpc(client, read_token, "tools/list")
        names = {tool["name"] for tool in response.json()["result"]["tools"]}
        assert names == {"get_current_user", "get_message", "get_artifact_download"}
        response = await rpc(
            client,
            read_token,
            "tools/call",
            {
                "name": "get_message",
                "arguments": {"request_id": request_id},
            },
        )
        assert response.json()["result"]["structuredContent"]["text"] == "Scoped permissions"
        response = await rpc(
            client,
            read_token,
            "tools/call",
            {
                "name": "respond_sync",
                "arguments": {"request_id": request_id, "text": "Forbidden"},
            },
        )
        denied = response.json()
        assert "error" in denied or denied.get("result", {}).get("isError") is True
        assert (await bridge.get_message(request_id))["reply"] is None

        reply_token = (await login(client, scope="messages:reply"))["access_token"]
        response = await rpc(client, reply_token, "events/list")
        assert response.json()["error"]["data"]["reason"] == "insufficient_scope"
        response = await rpc(client, reply_token, "tools/list")
        assert {tool["name"] for tool in response.json()["result"]["tools"]} == {
            "reply",
            "respond_sync",
            "request_artifact_upload",
        }
        response = await rpc(
            client,
            reply_token,
            "tools/call",
            {
                "name": "respond_sync",
                "arguments": {"request_id": request_id, "text": "Allowed"},
            },
        )
        assert response.json()["result"]["structuredContent"]["text"] == "Allowed"
        assert (await bridge.get_message(request_id))["reply"] == "Allowed"


@pytest.mark.asyncio
@pytest.mark.parametrize("replay_endpoint", ["/token", "/revoke"])
async def test_rotated_refresh_replay_revokes_successor_and_cancels_delivery(
    tmp_path, replay_endpoint
):
    async with running_app(tmp_path) as (client, app, bridge, webhook):
        tokens = await login(client)
        await subscribe(client, tokens["access_token"])
        response = await client.post(
            "/api/messages",
            headers=bearer(API_KEY),
            json={"text": "Must not deliver after revocation", "channel": "chat"},
        )
        request_id = response.json()["request_id"]
        response = await client.post(
            "/token",
            data={
                "client_id": "dots-bridge",
                "grant_type": "refresh_token",
                "refresh_token": tokens["refresh_token"],
            },
        )
        assert response.status_code == 200
        successor = response.json()
        if replay_endpoint == "/token":
            response = await client.post(
                "/token",
                data={
                    "client_id": "dots-bridge",
                    "grant_type": "refresh_token",
                    "refresh_token": tokens["refresh_token"],
                },
            )
            assert response.json()["error"] == "invalid_grant"
        else:
            response = await client.post(
                "/revoke",
                data={
                    "client_id": "dots-bridge",
                    "token": tokens["refresh_token"],
                    "token_type_hint": "refresh_token",
                },
            )
            assert response.status_code == 200
        assert (await rpc(client, successor["access_token"], "events/list")).status_code == 401
        assert (await client.get("/api/subscriptions", headers=bearer(API_KEY))).json() == {
            "subscriptions": [],
        }
        message = await bridge.get_message(request_id)
        assert message["delivery_status"] == "cancelled"
        assert message["error"] == "authorization_revoked"
        assert await bridge.process_next() is False
        assert not webhook.events


async def test_json_media_type_case_and_whitespace_only_messages(tmp_path):
    async with running_app(tmp_path) as (client, _, bridge, _):
        for content_type in ("Application/JSON", "APPLICATION/JSON ; charset=utf-8"):
            response = await client.post(
                "/api/messages",
                headers={**bearer(API_KEY), "Content-Type": content_type},
                json={"text": "plain text"},
            )
            assert response.status_code == 409
            assert response.json()["code"] == "no_subscription"
        for blank in ("\ufeff", " \ufeff\n", "\x85"):
            response = await client.post(
                "/api/messages", headers=bearer(API_KEY), json={"text": blank}
            )
            assert response.status_code == 422
            with pytest.raises(BridgeError) as caught:
                await bridge.reply(blank, None, send_key="blank")
            assert caught.value.code == "invalid_push"
        await bridge.reply("\ufeff hello", None, send_key="visible")
        assert (await bridge.list_received(channel="default"))[0]["text"] == "\ufeff hello"
