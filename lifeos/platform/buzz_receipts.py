"""Read receipts for addressed Buzz messages: `sent_not_read_back` turns into `read` when the addressed client reads the event.

The post hook records each accepted post addressed to a known client. When that client reads the event with any buzz_read operation (get_event, get_messages,
get_addressed, get_evidence, get_thread), the receipt is marked read with the time. Every event a reader sees that has a receipt carries `delivery`
(`sent_not_read_back` or `read`) and, once read, `read_at`. Only the addressed client's own read counts; the sender reading its own post never does.
No event text is stored: event id, recipient client, sender client, post time, read time. Bounded to the newest 2,000.
"""

import json
import os
import threading
import time

MAX = 2000
STATE = {"ledger": None}


class Ledger:
    def __init__(self, path, clients, pubkeys, clock=time.time):
        self.path, self.clock, self.lock = path, clock, threading.Lock()
        self.by_key = {pubkeys[(c, comm)]: c for c in clients for comm in {k[1] for k in pubkeys if k[0] == c}}
        self.rows = {}
        try:
            with open(path, encoding="utf-8") as f:
                loaded = json.load(f)
            if isinstance(loaded, dict):
                self.rows = loaded
        except (OSError, ValueError):
            pass

    def save(self):
        tmp = f"{self.path}.{os.getpid()}.tmp"
        with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
            json.dump(self.rows, f)
        os.replace(tmp, self.path)

    def record(self, e):
        """The accepted-post hook: remember a post addressed to a known client. Never raises into the post."""
        to = self.by_key.get(e.get("recipient"))
        if to is None or not isinstance(e.get("id"), str):
            return
        with self.lock:
            self.rows[e["id"]] = {"to": to, "from": e.get("sender"), "at": self.clock(), "read_at": None}
            for old in list(self.rows)[: max(0, len(self.rows) - MAX)]:
                self.rows.pop(old)
            self.save()

    def seen(self, reader, result):
        """(data, cursor) of a read as it is, with `delivery` on every event that has a receipt; the addressed client's read marks it read."""
        data, cursor = result
        events = [
            x
            for x in (data if isinstance(data, list) else [data])
            if isinstance(x, dict) and x.get("event_id") in self.rows
        ]
        if events:
            with self.lock:
                changed = False
                for x in events:
                    row = self.rows[x["event_id"]]
                    if row["read_at"] is None and reader == row["to"]:
                        row["read_at"], changed = self.clock(), True
                    x["delivery"] = "read" if row["read_at"] else "sent_not_read_back"
                    if row["read_at"]:
                        x["read_at"] = row["read_at"]
                if changed:
                    self.save()
        return data, cursor


def seen(who, result):
    """The read result with receipts applied (unchanged when receipts are off)."""
    ledger = STATE["ledger"]
    return ledger.seen(who.get("client"), result) if ledger else result
