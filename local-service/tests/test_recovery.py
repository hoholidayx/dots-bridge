import asyncio
import json
import os
import shutil
import socket
import ssl
import subprocess
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from dots_bridge.models import ReceivedMessage

from dots_local.config import upstream
from dots_local.runtime import Runtime
from dots_local.store import Store, Submission


async def test_lost_submit_response_and_snapshot_replay(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    (data / "host.token").write_text("fixture")
    s = Store(data)
    sent = {}

    async def send(text, **kw):
        if kw["idempotency_key"] not in sent:
            sent[kw["idempotency_key"]] = kw
            raise httpx.ReadTimeout("fixture")
        return dict(request_id="req-1", delivery_status="accepted", reply_status="pending")

    async def empty():
        pass

    client = SimpleNamespace(send_message=send, aclose=empty)
    runtime = Runtime(s, client, {"channel": "default"})
    runtime.subscription = "sub"
    with s.db:
        s.set("ready", 1)
        s.set("received", 0)
        s.set("baseline", 0)
        ident = s.submit(Submission(text="first", idempotency_key="stable"))
    await runtime.send()
    assert s.message(ident)["request_id"] is None
    with s.db:
        s.db.execute("UPDATE messages SET due=0")
    await runtime.send()
    assert s.message(ident)["request_id"] == "req-1"
    assert len(sent) == 1
    await runtime.stop()
    s.db.close()
    copy = tmp_path / "restored"
    shutil.copytree(data, copy)
    saved = Store(copy)
    r = ReceivedMessage(
        sequence=1,
        id="receipt",
        kind="reply",
        request_id="req-1",
        channel="default",
        text="done",
        metadata={},
        received_at="today",
    )

    async def cursor(*args):
        return 1

    async def page(**kwargs):
        return [r]

    async def start(**kwargs):
        pass

    worker = Runtime(
        saved,
        SimpleNamespace(
            get_consumer_cursor=cursor, list_received=page, start_receiving=start, aclose=empty
        ),
        {"channel": "default"},
    )
    await worker.connect()
    await worker.receive(r)
    assert saved.message(ident)["reply"] == "replied"
    assert len(saved.batch()) == 1
    assert saved.value("received") == "1"
    await worker.stop()
    saved.db.close()


@pytest.fixture
def certificates(tmp_path):
    for name in ("nas", "other"):
        subprocess.run(
            [
                "openssl",
                "req",
                "-x509",
                "-newkey",
                "rsa:2048",
                "-nodes",
                "-days",
                "1",
                "-subj",
                "/CN=localhost",
                "-addext",
                "subjectAltName=DNS:localhost",
                "-keyout",
                str(tmp_path / (name + ".key")),
                "-out",
                str(tmp_path / (name + ".crt")),
            ],
            capture_output=True,
            check=True,
        )
    return tmp_path


async def test_tls_identity_and_private_ca(certificates):
    tmp_path = certificates
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain(tmp_path / "nas.crt", tmp_path / "nas.key")

    async def respond(reader, writer):
        await reader.readuntil(b"\r\n\r\n")
        content = b'{"subscriptions":[]}'
        writer.write(
            b"HTTP/1.1 200 OK\r\nConnection: close\r\nContent-Length: "
            + str(len(content)).encode()
            + b"\r\n\r\n"
            + content
        )
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(respond, "127.0.0.1", 0, ssl=tls)
    (tmp_path / "bridge.token").write_text("fake")
    cfg = dict(mode="nas_https", nas_port=server.sockets[0].getsockname()[1], nas_host="localhost")
    async with server:
        async with upstream(tmp_path, cfg) as client:
            assert await client.list_subscriptions() == []
        async with upstream(tmp_path, {**cfg, "nas_host": "127.0.0.1"}) as client:
            with pytest.raises(httpx.ConnectError):
                await client.list_subscriptions()
        shutil.copyfile(tmp_path / "other.crt", tmp_path / "nas.crt")
        async with upstream(tmp_path, cfg) as client:
            with pytest.raises(httpx.ConnectError):
                await client.list_subscriptions()


def test_manager_refuses_foreign_listener_and_pid(tmp_path):
    script = Path(__file__).resolve().parents[1] / "manage.py"

    def run(action):
        return subprocess.run(
            [str(script), "--data", str(tmp_path), action], capture_output=True, text=True
        )

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        sock.listen()
        (tmp_path / "config.json").write_text(json.dumps({"port": sock.getsockname()[1]}))
        for action in ("start", "restart", "stop"):
            assert "another process" in run(action).stderr
        (tmp_path / "process.json").write_text(
            json.dumps(
                dict(
                    pid=os.getpid(),
                    identity="other start",
                    args=["-m", "dots_local.cli", "--data", str(tmp_path), "serve"],
                )
            )
        )
        assert "ownership mismatch" in run("stop").stderr


@pytest.mark.parametrize("delivery", ["cancelled", "accepted"])
def test_subscription_cancellation_without_a_receipt(tmp_path, delivery):
    (tmp_path / "host.token").write_text("fixture")
    store = Store(tmp_path)
    with store.db:
        store.set("ready", 1)
        ident = store.submit(Submission(text="request", idempotency_key="cancel"))
        status = dict(request_id="req-1", reply_status="cancelled", delivery_status=delivery)
        store.update_status(ident, {**status, "superseded_by": "req-2"})
        assert store.message(ident)["reply"] == "pending"
        assert not store.batch()
        store.update_status(ident, status)
        store.update_status(ident, status)
        assert store.message(ident)["reply"] == "cancelled"
        (event,) = store.batch()
        assert (event["kind"], event["request_id"]) == ("cancel", "req-1")
    store.db.close()


def test_empty_initial_host_credential(tmp_path):
    (tmp_path / "host.token").write_text("\n")
    with pytest.raises(ValueError, match="Empty initial host credential"):
        Store(tmp_path)
