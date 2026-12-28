"""Jira tickets (LIFE, LOS8, JFM) searched by meaning, beside the Notion pages in the same private file.

What is kept of a ticket is its key, title, status, due day, last change and a short passage of its own words; the passage is
screened as a shown line is (no TGP or TPG, no email text, no secret value, no line that may not be shown). It lives in one
table of the Notion index file, is measured with the same local model, and is read by the same thread that reads the pages:
every few minutes the tickets changed since the last round, and once an hour the keys, to see which are gone. A question only
reads the table: it never waits for a read or for a measure, and while the first fill runs it simply finds fewer tickets."""

import contextlib
import heapq
import sqlite3
import threading
import time
from datetime import datetime, timedelta

from lifeos.platform import drive_text
from lifeos.platform.graph import graph_index, graph_workspace_exclude as exclude
from lifeos.platform.graph.graph_canon_search import SHORT, _close, _known, small

PASSAGE = 500  # characters of a ticket's own words that are kept and measured
FLOOR = 0.7  # below this closeness nothing is shown for a match by meaning alone (nomic-embed-text, ticket title and passage)
BEST, CANDIDATES = 3, 30
LIST_SECONDS, POLL_SECONDS = 3600, 300  # the keys once an hour, what changed every five minutes (as the pages are)
MARGIN = 120  # seconds back from the last change seen: Jira gives the minute, so that minute is read twice

TABLE = (
    "CREATE TABLE IF NOT EXISTS ticket (key TEXT PRIMARY KEY, title TEXT, status TEXT, due TEXT, updated TEXT, "
    "passage TEXT, vector BLOB)"
)


def screened(row):
    """-> (title, passage) of a ticket that may be kept, or None. One whole ticket is left out by the same rules as the
    graph's own reading of Jira, and then every line of the passage by the rules for what is shown."""
    issue = exclude.jira_without_link_addresses(row["issue"])
    title = " ".join(str(row["summary"]).split())
    if not title or exclude.ticket_left_out(issue) or exclude.TGP.search(title):
        return None
    text = drive_text.safe(drive_text.labelled(f"{title}\n{row['text']}"))
    lines = [x for x in text.split("\n")[1:] if x.strip() and not exclude.shown_left_out("", x)]
    passage = " ".join(" ".join(lines).split())[:PASSAGE]
    if exclude.shown_left_out(title, passage):
        return None
    return title, passage


class JiraIndex:
    def __init__(self, canon, lister):
        self._canon, self._list = canon, lister
        self._vectors, self._listed, self._withheld = {}, None, False
        self._busy = threading.Lock()
        with canon._open() as db:
            db.execute(TABLE)
            for key, vector in db.execute("SELECT key, vector FROM ticket WHERE vector IS NOT NULL"):
                self._vectors[key] = _known(vector[:SHORT])

    # ------------------------------------------------------------------------------------------------ loading

    def start(self):
        """A thread of its own: a first fill of the pages (hours, when no index was staged) never holds the tickets back."""
        threading.Thread(target=self._run, name="canon-tickets", daemon=True).start()

    def _run(self):
        while not self._canon._stop.is_set():
            with contextlib.suppress(Exception):  # silent: what is held stays, and the next round tries again
                self.refresh()
            self._canon._stop.wait(POLL_SECONDS)

    def refresh(self):
        """Read what changed and measure it; once an hour also drop the tickets that are gone. Nothing here is awaited by a question."""
        with self._busy:
            canon = self._canon
            with canon._open() as db:
                since = canon._about(db, "jira_since")
            newest = self._read(since)
            if newest:
                with canon._open() as db:
                    canon._about(db, "jira_since", newest)
            if self._listed is None or time.monotonic() - self._listed > LIST_SECONDS:
                self._forget()
                self._listed = time.monotonic()
            self._measure()

    def _read(self, since):
        """Keep every ticket changed since `since` (all of them the first time). -> the newest change seen, as Jira writes it."""
        newest, page = since or "", None
        while True:
            rows, page = self._list(self._back(since), page)
            with self._canon._open() as db:
                for row in rows:
                    self._keep(db, row)
            if rows:
                newest = max([newest, *(r["updated"] for r in rows)])
            if not page:
                return newest

    @staticmethod
    def _back(since):
        if not since:
            return None
        return (datetime.fromisoformat(since) - timedelta(seconds=MARGIN)).isoformat(" ", "minutes")

    def _keep(self, db, row):
        kept = screened(row)
        old = db.execute("SELECT title, passage, vector FROM ticket WHERE key = ?", (row["key"],)).fetchone()
        if kept is None:  # not allowed (any more): nothing of it stays
            db.execute("DELETE FROM ticket WHERE key = ?", (row["key"],))
            self._vectors.pop(row["key"], None)
            return
        title, passage = kept
        vector = (
            old[2] if old and old[:2] == (title, passage) else None
        )  # an edit that changed no word is not measured again
        db.execute(
            "INSERT OR REPLACE INTO ticket VALUES (?, ?, ?, ?, ?, ?, ?)",
            (row["key"], title, row["status"][:40], row["due"], row["updated"][:10], passage, vector),
        )
        if vector is None:
            self._vectors.pop(row["key"], None)

    def _forget(self):
        keys, page = set(), None
        while True:
            rows, page = self._list(None, page, True)
            keys.update(r["key"] for r in rows)
            if not page:
                break
        self._withheld = (
            not keys
        )  # an empty list may be a glitch or a right taken away: nothing is lost, nothing is shown
        if not keys:
            return
        with self._canon._open() as db:
            for (key,) in db.execute("SELECT key FROM ticket").fetchall():
                if key not in keys:
                    db.execute("DELETE FROM ticket WHERE key = ?", (key,))
                    self._vectors.pop(key, None)

    def _measure(self):
        canon = self._canon
        with canon._open() as db:
            version = getattr(canon._embed_page, "version", "")
            if canon._about(db, "jira_model") != version:  # another model measures differently
                db.execute("UPDATE ticket SET vector = NULL")
                canon._about(db, "jira_model", version)
                self._vectors = {}
            left = [k for (k,) in db.execute("SELECT key FROM ticket WHERE vector IS NULL ORDER BY key")]
        for key in left:
            while canon._asking:  # a question comes first
                time.sleep(0.05)
            with canon._open() as db:
                row = db.execute("SELECT title, passage FROM ticket WHERE key = ?", (key,)).fetchone()
            if row is None:
                continue
            try:
                vector = small(canon._embed_page("\n".join(x for x in row if x), False))
            except graph_index.Unserved:  # the model is silent: the next round tries again
                return
            with canon._open() as db:
                if db.execute(
                    "UPDATE ticket SET vector = ? WHERE key = ? AND (title, passage) = (?, ?)", (vector, key, *row)
                ).rowcount:
                    self._vectors[key] = _known(vector[:SHORT])

    def counts(self):
        with self._canon._open() as db:
            one = lambda what: db.execute(f"SELECT count(*) FROM ticket {what}").fetchone()[0]  # noqa: E731
            return {"tickets": one(""), "unmeasured": one("WHERE vector IS NULL")}

    # ------------------------------------------------------------------------------------------------ asking

    def ask(self, question):
        """-> up to BEST tickets whose title and passage are close to the question in meaning, the closest first, each
        {key, title, status, due, updated, passage, score}. A ticket must be at least FLOOR close, and must hold every name,
        number and "not" the question has; below that nothing is returned. A silent model or a held-back file gives []."""
        if self._withheld:
            return []
        canon = self._canon
        canon._asking += 1
        try:
            asked = _known(small(canon._embed(question, True)))
            quick = _known(asked[0][:SHORT])
            first = heapq.nlargest(CANDIDATES, ((_close(quick, v), k) for k, v in list(self._vectors.items())))
            if not first:
                return []
            marks = ",".join("?" for _ in first)
            with canon._open() as db:
                rows = db.execute(
                    f"SELECT key, title, status, due, updated, passage, vector FROM ticket WHERE vector IS NOT NULL AND key IN ({marks})",
                    [k for _, k in first],
                ).fetchall()
            found = sorted(((_close(asked, _known(r[6])), r) for r in rows), key=lambda x: (-x[0], x[1][0]))
            out = []
            for score, (key, title, status, due, updated, passage, _) in found:
                if score < FLOOR or not drive_text.holds_named(f"{title}\n{passage}", question):
                    continue
                out.append(
                    {
                        "key": key,
                        "title": title,
                        "status": status,
                        "due": due,
                        "updated": updated,
                        "passage": passage,
                        "score": score,
                    }
                )
            return out[:BEST]
        except Exception:  # noqa: BLE001  silent: the words answer alone
            return []
        finally:
            canon._asking -= 1


def attach(canon, lister):
    """Give the page search its ticket index, which the same thread then reads. -> the index, or None without a lister."""
    if canon is None or lister is None:
        return None
    try:
        canon.jira = JiraIndex(canon, lister)
    except sqlite3.Error:  # no room or no right to write: the words alone answer
        return None
    canon.jira.start()
    return canon.jira
