"""Short SQLite transactions; network calls never run inside a transaction."""

import asyncio
import base64
import hashlib
import json
import os
import sqlite3
import time
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import Any, TypeVar
from uuid import uuid4

from cryptography.fernet import Fernet, InvalidToken
from pydantic import FiniteFloat, TypeAdapter

from .errors import BridgeError, artifact_changed, artifact_not_found
from .maintenance import SCHEMA as MAINTENANCE_SCHEMA
from .models import ARTIFACT_TTL_SECONDS, HistoryQuery, iso8601, reply_fingerprint

T = TypeVar("T")
_HISTORY_CURSOR = TypeAdapter(tuple[FiniteFloat, str, str])

RECEIVED_TABLE_SCHEMA = """
CREATE TABLE IF NOT EXISTS received_messages (
    sequence INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT UNIQUE NOT NULL,
    kind TEXT NOT NULL CHECK(kind IN ('reply', 'progress', 'push', 'cancel')), request_id TEXT,
    channel TEXT NOT NULL, text TEXT NOT NULL, metadata TEXT NOT NULL,
    received_at REAL NOT NULL, idempotency_key TEXT, fingerprint TEXT NOT NULL,
    superseded_by TEXT, artifact_ids TEXT NOT NULL DEFAULT '[]'
);
"""

RECEIVED_INDEX_SCHEMA = """
CREATE INDEX IF NOT EXISTS received_messages_channel ON received_messages(channel, sequence);
CREATE INDEX IF NOT EXISTS received_messages_request ON received_messages(request_id, sequence);
CREATE INDEX IF NOT EXISTS received_messages_time ON received_messages(received_at, id);
CREATE UNIQUE INDEX IF NOT EXISTS received_messages_terminal ON received_messages(request_id)
    WHERE kind IN ('reply', 'cancel');
CREATE UNIQUE INDEX IF NOT EXISTS received_messages_push_key ON received_messages(idempotency_key)
    WHERE kind='push';
CREATE UNIQUE INDEX IF NOT EXISTS received_messages_progress_key
    ON received_messages(request_id, idempotency_key) WHERE kind='progress';
"""

SCHEMA = """
CREATE TABLE IF NOT EXISTS bridge_meta (key TEXT PRIMARY KEY, value BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS subscriptions (
    id TEXT PRIMARY KEY, owner TEXT NOT NULL, channel TEXT NOT NULL,
    destination BLOB NOT NULL, expires_at REAL NOT NULL, verified_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS messages (
    request_id TEXT PRIMARY KEY, event_id TEXT NOT NULL UNIQUE,
    subscription_id TEXT NOT NULL, channel TEXT NOT NULL, text TEXT NOT NULL,
    metadata TEXT NOT NULL, created_at REAL NOT NULL, expires_at REAL NOT NULL,
    delivery_status TEXT NOT NULL DEFAULT 'queued', attempts INTEGER NOT NULL DEFAULT 0,
    next_attempt_at REAL NOT NULL, lease_until REAL, status_code INTEGER, error TEXT,
    reply TEXT, replied_at REAL, reply_cancelled INTEGER NOT NULL DEFAULT 0,
    idempotency_key TEXT UNIQUE, fingerprint TEXT NOT NULL,
    event TEXT NOT NULL, superseded_by TEXT, cancelled_at REAL,
    artifact_ids TEXT NOT NULL DEFAULT '[]', reply_artifact_ids TEXT NOT NULL DEFAULT '[]'
);
CREATE INDEX IF NOT EXISTS messages_pending ON messages(delivery_status, next_attempt_at);
CREATE INDEX IF NOT EXISTS messages_time ON messages(created_at, request_id);
CREATE TABLE IF NOT EXISTS artifacts (
    id TEXT PRIMARY KEY, owner TEXT NOT NULL, object_key TEXT NOT NULL UNIQUE,
    filename TEXT NOT NULL, content_type TEXT NOT NULL, size_bytes INTEGER NOT NULL,
    content_md5 TEXT NOT NULL, idempotency_key TEXT NOT NULL, etag TEXT,
    UNIQUE(owner, idempotency_key)
);
CREATE TABLE IF NOT EXISTS received_consumers (
    consumer_id TEXT PRIMARY KEY, channel TEXT, cursor INTEGER NOT NULL DEFAULT 0
);
"""


class Store:
    def __init__(self, path: Path, storage_key: str):
        self.path = Path(path)
        self.cipher = Fernet(storage_key.encode())
        self._ready = False
        self._lock = asyncio.Lock()

    def _execute(self, operation: Callable[[sqlite3.Connection], T]) -> T:
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if self.path.is_symlink():
            raise BridgeError("storage_error", "Database must not be a symbolic link.", 500)
        fd = os.open(self.path, os.O_CREAT | os.O_RDWR, 0o600)
        os.close(fd)
        with closing(sqlite3.connect(self.path, timeout=10)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA busy_timeout=10000")
            return operation(db)

    async def run(self, operation: Callable[[sqlite3.Connection], T]) -> T:
        try:
            return await asyncio.to_thread(self._execute, operation)
        except (sqlite3.Error, OSError):
            raise BridgeError(
                "storage_error", "Could not access the bridge database.", 500
            ) from None

    @staticmethod
    def _enable_wal(db: sqlite3.Connection) -> None:
        # Concurrent first opens can fail the journal-mode lock upgrade without
        # waiting for busy_timeout. Retry only this idempotent setup statement.
        deadline = time.monotonic() + 1
        while True:
            try:
                db.execute("PRAGMA journal_mode=WAL")
                return
            except sqlite3.OperationalError as error:
                if getattr(error, "sqlite_errorcode", None) != sqlite3.SQLITE_BUSY:
                    raise
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise
                time.sleep(min(0.01, remaining))
                if time.monotonic() >= deadline:
                    raise

    @staticmethod
    def _migrate_received_messages(db: sqlite3.Connection) -> None:
        # Rebuild older CHECK constraints and uniqueness rules while preserving
        # all public receipt identities and the AUTOINCREMENT high-water mark.
        sequence = db.execute(
            "SELECT seq FROM sqlite_sequence WHERE name='received_messages'"
        ).fetchone()
        columns = {row[1] for row in db.execute("PRAGMA table_info(received_messages)")}
        db.execute("ALTER TABLE received_messages RENAME TO received_messages_legacy")
        db.execute(RECEIVED_TABLE_SCHEMA)
        replacement = "superseded_by" if "superseded_by" in columns else "NULL"
        db.execute(
            "INSERT INTO received_messages "
            "(sequence, id, kind, request_id, channel, text, metadata, received_at, "
            "idempotency_key, fingerprint, superseded_by) "
            "SELECT sequence, id, kind, request_id, channel, text, metadata, received_at, "
            f"idempotency_key, fingerprint, {replacement} FROM received_messages_legacy"
        )
        db.execute("DROP TABLE received_messages_legacy")
        if sequence:
            updated = db.execute(
                "UPDATE sqlite_sequence SET seq=MAX(seq, ?) WHERE name='received_messages'",
                (sequence[0],),
            )
            if not updated.rowcount:
                db.execute(
                    "INSERT INTO sqlite_sequence (name, seq) VALUES ('received_messages', ?)",
                    (sequence[0],),
                )

    async def initialize(self):
        async with self._lock:
            if self._ready:
                return

            def setup(db):
                self._enable_wal(db)
                db.execute("BEGIN IMMEDIATE")
                had_received = db.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='received_messages'"
                ).fetchone()
                # executescript commits an existing transaction, so execute the
                # static schema statements individually to keep migrations atomic.
                for statement in (SCHEMA + MAINTENANCE_SCHEMA).split(";"):
                    if statement.strip():
                        db.execute(statement)
                version = db.execute("SELECT value FROM bridge_meta WHERE key='schema'").fetchone()
                if version and version[0] not in (b"1", b"2", b"3", b"4", b"5", b"6", b"7"):
                    raise BridgeError(
                        "storage_version", "Unsupported database schema version.", 500
                    )
                if version and version[0] == b"1":
                    columns = {row[1] for row in db.execute("PRAGMA table_info(messages)")}
                    if "reply_cancelled" not in columns:
                        db.execute(
                            "ALTER TABLE messages ADD COLUMN "
                            "reply_cancelled INTEGER NOT NULL DEFAULT 0"
                        )
                columns = {row[1] for row in db.execute("PRAGMA table_info(messages)")}
                for name, column_type in (
                    ("superseded_by", "TEXT"),
                    ("cancelled_at", "REAL"),
                    ("artifact_ids", "TEXT NOT NULL DEFAULT '[]'"),
                    ("reply_artifact_ids", "TEXT NOT NULL DEFAULT '[]'"),
                    ("reply_fingerprint", "TEXT"),
                ):
                    if name not in columns:
                        db.execute(f"ALTER TABLE messages ADD COLUMN {name} {column_type}")
                check = db.execute("SELECT value FROM bridge_meta WHERE key='key_check'").fetchone()
                if check:
                    try:
                        if self.cipher.decrypt(check[0]) != b"dots-bridge":
                            raise InvalidToken
                    except InvalidToken:
                        raise BridgeError(
                            "storage_key_mismatch",
                            "Database storage key does not match configuration.",
                            500,
                        ) from None
                else:
                    db.execute(
                        "INSERT INTO bridge_meta VALUES ('key_check', ?)",
                        (self.cipher.encrypt(b"dots-bridge"),),
                    )
                if had_received and (not version or version[0] not in (b"5", b"6", b"7")):
                    self._migrate_received_messages(db)
                else:
                    db.execute(RECEIVED_TABLE_SCHEMA)
                    received_columns = {
                        row[1] for row in db.execute("PRAGMA table_info(received_messages)")
                    }
                    if "artifact_ids" not in received_columns:
                        db.execute(
                            "ALTER TABLE received_messages "
                            "ADD COLUMN artifact_ids TEXT NOT NULL DEFAULT '[]'"
                        )
                for statement in RECEIVED_INDEX_SCHEMA.split(";"):
                    if statement.strip():
                        db.execute(statement)
                artifact_columns = {row[1] for row in db.execute("PRAGMA table_info(artifacts)")}
                if "upload_until" not in artifact_columns:
                    db.execute(
                        "ALTER TABLE artifacts ADD COLUMN created_at REAL NOT NULL DEFAULT 0"
                    )
                    db.execute(
                        "ALTER TABLE artifacts ADD COLUMN upload_until REAL NOT NULL DEFAULT 0"
                    )
                    db.execute("ALTER TABLE artifacts ADD COLUMN deleting_by TEXT")
                    now = time.time()
                    db.execute(
                        "UPDATE artifacts SET created_at=?, upload_until=?",
                        (now, now + ARTIFACT_TTL_SECONDS),
                    )
                if "delete_attempts" not in artifact_columns:
                    db.execute(
                        "ALTER TABLE artifacts ADD COLUMN "
                        "delete_attempts INTEGER NOT NULL DEFAULT 0"
                    )
                db.execute(
                    "CREATE INDEX IF NOT EXISTS artifacts_deleting ON artifacts(deleting_by)"
                )
                # A final reply is backfilled even when progress for the same
                # request already exists. The partial unique index prevents repeats.
                replies = db.execute(
                    "SELECT * FROM messages WHERE reply IS NOT NULL AND request_id NOT IN "
                    "(SELECT request_id FROM received_messages "
                    "WHERE kind='reply' AND request_id IS NOT NULL) "
                    "AND NOT EXISTS (SELECT 1 FROM removed_receipts r "
                    "WHERE r.request_id=messages.request_id AND r.kind='reply') "
                    "ORDER BY COALESCE(replied_at, created_at), request_id"
                ).fetchall()
                for reply in replies:
                    self._append_reply(db, reply)
                db.execute(
                    "INSERT INTO bridge_meta VALUES ('schema', ?) "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (b"7",),
                )

            await self.run(setup)
            self._ready = True

    def destination(self, subscription: dict) -> dict:
        try:
            return json.loads(self.cipher.decrypt(subscription["destination"]))
        except (InvalidToken, ValueError, KeyError, TypeError):
            raise BridgeError(
                "storage_error", "Could not decrypt a stored subscription.", 500
            ) from None

    async def subscription(self, subscription_id: str) -> dict | None:
        def query(db):
            row = db.execute(
                "SELECT * FROM subscriptions WHERE id=?", (subscription_id,)
            ).fetchone()
            return dict(row) if row else None

        return await self.run(query)

    async def subscriptions(self, owner: str) -> list[dict]:
        return await self.run(
            lambda db: [
                dict(row)
                for row in db.execute(
                    "SELECT * FROM subscriptions WHERE owner=? AND expires_at>? ORDER BY id",
                    (owner, time.time()),
                )
            ]
        )

    async def save_subscription(self, sub: dict):
        encrypted = self.cipher.encrypt(json.dumps(sub["destination"]).encode())

        def save(db):
            db.execute("BEGIN IMMEDIATE")
            previous = db.execute(
                "SELECT expires_at FROM subscriptions WHERE id=?", (sub["id"],)
            ).fetchone()
            if previous and previous["expires_at"] <= time.time():
                # A new subscription after a lapse must not revive old requests
                # merely because its deterministic subscription ID is the same.
                self._cancel_requests(db, sub["id"], "subscription_expired")
            db.execute(
                "INSERT INTO subscriptions VALUES (?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(id) DO UPDATE SET destination=excluded.destination, "
                "expires_at=excluded.expires_at, verified_at=excluded.verified_at",
                (
                    sub["id"],
                    sub["owner"],
                    sub["channel"],
                    encrypted,
                    sub["expires_at"],
                    sub["verified_at"],
                ),
            )

        await self.run(save)

    @staticmethod
    def _cancel_requests(db, subscription_id: str, reason: str):
        db.execute(
            "UPDATE messages SET reply_cancelled=1 WHERE subscription_id=? AND reply IS NULL",
            (subscription_id,),
        )
        db.execute(
            "UPDATE messages SET delivery_status='cancelled', error=? "
            "WHERE subscription_id=? AND delivery_status IN ('queued','delivering')",
            (reason, subscription_id),
        )

    async def delete_subscription(self, subscription_id: str, owner: str):
        def delete(db):
            db.execute("BEGIN IMMEDIATE")
            exists = db.execute(
                "SELECT id FROM subscriptions WHERE id=? AND owner=?", (subscription_id, owner)
            ).fetchone()
            if not exists:
                return
            self._cancel_requests(db, subscription_id, "subscription_removed")
            db.execute("DELETE FROM subscriptions WHERE id=? AND owner=?", (subscription_id, owner))

        await self.run(delete)

    async def revoke_subscriptions(self, owner: str):
        def revoke(db):
            db.execute("BEGIN IMMEDIATE")
            subscriptions = list(db.execute("SELECT id FROM subscriptions WHERE owner=?", (owner,)))
            for subscription in subscriptions:
                self._cancel_requests(db, subscription["id"], "authorization_revoked")
            db.execute("DELETE FROM subscriptions WHERE owner=?", (owner,))

        await self.run(revoke)

    @staticmethod
    def _by_idempotency_key(db, key: str) -> dict | None:
        row = db.execute("SELECT * FROM messages WHERE idempotency_key=?", (key,)).fetchone()
        if row:
            return dict(row)
        removed = db.execute(
            "SELECT request_id,fingerprint FROM removed_requests WHERE idempotency_key=?", (key,)
        ).fetchone()
        return {**dict(removed), "removed": True} if removed else None

    async def by_idempotency_key(self, key: str) -> dict | None:
        return await self.run(lambda db: self._by_idempotency_key(db, key))

    async def reserve_artifact(
        self, owner: str, artifact_id: str, object_key: str, upload: dict
    ) -> dict:
        def reserve(db):
            db.execute("BEGIN IMMEDIATE")
            if db.execute(
                "SELECT 1 FROM removed_artifacts WHERE owner=? AND idempotency_key=?",
                (owner, upload["idempotency_key"]),
            ).fetchone():
                raise artifact_not_found()
            now = time.time()
            db.execute(
                "INSERT INTO artifacts "
                "(id, owner, object_key, filename, content_type, size_bytes, "
                "content_md5, idempotency_key, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(owner, idempotency_key) DO NOTHING",
                (
                    artifact_id,
                    owner,
                    object_key,
                    upload["filename"],
                    upload["content_type"],
                    upload["size_bytes"],
                    upload["content_md5"],
                    upload["idempotency_key"],
                    now,
                ),
            )
            row = db.execute(
                "SELECT * FROM artifacts WHERE owner=? AND idempotency_key=?",
                (owner, upload["idempotency_key"]),
            ).fetchone()
            if row["deleting_by"]:
                raise artifact_not_found()
            if any(row[field] != value for field, value in upload.items()):
                raise BridgeError(
                    "idempotency_conflict", "This upload key was used with different input.", 409
                )
            artifact = dict(row)
            if row["etag"] is None:
                artifact["upload_until"] = now + ARTIFACT_TTL_SECONDS
                db.execute(
                    "UPDATE artifacts SET upload_until=? WHERE id=?",
                    (artifact["upload_until"], row["id"]),
                )
            return artifact

        return await self.run(reserve)

    @staticmethod
    def _artifact_index(db, owner: str, ids: list[str]) -> dict[str, dict]:
        placeholders = ",".join("?" for _ in ids)
        return {
            row["id"]: dict(row)
            for row in db.execute(
                f"SELECT * FROM artifacts WHERE owner=? AND deleting_by IS NULL "
                f"AND id IN ({placeholders})",
                (owner, *ids),
            )
        }

    @classmethod
    def _artifact_rows(cls, db, owner: str, ids: list[str]) -> list[dict]:
        rows = cls._artifact_index(db, owner, ids)
        if len(rows) != len(ids):
            raise artifact_not_found()
        return [rows[artifact_id] for artifact_id in ids]

    async def artifacts(self, owner: str, ids: list[str]) -> list[dict]:
        return await self.run(lambda db: self._artifact_rows(db, owner, ids))

    async def artifact_metadata(self, owner: str, ids: list[str]) -> list[dict]:
        def read(db):
            return [
                public_artifact(row)
                for row in self._artifact_index(db, owner, ids).values()
                if row["etag"] is not None
            ]

        return await self.run(read)

    @classmethod
    def _confirm_artifacts(cls, db, owner: str, verified: dict[str, str]) -> None:
        for row in cls._artifact_rows(db, owner, list(verified)):
            etag = verified[row["id"]]
            if row["etag"] is None:
                db.execute("UPDATE artifacts SET etag=? WHERE id=?", (etag, row["id"]))
            elif row["etag"] != etag:
                raise artifact_changed()

    async def insert_message(
        self,
        message: dict,
        *,
        artifact_owner: str = "",
        verified_artifacts: dict[str, str] | None = None,
    ) -> dict:
        if verified_artifacts:
            message = {**message, "artifact_ids": json.dumps(list(verified_artifacts))}

        def insert(db):
            # Serialize idempotency lookup and insert against other submitters.
            db.execute("BEGIN IMMEDIATE")
            if message["idempotency_key"]:
                row = self._by_idempotency_key(db, message["idempotency_key"])
                if row:
                    return row
            subscription = db.execute(
                "SELECT id FROM subscriptions WHERE id=? AND expires_at>?",
                (message["subscription_id"], time.time()),
            ).fetchone()
            if not subscription:
                raise BridgeError(
                    "no_subscription", "The selected dots subscription is no longer active.", 409
                )
            if verified_artifacts:
                self._confirm_artifacts(db, artifact_owner, verified_artifacts)
            columns = ",".join(message)
            placeholders = ",".join("?" for _ in message)
            db.execute(
                f"INSERT INTO messages ({columns}) VALUES ({placeholders})", tuple(message.values())
            )
            return dict(
                db.execute(
                    "SELECT * FROM messages WHERE request_id=?", (message["request_id"],)
                ).fetchone()
            )

        return await self.run(insert)

    async def message(self, request_id: str) -> dict:
        def query(db):
            row = db.execute("SELECT * FROM messages WHERE request_id=?", (request_id,)).fetchone()
            if not row:
                raise BridgeError("message_not_found", "No matching message.", 404)
            return dict(row)

        return await self.run(query)

    @classmethod
    def _existing_reply(cls, db, request_id: str, text: str, ids: list[str]) -> dict | None:
        row = db.execute("SELECT * FROM messages WHERE request_id=?", (request_id,)).fetchone()
        if not row:
            raise BridgeError("message_not_found", "No matching message.", 404)
        if row["reply"] is None:
            cls._require_active_request(db, row)
            return None
        if (
            row["reply_fingerprint"]
            or reply_fingerprint(row["reply"], json.loads(row["reply_artifact_ids"]))
        ) != reply_fingerprint(text, ids):
            raise BridgeError("reply_conflict", "A different final reply is already stored.", 409)
        receipt = db.execute(
            "SELECT * FROM received_messages WHERE request_id=? AND kind='reply'", (request_id,)
        ).fetchone()
        if receipt is None:
            raise BridgeError("receipt_removed", "This reply receipt was removed.", 410)
        return public_received(dict(receipt))

    async def existing_reply(self, request_id: str, text: str, ids: list[str]) -> dict | None:
        def query(db):
            db.execute("BEGIN")
            return self._existing_reply(db, request_id, text, ids)

        return await self.run(query)

    async def save_reply(
        self,
        request_id: str,
        text: str,
        *,
        artifact_owner: str = "",
        verified_artifacts: dict[str, str] | None = None,
    ) -> dict:
        ids = list(verified_artifacts or {})

        def save(db):
            db.execute("BEGIN IMMEDIATE")
            existing = self._existing_reply(db, request_id, text, ids)
            if existing is not None:
                return existing
            if verified_artifacts:
                self._confirm_artifacts(db, artifact_owner, verified_artifacts)
            db.execute(
                "UPDATE messages SET reply=?, replied_at=?, reply_artifact_ids=? "
                "WHERE request_id=?",
                (text, time.time(), json.dumps(ids), request_id),
            )
            saved = db.execute(
                "SELECT * FROM messages WHERE request_id=?", (request_id,)
            ).fetchone()
            return self._append_reply(db, saved)

        return await self.run(save)

    @staticmethod
    def _require_active_request(db: sqlite3.Connection, row: sqlite3.Row) -> None:
        if row["superseded_by"] is not None:
            raise BridgeError(
                "message_inactive", "This request was replaced by a newer request.", 409
            )
        if row["expires_at"] <= time.time():
            raise BridgeError("reply_expired", "The reply deadline has passed.", 410)
        sub = db.execute(
            "SELECT id FROM subscriptions WHERE id=? AND expires_at>?",
            (row["subscription_id"], time.time()),
        ).fetchone()
        if not sub or row["reply_cancelled"] or row["delivery_status"] in {"failed", "cancelled"}:
            raise BridgeError("message_inactive", "This request is no longer active.", 409)

    async def save_progress(self, request_id: str, text: str, *, idempotency_key: str) -> dict:
        def save(db):
            db.execute("BEGIN IMMEDIATE")
            request = db.execute(
                "SELECT * FROM messages WHERE request_id=?", (request_id,)
            ).fetchone()
            if not request:
                raise BridgeError("message_not_found", "No matching message.", 404)
            existing = db.execute(
                "SELECT * FROM received_messages "
                "WHERE kind='progress' AND request_id=? AND idempotency_key=?",
                (request_id, idempotency_key),
            ).fetchone()
            if existing:
                if existing["text"] != text:
                    raise BridgeError(
                        "idempotency_conflict",
                        "This idempotency key was used with different input.",
                        409,
                    )
                return public_received(dict(existing))
            removed = db.execute(
                "SELECT fingerprint FROM removed_receipts WHERE kind='progress' "
                "AND request_id=? AND idempotency_key=?",
                (request_id, idempotency_key),
            ).fetchone()
            if removed:
                if removed["fingerprint"] != hashlib.sha256(text.encode("utf-8")).hexdigest():
                    raise BridgeError(
                        "idempotency_conflict", "This progress key was already used.", 409
                    )
                raise BridgeError("receipt_removed", "This progress receipt was removed.", 410)
            if request["reply"] is not None:
                raise BridgeError("reply_completed", "This request already has a final reply.", 409)
            self._require_active_request(db, request)
            message_id = str(uuid4())
            db.execute(
                "INSERT INTO received_messages "
                "(id, kind, request_id, channel, text, metadata, received_at, "
                "idempotency_key, fingerprint) VALUES (?, 'progress', ?, ?, ?, ?, ?, ?, ?)",
                (
                    message_id,
                    request_id,
                    request["channel"],
                    text,
                    request["metadata"],
                    time.time(),
                    idempotency_key,
                    hashlib.sha256(text.encode("utf-8")).hexdigest(),
                ),
            )
            return public_received(
                dict(
                    db.execute(
                        "SELECT * FROM received_messages WHERE id=?", (message_id,)
                    ).fetchone()
                )
            )

        return await self.run(save)

    async def cancel_request(self, request_id: str, *, superseded_by: str) -> dict:
        def cancel(db):
            db.execute("BEGIN IMMEDIATE")
            request = db.execute(
                "SELECT rowid AS creation_order, * FROM messages WHERE request_id=?", (request_id,)
            ).fetchone()
            if not request:
                raise BridgeError("message_not_found", "No matching message.", 404)
            existing = db.execute(
                "SELECT * FROM received_messages WHERE kind='cancel' AND request_id=?",
                (request_id,),
            ).fetchone()
            if existing:
                if existing["superseded_by"] != superseded_by:
                    raise BridgeError(
                        "cancellation_conflict",
                        "This request already has a different replacement.",
                        409,
                    )
                return public_received(dict(existing))
            removed = db.execute(
                "SELECT superseded_by FROM removed_receipts WHERE kind='cancel' AND request_id=?",
                (request_id,),
            ).fetchone()
            if removed:
                if removed["superseded_by"] != superseded_by:
                    raise BridgeError(
                        "cancellation_conflict", "A different replacement was stored.", 409
                    )
                raise BridgeError("receipt_removed", "This cancellation receipt was removed.", 410)
            if request["reply"] is not None:
                raise BridgeError("reply_completed", "This request already has a final reply.", 409)
            self._require_active_request(db, request)
            if request_id == superseded_by:
                raise BridgeError("invalid_replacement", "A request cannot replace itself.", 409)
            replacement = db.execute(
                "SELECT rowid AS creation_order, * FROM messages WHERE request_id=?",
                (superseded_by,),
            ).fetchone()
            if not replacement:
                raise BridgeError(
                    "replacement_not_found", "The replacement request does not exist.", 404
                )
            if (
                replacement["channel"] != request["channel"]
                or replacement["subscription_id"] != request["subscription_id"]
                or (replacement["created_at"], replacement["creation_order"])
                <= (request["created_at"], request["creation_order"])
            ):
                raise BridgeError(
                    "invalid_replacement",
                    "The replacement must be newer and use the same channel and subscription.",
                    409,
                )
            try:
                self._require_active_request(db, replacement)
            except BridgeError:
                raise BridgeError(
                    "invalid_replacement", "The replacement request is no longer active.", 409
                ) from None
            now = time.time()
            db.execute(
                "UPDATE messages SET reply_cancelled=1, superseded_by=?, cancelled_at=?, "
                "error=CASE WHEN delivery_status IN ('queued','delivering') "
                "THEN 'request_superseded' ELSE error END, "
                "delivery_status=CASE WHEN delivery_status IN ('queued','delivering') "
                "THEN 'cancelled' ELSE delivery_status END, lease_until=NULL WHERE request_id=?",
                (superseded_by, now, request_id),
            )
            message_id = str(uuid4())
            db.execute(
                "INSERT INTO received_messages "
                "(id, kind, request_id, channel, text, metadata, received_at, fingerprint, "
                "superseded_by) VALUES (?, 'cancel', ?, ?, '', ?, ?, ?, ?)",
                (
                    message_id,
                    request_id,
                    request["channel"],
                    request["metadata"],
                    now,
                    request["fingerprint"],
                    superseded_by,
                ),
            )
            return public_received(
                dict(
                    db.execute(
                        "SELECT * FROM received_messages WHERE id=?", (message_id,)
                    ).fetchone()
                )
            )

        return await self.run(cancel)

    @staticmethod
    def _append_reply(db: sqlite3.Connection, row: sqlite3.Row):
        receipt_id = str(uuid4())
        db.execute(
            "INSERT INTO received_messages "
            "(id, kind, request_id, channel, text, metadata, received_at, fingerprint, "
            "artifact_ids) "
            "VALUES (?, 'reply', ?, ?, ?, ?, ?, ?, ?)",
            (
                receipt_id,
                row["request_id"],
                row["channel"],
                row["reply"],
                row["metadata"],
                row["replied_at"] if row["replied_at"] is not None else row["created_at"],
                row["fingerprint"],
                row["reply_artifact_ids"],
            ),
        )
        return public_received(
            dict(db.execute("SELECT * FROM received_messages WHERE id=?", (receipt_id,)).fetchone())
        )

    @staticmethod
    def _existing_push(db, key: str, fingerprint: str) -> dict | None:
        row = db.execute(
            "SELECT * FROM received_messages WHERE kind='push' AND idempotency_key=?", (key,)
        ).fetchone()
        removed = row is None
        if removed:
            row = db.execute(
                "SELECT fingerprint FROM removed_receipts WHERE kind='push' AND idempotency_key=?",
                (key,),
            ).fetchone()
        if row is None:
            return None
        if row["fingerprint"] != fingerprint:
            raise BridgeError(
                "idempotency_conflict",
                "This idempotency key was already used with different message content.",
                409,
            )
        if removed:
            raise BridgeError("receipt_removed", "This push receipt was removed.", 410)
        return public_received(dict(row))

    async def existing_push(self, key: str, fingerprint: str) -> dict | None:
        return await self.run(lambda db: self._existing_push(db, key, fingerprint))

    async def save_push(
        self,
        *,
        text: str,
        channel: str,
        metadata: dict,
        idempotency_key: str,
        fingerprint: str,
        artifact_owner: str = "",
        verified_artifacts: dict[str, str] | None = None,
    ) -> dict:
        def save(db):
            db.execute("BEGIN IMMEDIATE")
            existing = self._existing_push(db, idempotency_key, fingerprint)
            if existing is not None:
                return existing
            if verified_artifacts:
                self._confirm_artifacts(db, artifact_owner, verified_artifacts)
            message_id = str(uuid4())
            db.execute(
                "INSERT INTO received_messages "
                "(id, kind, channel, text, metadata, received_at, idempotency_key, fingerprint, "
                "artifact_ids) VALUES (?, 'push', ?, ?, ?, ?, ?, ?, ?)",
                (
                    message_id,
                    channel,
                    text,
                    json.dumps(metadata, ensure_ascii=False),
                    time.time(),
                    idempotency_key,
                    fingerprint,
                    json.dumps(list(verified_artifacts or {})),
                ),
            )
            return public_received(
                dict(
                    db.execute(
                        "SELECT * FROM received_messages WHERE id=?", (message_id,)
                    ).fetchone()
                )
            )

        return await self.run(save)

    async def list_received(
        self, *, after: int = 0, limit: int = 100, channel: str | None = None
    ) -> list[dict]:
        def query(db):
            channel_clause = " AND channel=?" if channel is not None else ""
            parameters = (after, channel, limit) if channel is not None else (after, limit)
            return [
                public_received(dict(row))
                for row in db.execute(
                    "SELECT * FROM received_messages WHERE sequence>?"
                    + channel_clause
                    + " ORDER BY sequence LIMIT ?",
                    parameters,
                )
            ]

        return await self.run(query)

    async def list_response_messages(
        self, request_id: str, *, after: int = 0, limit: int = 100
    ) -> list[dict]:
        def query(db):
            db.execute("BEGIN")
            if not db.execute(
                "SELECT 1 FROM messages WHERE request_id=?", (request_id,)
            ).fetchone():
                raise BridgeError("message_not_found", "No matching message.", 404)
            return [
                public_received(dict(row))
                for row in db.execute(
                    "SELECT * FROM received_messages WHERE request_id=? "
                    "AND kind IN ('progress', 'reply', 'cancel') AND sequence>? "
                    "ORDER BY sequence LIMIT ?",
                    (request_id, after, limit),
                )
            ]

        return await self.run(query)

    async def list_history(self, query: HistoryQuery) -> dict[str, Any]:
        """Page through bridge requests and receipts without touching consumer cursors."""
        filters = {
            "channel": query.channel,
            "request_id": query.request_id,
            "since": query.since.timestamp() if query.since is not None else None,
            "until": query.until.timestamp() if query.until is not None else None,
        }
        clauses = []
        for name, comparison in (
            ("channel", "channel = :channel"),
            ("request_id", "request_id = :request_id"),
            ("since", "timestamp >= :since"),
            ("until", "timestamp < :until"),
        ):
            if filters[name] is not None:
                clauses.append(comparison)
        parameters = {**filters, "page_size": query.limit + 1}
        if query.before is not None:
            try:
                timestamp, kind, ident = _HISTORY_CURSOR.validate_json(
                    base64.b64decode(query.before, altchars=b"-_", validate=True), strict=True
                )
                if kind not in {"request", "reply", "progress", "push", "cancel"} or not ident:
                    raise ValueError("Invalid history cursor")
            except ValueError:
                raise BridgeError(
                    "invalid_history_cursor", "Invalid history cursor.", 422
                ) from None
            clauses.append("(timestamp, kind, id) < (:before_time, :before_kind, :before_id)")
            parameters.update(before_time=timestamp, before_kind=kind, before_id=ident)
        where = "WHERE " + " AND ".join(clauses) if clauses else ""

        def read(db):
            rows = db.execute(
                f"""
                WITH history AS (
                    SELECT request_id AS id, 'request' AS kind, request_id, channel,
                           text, metadata, artifact_ids, created_at AS timestamp,
                           NULL AS sequence, NULL AS superseded_by
                    FROM messages
                    UNION ALL
                    SELECT id, kind, request_id, channel, text, metadata, artifact_ids,
                           received_at, sequence, superseded_by
                    FROM received_messages
                )
                SELECT * FROM history {where}
                ORDER BY timestamp DESC, kind DESC, id DESC
                LIMIT :page_size
                """,
                parameters,
            ).fetchall()
            next_cursor = None
            if len(rows) > query.limit:
                last = rows[query.limit - 1]
                next_cursor = base64.urlsafe_b64encode(
                    _HISTORY_CURSOR.dump_json((last["timestamp"], last["kind"], last["id"]))
                ).decode("ascii")
            return {
                "entries": [public_history(row) for row in rows[: query.limit]],
                "next_cursor": next_cursor,
            }

        return await self.run(read)

    async def latest_received_sequence(self, *, channel: str | None = None) -> int:
        def query(db):
            if channel is None:
                row = db.execute("SELECT MAX(sequence) FROM received_messages").fetchone()
            else:
                row = db.execute(
                    "SELECT MAX(sequence) FROM received_messages WHERE channel=?", (channel,)
                ).fetchone()
            return row[0] or 0

        return await self.run(query)

    @staticmethod
    def _consumer_cursor(db: sqlite3.Connection, consumer_id: str, channel: str | None) -> int:
        row = db.execute(
            "SELECT channel, cursor FROM received_consumers WHERE consumer_id=?", (consumer_id,)
        ).fetchone()
        if row:
            if row["channel"] != channel:
                raise BridgeError(
                    "consumer_channel_conflict",
                    "This consumer ID is already bound to a different channel filter.",
                    409,
                )
            return row["cursor"]
        db.execute(
            "INSERT INTO received_consumers (consumer_id, channel) VALUES (?, ?)",
            (consumer_id, channel),
        )
        return 0

    async def get_consumer_cursor(self, consumer_id: str, channel: str | None = None) -> int:
        def query(db):
            db.execute("BEGIN IMMEDIATE")
            return self._consumer_cursor(db, consumer_id, channel)

        return await self.run(query)

    async def acknowledge_received(
        self, consumer_id: str, sequence: int, channel: str | None = None
    ) -> int:
        def acknowledge(db):
            db.execute("BEGIN IMMEDIATE")
            cursor = self._consumer_cursor(db, consumer_id, channel)
            if not isinstance(sequence, int) or isinstance(sequence, bool) or sequence < 0:
                raise BridgeError("invalid_received_cursor", "Invalid received message sequence.")
            if sequence:
                row = db.execute(
                    "SELECT channel FROM received_messages WHERE sequence=? UNION ALL "
                    "SELECT channel FROM removed_receipts WHERE sequence=?",
                    (sequence, sequence),
                ).fetchone()
                if not row or (channel is not None and row["channel"] != channel):
                    raise BridgeError(
                        "invalid_received_cursor", "No matching received message at this sequence."
                    )
            if sequence > cursor:
                db.execute(
                    "UPDATE received_consumers SET cursor=? WHERE consumer_id=?",
                    (sequence, consumer_id),
                )
                return sequence
            return cursor

        return await self.run(acknowledge)

    async def claim(self, max_attempts: int) -> dict | None:
        def claim(db):
            db.execute("BEGIN IMMEDIATE")
            now = time.time()
            db.execute(
                "UPDATE messages SET delivery_status='failed', error='delivery_expired' "
                "WHERE delivery_status IN ('queued','delivering') AND expires_at<=?",
                (now,),
            )
            db.execute(
                "UPDATE messages SET delivery_status='failed', error='attempts_exhausted' "
                "WHERE delivery_status='delivering' AND lease_until<=? AND attempts>=?",
                (now, max_attempts),
            )
            db.execute(
                "UPDATE messages SET delivery_status='cancelled', error='subscription_inactive' "
                "WHERE delivery_status IN ('queued','delivering') AND subscription_id NOT IN "
                "(SELECT id FROM subscriptions WHERE expires_at>?)",
                (now,),
            )
            row = db.execute(
                "SELECT * FROM messages WHERE attempts<? AND expires_at>? AND "
                "((delivery_status='queued' AND next_attempt_at<=?) OR "
                "(delivery_status='delivering' AND lease_until<=?)) ORDER BY created_at LIMIT 1",
                (max_attempts, now, now, now),
            ).fetchone()
            if not row:
                return None
            db.execute(
                "UPDATE messages SET delivery_status='delivering', attempts=attempts+1, "
                "lease_until=? WHERE request_id=?",
                (now + 30, row["request_id"]),
            )
            return dict(
                db.execute(
                    "SELECT * FROM messages WHERE request_id=?", (row["request_id"],)
                ).fetchone()
            )

        return await self.run(claim)

    async def delivery_result(
        self,
        request_id: str,
        status: str,
        status_code: int | None,
        error: str | None,
        next_attempt_at: float,
    ):
        await self.run(
            lambda db: db.execute(
                "UPDATE messages SET delivery_status=?, status_code=?, error=?, next_attempt_at=?, "
                "lease_until=NULL WHERE request_id=? AND delivery_status='delivering'",
                (status, status_code, error, next_attempt_at, request_id),
            )
        )

    async def prune(self, older_than: float) -> int:
        def prune(db):
            return db.execute(
                "DELETE FROM messages WHERE expires_at<? "
                "AND delivery_status NOT IN ('queued','delivering')",
                (older_than,),
            ).rowcount

        return await self.run(prune)


def public_artifact(row: dict) -> dict[str, Any]:
    return {
        "artifact_id": row["id"],
        "filename": row["filename"],
        "content_type": row["content_type"],
        "size_bytes": row["size_bytes"],
    }


def public_message(row: dict) -> dict[str, Any]:
    replied = row["reply"] is not None
    result = {
        "request_id": row["request_id"],
        "event_id": row["event_id"],
        "subscription_id": row["subscription_id"],
        "channel": row["channel"],
        "text": row["text"],
        "metadata": json.loads(row["metadata"]),
        "created_at": iso8601(row["created_at"]),
        "expires_at": iso8601(row["expires_at"]),
        "delivery_status": row["delivery_status"],
        "attempts": row["attempts"],
        "status_code": row["status_code"],
        "error": row["error"],
        "reply_status": "replied"
        if replied
        else (
            "cancelled"
            if row["reply_cancelled"]
            else ("expired" if row["expires_at"] <= time.time() else "pending")
        ),
        "reply": row["reply"],
        "replied_at": iso8601(row["replied_at"]) if row["replied_at"] else None,
    }
    if row.get("superseded_by") is not None:
        result["superseded_by"] = row["superseded_by"]
        result["cancelled_at"] = (
            iso8601(row["cancelled_at"]) if row["cancelled_at"] is not None else None
        )
    if result["metadata"].get("pi_dots/inbox") is True:
        result["reply_status"] = "not_requested"
    for field in ("artifact_ids", "reply_artifact_ids"):
        ids = json.loads(row[field])
        if ids:
            result[field] = ids
    return result


def public_received(row: dict) -> dict[str, Any]:
    result = {
        "sequence": row["sequence"],
        "id": row["id"],
        "kind": row["kind"],
        "request_id": row["request_id"],
        "channel": row["channel"],
        "text": row["text"],
        "metadata": json.loads(row["metadata"]),
        "received_at": iso8601(row["received_at"]),
    }
    if row["kind"] == "cancel":
        result["superseded_by"] = row["superseded_by"]
    ids = json.loads(row.get("artifact_ids", "[]"))
    if ids:
        result["artifact_ids"] = ids
    return result


def public_history(row: sqlite3.Row) -> dict[str, Any]:
    entry = {
        "id": row["id"],
        "kind": row["kind"],
        "request_id": row["request_id"],
        "channel": row["channel"],
        "text": row["text"],
        "metadata": json.loads(row["metadata"]),
        "artifact_ids": json.loads(row["artifact_ids"]),
        "timestamp": iso8601(row["timestamp"]),
    }
    if row["sequence"] is not None:
        entry["sequence"] = row["sequence"]
    if row["superseded_by"] is not None:
        entry["superseded_by"] = row["superseded_by"]
    return entry
