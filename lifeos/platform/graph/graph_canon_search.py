"""The current LIFE OS, jobs and career, and Bytalos pages in Notion, searched by words and by meaning.

The pages are everything below a few approved root pages, by mark, so a new page comes in by itself and nothing is guessed
from a title. What is cut from them is kept in one file in the service's own state folder and is never in a log. A thread
of the service reads what changed and measures it, never while a question waits; a question only reads the file."""

import collections
import concurrent.futures
import contextlib
import hashlib
import heapq
import itertools
import json
import math
import os
import re
import sqlite3
import textwrap
import threading
import time

from lifeos.platform import memory_honcho, secret_mask, source_lookup
from lifeos.platform.graph import graph_connected, graph_index
from lifeos.platform.graph.graph_workspace_exclude import TGP
from lifeos.platform.notion import notion_pages
from lifeos.platform.notion.notion_adapter import Client, NotionError

# The approved root pages: the start of a sha256 of each id, as this repository is public. In this order: product and
# development, infrastructure, assistant configuration, goals, the Bytalos plan, the application protocol, career; then what
# hangs beside career: resume and portfolio, the content calendar, three brand strategies, and the table of
# career evidence; and the doctrine every assistant follows (without the one rule named in _KEPT_BACK). The page above them
# is no root: health, money, tokens and client notes hang there too, and
# the pages on how Jim writes hold family stories and words of clients. Nor is the brand
# page: courses, saved libraries and design files of others hang there.
# Below those, added Dec 2026: single safe pages from beside and below the roots, never a branch that holds anything
# doubtful: brand and design, how posts are written, Bytalos design, and two operations notes.
ROOTS = (
    "ea9c199fb5ea9986",
    "4edeae72df22ed16",
    "85f249811c8c4674",
    "e0a36c81376e94a0",
    "04fbc9a7ab285e73",
    "156e4fdc50757848",
    "3653666ff1f2b770",
    "9118c9d06bc56522",
    "9e80939c0ff6793a",
    "ecbb58a41982115a",
    "6464953a8c12f1e4",
    "c2a13090e34a33ba",
    "f860db6bc6b164dd",
    "cd11904c7accec47",
    "faa255759f770994",
    "238ae5409423b8dc",
    "d6432003da5ac948",
    "717469d2a57ea8dd",
    "0c5c5732f48677cf",
    "b965ccd72c3f93d7",
    "63bc1a099b4f485a",
    "b12a91f11fec8be7",
    "18e9afbfb07c0433",
    "ac8d875d865cace2",
    "98e7bcf2adfa1a8b",
    "8ea58d35ad6a15bc",
    "e3ecef07c8075788",
    "33bc24a024031935",
    "e47a68f7c7135c61",
    "e46fc288b0a7ea9a",
    "49302b980ec9bb60",
    "639785c874bb0699",
    "25f1c76bebdfdfe3",
    "a08fadc67bc0d59b",
    "e261bc6fb7483834",
    "8ba741346d8bdc1a",
    "3627cef02b0e4c53",
)
BRANCHES = 14  # that many of them, the first, are whole branches; the rest are single pages
# A table of job adverts. The listing leaves out most of its older rows; they are counted and not read.
ADVERTS = ("33d643ff4fa4edb4",)
# The head of a table of test questions with their answers: such a page would answer the test with itself.
_TEST = re.compile(r"(?:^|\| *)questions?\b.*\| *(?:right|correct|expected) answers?\b", re.I)
# One rule of the doctrine is for three assistants only, and an answer here goes to every one of them.
_KEPT_BACK = re.compile(r"^\W*SAT-P15\b|\bSAT-P15 the well test\b|\bis the well clean\b", re.I)
# Money papers of an earlier job hang below career.
_MONEY = re.compile(r"\bpay ?(?:stub|slip|check)s?\b|\bw-?2(?:.?s)?\b|\bunemployment\b|\btax (?:return|form)s?\b", re.I)
# A title only. "Old" and "previous" count where a title or its last part begins, so "How old may a copy be" stays; what
# happens "when a page is replaced" is a current rule.
_WAS = r"superseded|retired|deprecated|archived|obsolete|outdated|replaced"
_OLD = re.compile(
    r"\b(?:history|historical|change ?log)\b"
    rf"|^(?!\W*(?:how|when|if|who|where|what happens|what to do) ).*\b(?:{_WAS})\b"
    r"|(?:^|[(\[:\u2013\u2014]|\s-\s)[\W\d]*(?:(?:the|our|all) )?"
    rf"(?:(?:old|previous|former|{_WAS})\b|archives?\W*$)",
    re.I,
)
# It may also begin or end with "Archive" or call its pages old, unless it asks or explains something.
_OLD_PAGE = re.compile(
    r"^(?!\W*(?:how|when|if|who|where|why|what)\b)(?:"
    r"\W*(?:(?:the|our|all) )?archives?\b(?! (?:(?:rule|policy|process|procedure)s?|an?|the|this|your)\b)|.*\barchives?\W*(?:(?:19|20)\d\d\W*)?$)"
    r"|\bold (?:page|version|cop(?:y|ie)|note|draft|doc|document|file|plan|stuff)s?\b",
    re.I,
)


def _old(title):
    return bool(_OLD.search(title) or _OLD_PAGE.search(title))


# A page about a test, a baseline or a measuring run, or about the graph store's own model, data or keys, is about how
# LIFE OS is checked, not an answer to a question: it is never a source, nor is what hangs below it. A general rule by its
# title's words, so no private title is in this public repository.
_CHECKS = re.compile(
    r"\b(?:tests?|testing|baselines?|benchmarks?|test runs?|dry runs?)\b"
    r"|\b(?:auradb|neo4j|graph store)\b.{0,60}\b(?:models?|data|schema|keys?|records?)\b",
    re.I,
)


def left_out(title):
    """True for a page that never counts as a source: old, archived or retired, or a test, baseline or graph-model page."""
    return _old(title) or bool(_CHECKS.search(title))


_NOT_TEXT = ("code", "child_page", "child_database")
SIZE, BEST, PER_PAGE, CANDIDATES = 600, 10, 3, 200
SHORT = 192  # the first numbers of a vector say most (the model is made so): they pick what is compared whole
POLL_SECONDS, LIST_SECONDS = 300, 3600  # what changed lately; every page, which also shows what moved or is gone
RULES = "4"  # raise it when what is left out changes: every page is read again, what is cut alike keeps its measure
# Below one of the first two nothing fits well, and the answer says so; it never takes a passage away. What is as close as
# SURE fits, whatever its words. Measured with nomic-embed-text over this repository's public rule files: the best passage
# for a related made-up question scored 0.65 to 0.76, for an unrelated one 0.43 to 0.60; over the real pages an unrelated
# one that names something of LIFE OS scored up to 0.75, and its best passage held less than half of what it says.
CLOSE, SAID, SURE = 0.63, 0.5, 0.75
TOP = 10  # how much more the first places of a ranking count than the later ones when the two are put together
MORE = 3  # how many further passages the page that ranks first may bring
# When a page clearly fits, the whole section of its best passage is given, with RELATED more sections of that page that fit
# too, each at most SECTION_MAX characters (LOS8-41 part C: single lines lost the rest of what a section says).
SECTION_MAX, RELATED = 3000, 2

# How a passage stands to a decision, by the words the pages use for one. A review or proposal is no decision.
_WHO = r"(?:Jim|the owner|owner|you)"
_DECIDED = re.compile(
    rf"\b(?:approved|decided|rejected|chosen|dropped|withdrawn|confirmed|settled|accepted)(?: \w+)? by {_WHO}\b"
    rf"|\b{_WHO}(?: \w+)? (?:chose|decided|approved|rejected|dropped|picked|confirmed|accepted|agreed)\b"
    r"|\b(?:Jim|Owner)(?:.s)? (?:answers?|decisions?|choice|approval)\b *[:(\u2014]|\(Jim, [A-Z][a-z]+ \d|\| Jim, "
    r"|^(?:Approved|Answered|Decided|Outcome|Decision|Verdict|Rejected|Applied)\b[^|\n]{0,30}:"
    r"|\b(?:is|are|was|were) (?:now )?(?:approved|rejected|withdrawn|signed off)\b"
    r"|\bbefore Jim approves|\bwaits? for (?:his|Jim.s) (?:yes|approval)|\b\d+ applied\b|\blost to\b",
    re.I | re.M,
)
_DECISIONS = re.compile(  # the title of a section that holds them
    r"\b(?:current|owner|Jim.s|approved|confirmed|product|earlier|later)\b[^|]{0,30}\bdecisions?\b"
    r"|\bdecisions?\b[^|]{0,30}\b(?:confirmed|approved|Jim|owner)\b"
    r"|^\W*(?:[\dA-Z]{1,2}\. )?(?:decisions?|decided|applied|approved)\b",
    re.I,
)
_UNDECIDED = re.compile(r"open decision|decision (?:open|requested|needed)|still requiring", re.I)
_REVIEW = re.compile(
    r"for Jim.s (?:review|decision|approval|choice)|(?:decision|question)s? for Jim\b|waiting for Jim|\bif Jim\b"
    r"|\brecommend(?:ed|ation|s)?\b|\bpropos(?:al|ed|es)\b|\bopen (?:question|decision|point)s?\b"
    r"|\bnot (?:yet )?approved\b|\bJim.s choice\b|\bone by one, for Jim",
    re.I,
)
_ASKS = re.compile(  # whether something was decided, is allowed or still holds
    r"\b(?:approv|decid|decision|agree|accept|reject|chos|choose|allow|settled|confirm|still|carried out|go ahead)"
    r"|^\W*(?:may|can|should|do|does|did|is|are|was|were|has|have)\b",
    re.I,
)
_IN_WORDS = " OR ".join("approved decided decision rejected chose dropped withdrawn confirmed accepted settled".split())
_PAST = re.compile(r"^\W*superseded (?:by|on) \w", re.I)
# "This replaces "x"", and the note above a rule that has gone: ""x" below lost to the decision of Dec 25"
_REPLACES = re.compile(
    r"\b(?:replac|supersed|overrid)(?:es?|ing)\b([^\n]{0,200})|^([^\n]{0,300})\blost to\b", re.I | re.M
)
_NAMES = re.compile(r'["\u201c]([^"\u201c\u201d]{8,}?)["\u201d]|\b(\d{1,2}:\d\d [AP]M)\b')
_DAY = re.compile(
    r"^\W*((?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]* \d{1,2}, \d{4}(?:, \d{1,2}:\d\d [AP]M)?)"
)


def _stands(title, heading, text):
    """ "decision", "review" (a proposal or a question still open) or "": a guess by its words. It only picks which passages
    stand side by side; it never goes out, because words cannot tell for sure what was decided."""
    if not _UNDECIDED.search(heading) and (_DECIDED.search(f"{heading}\n{text}") or _DECISIONS.search(heading)):
        return "decision"
    return "review" if _REVIEW.search(f"{title} {heading} {text}") else ""


def _when(day):
    """A day as the pages write it, "Dec 22, 2026, 12:50 PM", as something to compare."""
    date, _, clock = day.partition(", ")[2].partition(", ")
    month, number = day.split(", ")[0].split(" ")
    hour, minute = map(int, clock[:-3].split(":")) if clock else (0, 0)
    months = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
    return int(date), months.index(month[:3]), int(number), hour % 12 + 12 * clock.endswith("PM"), minute


def _replaces(new, old):
    """Whether a passage says that it replaces another of its page and names it: by some of its words or by its time. One
    that only quotes those words itself is not meant."""

    def says(q):
        return len(q.split()) > 2 and re.search(rf'(?<!["\u201c]){re.escape(q.strip(" ."))}', old, re.I)

    new_day, old_day = _DAY.match(new), _DAY.match(old)
    for match in _REPLACES.finditer(new):
        if re.search(r"\b(?:not|never|without)\b(?:\s+\w+){0,2}\s*$", new[: match.start()], re.I):
            continue
        passage = match.group(0)
        if re.match(r"\breplac(?:e|es|ing)\b", passage, re.I):
            passage = re.split(r"\bwith\b", passage, maxsplit=1, flags=re.I)[0]
        for quoted, at in _NAMES.findall(passage):
            if quoted and says(quoted):
                return True
            if at:
                if bool(new_day) != bool(old_day):
                    continue
                if new_day and _when(new_day[1])[:3] != _when(old_day[1])[:3]:
                    continue
                if re.search(rf"(?<!\d){re.escape(at)}(?!\d)", old[:30], re.I):
                    return True
    return False


def mark(ident):
    return hashlib.sha256(ident.replace("-", "").encode()).hexdigest()[:16]


def _open(block):
    """What a block shows: its lines, each table by itself and whole, each value with its column's title. A nested block has lost its type: from a short line on that is a title and says old, with more
    below it, the rest is left out."""
    lines, out = block["lines"], []
    table = {n: at for at, (first, end) in enumerate(block.get("tables") or (), 1) for n in range(first, end)}
    title = lambda n, x: n not in table and len(x) <= 80 and x.rstrip()[-1:] != "." and _old(x)
    end = next((n for n, x in enumerate(lines[:-1]) if title(n, x)), len(lines))
    first = str(block["type"]).startswith("heading_")  # its own title is not part of what it shows
    for at, run in itertools.groupby(range(first, end), lambda n: table.get(n, " | " in lines[n] and "row")):
        if at is False:
            out += [x for n in run for x in lines[n].split("\n")]
            continue
        out += secret_mask.table([lines[n].split(" | ") for n in run])
    return out


def passages(page):
    """The page in pieces of at most SIZE characters with their heading, a table row by itself. A section or toggle whose
    own title says it is old is left out with all below it, and every secret value is hidden, before anything is cut. A page
    with a table of test questions and their answers gives nothing."""
    if any(_TEST.search(line) for block in page["top"] for line in block["lines"] if " | " in line):
        return []
    out, heading, body, old = [], "", [], None

    def flush():
        lines = secret_mask.text("\n".join([heading, *body])).split("\n")
        top = lines[0][:120]
        room, piece = SIZE - len(top) - 1, ""
        for line in lines[1:]:
            row = " | " in line
            for part in textwrap.wrap(line, room):
                if piece and (row or len(piece) + len(part) >= room):
                    out.append((top, piece))
                    piece = ""
                piece = f"{piece}\n{part}" if piece else part
                if row:
                    out.append((top, piece))
                    piece = ""
        if piece:
            out.append((top, piece))
        body.clear()

    for block in page["top"]:
        kind, lines = block["type"], block["lines"]
        if kind in _NOT_TEXT or not lines:
            continue
        if str(kind).startswith("heading_"):
            flush()
            level, heading = int(kind[-1]), " ".join(lines[0].split())
            if old is None or level <= old:
                old = level if _old(heading) else None
        if old is None:
            body += [x for x in _open(block) if not x.startswith(("[child_", "```"))]
    flush()
    return [(top, text) for top, text in out if not TGP.search(f"{top} {text}")]


_TABLES = """
CREATE TABLE IF NOT EXISTS about (name TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS node (id TEXT PRIMARY KEY, kind TEXT, parent TEXT, out INTEGER, edited TEXT);
CREATE TABLE IF NOT EXISTS page (id TEXT PRIMARY KEY, edited TEXT, final INTEGER);
CREATE TABLE IF NOT EXISTS passage (id INTEGER PRIMARY KEY, page TEXT, vector BLOB);
CREATE INDEX IF NOT EXISTS passage_page ON passage (page);
CREATE VIRTUAL TABLE IF NOT EXISTS words USING fts5 (title, heading, text, tokenize = 'porter unicode61');
"""
_PATHS = {"page_id": "pages", "data_source_id": "data_sources", "database_id": "databases", "block_id": "blocks"}


def small(vector):
    """A vector as one byte per number, 128 being zero."""
    most = max(map(abs, vector)) or 1.0
    return bytes(round(x * 127 / most) + 128 for x in vector)


def _known(vector):
    """(the bytes, their sum, their length as a vector): what a comparison needs."""
    total = sum(vector)
    return vector, total, math.sqrt(math.sumprod(vector, vector) - 256 * total + 16384 * len(vector)) or 1.0


def _close(a, b):
    return (math.sumprod(a[0], b[0]) - 128 * (a[1] + b[1]) + 16384 * len(a[0])) / (a[2] * b[2])


def _shown(props):
    """The filled fields of a table row in one line: "Status: Applied | Company: ..."."""
    row = source_lookup._row({"properties": props})
    found = ((k.split(":")[1] if k.startswith("date:") else k, v) for k, v in row.items() if v)
    return " | ".join(f"{k}: {', '.join(map(str, v)) if isinstance(v, list) else v}" for k, v in found)


def _node(item, kind):
    """(kind, parent, whether its title leaves it out, edited) of a page, data source, database or block as Notion gives
    it. The title, which the link holds too, is not kept: most of what the login can see is outside the approved roots."""
    parent = (item.get("database_parent") if kind == "data_source_id" else item.get("parent")) or {}
    above = parent.get(parent.get("type"))
    above = f"{parent['type']}:{above.replace('-', '')}" if isinstance(above, str) else str(parent.get("type") or "")
    if kind == "page_id":
        rich = next((p["title"] for p in (item.get("properties") or {}).values() if "title" in p), [])
    elif kind == "block_id":
        name = str(item.get("type"))
        rich = (item.get(name) or {}).get("rich_text") if name == "toggle" or name.startswith("heading_") else []
    else:
        rich = item.get("title")
    title = source_lookup._plain(rich) if isinstance(rich, list) else ""
    out = left_out(title) or bool(TGP.search(title) or _MONEY.search(title))
    return kind, above, int(out), item.get("last_edited_time")


class CanonSearch:
    def __init__(self, client, path, embed=None):
        self._client, self._path = client, path
        self._embed = embed or graph_connected.Embedder(timeout=5)  # for a question: it has eight seconds in all
        self._embed_page = embed or graph_connected.Embedder(timeout=30)
        self._vectors = {}  # passage id -> short vector, sum and norm; whole vectors stay in SQLite
        self._asking, self._busy, self._stop = 0, threading.Lock(), threading.Event()
        self._changing = threading.Lock()  # what is held here and what the file holds change together
        self._listed, self.failed, self.whole, self.gave_up = None, 0, False, False
        self.not_shown = 0
        try:
            self._load()
        except (sqlite3.DatabaseError, ValueError, TypeError):  # damaged: it holds nothing that Notion does not have
            self._clear()
            self._load()

    def _clear(self):
        for end in ("", "-wal", "-shm"):
            with contextlib.suppress(FileNotFoundError):
                os.remove(self._path + end)

    def _load(self):
        os.close(os.open(self._path, os.O_CREAT | os.O_RDWR, 0o600))
        with self._open() as db:
            if db.execute("PRAGMA quick_check(1)").fetchone()[0] != "ok":
                raise sqlite3.DatabaseError("damaged")
            db.executescript(_TABLES)
            if self._about(db, "rules") != RULES:
                db.execute("DROP TABLE node")
                db.executescript(_TABLES)
                db.execute("DELETE FROM page")  # a passage is given only when its page is in here
                db.execute("DELETE FROM about WHERE name != 'model'")
                self._about(db, "rules", RULES)
            tests = db.execute(  # held since before this rule; the page counts as read, so it stays out until it is edited
                "SELECT p.page, w.text FROM passage p JOIN words w ON w.rowid = p.id WHERE w.text LIKE '%question%answer%'"
            )
            for page in {page for page, text in tests if _TEST.search(text)}:
                db.execute("DELETE FROM words WHERE rowid IN (SELECT id FROM passage WHERE page = ?)", (page,))
                db.execute("DELETE FROM passage WHERE page = ?", (page,))
            # and so for the one rule kept back: its passages may be held since a release without this rule
            held = db.execute(
                "SELECT rowid, heading || char(10) || text FROM words WHERE heading || text LIKE '%well%' OR heading LIKE '%SAT-P15%'"
            )
            for ident in [ident for ident, text in held if _KEPT_BACK.search(text)]:
                db.execute("DELETE FROM words WHERE rowid = ?", (ident,))
                db.execute("DELETE FROM passage WHERE id = ?", (ident,))
            if (
                self._about(db, "below") != "1"
            ):  # nobody wrote down yet what hangs below the pages: each is read once more
                rows = db.execute("SELECT id, parent FROM node").fetchall()
                adverts = {i for i, above in rows if mark(above.partition(":")[2]) in ADVERTS}
                again = [(i,) for (i,) in db.execute("SELECT id FROM page") if i not in adverts]
                db.executemany("UPDATE page SET final = 0 WHERE id = ?", again)
                self._about(db, "below", "1")
            if self._about(db, "tables") != "1":  # rows and tables were left out before: each page is read once more
                db.execute("UPDATE page SET final = 0")
                self._about(db, "tables", "1")
                self._about(db, "whole", "0")  # not complete before each page was read again
            self.whole = self._about(db, "whole") == "1"
            self._vectors = {}
            for ident, _, vector in db.execute(
                "SELECT id, page, vector FROM passage WHERE vector IS NOT NULL ORDER BY id"
            ):
                self._vectors[ident] = _known(vector[:SHORT])

    @contextlib.contextmanager
    def _open(self):
        """One connection for one piece of work: all of it is written, or nothing."""
        db = sqlite3.connect(self._path, timeout=5)
        try:
            db.execute("PRAGMA journal_mode = WAL")
            with db:
                yield db
        finally:
            db.close()

    @staticmethod
    def _about(db, name, value=None):
        if value is not None:
            db.execute("INSERT OR REPLACE INTO about VALUES (?, ?)", (name, value))
        return next(iter(db.execute("SELECT value FROM about WHERE name = ?", (name,))), (None,))[0]

    # ------------------------------------------------------------------------------------------------ loading

    def start(self):
        threading.Thread(target=self._run, name="canon-pages", daemon=True).start()

    def _run(self):
        while not self._stop.is_set():
            try:
                self.refresh()
            except sqlite3.OperationalError:  # busy or no room: what is held stays, and the next round tries again
                pass
            except (sqlite3.DatabaseError, UnicodeDecodeError):  # damaged while it was in use
                with contextlib.suppress(Exception), self._changing:
                    self._clear()
                    self._listed = None
                    self._load()
            except Exception:  # noqa: BLE001  silent: what is held stays, and the next round tries again
                pass
            self._stop.wait(POLL_SECONDS)

    def refresh(self):
        """Read and measure what changed since the last round; the first round reads everything."""
        with self._busy:
            was = self.whole  # a page found now makes `whole` false at once; the hourly full round is not waited for
            full = self._listed is None or time.monotonic() - self._listed > LIST_SECONDS
            listed = self._list(full)
            with concurrent.futures.ThreadPoolExecutor(
                1
            ) as beside:  # reading waits for Notion, measuring for the model
                reading = beside.submit(self._read_changed, listed if full else None)
                while not reading.done():
                    # one silent answer of the model ends this try, not the round: the pages are still read
                    with contextlib.suppress(graph_index.Unserved, sqlite3.OperationalError):
                        self._measure()
                    concurrent.futures.wait([reading], 1)
                reading.result()
            self._measure()
            # "complete" only when every page known, every approved branch included, has been read: one that could not be
            # read, or a branch not yet listed or read, keeps the answer saying that pages are still loading
            if (full or was) and self.failed == 0 and self._roots_read():
                with self._open() as db:
                    self._about(db, "whole", "1")
                self.whole = True
            else:
                self._unfinished()
            self.gave_up = self.failed > 0  # a round that ended with a page it could not read says so
            self._listed = time.monotonic() if full else self._listed

    def _roots_read(self):
        """True when every approved branch is known and every known root page is read; a table is known when its rows were
        asked for. A single page that a full round of Notion did not show is not loading: it is counted, not waited for."""
        with self._open() as db:
            nodes = {mark(i): kind for i, kind in db.execute("SELECT id, kind FROM node")}
            read = {mark(i) for (i,) in db.execute("SELECT id FROM page")}
        self.not_shown = sum(r not in nodes for r in ROOTS)
        return all(r in nodes for r in ROOTS[:BRANCHES]) and all(r in read for r in ROOTS if nodes.get(r) == "page_id")

    def _unfinished(self):
        """Pages are known that are not read: the answer says so until they are."""
        self.whole = False
        with self._open() as db:
            self._about(db, "whole", "0")

    def _list(self, full):
        """Keep where every page hangs and when it was edited, the newest first. -> the ids seen."""
        with self._open() as db:
            since = None if full else self._about(db, "since")
        newest, seen = since or "", set()
        for kind, value in (("data_source_id", "data_source"), ("page_id", "page")):
            body = {"filter": {"property": "object", "value": value}, "page_size": 100}
            body["sort"] = {"timestamp": "last_edited_time", "direction": "descending"}
            fetch = lambda cursor, body=body: self._client.call(
                "POST", "/search", {**body, **({"start_cursor": cursor} if cursor else {})}
            )
            for page in notion_pages.pages(fetch, LookupError, "incomplete"):
                rows = {i["id"].replace("-", ""): _node(i, kind) for i in page["results"] if i.get("last_edited_time")}
                with self._open() as db:
                    self._put(db, rows)
                seen.update(rows)
                edits = [n[3] for n in rows.values()]
                newest = max([newest, *edits])
                if since and edits and min(edits) < since:  # Notion gives the minute, so that minute is seen twice
                    break
        with self._open() as db:
            self._about(db, "since", newest)
        return seen

    def _get(self, db, ident, kind):
        """One node: held, or asked of Notion once. None when it is gone or the login cannot read it."""
        held = db.execute("SELECT kind, parent, out, edited FROM node WHERE id = ?", (ident,)).fetchone()
        if held:
            return held
        node = self._asked(ident, kind)
        if node:
            db.execute("INSERT INTO node VALUES (?, ?, ?, ?, ?)", (ident, *node))
            db.commit()  # Notion may be asked again before this work ends: the file is not kept locked for that long
        return node

    def _asked(self, ident, kind):
        try:
            item = self._client.call("GET", f"/{_PATHS[kind]}/{ident}")
        except NotionError as error:
            if str(error) != "NOTION_HTTP_404":
                raise
            return None
        if item.get("archived") or item.get("in_trash"):
            return None
        return _node(item, kind)

    def _order(self, db, ident, kind="page_id"):
        """Which approved root a page hangs under, or None."""
        order = self._place(db, ident, kind)
        return order if isinstance(order, int) else None

    def _place(self, db, ident, kind="page_id"):
        """Which approved root a page hangs under, or why it is left out: "gone", "title" (one on its way says old, TGP or
        pay), "outside" every root, or "broken": a step above it cannot be read. That step is not kept, so the next round asks
        for it again."""
        first = ident
        for _ in range(40):
            node = self._get(db, ident, kind)
            if node is None:
                return "gone" if ident == first else "broken"
            if node[2]:
                return "title"
            if mark(ident) in ROOTS:
                return ROOTS.index(mark(ident))
            kind, _, ident = node[1].partition(":")
            if kind not in _PATHS:
                return "outside" if kind == "workspace" else "broken"
        return "broken"

    def _rows_below(self, table):
        """The pages that are the rows of a table, some at a time, as {id: node}."""
        body = {"page_size": 100}
        for page in notion_pages.query(self._client, table, body, LookupError, incomplete="incomplete"):
            yield {i["id"].replace("-", ""): _node(i, "page_id") for i in page["results"]}

    def _unlisted(self, listed):
        """Notion's listing misses pages, tables and rows. What is known of them is asked for by its id, and every table below
        a root for its rows; what cannot be asked now stays as it is known. -> how many adverts are left out"""
        with self._open() as db:
            known = dict(db.execute("SELECT id, kind FROM node"))
        for ident, kind in known.items():
            if ident in listed:
                continue
            try:  # a block or database is asked for when something hangs below it
                node = self._asked(ident, kind) if kind in ("page_id", "data_source_id") else None
            except Exception:  # noqa: BLE001
                self.failed += 1
                continue
            with self._open() as db:
                db.execute("DELETE FROM node WHERE id = ?", (ident,))
                self._put(db, {ident: node} if node else {})
        adverts = 0
        for table in [i for i, kind in known.items() if kind == "data_source_id"]:
            try:
                with self._open() as db:
                    if self._order(db, table, "data_source_id") is None:
                        continue
                for rows in self._rows_below(table):
                    with self._open() as db:
                        new = {i: n for i, n in rows.items() if i not in known}
                        if mark(table) in ADVERTS:
                            adverts += len(new)
                        else:
                            self._put(db, new)
            except Exception:  # noqa: BLE001
                self.failed += 1
        return adverts

    @staticmethod
    def _put(db, nodes):
        db.executemany("INSERT OR REPLACE INTO node VALUES (?, ?, ?, ?, ?)", [(i, *n) for i, n in nodes.items()])

    def _read_changed(self, listed):
        """Read every page that is new or edited, and drop what is gone, moved out or old. `listed`: every id Notion has."""
        self.failed = 0
        adverts = self._unlisted(listed) if listed is not None else None
        with self._open() as db:
            held = dict(db.execute("SELECT id, edited FROM page WHERE final"))
            kept = [i for (i,) in db.execute("SELECT id FROM page UNION SELECT page FROM passage")]
            nodes = db.execute("SELECT id, edited FROM node WHERE kind = 'page_id'").fetchall()
            wanted = {ident: edited for ident, edited in nodes}
            wanted.update({ident: None for ident in kept if ident not in wanted})
        todo, inside, left = [], set(), collections.Counter()
        for ident, edited in wanted.items():
            try:
                with self._open() as db:
                    order = self._place(db, ident)
                    edited = edited or (self._get(db, ident, "page_id") or [None] * 4)[3]
            except Exception:  # noqa: BLE001  not known where it hangs: what is held of it stays
                self.failed += 1
                inside.add(ident)
                continue
            if isinstance(order, str):
                left[order] += 1
                continue
            inside.add(ident)
            if edited is None or held.get(ident) != edited:
                todo.append((order, edited or "", ident))
        with self._open() as db:
            before = json.loads(self._about(db, "left_out") or "{}").get("adverts", 0)
            left["adverts"] = before if adverts is None else adverts
            self._about(db, "left_out", json.dumps(left))
        for ident in set(kept) - inside:
            self._keep(ident, None, [], True)
        if any(held.get(ident) is None for *_, ident in todo):  # a page never read yet: not complete until it is
            self._unfinished()
        todo.sort(key=lambda t: t[1], reverse=True)
        todo.sort(key=lambda t: t[0])  # root by root, the newest page first
        done = {ident for *_, ident in todo}
        for _, _, ident in todo:  # it grows while it is read
            try:
                for child in self._read(ident):
                    if child not in wanted and child not in done:
                        done.add(child)
                        with self._open() as db:
                            if self._order(db, child) is not None:
                                todo.append((0, "", child))
                                self.whole = False  # a page below that was not known: not complete until it is read
            except Exception:  # noqa: BLE001  one page that cannot be read does not hide the others
                self.failed += 1

    def _read(self, ident):
        """-> the ids of the pages right below it."""
        now = time.time()
        try:
            got = source_lookup.notion_fetch(self._client)(ident)  # a reader of its own: it holds no earlier copy
        except source_lookup.LookupError_ as error:
            if error.reason != "unknown_source":
                raise
            self._keep(ident, None, [], True)
            return []
        with self._open() as db:
            in_table = self._get(db, ident, "page_id")[1].startswith("data_source_id:")
        row = _shown(self._client.call("GET", f"/pages/{ident}").get("properties") or {}) if in_table else ""
        cut = passages({**got, "top": [{"type": "paragraph", "lines": [row]}, *got["top"]]} if row else got)
        cut = [(heading, text) for heading, text in cut if not _KEPT_BACK.search(f"{heading}\n{text}")]
        below = self._below(got["text"].replace("-", ""))  # first: a page whose children are not known is read again
        # Notion gives the minute of an edit, so what was read within two minutes of it is read again
        final = now - got["modified"].timestamp() > 120
        self._keep(ident, got, cut, final)
        return below

    def _below(self, text):
        """The pages in a page, and the rows of a table in it that the listing missed, all written down."""
        below = re.findall(r"^\[child_page ([0-9a-f]{32})", text, re.M)
        with self._open() as db:
            for child in below:
                self._get(db, child, "page_id")
        for database in re.findall(r"^\[child_database ([0-9a-f]{32})", text, re.M):
            try:
                sources = self._client.call("GET", f"/databases/{database}").get("data_sources") or []
            except NotionError as error:
                if str(error) != "NOTION_HTTP_404":  # a view of a table elsewhere has none of its own
                    raise
                continue
            for table in (x["id"].replace("-", "") for x in sources):
                with self._open() as db:
                    if db.execute("SELECT 1 FROM node WHERE id = ?", (table,)).fetchone():
                        continue
                    if not self._get(db, table, "data_source_id") or mark(table) in ADVERTS:
                        continue
                for rows in self._rows_below(table):
                    with self._open() as db:
                        self._put(db, rows)
                    below += rows
        return below

    def _keep(self, ident, got, cut, final):
        """Put a page's passages in the place of what was held of it; an edit measures only what it changed."""
        with self._changing, self._open() as db:
            old = db.execute(
                "SELECT p.id, w.heading, w.text, p.vector FROM passage p JOIN words w ON w.rowid = p.id WHERE p.page = ?",
                (ident,),
            ).fetchall()
            vectors = {(heading, text): vector for _, heading, text, vector in old}
            db.executemany("DELETE FROM words WHERE rowid = ?", [(row[0],) for row in old])
            db.execute("DELETE FROM passage WHERE page = ?", (ident,))
            db.execute("DELETE FROM page WHERE id = ?", (ident,))
            for old_id, _, _, vector in old:
                self._vectors.pop(old_id, None)
            if got:
                edited = got["modified"].strftime("%Y-%m-%dT%H:%M:%S.000Z")
                db.execute("INSERT INTO page VALUES (?, ?, ?)", (ident, edited, int(final)))
                db.execute("UPDATE node SET edited = ? WHERE id = ?", (edited, ident))
                title = secret_mask.line(got["title"])
                for heading, text in dict.fromkeys(cut):
                    vector = vectors.get((heading, text))
                    at = db.execute("INSERT INTO passage (page, vector) VALUES (?, ?)", (ident, vector)).lastrowid
                    db.execute(
                        "INSERT INTO words (rowid, title, heading, text) VALUES (?, ?, ?, ?)",
                        (at, title, heading, text),
                    )
                    if vector is not None:
                        self._vectors[at] = _known(vector[:SHORT])

    def _measure(self):
        with self._open() as db:
            version = getattr(self._embed_page, "version", "")
            if self._about(db, "model") != version:  # another model measures differently
                db.execute("UPDATE passage SET vector = NULL")
                self._about(db, "model", version)
                self._vectors = {}
            left = [i for (i,) in db.execute("SELECT id FROM passage WHERE vector IS NULL ORDER BY id")]
        silent = 0
        for ident in left:
            while self._asking:  # a question comes first
                time.sleep(0.05)
            with self._open() as db:
                row = db.execute(
                    "SELECT p.page, w.title, w.heading, w.text FROM passage p JOIN words w ON w.rowid = p.id WHERE p.id = ?",
                    (ident,),
                ).fetchone()
            if row is None:  # its page was read again meanwhile
                continue
            try:
                vector = small(self._embed_page("\n".join(x for x in row[1:] if x), False))
            except graph_index.Unserved:  # a text it cannot measure waits for the next try and holds up no other
                silent += 1
                if silent == 3:  # the texts or the model? A model that does not answer this either ends the try
                    self._embed_page("Is the model there?", False)
                    silent = 0
                continue
            silent = 0
            with self._changing, self._open() as db:
                # a page read again meanwhile can have given this number to another text
                same = "SELECT 1 FROM words WHERE rowid = passage.id AND (title, heading, text) = (?, ?, ?)"
                keep = f"UPDATE passage SET vector = ? WHERE id = ? AND page = ? AND EXISTS ({same})"
                if db.execute(keep, (vector, ident, *row)).rowcount:
                    self._vectors[ident] = _known(vector[:SHORT])

    def counts(self):
        with self._open() as db:
            one = lambda what: db.execute(f"SELECT count(*) FROM {what}").fetchone()[0]
            return {
                "pages": one("page"),
                "passages": one("passage"),
                "unmeasured": one("passage WHERE vector IS NULL"),
                "failed": self.failed,
                "roots_not_shown": self.not_shown,
                "left_out": json.loads(self._about(db, "left_out") or "{}"),
            }

    # ------------------------------------------------------------------------------------------------ asking

    @staticmethod
    def _words(text):
        return [w for w in dict.fromkeys(re.findall(r"[a-z0-9]+", text.casefold())) if memory_honcho._words(w)]

    def _by_words(self, db, question):
        """[passage id], the best first, and the share of what the question says that the best of them holds. A rare word
        says more; one that is on no page says most."""
        words = self._words(question)
        if not words:
            return [], 0.0
        find = lambda match, more="": [
            i for (i,) in db.execute(f"SELECT rowid FROM words WHERE words MATCH ? {more}", (match,))
        ]
        ranked = find(" OR ".join(f'"{w}"' for w in words), f"ORDER BY bm25(words, 2, 2, 1) LIMIT {CANDIDATES}")
        every = db.execute("SELECT count(*) FROM passage").fetchone()[0]
        said, holds = dict.fromkeys(ranked, 0.0), 0.0
        for w in words:
            found = find(f'"{w}"')
            weight = math.log((every + 1) / (len(found) + 0.5))
            holds += weight
            for i in found:
                if i in said:
                    said[i] += weight
        return ranked, max(said.values(), default=0.0) / holds if holds > 0 else 0.0

    def _by_meaning(self, db, question):
        """[passage id], the best first, how close that is, and the question as measured; None when the model is silent."""
        try:
            asked = _known(small(self._embed(question, True)))
        except Exception:  # noqa: BLE001  silent: the words answer, marked uncertain
            return None, 0.0, None, {}
        quick = _known(asked[0][:SHORT])
        first = heapq.nlargest(
            2 * CANDIDATES,
            ((_close(quick, vector), ident) for ident, vector in list(self._vectors.items())),
        )
        full = (
            {
                ident: _known(vector)
                for ident, vector in db.execute(
                    f"SELECT id, vector FROM passage WHERE id IN ({','.join('?' for _ in first)}) AND vector IS NOT NULL",
                    [ident for _, ident in first],
                )
            }
            if first
            else {}
        )
        near = sorted(((_close(asked, full[i]), i) for _, i in first if i in full), reverse=True)
        return [i for _, i in near[:CANDIDATES]], near[0][0] if near else 0.0, asked, full

    def ask(self, question, note):
        """The router's provider: at most BEST passages, by the two rankings together, and PER_PAGE of one page.
        `note["canon"]` says what is missing: "loading" or "could_not_be_read"; `note["weak"]` that nothing fits well."""
        self._asking += 1
        try:
            with self._open() as db:
                return self._answer(db, question, note)
        except (sqlite3.Error, ValueError, TypeError):
            note["canon"] = "could_not_be_read"
            return {"facts": []}
        finally:
            self._asking -= 1

    @staticmethod
    def _merge(*ranked):
        """The rankings together, the best first: what stands at the top of one counts, also when the other misses it."""
        score = {}
        for one in ranked:
            for place, ident in enumerate(one):
                score[ident] = score.get(ident, 0.0) + 1 / (TOP + place)
        return sorted(score, key=lambda i: (-score[i], i))

    def _rows(self, db, where, values):
        """{passage id: (page, title, heading, text, edited)}. A page held from before a rule that now leaves it out (a test or
        baseline page) is never given: the next full round drops it from the file."""
        found = db.execute(
            "SELECT p.id, p.page, w.title, w.heading, w.text, g.edited FROM passage p JOIN words w ON w.rowid = p.id "
            f"JOIN page g ON g.id = p.page WHERE p.{where} IN ({','.join('?' * len(values))}) ORDER BY p.id",
            values,
        )
        return {ident: tuple(row) for ident, *row in found if not left_out(row[1])}

    def _elsewhere(self, db, question, title, near, close):
        """The decision on another page: it names the page it is about, so that title is looked for too."""
        words = " OR ".join(f'"{w}"' for w in self._words(f"{question} {title}"))
        find = "SELECT rowid FROM words WHERE words MATCH ? ORDER BY bm25(words, 2, 2, 1) LIMIT 100"
        worded = [i for (i,) in db.execute(find, (f"({words}) AND ({_IN_WORDS})",))] if words else []
        rows = self._rows(db, "id", list({*near, *worded}))
        anchor = next((i for i in near if i in rows and rows[i][1] == title), None)
        if anchor is None:
            return {}

        def family(page):  # by what is held: a question asks Notion nothing and writes nothing
            found = {page}
            for _ in range(40):
                node = db.execute("SELECT parent FROM node WHERE id = ?", (page,)).fetchone()
                kind, _, parent = node[0].partition(":") if node else ("", "", "")
                if kind != "page_id" or mark(parent) in ROOTS:
                    break
                found.add(parent)
                page = parent
            return found

        anchor_page, relatives = rows[anchor][0], family(rows[anchor][0])
        good = {  # how close it is costs least to ask, so that comes first
            i
            for i, row in rows.items()
            if row[1] != title
            and (row[0] in relatives or anchor_page in family(row[0]) or relatives.intersection(family(row[0])))
            and close(i) >= CLOSE
            and _stands(*row[1:4]) == "decision"
        }
        best = self._merge([i for i in near if i in good], [i for i in worded if i in good])[:1]
        return {i: rows[i] for i in best}

    def _fields(self, db, question):
        """The table row whose own title is asked about, when the question names one of its columns ("What is the status of
        the Kite plan?"): its fields in one passage. Its page speaks of the subject everywhere, so by rank this one line
        is easily lost behind the page's text."""
        words = self._words(question)
        if not words:
            return None
        find = "SELECT rowid FROM words WHERE words MATCH ?"
        count = {w: len(db.execute(find, (f'"{w}"',)).fetchall()) for w in words}
        titled = {w: {i for (i,) in db.execute(find, (f'title : "{w}"',))} for w in words}
        every = db.execute("SELECT count(*) FROM passage").fetchone()[0]
        weight = {w: math.log((every + 1) / (n + 0.5)) for w, n in count.items()}
        rows = db.execute(
            "SELECT p.id, w.title, w.text FROM words w JOIN passage p ON p.id = w.rowid JOIN node n ON n.id = p.page "
            "WHERE words MATCH ? AND w.heading = '' AND w.text LIKE '%: % | %: %' AND n.parent LIKE 'data_source_id:%'",
            ("title : (" + " OR ".join(f'"{w}"' for w in words) + ")",),
        )
        best = None
        for ident, title, text in rows:
            labels = {w for part in text.split(" | ") if ": " in part for w in self._words(part.split(": ")[0])}
            asked = {w for w in words if w in labels}
            about = [w for w in words if w not in asked]
            whole = sum(weight[w] for w in about)
            if not asked or whole <= 0:
                continue
            share = sum(weight[w] for w in about if ident in titled[w]) / whole
            if share >= SAID and (best is None or (share, len(asked), -len(title)) > best[0]):
                best = ((share, len(asked), -len(title)), ident)
        return best and best[1]

    def _complete(self, db, question, shown, rows, near, close):
        """`shown` with what its best pages say beside it: where they stand, the decision a review waited for, and more of
        the first page. It takes the place of the last ones, never of a decision that was asked for."""
        first = rows[shown[0]][0]
        best = list(dict.fromkeys(rows[i][0] for i in shown))[:2]
        # under no title, or under one for decisions, a passage speaks for the page and not for one line of it
        whole = lambda i: not rows[i][2] or _DECISIONS.search(rows[i][2])
        stands = {i: _stands(*rows[i][1:4]) for i in shown}
        add, asks = {}, bool(_ASKS.search(question))  # passage id -> the place it takes
        if asks or any(stands[i] == "review" for i in shown[:3]):
            for page in best:
                own = sorted((i for i, row in rows.items() if row[0] == page), key=close, reverse=True)
                said = next((i for i in own if whole(i) and _stands(*rows[i][1:4]) == "decision"), None)
                if said is not None and said not in shown:
                    add[said] = 1 + next(n for n, i in enumerate(shown) if rows[i][0] == page)
            for ident, row in self._elsewhere(db, question, rows[shown[0]][1], near, close).items():
                rows[ident], stands[ident] = row, "decision"
                if ident not in shown and ident not in add:
                    add[ident] = 3
        last = sorted(reversed(shown), key=lambda i: asks and stands[i] == "decision")  # the first of these goes first
        own = [i for i, row in rows.items() if row[0] == first and i not in shown and i not in add]
        room = BEST - len(shown)
        for ident in sorted(own, key=close, reverse=True)[:MORE]:
            at = len(add) - room
            if at < 0 or (at < len(last) and close(last[at]) < close(ident)):  # closer than what it takes the place of
                add[ident] = 7
        gone = set(last[: max(0, len(add) - room)])
        shown = [i for i in shown if i not in gone]
        for ident, at in sorted(add.items(), key=lambda a: -a[1]):
            shown.insert(at, ident)
        return shown

    @staticmethod
    def _names(rows, new, old):
        return rows[new][0] == rows[old][0] and _replaces(rows[new][3], rows[old][3])

    def _in_order(self, shown, rows):
        """What is replaced comes last. -> (the order, {passage id: what replaces it, None when only it says so})"""
        past = {i: None for i in shown if _PAST.search(rows[i][3])}
        for new in [i for i, row in rows.items() if _REPLACES.search(row[3])]:
            past.update({old: new for old in shown if old != new and self._names(rows, new, old)})
        order = [i for i in shown if i not in past] + [i for i in shown if i in past]
        # rows of one list with their day: the later one that replaces something stands before the earlier
        for new in shown:
            day = _DAY.match(rows[new][3])
            if not day or not _REPLACES.search(rows[new][3]):
                continue
            for old in order[: order.index(new)]:
                other = _DAY.match(rows[old][3])
                if (
                    other
                    and (rows[old][0], rows[old][2]) == (rows[new][0], rows[new][2])
                    and _when(other[1]) < _when(day[1])
                ):
                    order.remove(new)
                    order.insert(order.index(old), new)
                    break
        return order, past

    @staticmethod
    def _sections(shown, rows, fits, close):
        """{the passage that fits best: [(kind, [passage ids], text, cut)]} for the first shown page that clearly fits: the
        whole section that passage is in ("whole"), then up to RELATED other sections of the same page that fit the question
        ("related"), each whole up to SECTION_MAX characters. {} when no page clearly fits: then single passages are shown."""
        anchor = next((i for i in shown if i in fits), None)
        if anchor is None:
            return {}
        page, heading = rows[anchor][0], rows[anchor][2]
        by_heading = {}
        for ident in sorted(i for i, row in rows.items() if row[0] == page):
            by_heading.setdefault(rows[ident][2], []).append(ident)
        near = sorted(
            ((max(map(close, idents)), h) for h, idents in by_heading.items() if h != heading),
            key=lambda x: -x[0],
        )
        chosen = [("whole", heading)] + [("related", h) for score, h in near[:RELATED] if score >= CLOSE]
        out = []
        for kind, name in chosen:
            idents, whole = by_heading[name], ""
            for ident in by_heading[name]:
                more = f"{whole}\n{rows[ident][3]}" if whole else rows[ident][3]
                if len(more) > SECTION_MAX:
                    break
                whole = more
            cut = len(whole) < len("\n".join(rows[i][3] for i in idents))
            out.append((kind, idents, whole or rows[idents[0]][3][:SECTION_MAX], cut))
        return {anchor: out}

    def _answer(self, db, question, note):
        db.execute("BEGIN")  # keep both passage reads on the same SQLite snapshot while a refresh runs beside us
        near, close, asked, full = self._by_meaning(db, question)
        worded, said = self._by_words(db, question)

        def measure(ident):
            if not asked:
                return 0.0
            if ident not in full:
                row = db.execute("SELECT vector FROM passage WHERE id = ?", (ident,)).fetchone()
                if not row or row[0] is None:
                    return 0.0
                full[ident] = _known(row[0])
            return _close(asked, full[ident])

        ranked = self._merge(near or [], worded)
        rows, shown, pages = self._rows(db, "id", ranked), [], {}
        for ident in ranked:
            page = rows[ident][0] if ident in rows else None
            if page and pages.get(page, 0) < PER_PAGE and len(shown) < BEST:
                pages[page] = pages.get(page, 0) + 1
                shown.append(ident)
        facts, past = [], {}
        row = self._fields(db, question)
        if row is not None:
            rows.update(self._rows(db, "id", [row]))
            row = row if row in rows else None  # a page that never counts gives no row
        if row is not None:
            shown = [row, *(i for i in shown if i != row)][:BEST]
            pages.setdefault(rows[row][0], 1)
        if shown:
            # A refresh may replace passage ids between these reads. Keep the rows that chose `shown`;
            # the second read can add the new passages, but cannot invalidate or relabel this answer.
            rows = {**self._rows(db, "page", list(pages)), **rows}
            shown = self._complete(db, question, shown, rows, near or [], measure)
            if row is not None and row not in shown:  # asked for by its column: nothing takes its place
                shown[-1] = row
            shown, past = self._in_order(shown, rows)
            db.commit()  # keep the answer's snapshot consistent, then recheck current approval
            pages = {rows[ident][0] for ident in shown}
            eligible = {
                page
                for (page,) in db.execute(
                    f"SELECT page FROM passage WHERE page IN ({','.join('?' for _ in pages)})",
                    list(pages),
                )
            }
            shown = [ident for ident in shown if rows[ident][0] in eligible]
            past = {
                ident: newer
                for ident, newer in past.items()
                if rows[ident][0] in eligible and (newer is None or rows[newer][0] in eligible)
            }
        if self.gave_up:
            note["canon"] = "could_not_be_read"
        elif not self.whole or (
            near is not None and not db.execute("SELECT 1 FROM passage WHERE vector IS NOT NULL LIMIT 1").fetchone()
        ):
            note["canon"] = "loading"
        note.pop("unmeasured", None)
        fits = set()
        if shown and near is not None:  # the words alone cannot say that nothing fits
            words = self._words(question)
            every = db.execute("SELECT count(*) FROM passage").fetchone()[0]
            coverage = dict.fromkeys(shown, 0.0)
            total = 0.0
            for word in words:
                found = {i for (i,) in db.execute("SELECT rowid FROM words WHERE words MATCH ?", (f'"{word}"',))}
                weight = math.log((every + 1) / (len(found) + 0.5))
                total += weight
                for ident in shown:
                    if ident in found:
                        coverage[ident] += weight
            coverage = {i: value / total for i, value in coverage.items()} if total else coverage
            fits = {i for i in shown if measure(i) >= SURE or (measure(i) >= CLOSE and coverage[i] >= SAID)}
            if not fits:
                note["weak"] = True
            else:
                note.pop("weak", None)
        elif shown:
            note["unmeasured"] = True
        sections = self._sections(shown, rows, fits, measure)
        within = {i for parts in sections.values() for _, idents, _, _ in parts for i in idents}
        fitted = {
            rows[i][0] for i in sections
        }  # the page that fits says it through its sections, not single lines beside them
        for ident in shown:
            page, title, heading, text, edited = rows[ident]
            if (
                ident in sections
            ):  # the page clearly fits: its whole section, and the sections of it nearest the question
                for kind, idents, whole, cut in sections[ident]:
                    facts.append(
                        {
                            "subject": f"{' — '.join(x for x in (title, rows[idents[0]][2]) if x)}: {whole[:40]}",
                            "value": whole,
                            "title": title,
                            "heading": rows[idents[0]][2],
                            "edited": edited[:10],
                            "link": f"https://www.notion.so/{page}",
                            "section": kind,
                            **({"cut": f"the first {SECTION_MAX} characters of the section"} if cut else {}),
                        }
                    )
                continue
            if ident in within or page in fitted:
                continue
            newer = past.get(ident)
            facts.append(
                {
                    "subject": f"{' — '.join(x for x in (title, heading) if x)}: {text[:40]}",
                    "value": text,
                    "title": title,
                    "heading": heading,
                    "edited": edited[:10],
                    "link": f"https://www.notion.so/{page}",
                    **({"stands": "replaced"} if ident in past else {}),
                    **({"replaced_by": rows[newer][3][:300]} if newer and newer not in shown else {}),
                    **({"uncertain": "found by its words only, not by its meaning"} if near is None else {}),
                }
            )
        facts = facts[:BEST]
        cited = len({rows[i][0] for i in shown})
        return {"facts": facts, "freshness": "fresh", "revision": {"source": "notion", "pages": cited}}


def wire(environ):
    """The search, already loading, or None without the gateway's Notion login or its state folder."""
    token = (environ.get("NOTION_READONLY_TOKEN") or "").strip()
    folder = (environ.get("STATE_DIRECTORY") or "").split(":")[0]
    if not token or not os.path.isdir(folder):
        return None
    client = Client({"NOTION_READONLY_TOKEN": token}, token_name="NOTION_READONLY_TOKEN", allow_missing_source=True)
    try:
        search = CanonSearch(client, os.path.join(folder, "notion-search.db"))
    except (
        OSError,
        sqlite3.Error,
        ValueError,
        TypeError,
    ):  # no room or no right to write: the service runs without the search
        return None
    search.start()
    return search


# ---------------------------------------------------------------------------------------------------- the answer


def settle(out, note):
    """Say what of the pages is missing. That nothing in them was found is no gap."""
    if out["skipped"].get("notion") not in (None, "incomplete"):
        return
    gap = note.get("canon")
    if gap:
        out["skipped"]["notion"], out["status"] = gap, "PARTIAL"
        out["notice"] = "some pages are still loading" if gap == "loading" else "the pages could not be read"
        return
    if out["skipped"].pop("notion", None) is None:
        return
    if not out["skipped"]:
        out["status"] = "OK" if out["facts"] else "UNKNOWN"


def plainly(out, note, found, others):
    """Say that nothing fits, also when a source is missing; that one is then named too."""
    if found and note.get("unmeasured"):  # never as if it had been checked
        said = "it could not be checked whether these passages fit the question: they only share words with it"
    elif found and not note.get("weak"):
        said = ""
    elif found and others:
        said = "no page clearly fits this question: their passages are only the nearest"
    elif found:
        said = "nothing clearly fits this question: these passages are only the nearest"
    else:
        said = "" if others else "nothing stored answers this question"
    if not said:
        return
    silent = [
        "memory" if s == "honcho" else s
        for s, why in out["skipped"].items()
        if why not in ("no_target", "incomplete", "loading")
    ]
    more = f"could not be asked: {', '.join(silent)}" if silent else ""
    out["notice"] = "; ".join(x for x in (said, out.get("notice"), more) if x)


_SAYS = re.compile(r"^\W*(.{3,60}?)\s*(?::|=|\||\bis\b|\bare\b)\s+([^|]{1,60}?)[.\s]*$", re.I)


_POINTS = set("this that these those it there here what which who he she they we you i".split())
_LABELS = set(
    "owner status note notes date due source next step last update updated type name result evidence link".split()
)


def _said(text):
    """{the thing: its value} of every short "thing: value", "thing | value" or "thing is value" in a text. One word, or
    only words that label anything ("Owner", "Next step", "This rule"), does not name a thing."""
    found = {}
    for line in re.split(r"\n|(?<=[.;])\s", str(text)):
        hit = _SAYS.match(line)
        if hit:
            thing = " ".join(w for w in re.findall(r"\w+", hit[1].casefold()) if w not in ("the", "a", "an", "our"))
            words = set(thing.split())
            if len(words) < 2 or words & _POINTS or words <= _LABELS:
                continue
            found[thing] = " ".join(re.findall(r"\w+", hit[2].casefold()))
    return found


def conflicts(facts):
    """A memory and a rule page that name the same thing with a different value. Both stay; the page is the one to follow."""
    page = {k: v for f in facts if f["source"] == "notion" for k, v in _said(f["value"]).items()}
    return [
        {"subject": thing, "derived_source": "honcho", "canonical_source": "notion"}
        for f in facts
        if f["source"] == "honcho"
        for thing, value in _said(f["value"]).items()
        if thing in page and page[thing] != value
    ]
