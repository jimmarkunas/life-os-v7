"""What the hiring tests share: the Job Ledger, the Hiring Pipeline pages, and the Close service as the gate calls it."""

import html
import re
from contextlib import ExitStack
from datetime import date, datetime
from unittest import mock

from lifeos.edge import close_gate
from lifeos.hiring import decision as D, models as M
from lifeos.interview import notion as interview_notion
from lifeos.platform import gdrive
from lifeos.sources.apps import close_app, manage_app, resume_app
from tests.lean import Ledger, clock, make, props

TARGET, SIBLING, STAGED = "a1" * 16, "b2" * 16, "ee" * 16
NOW = datetime(2026, 10, 6, 14, 0, tzinfo=close_app.TZ)
GDRIVE = b'{"client_id": "cid", "client_secret": "csecret", "refresh_token": "rtoken"}'
ROW = make("hiring_ledger_row")
COMPANY, ROLE = ROW["company"], ROW["role"]
OPTIONS = {"type": "select", "select": {"options": [{"name": n} for n in M.CLOSED_DECISIONS]}}
HIRING = {D.DECISION: OPTIONS} | {n: {"type": "rich_text"} for n in (D.HISTORY, D.DISMISSED, D.HAND_SET)}


def ledger(*rows, notion=None):  # the Job Ledger with its hiring columns; rows laid over hiring_ledger_row.json
    notion = notion or Ledger("e5" * 16, **HIRING)
    for page_id, over in rows:
        r = {**ROW, **over}
        values = {"Company": r["company"], "Applied": r["applied"], "Stage": ("select", r["stage"])}
        values |= {"Applied On": date.fromisoformat(r["applied_on"]), "Stable Job Key": r["stable_job_key"]}
        values |= {"Saturn Decision": ("select", r["saturn"]), D.DECISION: ("select", r["decision"])}
        values |= {D.HISTORY: r["history"] or None, D.DISMISSED: None, D.HAND_SET: None}
        notion.page(page_id, source=notion.source, properties=props(r["role"], title_name="Job", **values))
    return notion


def read(notion, name, page_id=TARGET):  # a row's select or text as the code wrote it (a write carries no "type")
    prop = notion.pages[page_id]["properties"].get(name) or {}
    if "select" in prop:
        return (prop["select"] or {}).get("name")
    return "".join(p.get("plain_text") or p["text"]["content"] for p in prop.get("rich_text") or [])


def pipeline(notion, *titles, retired=()):  # one opportunity page per title under Active (Retired) Opportunities
    root, pages = notion.page(), []
    for heading, names in (("Active Opportunities", titles), ("Retired Opportunities", retired)):
        if names:
            notion.block(root, "heading_2", heading)
            pages += [notion.block(root, "child_page", title=title) for title in names]
    return root, pages


def fold(notion, page, *lines):  # what the Interview writer puts first on an opportunity page
    toggle = notion.block(page, "toggle", interview_notion.FOLD)
    render = "v7-render:1;job=none;source=0123456789abcdef;page=pending"
    for line in (interview_notion.MARKERS["opportunity"], render, *lines):
        notion.block(toggle, "paragraph", line)


def forms(body):
    return [fields(chunk) for chunk in re.findall(r"<form.*?</form>", body, re.S)]


def fields(body):
    return {k: html.unescape(v) for k, v in re.findall(r'type="hidden" name="(\w+)" value="([^"]*)"', body)}


class Screen:  # the private Close service over one Notion (GET reads, POST writes), Google Drive through `web`
    def __init__(self, notion, root=None, web=None, **secrets):
        self.notion, self.web, self.after = notion, web, []
        config = {"ledger": notion.source, "pipeline": root}
        self.secrets = {"link": b"link-signing-key-0123456789abcdef", "config": config, **secrets}

    def __call__(self, method, path, query=None, form=None):
        get, real = method == "GET", gdrive.Drive
        more = {"reader": close_gate.ReadOnly(self.notion)} if get else {"notion": b"token", "after": self.after}
        req = {"method": method, "path": path, "query": query or {}, "headers": {}, "body": b"", "form": form or {}}
        with ExitStack() as stack:
            stack.enter_context(clock(NOW, close_app))
            for app in (close_app, manage_app, resume_app):
                stack.enter_context(mock.patch.object(app, "Client", lambda cfg: None if get else self.notion))
            if self.web:
                stack.enter_context(mock.patch.object(gdrive, "Drive", lambda raw: real(raw, self.web.urlopen)))
            status, _, body, _ = close_app.handle(req, {"login": "jim@example.com"}, {**self.secrets, **more})
        return status, body.decode()
