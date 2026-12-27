"""The current rule pages in Notion, searched by meaning for a question that names no target.

The pages are one fixed list, by mark. A new page enters only by adding its mark here: nothing is guessed from a title.
Text and vectors live in memory alone and never in a log. The first load runs in its own thread when the service starts;
a page is read again only when its edit time changed."""

import contextlib
import hashlib
import itertools
import json
import math
import re
import textwrap
import threading
import time
from array import array
from datetime import datetime
from operator import mul

from lifeos.platform import canon_pages, drive_text, memory_honcho, source_lookup
from lifeos.platform.graph import graph_connected
from lifeos.platform.notion.notion_adapter import NotionError

# The start of a sha256 of each page's id: this repository is public, so it holds no title and no id. 26 pages.
PAGES = frozenset(
    """
    a0ee4048b046addb 6490d316ed1d75b9 6206b668cd51d87a fc0baaae3912ee82 6227cc97bad71be3
    156e4fdc50757848 0179177d0b7c8cbe 2fa3fe17d42b274f 9324b76bdcac0568 118785f4c9b846e6
    9d76abc526de5c34 efb9f72d60e27059 b59036f381e92ac1 e49853b476c492b2 9ada973f71ef0509
    ab5f1c58a0429d73 29a7c48ab6bcd172 6fb3bbe470ebb4a8 4e0487b50b71e1bb da09aa68a0931c14
    9544197bc945fe0a b28d2d4061162204 d3ea78a485e40bd1 bca0f127e8b4df47 236df6fd95d7864a
    aa3fdf4150054962
    """.split()
)
_ID = re.compile(r"[0-9a-f]{8}-?[0-9a-f]{4}-?[0-9a-f]{4}-?[0-9a-f]{4}-?[0-9a-f]{12}")
# A title only. "Old" and "previous" count where a title or its last part begins, so "How old may a copy be" stays; what
# happens "when a page is replaced" is a current rule.
_WAS = r"superseded|retired|deprecated|archived|obsolete|outdated|replaced"
_OLD = re.compile(
    r"\b(?:history|historical|change ?log)\b"
    rf"|^(?!\W*(?:how|when|if|what|who|where) ).*\b(?:{_WAS})\b"
    r"|(?:^|[(\[:\u2013\u2014]|\s-\s)[\W\d]*(?:(?:the|our|all) )?"
    rf"(?:(?:old|previous|former|{_WAS})\b|archives?\W*$)",
    re.I,
)
_NOT_TEXT = ("code", "child_page", "child_database")
SIZE, BEST, CHECK_SECONDS = 600, 2, 60
# Measured with nomic-embed-text, the best passage for each made-up question over this repository's public rule files:
# related 0.65 to 0.76, unrelated 0.43 to 0.60. It is higher than a memory's limit, as the best of many is high by chance.
CLOSE = 0.63


def marked(text):
    """The ids in a text whose mark is on the list."""
    ids = dict.fromkeys(ident.replace("-", "") for ident in _ID.findall(text))
    return [ident for ident in ids if hashlib.sha256(ident.encode()).hexdigest()[:16] in PAGES]


class Passage:
    def __init__(self, page_id, title, edited, heading, text):
        self.page_id, self.title, self.edited, self.heading, self.text = page_id, title, edited, heading, text
        self.words = memory_honcho._words(f"{heading} {text}")
        self.vector = None

    def fact(self, uncertain):
        subject = " — ".join(x for x in (self.title, self.heading) if x)
        return {
            "subject": f"{subject}: {self.text[:40]}",  # two passages under one heading are two facts
            "value": self.text,
            **({"uncertain": "found by its words only, not by its meaning"} if uncertain else {}),
        }


def _open(block):
    """What a block shows: its lines without the rows that hold a value in a private column, each table judged by itself and
    whole, with its header. A nested block has lost its type: from a short line on that is a title and says old, with more
    below it, the rest is left out."""
    lines, out = block["lines"], []
    table = {n: at for at, (first, end) in enumerate(block.get("tables") or (), 1) for n in range(first, end)}
    title = lambda n, x: (
        n not in table and " | " not in x and len(x) <= 80 and x.rstrip()[-1:] != "." and _OLD.search(x)
    )
    end = next((n for n, x in enumerate(lines[:-1]) if title(n, x)), len(lines))
    first = str(block["type"]).startswith("heading_")  # its own title is not part of what it shows
    for at, run in itertools.groupby(range(first, end), lambda n: table.get(n, " | " in lines[n] and "row")):
        if at is False:
            out += [x for n in run for x in lines[n].split("\n")]
            continue
        text, _ = drive_text.table([(n, lines[n].split(" | ")) for n in run], "t")
        found = (x.split("] ", 1)[1] for x in text.split("\n") if x)
        out += [x for x in found if x != drive_text.LEFT_OUT]
    return out


def passages(page_id, page):
    """The page in pieces of at most SIZE characters with their heading, a table row by itself. A section or toggle whose
    own title says it is old is left out with all below it, and so is every private line, before anything is cut."""
    out, heading, body, old = [], "", [], None

    def flush():
        lines = drive_text.safe("\n".join([heading, *body])).split("\n")
        top = heading[:120] if lines[0] == heading else ""  # a private heading is gone, and what it names with it
        room, piece = SIZE - len(top) - 1, ""
        for line in lines[1:] if lines[0] == heading else lines:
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
                old = level if _OLD.search(heading) else None
        if old is None:
            body += [x for x in _open(block) if not x.startswith(("[child_", "```"))]
    flush()
    edited = page["modified"].isoformat()
    return [Passage(page_id, str(page.get("title") or ""), edited, top, text) for top, text in out]


class CanonSearch:
    def __init__(self, environ, embed=None):
        self._environ = environ
        self._embed = embed or graph_connected.Embedder(timeout=2)  # for a question, which cannot wait
        self._embed_page = embed or graph_connected.Embedder(timeout=20)
        self._client = None
        self._pages = {}  # id -> (when edited, its passages, the marked ids it names, whether that is final)
        self._ids, self._missing = [], len(PAGES)
        self._busy, self._swap = threading.Lock(), threading.Lock()
        self._loaded, self._checked = False, None

    # ------------------------------------------------------------------------------------------------ loading

    def start(self):
        """Load or refresh in a thread of its own; one at a time."""
        if self._busy.acquire(blocking=False):
            threading.Thread(target=self._run, name="canon-pages", daemon=True).start()

    def _run(self):
        try:
            self._read_all()
            self._measure()
        except Exception:  # noqa: BLE001  the next question starts it again; what is held stays
            pass
        finally:
            self._checked = time.monotonic()
            self._busy.release()

    def _find(self):
        """The ids behind the marks, from the Bootstrap page: what its index links, the pages beside and below it, and the
        rows of the requirements table. Only a page whose mark is on the list is read as a rule page."""
        self._client, _, index, record = canon_pages._current_index(self._environ)
        self._ids, tables = marked(record["page_id"] + json.dumps(index)), set()
        for ident in self._ids:  # it grows while it is read
            try:
                parent = self._client.get_page(ident).get("parent") or {}
                self._read(ident)
                near = list(self._pages[ident][2]) if ident in self._pages else []
                if ident == record["page_id"] and parent.get("page_id"):
                    near += marked(self._fetch(parent["page_id"].replace("-", ""))["text"])
                table = parent.get("data_source_id")
                if table and table not in tables:
                    tables.add(table)
                    rows = self._client.query_data_source(table, {"page_size": 100}).get("results") or []
                    near += marked(" ".join(str(row.get("id")) for row in rows))
            except Exception:  # noqa: BLE001  one page that cannot be read does not hide the others
                continue
            self._ids += [i for i in near if i not in self._ids]

    def _fetch(self, ident):
        return source_lookup.notion_fetch(self._client)(ident)  # a reader of its own: it holds no earlier copy

    def _read(self, ident):
        """Read one page if it was edited since; a page that is gone goes from here too. -> True when it changed. Notion
        gives the minute of an edit, so what was read within two minutes of it is not final and is read again."""
        now = time.time()
        try:
            page = self._client.get_page(ident)
        except NotionError as error:
            if str(error) != "NOTION_HTTP_404":
                raise
            page = None
        gone = page is None or page.get("archived") or page.get("in_trash")
        edited = None if gone else page["last_edited_time"]
        held = self._pages.get(ident)
        if (held[0] == edited and held[3]) if held else gone:
            return False
        new, same = {}, False
        if not gone:
            got = self._fetch(ident)
            cut, final = (
                passages(ident, got),
                now - datetime.fromisoformat(edited.replace("Z", "+00:00")).timestamp() > 120,
            )
            kept = {(p.heading, p.text): p.vector for p in held[1]} if held else {}
            same = (
                bool(held)
                and held[0] == edited
                and [(p.heading, p.text) for p in cut] == [(p.heading, p.text) for p in held[1]]
            )
            for p in cut:
                p.vector = kept.get((p.heading, p.text))  # an edit measures only what it changed
            new = {ident: (edited, held[1] if same else cut, marked(got["text"]), final)}
        with self._swap:
            self._pages = {**{k: v for k, v in self._pages.items() if k != ident}, **new}
        return not same

    def _read_all(self):
        if len(self._ids) < len(PAGES):
            self._find()
        failed = 0
        for ident in self._ids:
            try:
                self._read(ident)
            except Exception:  # noqa: BLE001  one page that cannot be read does not hide the others
                failed += 1
        self._checked = time.monotonic()  # they answer from here on, by words until they are measured
        self._missing, self._loaded = max(failed, len(PAGES) - len(self._pages)), bool(self._pages)

    def _all(self):
        return [p for held in self._pages.values() for p in held[1]]

    def _vector(self, embed, text, query=False):
        vector = embed(text, query)
        size = math.hypot(*vector) or 1.0
        return array("f", (x / size for x in vector))

    def _measure(self, seconds=math.inf):
        """Silent: it stops here and the next question tries again."""
        due = time.monotonic() + seconds
        for p in self._all():
            if p.vector is None and time.monotonic() < due:
                embed = self._embed_page if seconds == math.inf else self._embed
                p.vector = self._vector(embed, f"{p.heading}\n{p.text}")

    # ------------------------------------------------------------------------------------------------ asking

    def _best(self, question, asked):
        """[(passage, uncertain)]: at most BEST, by meaning with a little help from the words. A passage with no number is
        judged by its words alone: at least two, and more than half of what the question says, where a rare word says more
        and a word that is on no page says most."""
        held, words, near, by_words = self._all(), memory_honcho._words(question), [], []
        says = {w: math.log((len(held) + 1) / (sum(w in p.words for p in held) + 0.5)) for w in words}
        for p in held:
            shared = words & p.words
            if asked is not None and p.vector is not None:
                number = sum(map(mul, asked, p.vector))
                if number >= CLOSE:
                    near.append((number + 0.02 * len(shared), p))
            elif len(shared) >= 2 and (part := sum(says[w] for w in shared) / sum(says.values())) > 0.5:
                by_words.append((part, p))
        ranked = [[(p, unsure) for _, p in sorted(r, key=lambda x: -x[0])] for r, unsure in ((near, 0), (by_words, 1))]
        return (ranked[0] + ranked[1])[:BEST]

    def ask(self, question, note):
        """The router's provider. `note["canon"]` says what is missing: "loading" or "could_not_be_read"."""
        if not self._loaded:
            note["canon"] = "loading" if self._busy.locked() or self._checked is None else "could_not_be_read"
            self.start()
            return {"facts": []}
        try:
            asked = self._vector(self._embed, question, True)
        except Exception:  # noqa: BLE001  silent: the words answer, marked uncertain
            asked = None
        try:
            for _ in range(3):
                best = self._best(question, asked)
                changed = [self._read(i) for i in {p.page_id for p, _ in best}]
                # A refresh can replace a page meanwhile: only a passage that its page still has is given
                if not any(changed) and all(p in self._pages.get(p.page_id, ((), ()))[1] for p, _ in best):
                    break
                with contextlib.suppress(Exception):
                    self._measure(1.5)
            else:
                raise LookupError("they change faster than they are read")
        except Exception:  # noqa: BLE001  whether they are still current is not known: they are not given
            note["canon"] = "could_not_be_read"
            return {"facts": []}
        if self._missing and not best:
            note["canon"] = "could_not_be_read"
        unmeasured = any(p.vector is None for p in self._all())
        if unmeasured and asked is not None and not best:
            note["canon"] = "loading"  # the words found nothing; the meaning is not known yet
        if time.monotonic() - self._checked > CHECK_SECONDS or unmeasured:
            self.start()
        pages = {p.page_id: {"page_id": p.page_id, "title": p.title, "last_edited_time": p.edited} for p, _ in best}
        return {
            "facts": [p.fact(unsure) for p, unsure in best],
            "freshness": "fresh",
            "revision": {"source": "notion", "pages": list(pages.values())},
        }


def wire(environ):
    """The search, already loading, or None without the gateway's Notion login."""
    if not (environ.get("NOTION_READONLY_TOKEN") or "").strip():
        return None
    search = CanonSearch(environ)
    search.start()
    return search


# ---------------------------------------------------------------------------------------------------- the answer


def settle(out, note):
    """Say what of the rule pages is missing. That nothing in them was related is no gap."""
    if out["skipped"].get("notion") != "incomplete":
        return
    gap = note.get("canon")
    if gap:
        out["skipped"]["notion"], out["status"] = gap, "PARTIAL"
        out["notice"] = "rule pages still loading" if gap == "loading" else "some rule pages could not be read"
        return
    del out["skipped"]["notion"]
    if not out["skipped"]:
        out["status"] = "OK" if out["facts"] else "UNKNOWN"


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
