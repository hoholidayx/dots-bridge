import hashlib
import json
import os
import secrets
import sqlite3
import time
from contextlib import contextmanager
from uuid import uuid4

from dots_bridge import BridgeError
from dots_bridge.models import MessageContent
from pydantic import Field, field_validator


class Submission(MessageContent):
    text: str = Field(default="", max_length=16000)
    idempotency_key: str = Field(min_length=1, max_length=128)
    correlation_id: str | None = Field(default=None, max_length=256)

    @field_validator("idempotency_key")
    @classmethod
    def nonblank(cls, value):
        if not value.strip():
            raise ValueError("Blank key")
        return value


def fingerprint(token):
    return hashlib.sha256(token.encode()).hexdigest()


class Store:
    def __init__(self, directory):
        self.directory = directory
        self.db = sqlite3.connect(directory / "inbox.sqlite3")
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS state(k TEXT PRIMARY KEY,v TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS messages(
                id TEXT PRIMARY KEY, key TEXT UNIQUE NOT NULL, payload TEXT NOT NULL,
                request TEXT UNIQUE, subscription TEXT,
                delivery TEXT NOT NULL DEFAULT 'local_queued',
                reply TEXT NOT NULL DEFAULT 'pending', problem TEXT, attempted REAL,
                due REAL NOT NULL DEFAULT 0);
            CREATE INDEX IF NOT EXISTS messages_due ON messages(reply,due);
            CREATE TABLE IF NOT EXISTS files(
                id TEXT PRIMARY KEY, remote TEXT UNIQUE, status TEXT NOT NULL, name TEXT,
                mime TEXT, size INTEGER, sha TEXT, md5 TEXT, due REAL NOT NULL DEFAULT 0);
            CREATE TABLE IF NOT EXISTS events(
                seq INTEGER PRIMARY KEY AUTOINCREMENT, eid TEXT NOT NULL UNIQUE,
                data TEXT NOT NULL);
        """)
        with self.db:
            self.db.execute(
                "INSERT OR IGNORE INTO state VALUES ('instance',?)", ("local-" + uuid4().hex,)
            )
            if self.value("host") is None:
                token = (directory / "host.token").read_text().strip()
                if not token:
                    raise ValueError("Empty initial host credential")
                self.set("host", fingerprint(token))
        self.instance = self.value("instance")

    def value(self, k, default=None):
        r = self.db.execute("SELECT v FROM state WHERE k=?", (k,)).fetchone()
        return r[0] if r else default

    def set(self, k, v):
        self.db.execute("INSERT OR REPLACE INTO state VALUES (?,?)", (k, str(v)))

    @contextmanager
    def host(self, token):
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            if not token or not secrets.compare_digest(fingerprint(token), self.value("host")):
                raise BridgeError("unauthorized", "Inactive host credential", 401)
            yield

    def takeover(self, output):
        token = secrets.token_urlsafe(48)
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            fd = os.open(output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w") as f:
                f.write(token + "\n")
                f.flush()
                os.fsync(f.fileno())
            self.set("host", fingerprint(token))
            self.set("offered", self.value("ack", 0))

    def event(self, eid, kind, **data):
        self.db.execute(
            "INSERT OR IGNORE INTO events(eid,data) VALUES (?,?)",
            (eid, json.dumps(dict(kind=kind, **data))),
        )

    def submit(self, payload):
        if self.value("ready") is None:
            raise BridgeError("initializing", "Waiting for first inbox baseline", 503)
        body = payload.model_dump_json()
        row = self.db.execute(
            "SELECT id,payload FROM messages WHERE key=?", (payload.idempotency_key,)
        ).fetchone()
        if row:
            if row["payload"] != body:
                raise BridgeError("key_conflict", "Key previously used for different content", 409)
            return row["id"]
        for file in payload.artifact_ids:
            if not self.db.execute(
                "SELECT 1 FROM files WHERE id=? AND status='ready'", (file,)
            ).fetchone():
                raise BridgeError(
                    "attachment_unavailable", "Unknown or unavailable local file", 409
                )
        ident = "msg_" + uuid4().hex
        self.db.execute(
            "INSERT INTO messages(id,key,payload) VALUES (?,?,?)",
            (ident, payload.idempotency_key, body),
        )
        return ident

    def message(self, ident):
        r = self.db.execute("SELECT * FROM messages WHERE id=?", (ident,)).fetchone()
        if not r:
            raise BridgeError("not_found", "Unknown local message", 404)
        return dict(
            id=ident,
            request_id=r["request"],
            delivery=r["delivery"],
            reply=r["reply"],
            problem=r["problem"],
            **json.loads(r["payload"]),
        )

    def batch(self):
        ack = int(self.value("ack", 0))
        rows = self.db.execute(
            "SELECT * FROM events WHERE seq>? ORDER BY seq LIMIT 100", (ack,)
        ).fetchall()
        if rows:
            self.set("offered", rows[-1]["seq"])
        result = []
        for row in rows:
            item = dict(sequence=row["seq"], id=row["eid"], **json.loads(row["data"]))
            if item.get("artifact_ids"):
                item["attachments"] = [
                    dict(
                        self.db.execute(
                            "SELECT id,name,status,mime AS content_type,size,sha AS sha256 "
                            "FROM files WHERE id=?",
                            (ident,),
                        ).fetchone()
                    )
                    for ident in item["artifact_ids"]
                ]
            result.append(item)
        return result

    def acknowledge(self, seq):
        if seq > int(self.value("offered", 0)):
            raise BridgeError("invalid_cursor", "Batch not delivered to current host", 409)
        ack = max(seq, int(self.value("ack", 0)))
        self.set("ack", ack)
        return ack

    def receive(self, r):
        with self.db:
            if self.db.execute("SELECT 1 FROM events WHERE eid=?", (r.id,)).fetchone():
                return
            local = None
            if r.kind != "push":
                msg = self.db.execute(
                    "SELECT * FROM messages WHERE request=?", (r.request_id,)
                ).fetchone()
                if not msg and r.metadata.get("instance") == self.instance:
                    msg = self.db.execute(
                        "SELECT * FROM messages WHERE id=? AND request IS NULL AND "
                        "attempted IS NOT NULL",
                        (r.metadata.get("local_id"),),
                    ).fetchone()
                if not msg:
                    self.set("unmatched", int(self.value("unmatched", 0)) + 1)
                    return
                local = msg["id"]
                correlation = json.loads(msg["payload"]).get("correlation_id")
                reply = {"reply": "replied", "cancel": "cancelled"}.get(r.kind, msg["reply"])
                self.db.execute(
                    "UPDATE messages SET "
                    "request=?,delivery='accepted',reply=?,problem=NULL WHERE id=?",
                    (r.request_id, reply, local),
                )
            ids = []
            for remote in r.artifact_ids:
                self.db.execute(
                    "INSERT OR IGNORE INTO files(id,remote,status) VALUES (?,?,'pending')",
                    ("art_" + uuid4().hex, remote),
                )
                ids.append(
                    self.db.execute("SELECT id FROM files WHERE remote=?", (remote,)).fetchone()[0]
                )
            self.event(
                r.id,
                r.kind,
                message_id=local,
                correlation_id=correlation if local else None,
                request_id=r.request_id,
                text=r.text,
                artifact_ids=ids,
                received_at=r.received_at,
                superseded_by=r.superseded_by,
            )

    def update_status(self, local, status):
        r = self.db.execute("SELECT reply FROM messages WHERE id=?", (local,)).fetchone()
        if r["reply"] in ("cancelled", "replied"):
            return
        reply = status["reply_status"]
        # Subscription expiry/revocation has no receipt. Supersession has a durable one.
        if reply == "replied" or (reply == "cancelled" and status.get("superseded_by")):
            reply = "pending"
        delivery = status["delivery_status"]
        if delivery in ("failed", "cancelled") and status["reply_status"] == "pending":
            reply = "failed"
        self.db.execute(
            "UPDATE messages SET request=?,delivery=?,reply=?,problem=?,due=? WHERE id=?",
            (status["request_id"], delivery, reply, status.get("error"), time.time() + 10, local),
        )
        if reply == "cancelled":
            self.event(
                "status-" + local,
                "cancel",
                message_id=local,
                request_id=status["request_id"],
                superseded_by=None,
                reason=status.get("error"),
            )
        elif reply in ("failed", "expired"):
            self.event("status-" + local, reply, message_id=local, request_id=status["request_id"])

    def counts(self):
        return dict(
            pending_send=self.db.execute(
                "SELECT count(*) FROM messages WHERE request IS NULL AND reply='pending'"
            ).fetchone()[0],
            pending_archive=self.db.execute(
                "SELECT count(*) FROM files WHERE status='pending'"
            ).fetchone()[0],
            unread=self.db.execute(
                "SELECT count(*) FROM events WHERE seq>?", (int(self.value("ack", 0)),)
            ).fetchone()[0],
        )
