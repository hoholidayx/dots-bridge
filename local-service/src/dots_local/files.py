import base64
import hashlib
import os
import time
from contextlib import contextmanager
from pathlib import Path
from tempfile import NamedTemporaryFile
from uuid import uuid4

import httpx
from dots_bridge import BridgeError
from dots_bridge.artifacts import MAX_ARTIFACT_BYTES, ArtifactUploadInput


def object_url(value):
    url = httpx.URL(value)
    if (
        url.scheme != "https"
        or url.userinfo
        or url.port not in (443, None)
        or not url.host.endswith(".r2.cloudflarestorage.com")
    ):
        raise BridgeError("invalid_object_url", "Unexpected object storage origin", 502)
    return url


class Files:
    def __init__(self, store, client):
        self.s = store
        self.client = client
        self.directory = store.directory / "files"
        self.directory.mkdir(exist_ok=True, mode=0o700)
        for part in self.directory.glob(".part-*"):
            part.unlink()
        self.http = httpx.AsyncClient(timeout=30, follow_redirects=False, trust_env=False)

    @contextmanager
    def staging(self):
        with NamedTemporaryFile(dir=self.directory, prefix=".part-", delete=False) as f:
            try:
                yield f
            finally:
                Path(f.name).unlink(missing_ok=True)

    async def save(self, f, chunks, expected=None):
        sha = hashlib.sha256()
        md5 = hashlib.md5(usedforsecurity=False)
        size = 0
        async for chunk in chunks:
            size += len(chunk)
            if size > MAX_ARTIFACT_BYTES or (expected is not None and size > expected):
                raise BridgeError("oversize", "Attachment exceeds allowed size", 413)
            sha.update(chunk)
            md5.update(chunk)
            f.write(chunk)
        if expected is not None and size != expected:
            raise BridgeError("size_mismatch", "Incomplete download", 502)
        f.flush()
        os.fsync(f.fileno())
        return size, sha.hexdigest(), base64.b64encode(md5.digest()).decode()

    def publish(self, f, ident):
        os.replace(f.name, self.directory / ident)
        fd = os.open(self.directory, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)

    async def accept(self, token, name, mime, chunks):
        ident = "art_" + uuid4().hex
        with self.staging() as f:
            size, sha, md5 = await self.save(f, chunks)
            meta = ArtifactUploadInput(
                filename=name,
                content_type=mime,
                size_bytes=size,
                content_md5=md5,
                idempotency_key=ident,
            )
            with self.s.host(token):
                self.publish(f, ident)
                self.s.db.execute(
                    "INSERT INTO files(id,status,name,mime,size,sha,md5) VALUES "
                    "(?,'ready',?,?,?,?,?)",
                    (ident, meta.filename, meta.content_type, size, sha, md5),
                )
        return ident

    def lookup(self, ident):
        row = self.s.db.execute("SELECT * FROM files WHERE id=?", (ident,)).fetchone()
        if not row:
            raise BridgeError("not_found", "Unknown local attachment", 404)
        if row["status"] != "ready":
            raise BridgeError(
                row["status"],
                "Attachment is not available",
                410 if row["status"] == "missing" else 409,
            )
        return row

    async def upload_ids(self, ids, *, replacement_for=None):
        result = []
        for ident in ids:
            row = self.lookup(ident)
            if row["remote"] and replacement_for is None:
                result.append(row["remote"])
                continue
            grant = await self.client.request_artifact_upload(
                filename=row["name"],
                content_type=row["mime"],
                size_bytes=row["size"],
                content_md5=row["md5"],
                idempotency_key=(replacement_for or self.s.instance) + "-" + ident,
            )
            if grant["status"] == "pending":
                data = (self.directory / ident).read_bytes()
                if len(data) != row["size"] or hashlib.sha256(data).hexdigest() != row["sha"]:
                    raise BridgeError("local_file_changed", "Archived content changed", 409)
                res = await self.http.put(
                    object_url(grant["upload_url"]), headers=grant["required_headers"], content=data
                )
                if res.status_code != 412:
                    res.raise_for_status()
            if replacement_for is None:
                with self.s.db:
                    self.s.db.execute(
                        "UPDATE files SET remote=? WHERE id=?", (grant["artifact_id"], ident)
                    )
            result.append(grant["artifact_id"])
        return result

    async def download(self, row):
        grant = await self.client.get_artifact_download(row["remote"])
        limit = grant["size_bytes"]
        if grant["artifact_id"] != row["remote"] or not 0 <= limit <= MAX_ARTIFACT_BYTES:
            raise ValueError("Invalid download grant")
        with self.staging() as f:
            async with self.http.stream("GET", object_url(grant["download_url"])) as res:
                res.raise_for_status()
                size, sha, md5 = await self.save(f, res.aiter_bytes(), limit)
            with self.s.db:
                self.publish(f, row["id"])
                self.s.db.execute(
                    "UPDATE files SET status='ready',name=?,mime=?,size=?,sha=?,md5=? WHERE id=?",
                    (grant["filename"], grant["content_type"], size, sha, md5, row["id"]),
                )
                self.s.event(
                    "archive-" + row["id"],
                    "attachment_ready",
                    artifact_id=row["id"],
                    filename=grant["filename"],
                    content_type=grant["content_type"],
                    size=size,
                    sha256=sha,
                )

    async def archive(self):
        row = self.s.db.execute(
            "SELECT * FROM files WHERE status='pending' AND due<=? ORDER BY due,rowid LIMIT 1",
            (time.time(),),
        ).fetchone()
        if not row:
            return 0.5
        try:
            await self.download(row)
        except Exception as error:
            with self.s.db:
                if isinstance(error, BridgeError) and error.code in (
                    "artifact_not_found",
                    "artifact_changed",
                ):
                    self.s.db.execute("UPDATE files SET status='missing' WHERE id=?", (row["id"],))
                    self.s.event(
                        "archive-" + row["id"],
                        "attachment_unavailable",
                        artifact_id=row["id"],
                        reason=error.code,
                    )
                else:
                    self.s.db.execute(
                        "UPDATE files SET due=? WHERE id=?", (time.time() + 10, row["id"])
                    )
                    self.s.event(
                        "retry-" + row["id"],
                        "attachment_retry",
                        artifact_id=row["id"],
                        reason=type(error).__name__,
                    )
            raise
        return 0.05
