"""What the hiring tests share on top of tests.lean: the Job Ledger as a Notion data source (filters, schema, writes
that are logged but lost), the Hiring Pipeline page tree, and the private Close service called the way the Edge gate
calls it.
"""

import html
import re
from datetime import date, datetime
from unittest import mock

from lifeos.edge import close_gate
from lifeos.hiring import decision as D, models as M
from lifeos.interview import notion as interview_notion
from lifeos.jobs import ledger as job_ledger
from lifeos.sources.apps import close_app, manage_app, resume_app
from tests.lean import Db, Notion, clock, make, props

SOURCE, TARGET, SIBLING, STAGED = "e5" * 16, "a1" * 16, "b2" * 16, "ee" * 16
NOW = datetime(2026, 10, 6, 14, 0, tzinfo=close_app.TZ)
SECRET, TOKEN, WHO = b"link-signing-key-0123456789abcdef", b"notion-token-secret", {"login": "jim@example.com"}
GDRIVE = b'{"client_id": "cid", "client_secret": "csecret", "refresh_token": "rtoken"}'
ROW = make("hiring_ledger_row")
COMPANY, ROLE = ROW["company"], ROW["role"]


def _matches(page, flt):
    if "or" in flt:
        return any(_matches(page, f) for f in flt["or"])
    prop = page["properties"].get(flt["property"]) or {}
    if "checkbox" in flt:
        return prop.get("checkbox") is flt["checkbox"]["equals"]
    return bool((prop.get("select") or {}).get("name")) is flt["select"]["is_not_empty"]


class Ledger(Notion):
    """Notion holding the Job Ledger data source `source`: queries honour the filters the code sends, and a write whose
    path holds a fragment in `lose` is logged but never lands (Notion answered, the row did not change).
    """

    def __init__(self, source=SOURCE, options=M.CLOSED_DECISIONS, hand_set=True):
        super().__init__()
        self.source, self.lose = source, set()
        schema = {name: {"type": kind} for name, kind in job_ledger.REQUIRED.items()}
        schema[D.DECISION] = {"type": "select", "select": {"options": [{"name": n} for n in options]}}
        schema |= {D.HISTORY: {"type": "rich_text"}, D.DISMISSED: {"type": "rich_text"}}
        if hand_set:
            schema[D.HAND_SET] = {"type": "rich_text"}
        self.meta[source] = {"id": source, "properties": schema}

    def query_data_source(self, source_id=None, body=None):
        rows, flt = super().query_data_source(source_id or self.source, body), (body or {}).get("filter")
        rows["results"] = [p for p in rows["results"] if not flt or _matches(p, flt)]
        return rows

    def call(self, method, path, body=None, **kw):
        if method != "GET" and any(fragment in path for fragment in self.lose):
            self.log.append((method, path, body))
            return {"results": []}
        return super().call(method, path, body, **kw)

    call_once = call

    def row(self, page_id, hand="", **over):
        """A Ledger row from tests/lean/data/hiring_ledger_row.json with `over` laid on top."""
        r = {**ROW, **over}
        values = {
            "Company": r["company"],
            "Applied": r["applied"],
            "Stage": ("select", r["stage"]),
            "Applied On": date.fromisoformat(r["applied_on"]),
            "Stable Job Key": r["stable_job_key"],
            "Saturn Decision": ("select", r["saturn"]),
            D.DECISION: ("select", r["decision"]),
            D.HISTORY: r["history"] or None,
            D.DISMISSED: None,
            **({D.HAND_SET: hand or None} if hand is not None else {}),
        }
        return self.page(page_id, source=self.source, properties=props(r["role"], title_name="Job", **values))

    def text(self, page_id, name=D.HAND_SET):
        """A row property's plain text (its rich_text as Notion holds it)."""
        return D._text(self.pages[page_id]["properties"].get(name), "rich_text")

    def decision(self, page_id=TARGET):
        return (self.pages[page_id]["properties"][D.DECISION].get("select") or {}).get("name")


class Store(Db):
    """The Jobs database, also answering MySQL's SHOW TABLES (the outcome-mail store asks before it reads)."""

    def cursor(self):
        cur = super().cursor()
        run = cur.execute
        show = "SELECT name FROM sqlite_master WHERE type='table' AND name LIKE %s"
        cur.execute = lambda sql, args=(): run(show if sql.startswith("SHOW TABLES") else sql, args)
        return cur


def pipeline(notion, *titles, retired=()):
    """The Hiring Pipeline page: one opportunity page per title under Active (and Retired) Opportunities."""
    root = notion.page()
    pages = []
    for heading, names in (("Active Opportunities", titles), ("Retired Opportunities", retired)):
        if names:
            notion.block(root, "heading_2", heading)
            pages += [notion.block(root, "child_page", title=title) for title in names]
    return root, pages


def fold(notion, page, *lines):
    """The fold the Interview writer puts first on an opportunity page: marker, render line, then `lines`."""
    toggle = notion.block(page, "toggle", interview_notion.FOLD)
    for line in (interview_notion.MARKERS["opportunity"], "v7-render:1;job=none;source=0123456789abcdef;page=pending"):
        notion.block(toggle, "paragraph", line)
    for line in lines:
        notion.block(toggle, "paragraph", line)
    return toggle


def forms(body):
    """The hidden fields of each form on a screen."""
    return [fields(chunk) for chunk in re.findall(r"<form.*?</form>", body, re.S)]


def fields(body):
    return {k: html.unescape(v) for k, v in re.findall(r'type="hidden" name="(\w+)" value="([^"]*)"', body)}


class Screen:
    """The private Close service over one Notion: GET gets the read-only reader, POST the writing client."""

    def __init__(self, notion, root=None, **secrets):
        self.notion, self.after, self.secrets = notion, [], secrets
        self.config = {"ledger": notion.source, "pipeline": root}

    def __call__(self, method, path, query=None, form=None, who=WHO, at=NOW):
        req = {"method": method, "path": path, "query": query or {}, "headers": {}, "body": b"", "form": form or {}}
        secrets = {"link": SECRET, "config": self.config, **self.secrets}
        if method == "GET":
            secrets["reader"], client = close_gate.ReadOnly(self.notion), None
        else:
            secrets |= {"notion": TOKEN, "after": self.after}
            client = self.notion
        with (
            clock(at, close_app),
            mock.patch.object(close_app, "Client", lambda cfg: client),
            mock.patch.object(manage_app, "Client", lambda cfg: client),
            mock.patch.object(resume_app, "Client", lambda cfg: client),
        ):
            status, _, body, _ = close_app.handle(req, who, secrets)
        return status, body.decode()
