"""What the hiring tests share: the Job Ledger, the Hiring Pipeline pages, and the Close service as the gate calls it."""

import hashlib
import html
import json
import re
from contextlib import ExitStack
from datetime import date, datetime
from unittest import mock

from lifeos.edge import close_gate
from lifeos.hiring import decision as D
from lifeos.hiring import models as M
from lifeos.interview import notion as interview_notion
from lifeos.interview import template
from lifeos.platform import gdrive
from lifeos.sources.apps import close_app, manage_app, resume_app
from tests.kit.http import Response, http_error
from tests.lean import Http, Ledger, clock, make, props

TARGET = "a1" * 16
NOW = datetime(2026, 10, 6, 14, 0, tzinfo=close_app.TZ)
GDRIVE = b'{"client_id": "cid", "client_secret": "csecret", "refresh_token": "rtoken"}'
ROW = make("hiring_ledger_row")
FID = "file-1-0123456789"  # the one file Drive holds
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


class Manage(Screen):  # one pursuit: its Ledger row(s), its opportunity page with the writer's fold, and Manage
    def __init__(self, *rows, action="Prepare for Interview 1 on 2026-10-28.", drive=None):
        notion = ledger(*(rows or [(TARGET, {})]))
        root, (self.page,) = pipeline(notion, f"{COMPANY} — {ROLE}")
        fold(notion, self.page, template.action_line(action))
        web = Http({"oauth2": {"access_token": "at"}, **(drive or {})})
        super().__init__(notion, root, web, **({"gdrive": GDRIVE} if drive is not None else {}))

    def hub(self, page=None):
        return self("GET", "/manage", {"o": page or self.page})

    def post(self, form, **values):
        return self("POST", "/manage", form={**form, **values})

    def review(self, act, /, **values):
        return self.post(next(f for f in forms(self.hub()[1]) if f.get("act") == act), **values)

    def hand(self, act, /, **values):
        return self.post(fields(self.review(act, **values)[1]), step="confirm")

    def lines(self, page_id=TARGET):
        return read(self.notion, D.HAND_SET, page_id).splitlines()


class Drive(Http):  # My Drive / LIFE OS / Résumés: uploads with their checksum, reads, locks; routes answer first
    def __init__(self, routes=None, broken=None):
        super().__init__({"oauth2": {"access_token": "at", "scope": gdrive.SCOPE}, **(routes or {})})
        self.sent, self.files, self.broken, self.trashed, self.no_lock = [], {}, broken or {}, False, False

    def urlopen(self, request, *args, **kwargs):
        url, method, data = request.full_url, request.get_method(), request.data
        self.sent.append((method, url, dict(request.header_items()), data))
        if any(fragment in url for fragment in self.routes):
            return super().urlopen(request)
        if method in self.broken:
            raise http_error(request, self.broken[method])
        if "in+parents" in url:
            return Response({"files": [{"id": "home-1" if "%27root%27" in url else "folder-1"}]})
        if "/upload/" in url:
            _, meta, body = data.split(b"\r\n\r\n", 2)
            body, link = body.rsplit(b"\r\n--", 1)[0], f"https://docs.google.com/document/d/{FID}/edit"
            self.files[FID] = {**json.loads(meta.split(b"\r\n--")[0]), "id": FID, "webViewLink": link}
            self.files[FID]["md5Checksum"] = hashlib.md5(body).hexdigest()
        elif method == "PATCH" and not self.no_lock:
            self.files[FID]["contentRestrictions"] = json.loads(data)["contentRestrictions"]
        return Response({**self.files[FID], "trashed": self.trashed})
