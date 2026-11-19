import asyncio
import json

import httpx
from dots_bridge import AsyncBridgeClient
from dots_bridge.models import ReceivedMessage

from dots_local.api import create_app


def receipt(seq, kind="push", request_id=None, meta=None):
    return ReceivedMessage(
        id=f"receipt-{seq}",
        sequence=seq,
        kind=kind,
        request_id=request_id,
        channel="default",
        text=f"text-{seq}",
        metadata=meta or {},
        received_at="2026-11-19T00:00:00Z",
    )


async def test_host_handoff_receipts_and_restart(tmp_path):
    (tmp_path / "host.token").write_text("old")
    (tmp_path / "config.json").write_text('{"channel":"default"}')
    receipts = [receipt(1)]
    cursor = 0
    sends = []

    def upstream(req):
        nonlocal cursor
        path = req.url.path
        if path.endswith("/ack"):
            cursor = json.loads(req.content)["sequence"]
            return httpx.Response(200, json={"cursor": cursor})
        if "/consumers/" in path:
            return httpx.Response(200, json={"cursor": cursor})
        if path.endswith("/received"):
            return httpx.Response(
                200,
                json={
                    "messages": [
                        r.model_dump()
                        for r in receipts
                        if r.sequence > int(req.url.params["after"])
                    ]
                },
            )
        if path.endswith("/subscriptions"):
            return httpx.Response(200, json={"subscriptions": [dict(id="sub1", channel="default")]})
        if path.endswith("/messages"):
            sends.append(json.loads(req.content))
            return httpx.Response(
                202, json=dict(request_id="req1", delivery_status="queued", reply_status="pending")
            )
        raise AssertionError(path)

    def app():
        return create_app(
            tmp_path, AsyncBridgeClient(api_key="test", transport=httpx.MockTransport(upstream))
        )

    first = app()
    old = {"Authorization": "Bearer old"}
    async with (
        first.router.lifespan_context(first),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=first), base_url="http://local", headers=old
        ) as c,
    ):
        for _ in range(50):
            if first.state.store.value("ready"):
                break
            await asyncio.sleep(0.02)
        assert cursor == 1
        p = {"idempotency_key": "same", "text": "first"}
        ident = (await c.post("/v1/messages", json=p)).json()["id"]
        assert (await c.post("/v1/messages", json=p)).json()["id"] == ident
        assert (await c.post("/v1/messages", json={**p, "text": "other"})).status_code == 409
        for _ in range(100):
            if sends:
                break
            await asyncio.sleep(0.02)
        assert len(sends) == 1
        waiting = asyncio.create_task(c.get("/v1/events?wait=2"))
        await asyncio.sleep(0.05)
        first.state.store.takeover(tmp_path / "new.token")
        assert (await waiting).status_code == 401
        assert (await c.post("/v1/events/ack", json={"sequence": 1})).status_code == 401
    receipts.extend([receipt(2, "reply", "req1"), receipt(3)])
    second = app()
    new = {"Authorization": "Bearer " + (tmp_path / "new.token").read_text().strip()}
    async with (
        second.router.lifespan_context(second),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=second), base_url="http://local", headers=new
        ) as c,
    ):
        items = (await c.get("/v1/events?wait=3")).json()["events"]
        assert [i["message_id"] for i in items] == [ident, None]
        assert (
            await c.post("/v1/events/ack", json={"sequence": items[-1]["sequence"] + 1})
        ).status_code == 409
        for _ in range(2):
            assert (
                await c.post("/v1/events/ack", json={"sequence": items[-1]["sequence"]})
            ).is_success
        assert (await c.get("/v1/events")).json() == {"events": []}
        assert (await c.get("/v1/messages/" + ident)).json()["reply"] == "replied"
        assert cursor == 3


def test_overlapping_requests_cancel_and_out_of_order_replies(tmp_path):
    from dots_local.store import Store, Submission

    (tmp_path / "host.token").write_text("fixture")
    s = Store(tmp_path)
    with s.db:
        s.set("ready", 1)
        old = s.submit(Submission(text="older", idempotency_key="1"))
        new = s.submit(Submission(text="newer", idempotency_key="2"))
        s.db.execute("UPDATE messages SET attempted=1")
    s.receive(receipt(1, "progress", "remote-new", {"instance": s.instance, "local_id": new}))
    cancel = receipt(
        2, "cancel", "remote-old", {"instance": s.instance, "local_id": old}
    ).model_copy(update={"superseded_by": "remote-new"})
    s.receive(cancel)
    s.receive(cancel)
    s.receive(receipt(3, "reply", "remote-new"))
    s.receive(receipt(4, "reply", "legacy"))
    assert s.message(old)["reply"] == "cancelled"
    assert s.message(new)["reply"] == "replied"
    assert [e["message_id"] for e in s.batch()] == [new, old, new]
    assert s.value("unmatched") == "1"
    s.db.close()
