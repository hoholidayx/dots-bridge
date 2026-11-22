import errno
import hashlib
import os
from types import SimpleNamespace

import httpx
import pytest
from dots_bridge import BridgeError
from dots_bridge.artifacts import MAX_ARTIFACT_BYTES
from dots_bridge.models import MessageContent
from pydantic import ValidationError

from dots_local.files import Files
from dots_local.store import Store


async def parts(data):
    yield data


@pytest.mark.parametrize("data,name", [(b"", "empty"), (b"local content", "记录.bin")])
async def test_upload_and_archive(tmp_path, data, name):
    (tmp_path / "host.token").write_text("fixture")
    store = Store(tmp_path)
    remote = "art_" + "1" * 32
    url = "https://demo.r2.cloudflarestorage.com/fixture"
    uploads = []

    async def grant(**params):
        uploads.append(params)
        return dict(
            status="pending",
            artifact_id=remote,
            upload_url=url,
            required_headers={"Content-MD5": params["content_md5"]},
        )

    download_count = 0

    async def dl(ident):
        assert ident == remote
        return dict(
            download_url=url,
            artifact_id=remote,
            size_bytes=len(data),
            filename=name,
            content_type="application/octet-stream",
        )

    files = Files(store, SimpleNamespace(request_artifact_upload=grant, get_artifact_download=dl))

    def transfer(req):
        nonlocal download_count
        assert "authorization" not in req.headers
        if req.method == "PUT":
            assert req.content == data
            return httpx.Response(412)
        download_count += 1
        return httpx.Response(403 if download_count == 1 else 200, content=data)

    await files.http.aclose()
    files.http = httpx.AsyncClient(transport=httpx.MockTransport(transfer))
    ident = await files.accept("fixture", name, "application/octet-stream", parts(data))
    assert await files.upload_ids([ident]) == [remote]
    assert (files.directory / ident).read_bytes() == data
    with store.db:
        store.db.execute("UPDATE files SET remote=NULL WHERE id=?", (ident,))
        store.db.execute(
            "INSERT INTO files(id,remote,status) VALUES ('incoming',?,'pending')", (remote,)
        )
    with pytest.raises(httpx.HTTPStatusError):
        await files.archive()
    with store.db:
        store.db.execute("UPDATE files SET due=0")
    await files.archive()
    assert files.lookup("incoming")["sha"] == hashlib.sha256(data).hexdigest()
    await files.http.aclose()
    store.db.close()


async def test_storage_failures(tmp_path, monkeypatch):
    (tmp_path / "host.token").write_text("fixture")
    s = Store(tmp_path)

    async def missing(_):
        raise BridgeError("artifact_not_found", "gone", 404)

    files = Files(s, SimpleNamespace(get_artifact_download=missing))
    with pytest.raises(BridgeError):
        await files.accept(
            "fixture", "too-large", "text/plain", parts(bytes(MAX_ARTIFACT_BYTES + 1))
        )
    with pytest.raises(ValidationError):
        MessageContent(text="x", artifact_ids=["art_" + f"{i:032x}" for i in range(5)])

    def full(_):
        raise OSError(errno.ENOSPC, "fixture full")

    monkeypatch.setattr(os, "fsync", full)
    with pytest.raises(OSError):
        await files.accept("fixture", "full", "text/plain", parts(b"x"))
    assert not list(files.directory.iterdir())
    with s.db:
        s.db.execute("INSERT INTO files(id,remote,status) VALUES ('lost','r','pending')")
    with pytest.raises(BridgeError):
        await files.archive()
    assert s.db.execute("SELECT status FROM files").fetchone()[0] == "missing"
    assert s.batch()[0]["kind"] == "attachment_unavailable"
    await files.http.aclose()
    s.db.close()


async def test_restore_pending_archive_without_a_host(tmp_path):
    import shutil

    from dots_bridge.models import ReceivedMessage

    source = tmp_path / "source"
    source.mkdir()
    (source / "host.token").write_text("fixture")
    remote = "art_" + "2" * 32
    store = Store(source)
    store.receive(
        ReceivedMessage(
            id="push-1",
            sequence=1,
            kind="push",
            request_id=None,
            channel="default",
            text="",
            metadata={},
            received_at="now",
            artifact_ids=[remote],
        )
    )
    original_id = store.batch()[0]["artifact_ids"][0]
    store.db.close()
    dest = tmp_path / "restore"
    shutil.copytree(source, dest)
    (dest / "files").mkdir()
    (dest / "files/.part-interrupted").write_bytes(b"partial")
    saved = Store(dest)

    async def grant(ident):
        return dict(
            download_url="https://demo.r2.cloudflarestorage.com/x",
            artifact_id=ident,
            size_bytes=2,
            filename="复原",
            content_type="text/plain",
        )

    files = Files(saved, SimpleNamespace(get_artifact_download=grant))
    await files.http.aclose()
    files.http = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: httpx.Response(200, content=b"ok"))
    )
    await files.archive()
    assert not (dest / "files/.part-interrupted").exists()
    assert (dest / "files" / original_id).read_bytes() == b"ok"
    message, ready = saved.batch()
    assert (message["kind"], ready["kind"]) == ("push", "attachment_ready")
    proof = {"content_type": "text/plain", "size": 2, "sha256": hashlib.sha256(b"ok").hexdigest()}
    assert message["attachments"] == [
        {"id": original_id, "name": "复原", "status": "ready", **proof}
    ]
    assert ready["artifact_id"] == original_id
    assert {key: ready[key] for key in proof} == proof
    await files.http.aclose()
    saved.db.close()


async def test_send_recovers_deleted_remote_file_and_lost_response(tmp_path):
    from dots_local.runtime import Runtime
    from dots_local.store import Submission

    (tmp_path / "host.token").write_text("fixture")
    store = Store(tmp_path)
    old, new = ("art_" + c * 32 for c in ("1", "2"))
    grants = []
    requests = []

    async def grant(**params):
        grants.append(params["idempotency_key"])
        return dict(
            status="pending",
            artifact_id=new,
            upload_url="https://demo.r2.cloudflarestorage.com/new",
            required_headers={},
        )

    async def send(text, **params):
        requests.append(params)
        if params["artifact_ids"] == [old]:
            raise BridgeError("artifact_not_uploaded", "gone", 409)
        if len(requests) == 2:
            raise httpx.ReadTimeout("fixture")
        assert params["artifact_ids"] == [new]
        return dict(request_id="req-1", delivery_status="accepted", reply_status="pending")

    async def close():
        pass

    runtime = Runtime(
        store,
        SimpleNamespace(request_artifact_upload=grant, send_message=send, aclose=close),
        {"channel": "default"},
    )
    runtime.subscription = "sub"
    await runtime.files.http.aclose()

    def put(request):
        assert request.content == b"archive"
        return httpx.Response(200)

    runtime.files.http = httpx.AsyncClient(transport=httpx.MockTransport(put))
    file_id = await runtime.files.accept("fixture", "file", "text/plain", parts(b"archive"))
    with store.db:
        store.db.execute("UPDATE files SET remote=? WHERE id=?", (old, file_id))
        store.set("ready", 1)
        local = store.submit(Submission(artifact_ids=[file_id], idempotency_key="file"))
    await runtime.send()
    assert store.message(local)["delivery"] == "local_reupload"
    await runtime.send()
    with store.db:
        store.db.execute("UPDATE messages SET due=0")
    await runtime.send()
    assert store.message(local)["request_id"] == "req-1"
    assert requests[1] == requests[2]
    assert grants == [local + "-" + file_id] * 2
    assert runtime.files.lookup(file_id)["remote"] == old
    await runtime.stop()
    store.db.close()
