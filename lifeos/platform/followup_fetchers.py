"""Read-only fetchers behind the Followup readers: per source, GET only, from the checkpoint, at most MAX_ROWS + 1 rows.
`build_fetchers(environ)` -> {source: fetch(credential_ref, since)}: only that source's CREDENTIAL_NAMES, fixed error
codes, no TGP mail. Jira's token can write, so its client is GET-only (a test pins it). Outlook tokens rotate in a store."""

from datetime import datetime, timedelta, timezone
import functools
import json
import math
import re
import types
import urllib.parse

from lifeos.platform import followup_readers as readers, gcal, gmail_adapter as gmail, outlook, todoist
from lifeos.platform.jira import jira_adapter as jira
from lifeos.platform.notion import notion_adapter

SOURCES = ("jira", "calendar", "gmail", "outlook", "todoist", "notion", "interview_os")
TENANTS, MAX_ROWS, INCOMPLETE = readers.TENANTS, readers.MAX_ROWS, "FOLLOWUP_LISTING_INCOMPLETE"
LOOKBACK_DAYS, NOTION_LOOKBACK_DAYS, CALENDAR_AHEAD_DAYS, MAX_PAGES, MARGIN = 7, 1, 30, 10, timedelta(minutes=5)
JIRA_ENV = ("JIRA_BASE_URL", "JIRA_EMAIL", "JIRA_API_TOKEN")
JIRA_PROJECTS = {"personal": ("JFM", "LIFE"), "bytalos": ("BAD", "BPP")}
OUTLOOK_SCOPES, NOT_USED = outlook.SCOPES, {("outlook", "bytalos"), ("todoist", "bytalos")}
SLOTS, OUTLOOK_LABELS, STORED_TOKENS = {("outlook", "personal"): 2}, {1: "personal", 2: "work"}, {"outlook"}
TGP_ADDRESS = re.compile(r"(?<![a-z0-9-])(?:[a-z0-9-]+\.)*tgpinternational\.com(?![a-z0-9-])", re.I)
GMAIL_HEADERS = tuple("Subject From To Cc Reply-To Sender Return-Path Resent-From Resent-To Delivered-To".split())
GMAIL_HEADERS += tuple("X-Forwarded-For X-Forwarded-To X-Original-From X-Original-To X-Original-Sender".split())
OUTLOOK_TRACE = {name.lower() for name in GMAIL_HEADERS[4:]}  # the routing headers, from Reply-To on
OUTLOOK_PEOPLE = ("from", "sender", "toRecipients", "ccRecipients", "replyTo")
OUTLOOK_FIELDS = ",".join(("id", "receivedDateTime", "subject", "webLink", *OUTLOOK_PEOPLE, "internetMessageHeaders"))
# the credential name of a (source, workspace, slot), a source or a (source, workspace); else FOLLOWUP_<S>_<W>_TOKEN
NAMES = {"jira": "JIRA_API_TOKEN", "calendar": "GCAL_SERVICE_ACCOUNT_JSON", "notion": "NOTION_API_TOKEN"}
NAMES |= {"interview_os": "NOTION_API_TOKEN", ("gmail", "personal"): "GMAIL_OAUTH_REFRESH_TOKEN"}
NAMES[("gmail", "bytalos")] = "FOLLOWUP_GMAIL_BYTALOS_READONLY_REFRESH"
NAMES |= {("outlook", "personal", n): label for n, label in OUTLOOK_LABELS.items()}
CREDENTIAL_NAMES = {
    (s, t, n): NAMES.get((s, t, n)) or NAMES.get(s) or NAMES.get((s, t), f"FOLLOWUP_{s}_{t}_TOKEN".upper())
    for s in SOURCES
    for t in TENANTS
    if (s, t) not in NOT_USED
    for n in range(1, SLOTS.get((s, t), 1) + 1)
}
_SHARED = {name for name in CREDENTIAL_NAMES.values() if list(CREDENTIAL_NAMES.values()).count(name) > 1}
GRANT_REFS = {key: (f"{name}:{key[0]}.{key[1]}" if name in _SHARED else name) for key, name in CREDENTIAL_NAMES.items()}
NEW_NAMES = sorted({name for name in CREDENTIAL_NAMES.values() if name.startswith("FOLLOWUP_")})
REUSED_NAMES = sorted({name for key, name in CREDENTIAL_NAMES.items() if key[0] not in STORED_TOKENS} - set(NEW_NAMES))
ACCOUNT_NAMES = {  # interview_os is INTERVIEW
    (s, t, n): f"FOLLOWUP_ACCOUNT_{s.upper().removesuffix('_OS')}_{t.upper()}" + (f"_{n}" if (s, t) in SLOTS else "")
    for s, t, n in CREDENTIAL_NAMES
}
_BY_REF = {ref: key for key, ref in GRANT_REFS.items()}


class FetchError(RuntimeError):
    """The message is always a fixed code."""


def missing(environ):  # the environment-held names (every source but the stored Outlook tokens) that are unset
    return sorted(name for name in {*NEW_NAMES, *REUSED_NAMES} if not (environ.get(name) or "").strip())


def _guarded(self, base, name, allowed, /, *args, **kwargs):  # FOLLOWUP_READ_ONLY unless `allowed` (None: never)
    if allowed is None or not allowed(*args, **kwargs):
        raise FetchError("FOLLOWUP_READ_ONLY")
    return getattr(base, name)(self, *args, **kwargs)


def _read_only(title, base, guards, **members):
    guarded = {name: functools.partialmethod(_guarded, base, name, ok) for name, ok in guards.items()}
    return type(title, (base,), guarded | members)


def _gmail_ok(method, url, body=None, form=None, auth=True):  # GET, or the token refresh, which sends no auth
    return method == "GET" or (method == "POST" and url == gmail.TOKEN_URL and not auth)


def _notion_ok(method, path, body=None):  # GET, search and data-source queries
    return method == "GET" or (method == "POST" and re.fullmatch(r"/search|/data_sources/(?:.*/)?query", path, re.S))


def _calendar_init(self, service_account_json, calendar_id, **kwargs):
    gcal.GoogleCalendar.__init__(self, service_account_json, calendar_id, scope=gcal.SCOPE_READONLY, **kwargs)


def _metadata(self, message_id):  # a message's time and the headers the reader needs; never the body
    query = "&".join("metadataHeaders=" + urllib.parse.quote(name) for name in GMAIL_HEADERS)
    quoted = urllib.parse.quote(str(message_id), safe="")
    return self._request("GET", f"{gmail.API}/messages/{quoted}?format=metadata&{query}")


_get_only = lambda method, *_args, **_kwargs: method == "GET"  # noqa: E731
ReadOnlyJira = _read_only("ReadOnlyJira", jira.Jira, {"request": _get_only, "post": None})
ReadOnlyOutlook = _read_only("ReadOnlyOutlook", outlook.Outlook, {"_request": _get_only})
ReadOnlyCalendar = _read_only("ReadOnlyCalendar", gcal.GoogleCalendar, {"request": _get_only}, __init__=_calendar_init)
ReadOnlyGmail = _read_only("ReadOnlyGmail", gmail.Gmail, {"_request": _gmail_ok}, message_metadata=_metadata)
ReadOnlyNotion = _read_only("ReadOnlyNotion", notion_adapter.Client, {"call": _notion_ok, "call_once": None})
FACTORIES = {"jira": ReadOnlyJira, "calendar": ReadOnlyCalendar, "gmail": ReadOnlyGmail, "outlook": ReadOnlyOutlook}
_notion_client = lambda secret: ReadOnlyNotion({"T": secret, "S": "search"}, token_name="T", source_name="S")  # noqa: E731
FACTORIES |= {"todoist": todoist.Todoist, "notion": _notion_client, "interview_os": _notion_client}


def _stored(name, *args):  # the private Outlook refresh-token store: load by label, save a rotated token
    from lifeos.platform import db, outlook_tokens  # noqa: PLC0415

    with db.connect() as connection:
        return getattr(outlook_tokens, name)(connection, *args)


DB_TOKENS = types.SimpleNamespace(load=functools.partial(_stored, "load"), save=functools.partial(_stored, "save"))


def _config(environ, name):
    if value := (environ.get(name) or "").strip():
        return value
    raise FetchError("FOLLOWUP_CONFIG_MISSING")


def _start(since, now, days=LOOKBACK_DAYS):
    return (since - MARGIN) if since else now - timedelta(days=days)


def _utc(text):
    text = re.sub(r"([+-]\d{2})(\d{2})$", r"\1:\2", text.replace("Z", "+00:00")) if isinstance(text, str) else None
    parsed = datetime.fromisoformat(text) if text is not None else None
    return parsed.astimezone(timezone.utc).isoformat() if parsed and parsed.tzinfo else None


def _pages(get, items, cursor_key, last):  # each page's `items`, at most MAX_PAGES; `last(page, cursor)` ends the read
    cursor = None
    for _ in range(MAX_PAGES):
        page = get(cursor)
        if not isinstance(page, dict) or not isinstance(page.get(items), list):
            raise FetchError(INCOMPLETE)
        yield page[items]
        if last(page, cursor := page.get(cursor_key)):
            return
        if not isinstance(cursor, str) or not cursor:
            raise FetchError(INCOMPLETE)
    raise FetchError(INCOMPLETE)


ENDED_STATUSES = frozenset({"done", "cancelled", "canceled", "closed", "resolved", "won't do"})
JIRA_KEY = re.compile(r"^[A-Z][A-Z0-9]+-\d{1,7}$")
STATUS_KEYS = 100  # tickets one status call asks for


def jira_ended(fields):
    """True when a ticket is finished: its status category is Done (Cancelled included), or it carries a resolution."""
    status = fields.get("status") if isinstance(fields, dict) else None
    status = status if isinstance(status, dict) else {}
    category = status.get("statusCategory") if isinstance(status.get("statusCategory"), dict) else {}
    name = str(status.get("name") or "").casefold()
    return category.get("key") == "done" or name in ENDED_STATUSES or bool(fields.get("resolution"))


def _jira_status(make, environ, tenant, secret, keys):
    """{key: "done" | "open"} for the tickets asked, in one GET; a ticket that is not returned is left out (unknown)."""
    asked = sorted({k for k in keys if JIRA_KEY.match(str(k)) and k.split("-")[0] in JIRA_PROJECTS[tenant]})
    if not asked:
        return {}
    client = make(_config(environ, "JIRA_BASE_URL"), _config(environ, "JIRA_EMAIL"), secret)
    query = {
        "jql": f"key in ({', '.join(asked[:STATUS_KEYS])})",
        "fields": "status,resolution",
        "maxResults": STATUS_KEYS,
    }
    page = client.get("/rest/api/3/search/jql", query)
    if not isinstance(page, dict) or not isinstance(page.get("issues"), list):
        raise FetchError(INCOMPLETE)
    out = {}
    for issue in page["issues"]:
        key = issue.get("key") if isinstance(issue, dict) else None
        if key in asked:
            out[key] = "done" if jira_ended(issue.get("fields") or {}) else "open"
    return out


def _todoist_status(make, environ, tenant, secret, keys):
    """{task id: "done" | "open"}: a task gone from the complete list of open tasks is finished (completed or deleted)."""
    tasks = make(secret).tasks(MAX_ROWS + 1)
    if len(tasks) > MAX_ROWS:
        raise FetchError(INCOMPLETE)  # a list that may be cut proves nothing about a missing task
    open_ids = {str(t.get("id")) for t in tasks}
    return {str(k): "open" if str(k) in open_ids else "done" for k in keys}


def _read_jira(make, environ, tenant, secret, since, now):
    client = make(_config(environ, "JIRA_BASE_URL"), _config(environ, "JIRA_EMAIL"), secret)
    keys, minutes = JIRA_PROJECTS[tenant], math.ceil((now - _start(since, now)).total_seconds() / 60)
    jql = f"project in ({', '.join(keys)}) AND (assignee = currentUser() OR reporter = currentUser()) AND updated >= -{minutes}m ORDER BY updated ASC"
    query, rows = {"jql": jql, "fields": "summary,updated,duedate,status,resolution", "maxResults": 100}, []
    get = lambda token: client.get("/rest/api/3/search/jql", {**query, **({"nextPageToken": token} if token else {})})  # noqa: E731
    for issues in _pages(get, "issues", "nextPageToken", lambda page, token: page.get("isLast", not token)):
        for issue in issues:
            key = issue.get("key") if isinstance(issue, dict) else None
            if isinstance(key, str) and key.split("-")[0] in keys:
                f = issue.get("fields") or {}
                ended = jira_ended(f)
                f = {"updated": _utc(f.get("updated")), "summary": f.get("summary"), "duedate": f.get("duedate")}
                rows.append({"key": key, "fields": {**f, **({"ended": True} if ended else {})}})
        if len(rows) > MAX_ROWS:
            break
    return rows


def _read_calendar(make, environ, tenant, secret, since, now):
    client = make(secret, _config(environ, f"FOLLOWUP_GCAL_{tenant.upper()}_CALENDAR_ID"))
    low, high = now - timedelta(days=LOOKBACK_DAYS), now + timedelta(days=CALENDAR_AHEAD_DAYS)
    events = client.list_events(low.isoformat(), high.isoformat())
    return [{**{k: e.get(k) for k in ("id", "htmlLink", "summary")}, "updated": _utc(e.get("updated"))} for e in events]


def _gmail_ids(client, low, high):
    # the oldest part of [low, high) (epoch seconds) with at most MAX_ROWS messages, so the checkpoint advances
    ids = client.list_ids(f"after:{low}", limit=MAX_ROWS + 1)
    fits, fit_ids, over = low, [], (high if len(ids) > MAX_ROWS else low)  # narrow only when the window overflows
    while over - fits > 1:
        middle = (fits + over) // 2
        found = client.list_ids(f"after:{low} before:{middle}", limit=MAX_ROWS + 1)
        fits, fit_ids, over = (middle, found, over) if len(found) <= MAX_ROWS else (fits, fit_ids, middle)
    return fit_ids or ids


def _read_gmail(make, environ, tenant, secret, since, now):
    app = (_config(environ, "GMAIL_OAUTH_CLIENT_ID"), _config(environ, "GMAIL_OAUTH_CLIENT_SECRET"))
    if secret.startswith("{"):
        try:
            secret = str(json.loads(secret).get("refresh_token") or "").strip()
        except (ValueError, AttributeError):
            secret = ""
    if not secret:
        raise FetchError("FOLLOWUP_CREDENTIAL_MISSING")
    client, rows = make(*app, secret), []
    for message_id in _gmail_ids(client, int(_start(since, now).timestamp()), int(now.timestamp()) + 1):
        reply = client.message_metadata(message_id)
        if not isinstance(reply, dict):
            raise FetchError(INCOMPLETE)
        headers = [h for h in (reply.get("payload") or {}).get("headers") or [] if isinstance(h, dict)]
        subject = [h.get("value") for h in headers if str(h.get("name")).lower() == "subject"]
        routing = [h.get("value") for h in headers if str(h.get("name")).lower() != "subject"]
        if any(TGP_ADDRESS.search(str(value)) for value in routing if value):
            continue
        try:
            at = datetime.fromtimestamp(int(reply["internalDate"]) / 1000, timezone.utc).isoformat()
        except (KeyError, TypeError, ValueError, OverflowError, OSError):
            at = None
        link = f"https://mail.google.com/mail/u/0/#all/{urllib.parse.quote(str(message_id), safe='')}"
        rows.append({"id": str(reply.get("id") or message_id), "link": link, "at": at, "subject": (subject or [""])[0]})
    return rows


def _read_outlook(make, environ, tenant, secret, since, now, save=None):
    client, rows = make(_config(environ, "OUTLOOK_CLIENT_ID"), secret, save), []
    start = _start(since, now).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    for m in client.messages(folder="inbox", since=start, limit=MAX_ROWS + 1, fields=OUTLOOK_FIELDS):
        entries = [e for k in OUTLOOK_PEOPLE for e in (m.get(k) if isinstance(m.get(k), list) else [m.get(k)])]
        texts = [((e or {}).get("emailAddress") or {}).get("address") if isinstance(e, dict) else None for e in entries]
        headers = [h for h in m.get("internetMessageHeaders") or [] if isinstance(h, dict)]
        texts += [h.get("value") for h in headers if str(h.get("name")).lower() in OUTLOOK_TRACE]
        if not any(TGP_ADDRESS.search(str(text)) for text in texts if text):
            at = _utc(m.get("receivedDateTime"))
            rows.append({"id": m.get("id"), "link": m.get("webLink"), "at": at, "subject": m.get("subject")})
    return rows


_WHO = r"[A-Z][a-z][A-Za-z'\-]*(?: [A-Z][a-z][A-Za-z'\-]*){0,2}"
_OWES = {  # a sentence of the description that says who owes whom, by the label it must agree with
    "owed-by-jim": re.compile(
        rf"(?:^|[.!?\n])\s*(Jim owes )({_WHO})\b(?! [A-Z]|\s*(?:,|&|/|and\b|or\b)\s*[A-Z])([^.!?\n]*)"
    ),
    "owed-to-jim": re.compile(rf"(?:^|[.!?\n])\s*()({_WHO})( owes Jim\b[^.!?\n]*)"),
}


def _stated(task):
    """The one sentence of the description that says who owes whom, with the full name; else the title as it is. One full
    name in the title completes a first name. Two parties or two promises in it leave the title."""
    title, labels = task.get("content"), task.get("labels")
    if not isinstance(title, str) or not isinstance(labels, list):
        return title
    description = task.get("description")
    if not isinstance(description, str):
        return title
    labels = {x.lower() for x in labels if isinstance(x, str)}
    found = [hit for label in labels & set(_OWES) for hit in _OWES[label].findall(description)]
    if len(found) != 1 or len(re.findall(r"\bowes?\b", "".join(found[0]))) != 1:
        return title
    before, name, after = found[0]
    full = {name} if " " in name else set(re.findall(rf"\b{re.escape(name)} [A-Z][a-z][A-Za-z'\-]*", title))
    return before + full.pop() + after if len(full) == 1 else title


def _read_todoist(make, environ, tenant, secret, since, now):
    rows = []
    for t in make(secret).tasks(MAX_ROWS + 1):
        url = f"https://app.todoist.com/app/task/{urllib.parse.quote(str(t.get('id')), safe='')}"
        row = {"id": t.get("id"), "url": url, "updated_at": _utc(t.get("updated_at") or t.get("added_at"))}
        due = (t.get("due") or {}).get("date") if isinstance(t.get("due"), dict) else None
        rows.append(row | {"content": _stated(t), "labels": t.get("labels") or [], "due": due})
    return rows


def _notion(time_key):  # search returns every edited page, so a first Notion read looks back NOTION_LOOKBACK_DAYS
    def read(make, environ, tenant, secret, since, now):
        client, start, rows = make(secret), _start(since, now, NOTION_LOOKBACK_DAYS), []
        try:  # the bot behind this token, whose own edits are skipped; None when unreadable
            own = client.call("GET", "/users/me").get("id")
            own = own if isinstance(own, str) else None
        except Exception:  # noqa: BLE001
            own = None
        body = {"page_size": 100, "filter": {"property": "object", "value": "page"}}
        body["sort"] = {"direction": "descending", "timestamp": "last_edited_time"}
        get = lambda cursor: client.call("POST", "/search", {**body, **({"start_cursor": cursor} if cursor else {})})  # noqa: E731
        for results in _pages(get, "results", "next_cursor", lambda page, _cursor: not page.get("has_more")):
            for item in results:
                edited = _utc(item.get("last_edited_time")) if isinstance(item, dict) else None
                if edited is not None and datetime.fromisoformat(edited) < start:
                    return rows
                if edited is None or (own and (item.get("last_edited_by") or {}).get("id") == own):
                    continue
                props = (item.get("properties") or {}).values()
                props = [p for p in props if isinstance(p, dict) and p.get("type") == "title"]
                parts = (props[0].get("title") or []) if props else []
                title = "".join(str(part.get("plain_text") or "") for part in parts if isinstance(part, dict))
                rows.append({"id": item.get("id"), "url": item.get("url"), time_key: edited, "title": title})
                if len(rows) > MAX_ROWS:
                    return rows
        return rows

    return read


READ = {"jira": _read_jira, "calendar": _read_calendar, "gmail": _read_gmail, "outlook": _read_outlook}
READ |= {"todoist": _read_todoist, "notion": _notion("last_edited_time"), "interview_os": _notion("at")}


def _fetch(source, environ, make, now, store, credential_ref, since):
    key, read = _BY_REF.get(credential_ref), READ[source]
    if key is None or key[0] != source:
        raise FetchError("FOLLOWUP_CREDENTIAL_NOT_ALLOWED")
    if source in STORED_TOKENS:
        secret = (store.load(credential_ref) or "").strip()
        read = functools.partial(read, save=lambda token, label=credential_ref: store.save(label, token))
    else:
        secret = (environ.get(CREDENTIAL_NAMES[key]) or "").strip()
        if not secret and source == "calendar" and gcal.keyless_available(environ):
            secret = gcal.KEYLESS  # the calendar key is retired; the job signs in with its OIDC token
    if not secret:
        raise FetchError("FOLLOWUP_CREDENTIAL_MISSING")
    rows = read(make[source], environ, key[1], secret, since, now())[: MAX_ROWS + 1]
    if readers.SECRET.search(repr(rows)):
        raise FetchError("FOLLOWUP_SECRET_IN_REPLY")
    return rows


STATUS = {"jira": _jira_status, "todoist": _todoist_status}


def _status(source, environ, make, credential_ref, keys):
    key = _BY_REF.get(credential_ref)
    if key is None or key[0] != source:
        raise FetchError("FOLLOWUP_CREDENTIAL_NOT_ALLOWED")
    secret = (environ.get(CREDENTIAL_NAMES[key]) or "").strip()
    if not secret:
        raise FetchError("FOLLOWUP_CREDENTIAL_MISSING")
    return STATUS[source](make[source], environ, key[1], secret, keys)


def build_status(environ, factories=None):
    """{source: status(credential_ref, keys) -> {key: "done" | "open"}}: GET only, the same credential as the read."""
    make = {**FACTORIES, **(factories or {})}
    return {s: functools.partial(_status, s, environ, make) for s in STATUS}


def build_fetchers(environ, factories=None, clock=None, token_store=None):
    """{source: fetch(credential_ref, since)}; `environ` is read at call time, `factories` replace the clients."""
    make, now = {**FACTORIES, **(factories or {})}, clock or (lambda: datetime.now(timezone.utc))
    return {s: functools.partial(_fetch, s, environ, make, now, token_store or DB_TOKENS) for s in SOURCES}
