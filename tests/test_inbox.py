"""PI-6 single-inbox delivery, through real HTTP and MCP with fake storage/webhooks."""

from test_app import API_KEY, bearer, login, rpc, running_app, subscribe
from test_artifacts import LocalObjects, call_tool, upload_fields


async def test_reply_without_request_preserves_order_and_repeated_text(tmp_path):
    objects = LocalObjects()
    async with running_app(tmp_path, artifact_storage=objects) as (client, _, bridge, _):
        token = (await login(client))["access_token"]
        tools = (await rpc(client, token, "tools/list")).json()["result"]["tools"]
        reply = next(t for t in tools if t["name"] == "reply")
        assert set(reply["inputSchema"]["properties"]) == {"text", "attachments"}
        ids = []
        for data in [b"alpha", b"beta"]:
            fields = upload_fields("unused", "image.png", data)
            del fields["idempotency_key"]
            grant = await call_tool(client, token, "request_artifact_upload", **fields)
            assert objects.put(grant, data) == 200
            ids.append(grant["artifact_id"])
        for _ in range(2):
            assert await call_tool(client, token, "reply", text="same") == {"sent": True}
        await call_tool(client, token, "reply", text="both", attachments=ids[::-1])
        await call_tool(client, token, "reply", attachments=ids[:1])
        rows = await bridge.list_received(channel="default")
        assert [r["text"] for r in rows] == ["same", "same", "both", ""]
        assert len({r["id"] for r in rows}) == 4
        assert rows[2]["artifact_ids"] == ids[::-1]
        assert rows[3]["artifact_ids"] == ids[:1]
        assert all(r["request_id"] is None and r["kind"] == "push" for r in rows)


async def test_inbox_transport_retry_and_conflict(tmp_path):
    async with running_app(tmp_path) as (client, _, bridge, _):
        token = (await login(client))["access_token"]
        client.headers["Idempotency-Key"] = "stable-per-invocation"
        for _ in range(2):
            await call_tool(client, token, "reply", text="once")
        conflict = await rpc(
            client, token, "tools/call", {"name": "reply", "arguments": {"text": "different"}}
        )
        assert conflict.json()["result"]["isError"]
        assert len(await bridge.list_received()) == 1


async def test_inbox_and_sync_have_separate_tools_and_no_fallback(tmp_path):
    async with running_app(tmp_path) as (client, _, bridge, webhook):
        token = (await login(client))["access_token"]
        await subscribe(client, token)
        bridge.settings.inbox_channel = "chat"
        data = {
            "text": "hello",
            "channel": "chat",
            "reply_mode": "inbox",
            "idempotency_key": "same",
        }
        for _ in range(2):
            r = await client.post("/api/messages", json=data, headers=bearer(API_KEY))
            assert r.status_code == 202
            incoming = r.json()
            assert incoming["reply_status"] == "not_requested"
        assert await bridge.process_next()
        event = webhook.events[-1][0]["data"]
        assert event == {"text": "hello", "channel": "chat", "metadata": {}, "reply_mode": "inbox"}
        assert not await bridge.process_next()
        sync = await bridge.send_message("normal", channel="chat", metadata={"pi_dots/inbox": True})
        event_read = await call_tool(
            client, token, "get_message", request_id=incoming["request_id"]
        )
        assert event_read == {
            "reply_mode": "inbox",
            "text": "hello",
            "channel": "chat",
            "metadata": {},
        }
        await call_tool(client, token, "reply", text="early")
        await call_tool(client, token, "respond_sync", request_id=sync["request_id"], text="final")
        for action in ("final", "progress"):
            result = await rpc(
                client,
                token,
                "tools/call",
                {
                    "name": "respond_sync",
                    "arguments": {
                        "action": action,
                        "request_id": incoming["request_id"],
                        "text": "wrong route",
                    },
                },
            )
            assert result.json()["result"]["isError"]
        for text in ("late", "later"):
            await call_tool(client, token, "reply", text=text)
        rows = await bridge.list_received(channel="chat")
        assert [r["kind"] for r in rows] == ["push", "reply", "push", "push"]
        assert [r["text"] for r in rows] == ["early", "final", "late", "later"]
        assert (await bridge.get_message(sync["request_id"]))["reply"] == "final"
        assert (await bridge.get_message(incoming["request_id"]))["reply"] is None
        assert (
            await call_tool(client, token, "get_message", request_id=incoming["request_id"])
            == event_read
        )
        assert (await bridge.get_message(incoming["request_id"]))["reply_status"] == "not_requested"
        status = await call_tool(client, token, "get_message", request_id=sync["request_id"])
        assert status["reply_status"] == "replied" and "reply_mode" not in status
