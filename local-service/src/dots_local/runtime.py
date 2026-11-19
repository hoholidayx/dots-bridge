import asyncio
import time

from dots_bridge import BridgeError

from .files import Files
from .store import Submission


def error_code(exc):
    return exc.code if isinstance(exc, BridgeError) else type(exc).__name__


class Runtime:
    def __init__(self, store, client, config):
        self.s = store
        self.client = client
        self.channel = config["channel"]
        self.selection = config.get("subscription_id")
        self.subscription = None
        self.health = {"transport": config.get("mode", "fixture")}
        self.tasks = []
        self.files = Files(store, client)

    async def receive(self, r):
        self.s.receive(r)
        with self.s.db:
            self.s.set("received", r.sequence)

    async def connect(self):
        s = self.s
        remote = await self.client.get_consumer_cursor(s.instance, self.channel)
        if s.value("baseline") is None:
            end = remote
            while page := await self.client.list_received(after=end, channel=self.channel):
                end = page[-1].sequence
            with s.db:
                s.set("baseline", end)
                s.set("received", end)
        cursor = int(s.value("received"))
        while cursor < remote:
            page = await self.client.list_received(after=cursor, channel=self.channel)
            if not page:
                raise ValueError("Missing receipt history")
            for r in page:
                if r.sequence > remote:
                    break
                await self.receive(r)
                cursor = r.sequence
            if page[0].sequence > remote:
                raise ValueError("Invalid upstream cursor")
        if cursor > remote:
            await self.client.acknowledge_received(s.instance, cursor, self.channel)
        await self.client.start_receiving(
            consumer_id=s.instance, channel=self.channel, poll_interval=1
        )
        with s.db:
            s.set("ready", 1)

    async def monitor(self):
        if not self.client.receiving:
            await self.connect()
        subs = [
            x["id"]
            for x in await self.client.list_subscriptions()
            if x["channel"] == self.channel and (not self.selection or self.selection == x["id"])
        ]
        self.health["subscription"] = (
            "active" if len(subs) == 1 else ("missing" if not subs else "ambiguous")
        )
        self.subscription = subs[0] if len(subs) == 1 else None
        return 5

    async def send(self):
        r = self.s.db.execute(
            "SELECT * FROM messages WHERE reply='pending' AND due<=? ORDER BY due,rowid LIMIT 1",
            (time.time(),),
        ).fetchone()
        if not r:
            return 0.5
        ident = r["id"]
        try:
            if r["request"]:
                status = await self.client.get_message(r["request"])
            else:
                target = r["subscription"] or self.subscription
                if not target:
                    with self.s.db:
                        self.s.db.execute(
                            "UPDATE messages SET due=?,problem='subscription_unavailable' "
                            "WHERE id=?",
                            (time.time() + 5, ident),
                        )
                    return 0.1
                p = Submission.model_validate_json(r["payload"])
                if r["attempted"] and time.time() - r["attempted"] > 3600:
                    raise BridgeError(
                        "needs_review", "Uncertain submission outside retry window", 409
                    )
                attachments = await self.files.upload_ids(
                    p.artifact_ids,
                    replacement_for=ident if r["delivery"] == "local_reupload" else None,
                )
                with self.s.db:
                    self.s.db.execute(
                        "UPDATE messages SET "
                        "attempted=coalesce(attempted,?),subscription=? WHERE id=?",
                        (time.time(), target, ident),
                    )
                status = await self.client.send_message(
                    p.text,
                    channel=self.channel,
                    subscription_id=target,
                    metadata={"instance": self.s.instance, "local_id": ident},
                    artifact_ids=attachments,
                    idempotency_key=self.s.instance + "-" + ident,
                )
            with self.s.db:
                self.s.update_status(ident, status)
        except Exception as exc:
            code = error_code(exc)
            terminal = (
                isinstance(exc, BridgeError)
                and exc.status_code < 500
                and exc.status_code not in (401, 403, 408, 425, 429)
                and code != "no_subscription"
            )
            with self.s.db:
                if code == "artifact_not_uploaded" and r["delivery"] == "local_queued":
                    # The Bridge checks message idempotency before testing the referenced objects.
                    self.s.db.execute(
                        "UPDATE messages SET delivery='local_reupload',attempted=NULL,due=0 "
                        "WHERE id=? AND request IS NULL AND reply='pending'",
                        (ident,),
                    )
                    return 0.05
                if code == "no_subscription":
                    self.subscription = None
                    self.s.db.execute(
                        "UPDATE messages SET attempted=NULL,subscription=NULL WHERE id=? "
                        "AND request IS NULL",
                        (ident,),
                    )
                if terminal:
                    changed = self.s.db.execute(
                        "UPDATE messages SET reply='failed',problem=? WHERE id=? AND "
                        "reply='pending'",
                        (code, ident),
                    )
                    if changed.rowcount:
                        self.s.event("status-" + ident, "failed", message_id=ident, problem=code)
                else:
                    self.s.db.execute(
                        "UPDATE messages SET due=?,problem=? WHERE id=? AND reply='pending'",
                        (time.time() + 10, code, ident),
                    )
            self.health["send"] = code
            return 0.5
        self.health["send"] = "ok"
        return 0.05

    async def run(self, name, operation):
        delay = 1
        while True:
            try:
                wait = await operation()
                if name != "send":
                    self.health[name] = "ok"
                delay = 1
            except Exception as exc:
                self.health[name] = error_code(exc)
                wait = delay
                delay = min(30, delay * 2)
            await asyncio.sleep(wait)

    def start(self):
        self.client.on_received(self.receive)
        self.tasks = [
            asyncio.create_task(self.run(name, op))
            for name, op in (
                ("upstream", self.monitor),
                ("send", self.send),
                ("archive", self.files.archive),
            )
        ]

    async def stop(self):
        for task in self.tasks:
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)
        await self.files.http.aclose()
        await self.client.aclose()
