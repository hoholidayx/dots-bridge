"""Plan and apply owner maintenance against the same store used for delivery."""

from __future__ import annotations

import asyncio
import hashlib
import json
import time
from collections import defaultdict
from typing import TYPE_CHECKING, Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, Field, model_validator

from .errors import BridgeError
from .models import ArtifactId, reply_fingerprint

if TYPE_CHECKING:
    from .artifacts import ObjectStorage
    from .store import Store

SCHEMA = """
CREATE TABLE IF NOT EXISTS removed_requests (
    request_id TEXT PRIMARY KEY, idempotency_key TEXT UNIQUE, fingerprint TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS removed_receipts (
    sequence INTEGER PRIMARY KEY, id TEXT UNIQUE NOT NULL, kind TEXT NOT NULL,
    request_id TEXT, channel TEXT NOT NULL, idempotency_key TEXT,
    fingerprint TEXT NOT NULL, superseded_by TEXT
);
CREATE INDEX IF NOT EXISTS removed_receipts_request ON removed_receipts(request_id, kind);
CREATE INDEX IF NOT EXISTS removed_receipts_key ON removed_receipts(idempotency_key);
CREATE TABLE IF NOT EXISTS removed_artifacts (
    owner TEXT NOT NULL, idempotency_key TEXT NOT NULL, PRIMARY KEY(owner, idempotency_key)
);
CREATE TABLE IF NOT EXISTS maintenance_operations (
    id TEXT PRIMARY KEY, selection TEXT NOT NULL, plan TEXT NOT NULL, result TEXT
);
"""


class Target(BaseModel, extra="forbid"):
    kind: Literal["request", "receipt", "terminal_receipt", "reply_artifact", "receipt_artifact"]
    id: Annotated[str, Field(min_length=1, max_length=200)]
    event: Literal["reply", "cancel"] | None = None
    artifact_id: ArtifactId | None = None

    @model_validator(mode="after")
    def validate_kind(self):
        if (self.event is not None) != (self.kind == "terminal_receipt") or (
            (self.artifact_id is not None) != self.kind.endswith("_artifact")
        ):
            raise ValueError("Provide the terminal event or artifact ID for its target kind.")
        return self


class Selection(BaseModel, extra="forbid"):
    targets: list[Target] = Field(default_factory=list)
    before: AwareDatetime | None = None

    @model_validator(mode="after")
    def validate_scope(self):
        if self.before is not None and self.targets:
            raise ValueError("Choose explicit targets or a cleanup cutoff.")
        return self


def _active(request, now: float) -> bool:
    return request is not None and (
        request["delivery_status"] in {"queued", "delivering"}
        or (
            request["delivery_status"] not in {"failed", "cancelled"}
            and request["reply"] is None
            and not request["reply_cancelled"]
            and not json.loads(request["metadata"]).get("pi_dots/inbox")
            and request["expires_at"] > now
        )
    )


def _request(db, ident: str | None):
    return db.execute("SELECT * FROM messages WHERE request_id=?", (ident,)).fetchone()


def _receipt(db, ident: str):
    return db.execute("SELECT * FROM received_messages WHERE id=?", (ident,)).fetchone()


def _latest_activity(db, request) -> float:
    received_at = db.execute(
        "SELECT max(received_at) FROM received_messages WHERE request_id=?",
        (request["request_id"],),
    ).fetchone()[0]
    terminal_at = (
        request["next_attempt_at"] if request["delivery_status"] in {"failed", "cancelled"} else 0
    )
    if (
        request["delivery_status"] == "accepted"
        and request["reply"] is None
        and not request["reply_cancelled"]
        and not json.loads(request["metadata"]).get("pi_dots/inbox")
    ):
        terminal_at = request["expires_at"]
    return max(
        request["created_at"],
        request["replied_at"] or 0,
        request["cancelled_at"] or 0,
        received_at or 0,
        terminal_at,
    )


def _references(db):
    """A final reply and its receipt are two copies of one attachment reference."""
    by_artifact = defaultdict(set)
    for kind, ident, artifact in db.execute("""
        SELECT 'request', request_id, j.value FROM messages, json_each(artifact_ids) AS j
        UNION ALL
        SELECT 'reply', request_id, j.value FROM messages, json_each(reply_artifact_ids) AS j
        UNION ALL
        SELECT CASE WHEN r.kind='reply' THEN 'reply' ELSE 'receipt' END,
               CASE WHEN r.kind='reply' THEN r.request_id ELSE r.id END, j.value
        FROM received_messages r, json_each(r.artifact_ids) AS j
    """):
        by_artifact[artifact].add((kind, ident))
    return by_artifact


def _preserved_references(db, requests, receipts, detach):
    removed = {(kind, key) for key in requests for kind in ("request", "reply")}
    for key in receipts:
        row = _receipt(db, key)
        if row is not None and row["kind"] != "reply":
            removed.add(("receipt", key))
        elif row is not None and _request(db, row["request_id"]) is None:
            removed.add(("reply", row["request_id"]))
    refs = _references(db)
    for links in refs.values():
        links.difference_update(removed)
    for kind, key, artifact in detach:
        refs[artifact].discard((kind, key))
    return refs


def _plan(db, selection: Selection, owner: str, now: float) -> dict:
    requests, receipts, active = set(), set(), set()
    detach = set()
    missing = 0
    before = selection.before.timestamp() if selection.before is not None else None
    preview = {}
    if before is not None:
        for row in db.execute("SELECT * FROM messages WHERE created_at<?", (before,)):
            key = row["request_id"]
            if _active(row, now):
                active.add(key)
            elif _latest_activity(db, row) < before:
                requests.add(key)
        # A cursor is a delivery checkpoint, not evidence that a person read a
        # push. Surface potential backlog without creating or advancing consumers.
        cursors = dict(
            db.execute("SELECT channel, min(cursor) FROM received_consumers GROUP BY channel")
        )
        pushes = unconfirmed = 0
        for row in db.execute(
            """
            SELECT r.id, r.kind, r.channel, r.sequence
            FROM received_messages r LEFT JOIN messages m USING(request_id)
            WHERE m.request_id IS NULL AND r.received_at<?
            """,
            (before,),
        ):
            receipts.add(row["id"])
            if row["kind"] == "push":
                pushes += 1
                relevant = (cursors.get(None), cursors.get(row["channel"]))
                low = min((value for value in relevant if value is not None), default=0)
                if low < row["sequence"]:
                    unconfirmed += 1
        preview = {"pushes": pushes, "unconfirmed_pushes": unconfirmed}

    references = _references(db) if any(t.artifact_id for t in selection.targets) else {}
    for target in selection.targets:
        key = target.id
        if target.kind == "request":
            row = _request(db, key)
            if row is None:
                missing += 1
            elif _active(row, now):
                active.add(key)
            else:
                requests.add(key)
            continue
        if target.kind == "reply_artifact":
            row = _request(db, key)
            link = ("reply", key)
            parent = row
        else:
            row = (
                _receipt(db, key)
                if target.kind != "terminal_receipt"
                else db.execute(
                    "SELECT * FROM received_messages WHERE request_id=? AND kind=?",
                    (key, target.event),
                ).fetchone()
            )
            if row is None:
                missing += 1
                continue
            parent = _request(db, row["request_id"])
            link = (
                ("reply", row["request_id"]) if row["kind"] == "reply" else ("receipt", row["id"])
            )
        if _active(parent, now):
            active.add(parent["request_id"])
        elif target.artifact_id is None:
            receipts.add(row["id"])
        elif link in references.get(target.artifact_id, ()):
            detach.add((*link, target.artifact_id))
        else:
            missing += 1

    for key in requests:
        receipts.update(
            row[0]
            for row in db.execute("SELECT id FROM received_messages WHERE request_id=?", (key,))
        )
    files = set()
    uploads = 0
    shared = 0
    if before is not None or detach:
        refs = _preserved_references(db, requests, receipts, detach)
        detached = {artifact for _, _, artifact in detach}
        candidates = set(detached)
        if before is not None:
            candidates.update(
                row[0]
                for row in db.execute(
                    "SELECT id FROM artifacts WHERE owner=? AND created_at<?", (owner, before)
                )
            )
            candidates.update(
                key for key, links in _references(db).items() if links and not refs[key]
            )
        for key in candidates:
            file = db.execute(
                "SELECT * FROM artifacts WHERE id=? AND owner=?", (key, owner)
            ).fetchone()
            if file is None or file["deleting_by"] or file["object_key"] != "artifacts/" + key:
                continue
            if refs[key]:
                # Old, still-referenced files are outside an orphan sweep.
                shared += int(key in detached)
            elif file["upload_until"] > now:
                uploads += 1
            else:
                files.add(key)

    return {
        "requests": sorted(requests),
        "receipts": sorted(receipts),
        "attachments": sorted(detach),
        "files": sorted(files),
        "active": len(active),
        "shared": shared,
        "uploads": uploads,
        "missing": missing,
        "before": before,
        "preview": preview,
    }


def _counts(plan: dict) -> dict:
    return {
        **{key: len(plan[key]) for key in ("requests", "receipts", "attachments", "files")},
        **{key: plan[key] for key in ("active", "shared", "uploads", "missing")},
        "pending_files": 0,
    }


def _preview_counts(plan: dict) -> dict:
    # Older, already saved plans have no push breakdown. Never imply it was zero.
    return {**_counts(plan), **plan.get("preview", {})}


def _detach(db, kind: str, key: str, artifact: str) -> bool:
    def remove(row, column: str) -> str | None:
        ids = json.loads(row[column]) if row is not None else []
        return (
            json.dumps([ident for ident in ids if ident != artifact]) if artifact in ids else None
        )

    changed = False
    if kind == "reply":
        request = _request(db, key)
        if (value := remove(request, "reply_artifact_ids")) is not None:
            db.execute(
                """
                UPDATE messages SET reply_artifact_ids=?,
                reply_fingerprint=coalesce(reply_fingerprint, ?) WHERE request_id=?
            """,
                (
                    value,
                    reply_fingerprint(request["reply"], json.loads(request["reply_artifact_ids"])),
                    key,
                ),
            )
            changed = True
        receipt = db.execute(
            "SELECT * FROM received_messages WHERE request_id=? AND kind='reply'", (key,)
        ).fetchone()
    else:
        receipt = _receipt(db, key)
    if (value := remove(receipt, "artifact_ids")) is not None:
        db.execute("UPDATE received_messages SET artifact_ids=? WHERE id=?", (value, receipt["id"]))
        changed = True
    return changed


def _apply_database(db, ident: str, plan: dict, owner: str, now: float) -> dict:
    result = _counts(plan)
    for key in ("requests", "receipts", "attachments", "files"):
        result[key] = 0
    blocked = set()
    for key in plan["requests"]:
        row = _request(db, key)
        if row is None:
            continue
        if _active(row, now) or (
            plan["before"] is not None and _latest_activity(db, row) >= plan["before"]
        ):
            blocked.add(key)
            continue
        db.execute(
            """
            INSERT INTO removed_requests SELECT request_id,idempotency_key,fingerprint
            FROM messages WHERE request_id=?
        """,
            (key,),
        )
        result["requests"] += db.execute("DELETE FROM messages WHERE request_id=?", (key,)).rowcount
    for key in plan["receipts"]:
        row = _receipt(db, key)
        if row is None:
            continue
        parent = row["request_id"]
        if parent in blocked or _active(_request(db, parent), now):
            blocked.add(parent)
            continue
        db.execute(
            """
            INSERT INTO removed_receipts
            SELECT sequence,id,kind,request_id,channel,idempotency_key,fingerprint,superseded_by
            FROM received_messages WHERE id=?
        """,
            (key,),
        )
        result["receipts"] += db.execute(
            "DELETE FROM received_messages WHERE id=?", (key,)
        ).rowcount
    for kind, key, artifact in plan["attachments"]:
        row = _receipt(db, key) if kind == "receipt" else None
        parent = key if kind == "reply" else row["request_id"] if row is not None else None
        if _active(_request(db, parent), now):
            blocked.add(parent)
        else:
            result["attachments"] += _detach(db, kind, key, artifact)
    result["active"] += len(blocked)
    refs = _references(db) if plan["files"] else {}
    for key in plan["files"]:
        if refs.get(key):
            result["shared"] += 1
            continue
        updated = db.execute(
            """
            UPDATE artifacts SET deleting_by=? WHERE id=? AND owner=? AND object_key=?
            AND deleting_by IS NULL AND upload_until<=?
        """,
            (ident, key, owner, "artifacts/" + key, now),
        )
        if updated.rowcount == 0:
            result["uploads"] += db.execute(
                "SELECT count(*) FROM artifacts WHERE id=? AND upload_until>?", (key, now)
            ).fetchone()[0]
    return result


class Maintenance:
    def __init__(self, store: Store, owner: str, storage: ObjectStorage | None):
        self.store = store
        self.owner = owner
        self.storage = storage

    async def preview(self, operation_id: UUID, selection: Selection) -> dict:
        ident = str(operation_id)
        encoded = hashlib.sha256(
            json.dumps(selection.model_dump(mode="json"), sort_keys=True).encode()
        ).hexdigest()

        def preview(db):
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM maintenance_operations WHERE id=?", (ident,)).fetchone()
            if row is not None:
                if row["selection"] != encoded:
                    raise BridgeError(
                        "maintenance_conflict", "This operation ID has another scope.", 409
                    )
                return (
                    json.loads(row["result"])
                    if row["result"]
                    else _preview_counts(json.loads(row["plan"]))
                )
            plan = _plan(db, selection, self.owner, time.time())
            db.execute(
                "INSERT INTO maintenance_operations VALUES (?, ?, ?, NULL)",
                (ident, encoded, json.dumps(plan)),
            )
            return _preview_counts(plan)

        return await self.store.run(preview)

    async def apply(self, operation_id: UUID) -> dict:
        ident = str(operation_id)

        def begin(db):
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM maintenance_operations WHERE id=?", (ident,)).fetchone()
            if row is None:
                raise BridgeError(
                    "maintenance_not_found", "Preview this operation before applying it.", 404
                )
            if row["result"] is None:
                result = _apply_database(
                    db, ident, json.loads(row["plan"]), self.owner, time.time()
                )
                db.execute(
                    "UPDATE maintenance_operations SET result=?, plan='{}' WHERE id=?",
                    (json.dumps(result), ident),
                )
            if self.storage is None:
                return []
            files = db.execute(
                "SELECT * FROM artifacts WHERE deleting_by=? AND owner=? "
                "ORDER BY delete_attempts, id LIMIT 20",
                (ident, self.owner),
            ).fetchall()
            # Give every reserved object a turn even when earlier deletes keep failing.
            db.executemany(
                "UPDATE artifacts SET delete_attempts=delete_attempts+1 WHERE id=?",
                ((row["id"],) for row in files),
            )
            return [dict(row) for row in files]

        files = await self.store.run(begin)
        for start in range(0, len(files), 5):
            await asyncio.gather(
                *(self._remove_file(ident, row) for row in files[start : start + 5])
            )

        def report(db):
            row = db.execute(
                "SELECT result FROM maintenance_operations WHERE id=?", (ident,)
            ).fetchone()
            result = json.loads(row[0])
            result["pending_files"] = db.execute(
                "SELECT count(*) FROM artifacts WHERE deleting_by=? AND owner=?",
                (ident, self.owner),
            ).fetchone()[0]
            return result

        return await self.store.run(report)

    async def _remove_file(self, operation_id: str, artifact: dict):
        assert self.storage is not None
        try:
            await self.storage.delete(artifact)
        except BridgeError:
            # Keep the reservation and retry using the same operation ID.
            return

        def finish(db):
            db.execute("BEGIN IMMEDIATE")
            removed = db.execute(
                "DELETE FROM artifacts WHERE id=? AND deleting_by=?", (artifact["id"], operation_id)
            )
            if removed.rowcount:
                db.execute(
                    "INSERT INTO removed_artifacts VALUES (?, ?)",
                    (artifact["owner"], artifact["idempotency_key"]),
                )
                row = db.execute(
                    "SELECT result FROM maintenance_operations WHERE id=?", (operation_id,)
                ).fetchone()
                result = json.loads(row[0])
                result["files"] += 1
                db.execute(
                    "UPDATE maintenance_operations SET result=? WHERE id=?",
                    (json.dumps(result), operation_id),
                )

        await self.store.run(finish)
