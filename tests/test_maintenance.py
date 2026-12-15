import asyncio
import json
import time
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from test_app import host_tool, login, running_app, subscribe
from test_artifacts import LocalObjects, upload_fields

from dots_bridge.errors import BridgeError
from dots_bridge.maintenance import Selection, Target
from dots_bridge.store import Store


class RemovableObjects(LocalObjects):
    def __init__(self):
        super().__init__()
        self.blocked_keys = set()

    async def delete(self, artifact):
        if self.unavailable or artifact["object_key"] in self.blocked_keys:
            raise BridgeError("artifact_storage_unavailable", "Storage unavailable.", 503)
        self.objects.pop(artifact["object_key"], None)


async def test_schema_six_upgrade_protects_existing_uploads_and_survives_restart(tmp_path):
    async with running_app(tmp_path, artifact_storage=RemovableObjects()) as (_, _, bridge, _):
        push = await bridge.send_to_app("note", kind="push", idempotency_key="push")
        await bridge.acknowledge_received("reader", push["sequence"])
        grant = await bridge.request_artifact_upload(upload_fields("existing", "a.txt", b"test"))

        def emulate_six(db):
            db.execute("BEGIN IMMEDIATE")
            db.execute("DROP INDEX artifacts_deleting")
            for column in ("created_at", "upload_until", "deleting_by", "delete_attempts"):
                db.execute(f"ALTER TABLE artifacts DROP COLUMN {column}")
            db.execute("ALTER TABLE messages DROP COLUMN reply_fingerprint")
            for table in (
                "removed_requests",
                "removed_receipts",
                "removed_artifacts",
                "maintenance_operations",
            ):
                db.execute(f"DROP TABLE {table}")
            db.execute("UPDATE bridge_meta SET value=? WHERE key='schema'", (b"6",))

        await bridge.store.run(emulate_six)
        started = time.time()
        deadlines = []
        for _ in range(2):
            store = Store(bridge.store.path, bridge.settings.storage_key)
            await store.initialize()
            assert await store.list_received() == [push]
            assert await store.get_consumer_cursor("reader") == push["sequence"]
            assert (
                await store.run(
                    lambda db: db.execute(
                        "SELECT value FROM bridge_meta WHERE key='schema'"
                    ).fetchone()[0]
                )
                == b"7"
            )
            row = await store.run(
                lambda db: db.execute(
                    "SELECT * FROM artifacts WHERE id=?", (grant["artifact_id"],)
                ).fetchone()
            )
            assert started <= row["created_at"] < row["upload_until"]
            assert row["deleting_by"] is None and row["delete_attempts"] == 0
            deadlines.append(row["upload_until"])
        assert deadlines[0] == deadlines[1]


async def test_unsupported_schema_version_is_rejected_without_rewriting_it(tmp_path):
    async with running_app(tmp_path) as (_, _, bridge, _):
        await bridge.initialize()
        await bridge.store.run(
            lambda db: db.execute("UPDATE bridge_meta SET value=? WHERE key='schema'", (b"99",))
        )
        store = Store(bridge.store.path, bridge.settings.storage_key)
        with pytest.raises(BridgeError) as exc:
            await store.initialize()
        assert exc.value.code == "storage_version"
        assert (
            await store.run(
                lambda db: db.execute(
                    "SELECT value FROM bridge_meta WHERE key='schema'"
                ).fetchone()[0]
            )
            == b"99"
        )


async def test_host_removes_a_receipt_while_its_ack_and_request_remain_valid(tmp_path):
    async with running_app(tmp_path, host_mcp=True) as (http, _, bridge, _):
        token = (await login(http))["access_token"]
        await subscribe(http, token)
        sent = await bridge.send_message("question", channel="chat", idempotency_key="request")
        ident = sent["request_id"]
        await bridge.store.run(
            lambda db: db.execute("UPDATE messages SET delivery_status='accepted'")
        )
        receipt = await bridge.send_to_app("answer", kind="reply", request_id=ident)
        operation = str(uuid4())
        preview = await host_tool(
            http,
            "preview_management",
            {
                "operation_id": operation,
                "selection": {"targets": [{"kind": "receipt", "id": receipt["id"]}]},
            },
        )
        assert preview["structuredContent"]["receipts"] == 1
        assert await bridge.list_received() == [receipt]
        result = await host_tool(http, "apply_management", {"operation_id": operation})
        assert result["structuredContent"]["receipts"] == 1
        assert await bridge.list_received() == []
        assert (await bridge.get_message(ident))["reply"] == "answer"
        assert (
            await bridge.acknowledge_received("test", receipt["sequence"], "chat")
            == receipt["sequence"]
        )
        restarted = Store(bridge.store.path, bridge.settings.storage_key)
        await restarted.initialize()
        assert await restarted.list_received() == []
        with pytest.raises(BridgeError, match="removed"):
            await bridge.send_to_app("answer", kind="reply", request_id=ident)
        request_op = uuid4()
        await bridge.preview_management(
            request_op, Selection(targets=[Target(kind="request", id=ident)])
        )
        assert (await bridge.apply_management(request_op))["requests"] == 1
        with pytest.raises(BridgeError, match="removed"):
            await bridge.send_message("question", channel="chat", idempotency_key="request")
        with pytest.raises(BridgeError, match="different input"):
            await bridge.send_message("different", channel="chat", idempotency_key="request")


async def test_attachment_removal_keeps_shared_original_and_resumes_storage_failure(tmp_path):
    objects = RemovableObjects()
    async with running_app(tmp_path, artifact_storage=objects) as (http, _, bridge, _):
        token = (await login(http))["access_token"]
        await subscribe(http, token)
        data = b"shared attachment"
        payload = upload_fields("shared", "a.txt", data)
        grant = await bridge.request_artifact_upload(payload)
        assert objects.put(grant, data) == 200
        artifact = grant["artifact_id"]
        request = await bridge.send_message("question", channel="chat")
        ident = request["request_id"]
        await bridge.store.run(
            lambda db: db.execute("UPDATE messages SET delivery_status='accepted'")
        )
        reply = await bridge.send_to_app(
            "answer", kind="reply", request_id=ident, artifact_ids=[artifact]
        )
        push = await bridge.send_to_app(
            "notice", kind="push", idempotency_key="notice", artifact_ids=[artifact]
        )
        await bridge.store.run(lambda db: db.execute("UPDATE artifacts SET upload_until=0"))

        first = uuid4()
        target = Target(kind="receipt_artifact", id=reply["id"], artifact_id=artifact)
        assert (await bridge.preview_management(first, Selection(targets=[target])))["shared"] == 1
        assert (await bridge.apply_management(first))["attachments"] == 1
        assert "reply_artifact_ids" not in await bridge.get_message(ident)
        replay = await bridge.send_to_app(
            "answer", kind="reply", request_id=ident, artifact_ids=[artifact]
        )
        assert replay["id"] == reply["id"] and "artifact_ids" not in replay
        assert objects.get(await bridge.get_artifact_download(artifact)) == data

        second = uuid4()
        target = Target(kind="receipt_artifact", id=push["id"], artifact_id=artifact)
        assert (await bridge.preview_management(second, Selection(targets=[target])))["files"] == 1
        objects.unavailable = True
        partial = await bridge.apply_management(second)
        assert (
            partial["attachments"] == 1 and partial["pending_files"] == 1 and partial["files"] == 0
        )
        with pytest.raises(BridgeError, match="attachment"):
            await bridge.get_artifact_download(artifact)
        with pytest.raises(BridgeError, match="attachment"):
            await bridge.request_artifact_upload(payload)
        objects.unavailable = False
        results = await asyncio.gather(
            bridge.apply_management(second), bridge.apply_management(second)
        )
        assert all(result["files"] == 1 and result["pending_files"] == 0 for result in results)
        assert not objects.objects
        with pytest.raises(BridgeError, match="attachment"):
            await bridge.request_artifact_upload(payload)


async def test_cutoff_preview_freezes_scope_and_skips_waiting_requests_and_uploads(tmp_path):
    objects = RemovableObjects()
    async with running_app(tmp_path, artifact_storage=objects) as (http, _, bridge, _):
        token = (await login(http))["access_token"]
        await subscribe(http, token)
        ending = await bridge.send_message("complete", channel="chat")
        waiting = await bridge.send_message("waiting", channel="chat")
        ending_id, waiting_id = ending["request_id"], waiting["request_id"]
        await bridge.store.run(
            lambda db: db.execute("UPDATE messages SET delivery_status='accepted'")
        )
        await bridge.send_to_app("done", kind="reply", request_id=ending_id)
        await bridge.request_artifact_upload(upload_fields("active-grant", "pending.txt", b"x"))
        cutoff = datetime.now(UTC) - timedelta(days=30)
        past = cutoff.timestamp() - 1

        def age(db):
            db.execute(
                "UPDATE messages SET created_at=?, replied_at=? WHERE request_id=?",
                (past, past, ending_id),
            )
            db.execute("UPDATE messages SET created_at=? WHERE request_id=?", (past, waiting_id))
            db.execute("UPDATE received_messages SET received_at=?", (past,))
            db.execute("UPDATE artifacts SET created_at=?", (past,))

        await bridge.store.run(age)
        operation = uuid4()
        preview = await bridge.preview_management(operation, Selection(before=cutoff))
        assert (
            preview["requests"],
            preview["receipts"],
            preview["active"],
            preview["uploads"],
        ) == (1, 1, 1, 1)
        late = await bridge.send_to_app("after preview", kind="push", idempotency_key="later")
        await bridge.store.run(
            lambda db: db.execute("UPDATE received_messages SET received_at=?", (past,))
        )
        result = await bridge.apply_management(operation)
        assert result["requests"] == 1 and result["receipts"] == 1 and result["files"] == 0
        assert (await bridge.get_message(waiting_id))["reply_status"] == "pending"
        assert [row["id"] for row in await bridge.list_received()] == [late["id"]]
        assert await bridge.apply_management(operation) == result
        assert await bridge.acknowledge_received("test", late["sequence"]) == late["sequence"]
        assert await bridge.store.run(
            lambda db: bool(
                db.execute(
                    "SELECT 1 FROM artifacts WHERE upload_until>?", (time.time(),)
                ).fetchone()
            )
        )


async def test_cutoff_preview_counts_push_backlog_without_touching_cursors(tmp_path):
    async with running_app(tmp_path) as (_, _, bridge, _):

        async def push(key, channel):
            return await bridge.send_to_app(
                "private content", kind="push", channel=channel, idempotency_key=key
            )

        first = await push("first", "chat")
        second = await push("second", "chat")
        other = await push("other", "alerts")
        selection = Selection(before=datetime.now(UTC))
        await push("newer", "chat")
        await bridge.acknowledge_received("unrelated", other["sequence"], "alerts")

        # The chat channel has no registered reader. The other cursor cannot cover it.
        initial = await bridge.preview_management(uuid4(), selection)
        assert (initial["receipts"], initial["pushes"], initial["unconfirmed_pushes"]) == (3, 3, 2)
        assert (
            await bridge.store.run(
                lambda db: db.execute("SELECT count(*) FROM received_consumers").fetchone()[0]
            )
            == 1
        )
        await bridge.acknowledge_received("fast", second["sequence"], "chat")
        await bridge.acknowledge_received("slow", first["sequence"], "chat")
        await bridge.acknowledge_received("global", second["sequence"])
        operation = uuid4()
        preview = await bridge.preview_management(operation, selection)
        assert preview["unconfirmed_pushes"] == 2  # slow misses second, global misses other
        assert "private content" not in json.dumps(preview)
        assert await bridge.get_consumer_cursor("slow", "chat") == first["sequence"]
        assert len(await bridge.list_received()) == 4

        await bridge.acknowledge_received("slow", second["sequence"], "chat")
        await bridge.acknowledge_received("global", other["sequence"])
        assert await bridge.preview_management(operation, selection) == preview
        fresh = uuid4()
        assert (await bridge.preview_management(fresh, selection))["unconfirmed_pushes"] == 0
        result = await bridge.apply_management(fresh)
        assert result["receipts"] == 3
        assert await bridge.get_consumer_cursor("global") == other["sequence"]
        assert len(await bridge.list_received()) == 1


async def test_legacy_cutoff_plan_keeps_unknown_push_counts_and_can_be_resumed(tmp_path):
    async with running_app(tmp_path) as (_, _, bridge, _):
        await bridge.send_to_app("notice", kind="push", idempotency_key="notice")
        operation = uuid4()
        selection = Selection(before=datetime.now(UTC))
        await bridge.preview_management(operation, selection)
        await bridge.store.run(
            lambda db: db.execute(
                "UPDATE maintenance_operations SET plan=json_remove(plan,'$.preview') WHERE id=?",
                (str(operation),),
            )
        )
        preview = await bridge.preview_management(operation, selection)
        assert "unconfirmed_pushes" not in preview and preview["receipts"] == 1
        assert (await bridge.apply_management(operation))["receipts"] == 1


async def test_failed_objects_do_not_starve_later_batches_on_retry(tmp_path):
    objects = RemovableObjects()
    async with running_app(tmp_path, artifact_storage=objects) as (_, _, bridge, _):
        for index in range(21):
            grant = await bridge.request_artifact_upload(
                upload_fields(f"file-{index}", "fixture.txt", b"x")
            )
            assert objects.put(grant, b"x") == 200
        objects.blocked_keys.update(sorted(objects.objects)[:20])
        await bridge.store.run(
            lambda db: db.execute("UPDATE artifacts SET created_at=0, upload_until=0")
        )
        operation = uuid4()
        assert (await bridge.preview_management(operation, Selection(before=datetime.now(UTC))))[
            "files"
        ] == 21
        first = await bridge.apply_management(operation)
        assert first["files"] == 0 and first["pending_files"] == 21
        retry = await bridge.apply_management(operation)
        assert retry["files"] == 1 and retry["pending_files"] == 20
        assert set(objects.objects) == objects.blocked_keys
