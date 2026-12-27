"""One stand-in per outside system the job and hiring code talks to: Notion, the database, HTTP, mail, Jira and the
clock. Each records what it was asked, so a test checks what the feature did, not how.
"""

import copy
import json
import sqlite3
import urllib.error
import urllib.request
from contextlib import ExitStack, contextmanager, nullcontext
from datetime import datetime, timezone
from unittest import mock

from lifeos.jobs import store as jobs_store
from lifeos.platform.http import Fetched
from lifeos.platform.notion.notion_client import NotionError
from tests.fakes.gmail import FakeGmail
from tests.fakes.jira import FakeJira
from tests.jobs.fakes_jobsdb import JobsDB
from tests.kit.http import Response, http_error


def _key(ident):
    return str(ident).replace("-", "")


def _answered(properties):
    """Properties as Notion gives them back after a write: each with its type, each text with its plain text."""
    out = copy.deepcopy(properties or {})
    for prop in out.values():
        prop.setdefault("type", next(iter(prop), None))
        for part in prop[prop["type"]] if prop["type"] in ("title", "rich_text") else ():
            part.setdefault("plain_text", part.get("text", {}).get("content", ""))
    return out


class Notion:
    """In-memory Notion over its REST paths: pages with properties (rows of data sources too), block trees, search.

    `fail` maps a path fragment to the NotionError code any write on it raises (`fail_reads` for reads too); a write
    whose path holds a fragment in `lose` is answered but never lands. `before(method, path)` runs ahead of every call.
    `filters` makes data-source queries honour the filter sent; `per_page` pages their answers with a cursor.
    `log` is every (method, path, body); `writes()` the non-GET ones.
    """

    filters, per_page, before, calls = False, None, None, 0

    def __init__(self):
        self.pages, self.sources, self.meta, self.blocks, self.kids = {}, {}, {}, {}, {}
        self.found, self.log, self.fail, self.fail_reads, self.lose, self.n = [], [], {}, {}, set(), 0

    # building -------------------------------------------------------------------------------------------------------
    def new_id(self):
        self.n += 1
        return f"{self.n:032x}"

    def page(self, page_id=None, source=None, parent=None, edited="2026-12-01T00:00:00.000Z", **properties):
        """A page (a row of `source` when given) with Notion properties (see tests.lean.props). -> its id."""
        page_id = page_id or self.new_id()
        where = {"type": "data_source_id", "data_source_id": source} if source else None
        where = where or ({"type": "page_id", "page_id": parent} if parent else {"type": "workspace"})
        self.pages[_key(page_id)] = {
            "object": "page",
            "id": page_id,
            "parent": where,
            "properties": properties.pop("properties", None) or properties,
            "archived": False,
            "in_trash": False,
            "last_edited_time": edited,
            "url": f"https://www.notion.so/{_key(page_id)}",
        }
        if source:
            self.sources.setdefault(_key(source), []).append(_key(page_id))
        self.kids.setdefault(_key(page_id), [])
        return page_id

    def block(self, parent, kind, text=None, block_id=None, **content):
        """A block under `parent` (a page or block); `text` fills its rich_text. -> its id."""
        block_id = block_id or self.new_id()
        body = content or {}
        if text is not None:
            body.setdefault("rich_text", [{"plain_text": text, "text": {"content": text, "link": None}}])
        self.blocks[_key(block_id)] = {
            "object": "block",
            "id": block_id,
            "type": kind,
            kind: body,
            "has_children": False,
            "parent": {"type": "page_id", "page_id": parent}
            if _key(parent) in self.pages
            else {"type": "block_id", "block_id": parent},
            "in_trash": False,
        }
        self.kids.setdefault(_key(parent), []).append(_key(block_id))
        if _key(parent) in self.blocks:
            self.blocks[_key(parent)]["has_children"] = True
        return block_id

    def text(self, page_or_block):
        """Every plain text under a page or block, in order, one line per block (a test reads what was written)."""
        lines = []
        for child in self.kids.get(_key(page_or_block), []):
            block = self.blocks[child]
            if block["in_trash"]:
                continue
            body = block[block["type"]]
            cells = body.get("cells")
            parts = [p.get("plain_text") or p.get("text", {}).get("content", "") for p in body.get("rich_text") or []]
            if cells:
                parts = [" | ".join("".join(p.get("plain_text", "") for p in cell) for cell in cells)]
            lines.append("".join(parts))
            lines.extend(self.text(child))
        return lines

    def writes(self):
        return [entry for entry in self.log if entry[0] != "GET"]

    # the API --------------------------------------------------------------------------------------------------------
    def call(self, method, path, body=None, **_):
        if self.before:
            self.before(method, path)
        self.log.append((method, path, copy.deepcopy(body)))
        if method != "GET" and any(fragment in path for fragment in self.lose):
            return {"results": []}
        for fragment, code in {**self.fail, **(self.fail_reads if method == "GET" else {})}.items():
            if fragment in path and (method != "GET" or fragment in self.fail_reads):
                raise NotionError(code)
        route = path.split("?")[0].strip("/").split("/")
        head, ident, rest = route[0], _key(route[1]) if len(route) > 1 else None, route[2:]
        if head == "search":
            return {"results": copy.deepcopy(self.found), "has_more": False}
        if head == "pages":
            if method == "POST":
                return copy.deepcopy(self._create(body))
            page = self._page(ident)
            if method == "PATCH":
                page["properties"].update(_answered((body or {}).get("properties")))
                for flag in ("archived", "in_trash"):
                    if flag in (body or {}):
                        page[flag] = body[flag]
            return copy.deepcopy(page)
        if head in ("data_sources", "databases"):
            if rest == ["query"] or method == "POST":
                return self.query_data_source(ident, body)
            return copy.deepcopy(self.meta.get(ident, {"id": route[1], "parent": {"type": "workspace"}}))
        if head == "blocks" and rest == ["children"]:
            if method == "GET":
                return {"results": [self._view(k) for k in self._live(ident)], "has_more": False, "next_cursor": None}
            return {
                "results": [self._view(self._append(ident, child, body.get("after"))) for child in body["children"]]
            }
        if head == "blocks":
            block = self.blocks.get(ident) or self._missing()
            if method == "DELETE" or (method == "PATCH" and (body or {}).get("in_trash") is True):
                block["in_trash"] = True
                return {}
            if method == "PATCH":
                for key, value in (body or {}).items():
                    if key == "in_trash":
                        block["in_trash"] = value
                    elif key == block["type"]:
                        block[key] = {**block[key], **copy.deepcopy(value)}
            return self._view(ident)
        raise AssertionError(f"the Notion stand-in has no route for {method} {path}")

    call_once = call

    def query_data_source(self, source_id=None, body=None):
        source_id = source_id or getattr(self, "source", None)
        rows = [
            copy.deepcopy(self.pages[k]) for k in self.sources.get(_key(source_id), []) if not self.pages[k]["in_trash"]
        ]
        if self.filters and (body or {}).get("filter"):
            rows = [row for row in rows if _matches(row, body["filter"])]
        if not self.per_page:
            return {"results": rows, "has_more": False, "next_cursor": None}
        at, size = int((body or {}).get("start_cursor") or 0), self.per_page
        more = at + size < len(rows)
        return {"results": rows[at : at + size], "has_more": more, "next_cursor": str(at + size) if more else None}

    def create(self, properties, blocks=()):
        """The Job Ledger client's create: one page with its blocks in the data source. -> its id."""
        body = {"parent": {"data_source_id": self.source}, "properties": properties, "children": list(blocks)}
        return self.call("POST", "/pages", body)["id"]

    def value(self, page_id, name):
        """A page property's plain value: text, select or status name, number, checkbox or date start."""
        prop = self.pages[_key(page_id)]["properties"].get(name) or {}
        inner = prop.get(prop.get("type") or next(iter(prop), None))  # a property the code wrote carries no "type"
        if isinstance(inner, list):
            return "".join(p.get("plain_text") or p.get("text", {}).get("content", "") for p in inner)
        return (inner or {}).get("name", (inner or {}).get("start")) if isinstance(inner, dict) else inner

    def get_page(self, page_id):
        return self.call("GET", f"/pages/{page_id}")

    def update_page_properties(self, page_id, properties):
        return self.call("PATCH", f"/pages/{page_id}", {"properties": properties})

    # inside ---------------------------------------------------------------------------------------------------------
    @staticmethod
    def _missing():
        raise NotionError("NOTION_HTTP_404")

    def _page(self, ident):
        return self.pages.get(ident) or self._missing()

    def _live(self, parent):
        if parent not in self.pages and parent not in self.blocks:
            self._missing()
        return [k for k in self.kids.get(parent, []) if not self.blocks[k]["in_trash"]]

    def _view(self, ident):
        block = copy.deepcopy(self.blocks[ident])
        block["has_children"] = bool(self._live(ident))
        return block

    def _append(self, parent, child, after=None):
        kind = child["type"]
        content = copy.deepcopy(child.get(kind) or {})
        grandchildren = content.pop("children", None) or child.get("children") or []
        for part in content.get("rich_text") or []:
            part.setdefault("plain_text", part.get("text", {}).get("content", ""))
        for cell in content.get("cells") or []:
            for part in cell:
                part.setdefault("plain_text", part.get("text", {}).get("content", ""))
        made = _key(self.block(parent, kind, **content))
        if after:
            siblings = self.kids[parent]
            siblings.remove(made)
            siblings.insert(siblings.index(_key(after)) + 1, made)
        for grandchild in grandchildren:
            self._append(made, grandchild)
        return made

    def _create(self, body):
        parent = body.get("parent") or {}
        source = parent.get("data_source_id") or parent.get("database_id")
        page_id = self.page(source=source, parent=parent.get("page_id"), properties=_answered(body.get("properties")))
        for child in body.get("children") or []:
            self._append(_key(page_id), child)
        return self.pages[_key(page_id)]


def _matches(page, flt):
    """A Notion query filter against a page: and/or, checkbox, select/status equals or is_not_empty, text equals or
    contains. A filter shape it does not know matches.
    """
    if "and" in flt or "or" in flt:
        return (all if "and" in flt else any)(_matches(page, f) for f in flt.get("and") or flt["or"])
    prop = page["properties"].get(flt.get("property")) or {}
    for kind, test in flt.items():
        if kind == "property" or not isinstance(test, dict):
            continue
        inner = prop.get(prop.get("type"))
        name = inner.get("name") if isinstance(inner, dict) else None
        text = "".join(p.get("plain_text", "") for p in inner) if isinstance(inner, list) else name or inner
        for op, want in test.items():
            if op == "equals" and (text if kind != "checkbox" else inner) != want:
                return False
            if op == "does_not_equal" and text == want:
                return False
            if op == "contains" and want not in (text or ""):
                return False
            if op in ("is_not_empty", "is_empty") and bool(text) != (op == "is_not_empty"):
                return False
    return True


class Ledger(Notion):
    """Notion holding the Job Ledger data source `source` with its required schema, honouring query filters."""

    filters = True

    def __init__(self, source="ledger", **extra_schema):
        from lifeos.jobs import ledger

        super().__init__()
        self.source = source
        schema = {name: {"type": kind} for name, kind in ledger.REQUIRED.items()} | extra_schema
        self.meta[_key(source)] = {"id": source, "properties": schema}


class Db(JobsDB):
    """The real Jobs schema and the stages' own SQL over in-memory sqlite (tests.jobs.fakes_jobsdb); `rows` reads a
    table back as dicts, `job` seeds one job from tests/lean/data/jobs_row.json, `connect` is what `store.connect`
    returns and `serve(test, *stores)` points those store modules at it. It answers MySQL's SHOW TABLES; with
    `dates=True` a datetime that sqlite gives back as text (MAX of a DATETIME) comes back a datetime.
    """

    built = []

    def __init__(self, path=":memory:", dates=False):
        self.dates, self.jobs = dates, 0  # set first: the base class builds the schema through cursor()
        empty = {"SCHEMA": (), "COLUMNS": ()} if Db.built and path == ":memory:" else {}
        with mock.patch.multiple(jobs_store, **empty) if empty else nullcontext():
            super().__init__(path)
        if empty:
            Db.built[0].backup(self.raw)  # the schema is built once a run, then copied
        elif path == ":memory:":
            Db.built.append(sqlite3.connect(":memory:"))
            self.raw.backup(Db.built[0])
        self.raw.create_function("TIMESTAMPDIFF", 3, self._hours)

    @staticmethod
    def _hours(unit, then, now):
        then, now = (datetime.fromisoformat(t) if t else None for t in (then, now))
        return int((now - then).total_seconds() // 3600) if then and now else None

    def cursor(self):
        cur = super().cursor()
        run, fetchone, fetchall = cur.execute, cur.fetchone, cur.fetchall
        show = "SELECT name FROM sqlite_master WHERE type='table' AND name LIKE %s"
        said = lambda sql: sql.replace("DIFF(HOUR,", "DIFF('HOUR',")  # noqa: E731
        cur.execute = lambda sql, args=(): run(show if sql.lstrip().startswith("SHOW TABLES") else said(sql), args)
        if self.dates:

            def when(row):
                return tuple(
                    datetime.fromisoformat(v) if isinstance(v, str) and v[:4].isdigit() and len(v) > 10 else v
                    for v in row
                )

            cur.fetchone = lambda: when(fetchone() or ())
            cur.fetchall = lambda: [when(row) for row in fetchall()]
        return cur

    def job(self, **over):
        """One v7_jobs row from the jobs_row defaults; ids and keys are numbered unless given. -> its id."""
        from tests.lean.build import make

        self.jobs += 1
        row = make("jobs_row", **{"id": self.jobs, "dedupe_key": f"{self.jobs:064d}", **over})
        self.insert("v7_jobs", **row)
        return row["id"]

    def serve(self, test, *stores):
        """For the test's life, each store module's connect gives this database and ensure_schema does nothing."""
        for store in stores:
            test.enterContext(mock.patch.object(store, "connect", self.connect))
            if hasattr(store, "ensure_schema"):
                test.enterContext(mock.patch.object(store, "ensure_schema", lambda *a, **k: None))
        return self

    def rows(self, table, where="1=1", *args):
        cur = self.raw.execute(f"SELECT * FROM {table} WHERE {where}", args)
        names = [c[0] for c in cur.description]
        return [dict(zip(names, row, strict=True)) for row in cur.fetchall()]

    @contextmanager
    def connect(self, *args, **kwargs):
        yield self


class Rows:
    """A database that answers canned rows by SQL fragment (first match wins) and records every statement; for code
    whose tables are not in the Jobs schema. `fail` is a fragment whose statement raises.
    """

    def __init__(self, answers=None, fail=None):
        self.answers, self.fail, self.sql, self._last = dict(answers or {}), fail, [], []
        self.rowcount, self.lastrowid = 0, 0

    def cursor(self, *args, **kwargs):
        return self

    def execute(self, sql, args=()):
        self.sql.append((" ".join(sql.split()), tuple(args) if isinstance(args, (list, tuple)) else args))
        if self.fail and self.fail in sql:
            raise RuntimeError("db failed")
        self._last = next((rows for fragment, rows in self.answers.items() if fragment in sql), [])
        self.rowcount = len(self._last) if sql.lstrip().upper().startswith("SELECT") else 1
        return self.rowcount

    def fetchall(self):
        return list(self._last)

    def fetchone(self):
        return self._last[0] if self._last else None

    def commit(self):
        self.sql.append(("COMMIT", ()))

    def rollback(self):
        self.sql.append(("ROLLBACK", ()))

    def close(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class Http:
    """The web by URL fragment: `routes` maps a fragment to (status, body), a body (status 200), an exception to raise,
    or a list answered one per call. `fetch` stands in for lifeos.platform.http.fetch, `urlopen` for urllib's.
    `asked` is every URL in order.
    """

    def __init__(self, routes=None):
        self.routes, self.asked = dict(routes or {}), []

    def _answer(self, url):
        self.asked.append(url)
        for fragment, answer in self.routes.items():
            if fragment in url:
                if isinstance(answer, list):
                    answer = answer.pop(0) if len(answer) > 1 else answer[0]
                if isinstance(answer, BaseException):
                    raise answer
                status, body = answer if isinstance(answer, tuple) else (200, answer)
                return status, body if isinstance(body, (str, bytes)) else json.dumps(body)
        return 404, ""

    def fetch(self, url, *args, **kwargs):
        status, body = self._answer(url)
        return Fetched(url, status, body.decode() if isinstance(body, bytes) else body)

    def urlopen(self, request, *args, **kwargs):
        url = getattr(request, "full_url", request)
        status, body = self._answer(url)
        if status >= 400:
            raise http_error(request if hasattr(request, "full_url") else urllib.request.Request(url), status)
        return Response(body if isinstance(body, bytes) else body.encode(), status)


class Mail(FakeGmail):
    """Gmail: `messages` maps an id to its record ({"from", "to", "subject", "date", "labels", "thread", "body"});
    `query_ids` maps a search fragment to ids (default: every id). Other calls take handlers as in FakeGmail.
    """

    def __init__(self, messages=None, query_ids=None, **handlers):
        super().__init__(handlers)
        self.messages, self.query_ids, self.relabeled = dict(messages or {}), dict(query_ids or {}), []

    def _default_list_ids(self, query, limit=5000):
        for fragment, ids in self.query_ids.items():
            if fragment in query:
                return list(ids)[:limit]
        return list(self.messages)[:limit]

    def _default_message(self, message_id):
        return copy.deepcopy(self.messages[message_id])

    def _default_relabel(self, ids, add=(), remove=()):
        self.relabeled.append((tuple(ids), tuple(add), tuple(remove)))


Jira = FakeJira


@contextmanager
def clock(at, *modules):
    """Freeze `datetime.now`/`utcnow`/`today` at `at` (ISO text or datetime, UTC when naive) in each module that
    imported `datetime`; sleeping there is skipped. Yields the frozen moment.
    """
    moment = at if isinstance(at, datetime) else datetime.fromisoformat(at)
    moment = moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)

    class Frozen(datetime):
        @classmethod
        def now(cls, tz=None):
            return moment.astimezone(tz) if tz else moment.replace(tzinfo=None)

        @classmethod
        def utcnow(cls):
            return moment.astimezone(timezone.utc).replace(tzinfo=None)

        @classmethod
        def today(cls):
            return cls.now()

    with ExitStack() as stack:
        for module in modules:
            if hasattr(module, "datetime"):
                stack.enter_context(mock.patch.object(module, "datetime", Frozen))
        stack.enter_context(no_sleep(*modules))
        yield moment


@contextmanager
def no_sleep(*modules):
    """No real waiting: `time.sleep` in each module records the seconds and returns at once. Yields the list."""
    slept = []
    with ExitStack() as stack:
        for module in modules:
            clock_module = getattr(module, "time", None)
            if clock_module is not None and hasattr(clock_module, "sleep"):
                stack.enter_context(mock.patch.object(clock_module, "sleep", slept.append))
        yield slept
