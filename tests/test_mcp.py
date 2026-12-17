"""Exercise actual HTTP wire responses through FastMCP and the MCP SDK."""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Any

import httpx
import pytest
from fastmcp.server.auth import StaticTokenVerifier

from dots_bridge.errors import BridgeError
from dots_bridge.mcp import PROTOCOL_VERSION, create_mcp
from dots_bridge.trace import Trace


class Backend:
    owner_user_id = "alice"

    def __init__(self):
        self.trace = Trace()
        self.calls = []

    async def list_events(self):
        return [{"name": "app.message.created", "delivery": ["webhook"]}]

    async def subscribe(self, params, owner):
        self.calls.append(("subscribe", params, owner))
        if params["name"] != "app.message.created":
            raise BridgeError("event_not_found", "Unknown event.")
        return {"id": "sub_test", "refreshBefore": None, "cursor": None, "truncated": False}

    async def unsubscribe(self, params, owner):
        self.calls.append(("unsubscribe", params, owner))
        return {}

    async def get_message(self, request_id):
        return {"request_id": request_id, "text": "Hello", "metadata": {"source": "test"}}

    async def send_to_app(self, text, *, kind, request_id, artifact_ids):
        self.calls.append((kind, request_id, text))
        if request_id == "missing":
            raise BridgeError("message_not_found", "Unknown request.", 404)
        return {"request_id": request_id, "text": text}

    async def reply(self, text, attachments, *, send_key):
        self.calls.append(("inbox", text, attachments))
        return {"id": send_key}

    async def request_artifact_upload(self, payload):
        self.calls.append(("upload", payload))
        return {"artifact_id": "art_" + "a" * 32}

    async def get_artifact_download(self, artifact_id):
        self.calls.append(("download", artifact_id))
        return {"artifact_id": artifact_id}


@asynccontextmanager
async def rpc_client(backend: Backend, *, auth=None, token=None):
    mcp = create_mcp(backend, auth)
    app = mcp.http_app(
        path="/mcp", json_response=True, stateless_http=True, allowed_hosts=["testserver"]
    )
    headers = {"Accept": "application/json, text/event-stream"}
    if token is not None:
        headers["Authorization"] = "Bearer " + token
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
            headers=headers,
        ) as client:

            async def call(method: str, params: dict[str, Any] | None = None):
                payload = {
                    **(params or {}),
                    "_meta": {
                        "io.modelcontextprotocol/protocolVersion": PROTOCOL_VERSION,
                        "io.modelcontextprotocol/clientCapabilities": {},
                    },
                }
                request_headers = {
                    "MCP-Protocol-Version": PROTOCOL_VERSION,
                    "Mcp-Method": method,
                }
                if "name" in payload:
                    request_headers["Mcp-Name"] = payload["name"]
                return await client.post(
                    "/mcp",
                    headers=request_headers,
                    json={"jsonrpc": "2.0", "id": "test", "method": method, "params": payload},
                )

            yield call


@pytest.mark.asyncio
async def test_modern_discovery_and_tools_survive_sdk_wire_validation():
    async with rpc_client(Backend()) as call:
        response = await call("server/discover")
        assert response.status_code == 200
        discovery = response.json()["result"]
        assert discovery["supportedVersions"] == [PROTOCOL_VERSION]
        assert discovery["capabilities"]["events"] == {}
        assert "tools" in discovery["capabilities"]
        assert discovery["resultType"] == "complete"
        assert discovery["_meta"]["io.modelcontextprotocol/serverInfo"]["name"] == "dots-bridge"

        tools = (await call("tools/list")).json()["result"]["tools"]
        assert {tool["name"] for tool in tools} == {
            "reply",
            "get_current_user",
            "get_message",
            "respond_sync",
            "request_artifact_upload",
            "get_artifact_download",
        }
        push = next(tool for tool in tools if tool["name"] == "reply")
        assert push["annotations"]["idempotentHint"] is False
        assert push["annotations"]["readOnlyHint"] is False
        assert push["_meta"]["securitySchemes"][0]["scopes"] == ["messages:reply"]
        assert push["securitySchemes"] == push["_meta"]["securitySchemes"]
        assert set(push["inputSchema"]["properties"]) == {"text", "attachments"}
        result = (await call("tools/call", {"name": "get_current_user", "arguments": {}})).json()[
            "result"
        ]
        assert result["structuredContent"] == {"user_id": "alice"}


@pytest.mark.asyncio
async def test_events_lifecycle_uses_extension_handlers_and_preserves_ttl_semantics():
    backend = Backend()
    async with rpc_client(backend) as call:
        events = (await call("events/list")).json()["result"]
        assert events["events"][0]["name"] == "app.message.created"
        params = {
            "name": "app.message.created",
            "arguments": {"channel": "chat"},
            "delivery": {
                "mode": "webhook",
                "url": "https://example.com/hook",
                "secret": "whsec_test",
            },
        }
        result = (await call("events/subscribe", params)).json()["result"]
        assert result["id"] == "sub_test"
        assert backend.calls[-1] == ("subscribe", params, "alice")
        await call("events/subscribe", {**params, "ttlMs": None})
        assert "ttlMs" in backend.calls[-1][1]
        assert backend.calls[-1][1]["ttlMs"] is None

        unsubscribe = {**params, "delivery": {"mode": "webhook", "url": "https://example.com/hook"}}
        result = (await call("events/unsubscribe", unsubscribe)).json()["result"]
        assert result["resultType"] == "complete"
        assert backend.calls[-1] == ("unsubscribe", unsubscribe, "alice")

        invalid = (await call("events/subscribe", {**params, "name": "unknown"})).json()["error"]
        assert invalid["code"] == -32602
        assert invalid["data"]["reason"] == "event_not_found"


@pytest.mark.asyncio
async def test_reply_tools_call_backend_and_return_safe_errors():
    backend = Backend()
    async with rpc_client(backend) as call:
        result = (
            await call("tools/call", {"name": "get_message", "arguments": {"request_id": "req_1"}})
        ).json()["result"]
        assert result["structuredContent"]["request_id"] == "req_1"
        result = (
            await call(
                "tools/call",
                {
                    "name": "respond_sync",
                    "arguments": {"request_id": "req_1", "text": "Done"},
                },
            )
        ).json()["result"]
        assert result["structuredContent"]["text"] == "Done"
        assert backend.calls[-1] == ("reply", "req_1", "Done")
        result = (
            await call(
                "tools/call",
                {
                    "name": "respond_sync",
                    "arguments": {"request_id": "missing", "text": "Done"},
                },
            )
        ).json()["result"]
        assert result["isError"] is True
        assert "message_not_found" in result["content"][0]["text"]


@pytest.mark.asyncio
@pytest.mark.parametrize("name", ["send_to_app", "report_progress", "cancel_request"])
async def test_retired_tools_have_no_aliases(name):
    backend = Backend()
    async with rpc_client(backend) as call:
        for args in (
            {"kind": "push", "text": "old"},
            {"kind": "reply", "text": "old", "request_id": "req_1"},
        ):
            result = (await call("tools/call", {"name": name, "arguments": args})).json()
            assert "error" in result or result["result"]["isError"]
        assert not backend.calls


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "args",
    [
        {"text": "hello"},
        {"request_id": "r", "action": "push", "text": "hello"},
        {"request_id": "r", "action": "final", "superseded_by": "r2", "text": "hello"},
        {
            "request_id": "r",
            "action": "progress",
            "attachments": ["art_" + "a" * 32],
            "text": "hello",
        },
        {"request_id": "r", "action": "cancel", "text": "hello", "superseded_by": "r2"},
        {"request_id": "r", "text": "x" * 64001},
        {"request_id": "r"},
        {"request_id": "r", "attachments": []},
    ],
)
async def test_sync_response_rejects_invalid_action_before_backend_calls(args):
    backend = Backend()
    async with rpc_client(backend) as call:
        result = (await call("tools/call", {"name": "respond_sync", "arguments": args})).json()
        assert "error" in result or result["result"]["isError"]
        assert not backend.calls


@pytest.mark.asyncio
async def test_authenticated_http_enforces_event_and_reply_scopes():
    auth = StaticTokenVerifier(
        tokens={
            "read-token": {"client_id": "test", "scopes": ["events:read"]},
            "reply-token": {"client_id": "test", "scopes": ["messages:reply"]},
        },
    )
    async with rpc_client(Backend(), auth=auth) as call:
        assert (await call("events/list")).status_code == 401
    backend = Backend()
    async with rpc_client(backend, auth=auth, token="read-token") as call:
        assert "events" in (await call("events/list")).json()["result"]
        tools = (await call("tools/list")).json()["result"]["tools"]
        assert {tool["name"] for tool in tools} == {
            "get_current_user",
            "get_message",
            "get_artifact_download",
        }
        upload = {
            "filename": "test",
            "size_bytes": 0,
            "content_md5": "1B2M2Y8AsgTpgAmY7PhCfg==",
            "idempotency_key": "test",
        }
        for name, arguments in (
            ("respond_sync", {"request_id": "req_1", "text": "Done"}),
            (
                "reply",
                {"text": "A reminder"},
            ),
            ("request_artifact_upload", upload),
        ):
            result = (await call("tools/call", {"name": name, "arguments": arguments})).json()
            assert "error" in result or result.get("result", {}).get("isError") is True
        assert backend.calls == []
        artifact_id = "art_" + "a" * 32
        download = await call(
            "tools/call",
            {"name": "get_artifact_download", "arguments": {"artifact_id": artifact_id}},
        )
        assert download.json()["result"]["structuredContent"]["artifact_id"] == artifact_id
    backend = Backend()
    async with rpc_client(backend, auth=auth, token="reply-token") as call:
        error = (await call("events/list")).json()["error"]
        assert error["data"]["reason"] == "insufficient_scope"
        tools = (await call("tools/list")).json()["result"]["tools"]
        assert {tool["name"] for tool in tools} == {
            "reply",
            "respond_sync",
            "request_artifact_upload",
        }
        result = (
            await call(
                "tools/call",
                {
                    "name": "reply",
                    "arguments": {"text": "A reminder"},
                },
            )
        ).json()["result"]
        assert result["structuredContent"] == {"sent": True}
        assert backend.calls == [("inbox", "A reminder", None)]
        grant = await call("tools/call", {"name": "request_artifact_upload", "arguments": upload})
        assert grant.json()["result"]["structuredContent"]["artifact_id"] == artifact_id
