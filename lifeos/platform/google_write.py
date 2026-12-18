"""Narrow Google writes for two named accounts (personal, bytalos), stdlib only, for the governed MCP.

What may be written: Gmail DRAFTS (create, and add or remove user labels), Drive files (create, edit name or text), Calendar
events on the primary calendar (create, update; never attendees), the Tool Inventory tab's B to H (column A read), and one
allowlisted S-06/S-09 row at a time on System Plan (E2E), through the existing after-tick writer (the `drive` scope covers Sheets).
One combined consent per account yields one refresh token
(gmail.modify, drive, calendar.events, calendar.calendarlist.readonly). There is NO route for send, delete, trash, share, permission change or attendee
invite: every request goes through `_allowed`, an explicit method-and-path allowlist, and anything else raises
`route_refused` before a request is built. A POST is sent once; an ambiguous failure is read back by a stable id first (the
Calendar event id, the Drive appProperties marker) and a Gmail draft is never retried. Every write is read back and returns
only a small receipt. An omitted or unknown account is refused before Google is called; the token's owner is checked
against the named account exactly as for reads. A credential is never logged, returned or put in an error. Fixed reasons only."""

import base64
import datetime
import email.message
import hashlib
import json
import re
import secrets
import urllib.error
import urllib.parse
import urllib.request
import zoneinfo

from lifeos.platform.google_read import (
    GMAIL,
    CALENDAR,
    OWNER_SHA256,
    SECRET,
    TOKEN_URL,
    GoogleError,
    check_account,
    _when,
)

DRIVE_API, DRIVE_UPLOAD = (
    "https://www.googleapis.com/drive/v3/files",
    "https://www.googleapis.com/upload/drive/v3/files",
)
WRITE_SCOPES = {
    "https://www.googleapis.com/auth/gmail.modify",
    "https://www.googleapis.com/auth/drive",
    "https://www.googleapis.com/auth/calendar.events",
    "https://www.googleapis.com/auth/calendar.calendarlist.readonly",
}
MIME_ALLOWED = ("text/plain", "text/markdown", "text/csv", "application/json")
FOLDER = "application/vnd.google-apps.folder"
MAX_CONTENT, MAX_DESCRIPTION, MAX_LINE, MAX_RECIPIENTS, MAX_LABELS, MAX_EVENT_DAYS = 20000, 4000, 300, 5, 5, 31
ID = re.compile(r"^[A-Za-z0-9_-]{5,128}$")
EVENT_ID = re.compile(r"^[A-Za-z0-9_-]{5,256}$")
ADDRESS = re.compile(r"^[^\s<>@,;\"'()\[\]\\]+@[^\s<>@,;\"'()\[\]\\]+\.[^\s<>@,;\"'()\[\]\\]+$")
REQUEST_ID = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")
LABEL_NAME = re.compile(r"^[^\x00-\x1f]{1,100}$")
SYSTEM_LABELS = {"TRASH", "SPAM", "DRAFT", "SENT", "INBOX", "UNREAD", "STARRED", "IMPORTANT", "CHAT"}
EVENT_FIELDS = ("summary", "description", "location", "start", "end")

_ID = r"[A-Za-z0-9_-]{5,256}"
SHEETS = "https://sheets.googleapis.com/v4/spreadsheets"
INVENTORY_TAB = "Tool Inventory"
_TAB = re.escape(urllib.parse.quote(f"'{INVENTORY_TAB}'!", safe=""))
INVENTORY_ROWS = 60
DRIFT_TAB = "Drift Check"
_DRIFT = re.escape(urllib.parse.quote(f"'{DRIFT_TAB}'!", safe=""))
DRIFT_ROWS = 400
DRIFT_ROW_PREFIX = "S06-DRIFT:"
PLAN_TAB = "System Plan (E2E)"
_PLAN = re.escape(urllib.parse.quote(f"'{PLAN_TAB}'!", safe=""))
PLAN_ROWS = 400
PLAN_ROW_PREFIX = "S09-GROOM:"


def _sheet(sheet):
    if not isinstance(sheet, str) or not ID.match(sheet):
        raise GoogleError("bad_argument")
    return sheet


# (method, host, path regex, allowed query keys): the only requests this module can make.
ROUTES = (
    ("POST", "oauth2.googleapis.com", r"/token", ()),
    ("GET", "gmail.googleapis.com", r"/gmail/v1/users/me/profile", ()),
    ("GET", "gmail.googleapis.com", r"/gmail/v1/users/me/labels", ()),
    ("GET", "gmail.googleapis.com", rf"/gmail/v1/users/me/(?:messages|drafts)/{_ID}", ("format",)),
    ("POST", "gmail.googleapis.com", r"/gmail/v1/users/me/drafts", ()),
    ("POST", "gmail.googleapis.com", rf"/gmail/v1/users/me/messages/{_ID}/modify", ()),
    ("GET", "www.googleapis.com", r"/drive/v3/files", ("q", "fields", "pageSize")),
    ("GET", "www.googleapis.com", rf"/drive/v3/files/{_ID}", ("fields",)),
    ("POST", "www.googleapis.com", r"/upload/drive/v3/files", ("uploadType", "fields")),
    ("PATCH", "www.googleapis.com", rf"/drive/v3/files/{_ID}", ("fields",)),
    ("PATCH", "www.googleapis.com", rf"/upload/drive/v3/files/{_ID}", ("uploadType", "fields")),
    ("GET", "www.googleapis.com", rf"/calendar/v3/calendars/primary/events/{_ID}", ("fields",)),
    ("POST", "www.googleapis.com", r"/calendar/v3/calendars/primary/events", ("sendUpdates", "fields")),
    ("PATCH", "www.googleapis.com", rf"/calendar/v3/calendars/primary/events/{_ID}", ("sendUpdates", "fields")),
    # the Tool Inventory tab only: read column A, write B1 to H<n>
    ("GET", "sheets.googleapis.com", rf"/v4/spreadsheets/{_ID}/values/{_TAB}A1%3AA[0-9]{{1,2}}", ()),
    ("PUT", "sheets.googleapis.com", rf"/v4/spreadsheets/{_ID}/values/{_TAB}B1%3AH[0-9]{{1,2}}", ("valueInputOption",)),
    # Separate S-06 and S-09 rows to their approved tabs.
    ("GET", "sheets.googleapis.com", rf"/v4/spreadsheets/{_ID}/values/{_DRIFT}A1%3AP[0-9]{{1,3}}", ()),
    ("GET", "sheets.googleapis.com", rf"/v4/spreadsheets/{_ID}/values/{_PLAN}A1%3AP[0-9]{{1,3}}", ()),
    (
        "PUT",
        "sheets.googleapis.com",
        rf"/v4/spreadsheets/{_ID}/values/{_DRIFT}A([0-9]{{1,3}})%3AP\1",
        ("valueInputOption",),
    ),
    (
        "PUT",
        "sheets.googleapis.com",
        rf"/v4/spreadsheets/{_ID}/values/{_PLAN}A([0-9]{{1,3}})%3AP\1",
        ("valueInputOption",),
    ),
)
BODY_KEYS = {  # a mutating request may carry only these top-level JSON keys
    ("POST", "/gmail/v1/users/me/drafts"): {"message"},
    ("POST", "/calendar/v3/calendars/primary/events"): {"id", "summary", "description", "location", "start", "end"},
}


def _allowed(method, url, body=None):
    """Raise `route_refused` unless this exact method, host and path (and query keys, and for a PATCH or draft POST the
    body keys) is on the allowlist. Called before any request is built."""
    parts = urllib.parse.urlparse(url)
    query = urllib.parse.parse_qs(parts.query)
    for verb, host, path, keys in ROUTES:
        if (method, parts.scheme, parts.netloc) == (verb, "https", host) and re.fullmatch(path, parts.path):
            if set(query) - set(keys):
                break
            if "calendar/v3" in path and method != "GET" and query.get("sendUpdates") != ["none"]:
                break  # an event write never emails anyone
            if verb == "PUT" and (
                query.get("valueInputOption") != ["RAW"]
                or not isinstance(body, dict)
                or set(body) - {"range", "majorDimension", "values"}
            ):
                break  # a sheet write is plain values, never formulas
            if "/modify" in path:
                if not isinstance(body, dict) or set(body) - {"addLabelIds", "removeLabelIds"}:
                    break
            if verb == "PATCH" and "/upload/" not in path:
                allowed = {"name"} if "/drive/" in path else {*EVENT_FIELDS}
                if not isinstance(body, dict) or set(body) - allowed:
                    break
            if (method, parts.path) in BODY_KEYS and (
                not isinstance(body, dict) or set(body) - BODY_KEYS[(method, parts.path)]
            ):
                break
            return
    raise GoogleError("route_refused")


def _text(value, limit, required=False):
    if not isinstance(value, str) or (required and not value.strip()) or len(value) > limit:
        raise GoogleError("bad_argument")
    if SECRET.search(value):
        raise GoogleError("content_has_secret")
    return value


def _line(value, limit=MAX_LINE, required=True):
    if _text(value, limit, required) and re.search(r"[\r\n\x00]", value):
        raise GoogleError("bad_argument")
    return value


def _names(value):
    """A comma-separated string -> a list of at most MAX_LABELS distinct names ('' or None -> [])."""
    if value in (None, ""):
        return []
    if not isinstance(value, str):
        raise GoogleError("bad_argument")
    names = [n.strip() for n in value.split(",") if n.strip()]
    if len(names) > MAX_LABELS or len(set(names)) != len(names) or not all(LABEL_NAME.match(n) for n in names):
        raise GoogleError("bad_label")
    return names


def _key(*parts):
    return hashlib.sha256("\x1f".join(str(p) for p in parts).encode()).hexdigest()


def _zone(value):
    try:
        zoneinfo.ZoneInfo(value)
    except Exception:  # noqa: BLE001
        raise GoogleError("bad_timezone") from None
    return value


class GoogleWrite:
    """`creds(account, "write")` -> {"client_id", "client_secret", "refresh_token"} or None (not configured)."""

    def __init__(self, creds, opener=urllib.request.urlopen):
        self.creds, self.opener, self.tokens = creds, opener, {}

    # ---- transport -------------------------------------------------------------------------------------------------
    def _send(self, method, url, body=None, headers=None, data=None, token=None):
        _allowed(method, url, body)
        payload = data if data is not None else (json.dumps(body).encode() if body is not None else None)
        head = {"Accept": "application/json", **(headers or {})}
        if token:
            head["Authorization"] = "Bearer " + token
        if payload is not None and "Content-Type" not in head:
            head["Content-Type"] = "application/json; charset=UTF-8"
        request = urllib.request.Request(url, payload, head, method=method)
        try:
            with self.opener(request, timeout=20) as reply:
                return json.loads(reply.read() or b"null")
        except urllib.error.HTTPError as error:
            text = error.read() if hasattr(error, "read") else b""
            if error.code == 401 or b"invalid_grant" in text:
                raise GoogleError("consent_revoked") from None
            if error.code == 404:
                raise GoogleError("not_found") from None
            if error.code == 409:
                raise GoogleError("conflict") from None
            if error.code == 403 and b"SERVICE_DISABLED" in text:
                raise GoogleError("api_disabled") from None  # the API is off in the login's Cloud project
            if 400 <= error.code < 500:
                raise GoogleError("rejected") from None
            raise GoogleError("outcome_unknown" if method != "GET" else "google_unavailable") from None
        except Exception:  # noqa: BLE001
            raise GoogleError("outcome_unknown" if method != "GET" else "google_unavailable") from None

    def _token(self, account):
        """The account's access token, checked once: all three write scopes granted, and Google reports the named
        account's address (`wrong_account` otherwise). One token serves Gmail, Drive and Calendar."""
        if account not in self.tokens:
            got = self.creds(account, "write")
            if not isinstance(got, dict) or not all(
                isinstance(got.get(k), str) and got[k] for k in ("client_id", "client_secret", "refresh_token")
            ):
                raise GoogleError("not_configured")
            form = urllib.parse.urlencode(
                {
                    "grant_type": "refresh_token",
                    "client_id": got["client_id"],
                    "client_secret": got["client_secret"],
                    "refresh_token": got["refresh_token"],
                }
            ).encode()
            data = self._send(
                "POST", TOKEN_URL, data=form, headers={"Content-Type": "application/x-www-form-urlencoded"}
            )
            if not isinstance(data, dict) or not isinstance(data.get("access_token"), str):
                raise GoogleError("consent_revoked")
            if not WRITE_SCOPES <= set(str(data.get("scope", "")).split()):
                raise GoogleError("scope_missing")
            who = self._send("GET", f"{GMAIL}/profile", token=data["access_token"]) or {}
            address = who.get("emailAddress")
            if (
                not isinstance(address, str)
                or hashlib.sha256(address.strip().lower().encode()).hexdigest() != OWNER_SHA256[account]
            ):
                raise GoogleError("wrong_account")
            self.tokens[account] = data["access_token"]
        return self.tokens[account]

    def _go(self, account, method, url, body=None, **kw):
        return self._send(method, url, body, token=self._token(account), **kw)

    # ---- Gmail -----------------------------------------------------------------------------------------------------
    def _label_ids(self, account, names):
        """User label names -> ids. A system label (INBOX, TRASH, SPAM, DRAFT, SENT...) or an unknown name is refused."""
        if any(n.upper() in SYSTEM_LABELS for n in names):
            raise GoogleError("label_not_allowed")
        if not names:
            return {}
        listed = (self._go(account, "GET", f"{GMAIL}/labels") or {}).get("labels", [])
        users = {l["name"]: l["id"] for l in listed if l.get("type") == "user" and l.get("name") and l.get("id")}
        if any(n not in users for n in names):
            raise GoogleError("label_unknown")
        return {n: users[n] for n in names}

    def gmail_draft_create(self, account, to, subject, body, labels=None, **extra):
        check_account(account)
        _no_extra(extra)
        recipients = [a.strip() for a in str(to if isinstance(to, str) else "").split(",") if a.strip()]
        if not recipients or len(recipients) > MAX_RECIPIENTS or not all(ADDRESS.match(a) for a in recipients):
            raise GoogleError("bad_recipient")
        _line(subject)
        _text(body, MAX_CONTENT)
        wanted = self._label_ids(account, _names(labels))
        message = email.message.EmailMessage()
        message["To"], message["Subject"] = ", ".join(recipients), subject
        message.set_content(body)
        raw = base64.urlsafe_b64encode(message.as_bytes()).decode()
        made = self._go(account, "POST", f"{GMAIL}/drafts", {"message": {"raw": raw}}) or {}
        draft_id, message_id = made.get("id"), (made.get("message") or {}).get("id")
        if not (
            isinstance(draft_id, str) and isinstance(message_id, str) and ID.match(draft_id) and ID.match(message_id)
        ):
            raise GoogleError("outcome_unknown")
        if wanted:
            self._go(account, "POST", f"{GMAIL}/messages/{message_id}/modify", {"addLabelIds": list(wanted.values())})
        back = self._go(account, "GET", f"{GMAIL}/drafts/{draft_id}?format=minimal") or {}
        have = set((back.get("message") or {}).get("labelIds") or [])
        ok = "DRAFT" in have and not have & {"SENT", "TRASH"} and set(wanted.values()) <= have
        return {
            "account": account,
            "service": "gmail",
            "outcome": "draft_created",
            "draft_id": draft_id,
            "message_id": message_id,
            "labels": sorted(wanted),
            "read_back": "verified" if ok else "mismatch",
        }

    def gmail_label_modify(self, account, message_id, add=None, remove=None, **extra):
        check_account(account)
        _no_extra(extra)
        if not isinstance(message_id, str) or not ID.match(message_id):
            raise GoogleError("bad_id")
        adding, removing = _names(add), _names(remove)
        if not adding and not removing or set(adding) & set(removing):
            raise GoogleError("bad_label")
        ids = self._label_ids(account, adding + removing)
        patch = {}
        if adding:
            patch["addLabelIds"] = [ids[n] for n in adding]
        if removing:
            patch["removeLabelIds"] = [ids[n] for n in removing]
        self._go(account, "POST", f"{GMAIL}/messages/{message_id}/modify", patch)
        back = self._go(account, "GET", f"{GMAIL}/messages/{message_id}?format=minimal") or {}
        have = set(back.get("labelIds") or [])
        ok = set(patch.get("addLabelIds", ())) <= have and not set(patch.get("removeLabelIds", ())) & have
        return {
            "account": account,
            "service": "gmail",
            "outcome": "labels_changed",
            "message_id": message_id,
            "added": adding,
            "removed": removing,
            "read_back": "verified" if ok else "mismatch",
        }

    # ---- Drive -----------------------------------------------------------------------------------------------------
    def drive_file_create(self, account, name, mime_type, content, parent_id=None, request_id=None, **extra):
        check_account(account)
        _no_extra(extra)
        _line(name, 200)
        if mime_type not in MIME_ALLOWED:
            raise GoogleError("bad_mime_type")
        _text(content, MAX_CONTENT)
        if parent_id is not None and (not isinstance(parent_id, str) or not ID.match(parent_id)):
            raise GoogleError("bad_id")
        marker = _key(account, _request_id(request_id), name, mime_type, content, parent_id or "")[:40]
        if parent_id:
            folder = self._go(account, "GET", f"{DRIVE_API}/{parent_id}?fields=id,mimeType,trashed") or {}
            if folder.get("mimeType") != FOLDER or folder.get("trashed"):
                raise GoogleError("bad_parent")
        meta = {"name": name, "mimeType": mime_type, "appProperties": {"lifeos_req": marker}}
        if parent_id:
            meta["parents"] = [parent_id]
        boundary = secrets.token_hex(16)
        payload = (
            f"--{boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n{json.dumps(meta)}\r\n"
            f"--{boundary}\r\nContent-Type: {mime_type}; charset=UTF-8\r\n\r\n{content}\r\n--{boundary}--"
        ).encode()
        url = f"{DRIVE_UPLOAD}?uploadType=multipart&fields=id"
        try:
            made = self._go(
                account, "POST", url, data=payload, headers={"Content-Type": f"multipart/related; boundary={boundary}"}
            )
            file_id, outcome = (made or {}).get("id"), "created"
        except GoogleError as error:
            if error.reason != "outcome_unknown":
                raise
            q = urllib.parse.urlencode(
                {
                    "q": f"appProperties has {{ key='lifeos_req' and value='{marker}' }} and trashed = false",
                    "fields": "files(id)",
                    "pageSize": 2,
                }
            )
            found = (self._go(account, "GET", f"{DRIVE_API}?{q}") or {}).get("files", [])
            if len(found) != 1:
                raise  # not proven either way: report, never retry a create
            file_id, outcome = found[0].get("id"), "already_created"
        if not isinstance(file_id, str) or not ID.match(file_id):
            raise GoogleError("outcome_unknown")
        back = self._go(account, "GET", f"{DRIVE_API}/{file_id}?fields=id,name,mimeType,size,trashed") or {}
        ok = (back.get("name"), back.get("mimeType"), int(back.get("size") or -1), bool(back.get("trashed"))) == (
            name,
            mime_type,
            len(content.encode()),
            False,
        )
        return {
            "account": account,
            "service": "drive",
            "outcome": outcome,
            "file_id": file_id,
            "read_back": "verified" if ok else "mismatch",
        }

    def drive_file_update(self, account, file_id, name=None, content=None, **extra):
        check_account(account)
        _no_extra(extra)  # sharing, ownership, trashed, parents: any other field is refused by name
        if not isinstance(file_id, str) or not ID.match(file_id):
            raise GoogleError("bad_id")
        if name is None and content is None:
            raise GoogleError("nothing_to_update")
        if name is not None:
            _line(name, 200)
        if content is not None:
            _text(content, MAX_CONTENT)
        have = self._go(account, "GET", f"{DRIVE_API}/{file_id}?fields=id,mimeType,trashed") or {}
        if have.get("trashed") or have.get("mimeType") not in MIME_ALLOWED:
            raise GoogleError("not_editable")
        if name is not None:
            self._go(account, "PATCH", f"{DRIVE_API}/{file_id}?fields=id", {"name": name})
        if content is not None:
            self._go(
                account,
                "PATCH",
                f"{DRIVE_UPLOAD}/{file_id}?uploadType=media&fields=id",
                data=content.encode(),
                headers={"Content-Type": f"{have['mimeType']}; charset=UTF-8"},
            )
        back = self._go(account, "GET", f"{DRIVE_API}/{file_id}?fields=id,name,mimeType,size,trashed") or {}
        ok = (
            not back.get("trashed")
            and (name is None or back.get("name") == name)
            and (content is None or int(back.get("size") or -1) == len(content.encode()))
        )
        return {
            "account": account,
            "service": "drive",
            "outcome": "updated",
            "file_id": file_id,
            "read_back": "verified" if ok else "mismatch",
        }

    # ---- Calendar --------------------------------------------------------------------------------------------------
    def calendar_event_create(
        self,
        account,
        summary,
        start,
        end,
        timezone,
        description=None,
        location=None,
        attendees=None,
        request_id=None,
        **extra,
    ):
        check_account(account)
        _no_extra(extra)
        _no_attendees(attendees)
        body = _event_body(summary, description, location, start, end, timezone, create=True)
        event_id = (
            "lo" + _key(account, _request_id(request_id), summary, start, end, timezone)[:40]
        )  # hex digits are valid event-id characters
        url = f"{CALENDAR}/calendars/primary/events?sendUpdates=none"
        outcome = "created"
        for attempt in (1, 2):
            try:
                self._go(account, "POST", url, {"id": event_id, **body})
                break
            except GoogleError as error:
                if error.reason not in ("outcome_unknown", "conflict"):
                    raise
                try:  # the id is ours and stable: read it back before anything else
                    self._go(account, "GET", f"{CALENDAR}/calendars/primary/events/{event_id}")
                    outcome = "already_created"
                    break
                except GoogleError as missing:
                    if missing.reason != "not_found" or attempt == 2 or error.reason == "conflict":
                        raise GoogleError("outcome_unknown") from None
        return _event_receipt(self, account, event_id, body, outcome)

    def calendar_event_update(
        self,
        account,
        event_id,
        summary=None,
        start=None,
        end=None,
        timezone=None,
        description=None,
        location=None,
        attendees=None,
        **extra,
    ):
        check_account(account)
        _no_extra(extra)
        _no_attendees(attendees)
        if not isinstance(event_id, str) or not EVENT_ID.match(event_id):
            raise GoogleError("bad_id")
        body = _event_body(summary, description, location, start, end, timezone, create=False)
        if not body:
            raise GoogleError("nothing_to_update")
        now = (
            self._go(account, "GET", f"{CALENDAR}/calendars/primary/events/{event_id}?fields=id,status,attendees/email")
            or {}
        )
        if now.get("status") == "cancelled":
            raise GoogleError("not_editable")
        if now.get("attendees"):
            raise GoogleError("has_attendees")  # an event with guests is never changed from here
        self._go(account, "PATCH", f"{CALENDAR}/calendars/primary/events/{event_id}?sendUpdates=none", body)
        return _event_receipt(self, account, event_id, body, "updated")

    # ---- the Tool Inventory tab -----------------------------------------------------------------------------------
    def inventory_labels(self, account, sheet):
        """-> column A of the Tool Inventory tab (row 1 first), as text."""
        a1 = urllib.parse.quote(f"'{INVENTORY_TAB}'!A1:A{INVENTORY_ROWS}", safe="")
        got = self._go(check_account(account), "GET", f"{SHEETS}/{_sheet(sheet)}/values/{a1}") or {}
        return [str(r[0]) if r else "" for r in got.get("values") or []]

    def inventory_write(self, account, sheet, values):
        """Write `values` (rows of seven text cells) to B1:H<n> of the Tool Inventory tab -> {"range", "cells"}."""
        cells = (
            [c for row in values for c in row]
            if isinstance(values, list) and all(isinstance(r, list) for r in values)
            else []
        )
        if (
            not 0 < len(values or ()) <= INVENTORY_ROWS
            or len(cells) != 7 * len(values)
            or not all(isinstance(c, str) and len(c) <= 2000 for c in cells)
        ):
            raise GoogleError("bad_argument")
        if any(SECRET.search(c) for c in cells):
            raise GoogleError("content_has_secret")
        a1 = f"'{INVENTORY_TAB}'!B1:H{len(values)}"
        url = f"{SHEETS}/{_sheet(sheet)}/values/{urllib.parse.quote(a1, safe='')}?valueInputOption=RAW"
        got = (
            self._go(check_account(account), "PUT", url, {"range": a1, "majorDimension": "ROWS", "values": values})
            or {}
        )
        if not isinstance(got.get("updatedCells"), int):
            raise GoogleError("outcome_unknown")
        return {"range": a1, "cells": got["updatedCells"]}

    # ---- the Drift Check tab: S-06 rows --------------------------------------------------------
    def drift_rows(self, account, sheet):
        a1 = urllib.parse.quote(f"'{DRIFT_TAB}'!A1:P{DRIFT_ROWS}", safe="")
        got = self._go(check_account(account), "GET", f"{SHEETS}/{_sheet(sheet)}/values/{a1}") or {}
        return [[str(c) for c in (r + [""] * 16)[:16]] for r in got.get("values") or []]

    def drift_row_write(self, account, sheet, row, values):
        return self._write_plan_row(account, sheet, row, values, DRIFT_TAB, DRIFT_ROWS, DRIFT_ROW_PREFIX)

    # ---- System Plan (E2E): S-09 groom rows ----------------------------------------------------
    def plan_rows(self, account, sheet):
        a1 = urllib.parse.quote(f"'{PLAN_TAB}'!A1:P{PLAN_ROWS}", safe="")
        got = self._go(check_account(account), "GET", f"{SHEETS}/{_sheet(sheet)}/values/{a1}") or {}
        return [[str(c) for c in (r + [""] * 16)[:16]] for r in got.get("values") or []]

    def plan_row_write(self, account, sheet, row, values):
        return self._write_plan_row(account, sheet, row, values, PLAN_TAB, PLAN_ROWS, PLAN_ROW_PREFIX)

    def _write_plan_row(self, account, sheet, row, values, tab, row_limit, prefix):
        if (
            type(row) is not int
            or not 2 <= row <= row_limit
            or not isinstance(values, list)
            or len(values) != 16
            or not all(isinstance(c, str) and len(c) <= 2000 for c in values)
            or not values[1].startswith(prefix)
        ):
            raise GoogleError("bad_argument")
        if any(SECRET.search(c) for c in values):
            raise GoogleError("content_has_secret")
        if tab == DRIFT_TAB:
            current = self.drift_rows(account, sheet)
        else:
            current = self.plan_rows(account, sheet)
        held = current[row - 1] if row <= len(current) else [""] * 16
        if held[1] != values[1] and any(held):
            raise GoogleError("row_not_ours")
        a1 = f"'{tab}'!A{row}:P{row}"
        url = f"{SHEETS}/{_sheet(sheet)}/values/{urllib.parse.quote(a1, safe='')}?valueInputOption=RAW"
        got = (
            self._go(check_account(account), "PUT", url, {"range": a1, "majorDimension": "ROWS", "values": [values]})
            or {}
        )
        if not isinstance(got.get("updatedCells"), int):
            raise GoogleError("outcome_unknown")
        return {"range": a1, "cells": got["updatedCells"]}


def _no_extra(extra):
    if extra:
        raise GoogleError("field_not_allowed")  # sharing, permissions, ownership, trashed, status, send...


def _no_attendees(attendees):
    if attendees not in (None, "", [], ()):
        raise GoogleError("attendees_refused")  # an invite is an email; none is ever sent from here


def _request_id(value):
    if value is None:
        return ""
    if not isinstance(value, str) or not REQUEST_ID.match(value):
        raise GoogleError("bad_argument")
    return value


def _event_body(summary, description, location, start, end, timezone, create):
    body = {}
    if summary is not None or create:
        body["summary"] = _line(summary, 300)
    if description is not None:
        body["description"] = _text(description, MAX_DESCRIPTION)
    if location is not None:
        body["location"] = _line(location, 300, required=False)
    if create or start is not None or end is not None:
        if start is None or end is None or timezone is None:
            raise GoogleError("bad_window")
        low, high = _when(start), _when(end)
        if not low < high or high - low > datetime.timedelta(days=MAX_EVENT_DAYS):
            raise GoogleError("bad_window")
        zone = _zone(timezone)
        body["start"], body["end"] = {"dateTime": start, "timeZone": zone}, {"dateTime": end, "timeZone": zone}
    elif timezone is not None:
        raise GoogleError("bad_window")
    return body


def _event_receipt(client, account, event_id, body, outcome):
    back = (
        client._go(
            account,
            "GET",
            f"{CALENDAR}/calendars/primary/events/{event_id}?fields=id,status,summary,description,location,attendees/email",
        )
        or {}
    )
    ok = back.get("id") == event_id and back.get("status") != "cancelled" and not back.get("attendees")
    for key in ("summary", "description", "location"):
        ok = ok and (key not in body or back.get(key, "") == body[key])
    return {
        "account": account,
        "service": "calendar",
        "outcome": outcome,
        "event_id": event_id,
        "read_back": "verified" if ok else "mismatch",
    }


OPS = {
    "gmail_draft_create": (
        "Create one Gmail DRAFT in the named account (never sends): to (up to 5 addresses, comma-separated), subject, body text; optional labels (comma-separated names of existing user labels). Returns draft and message ids after reading the draft back.",
        {
            "account": ("str", True),
            "to": ("str", True),
            "subject": ("str", True),
            "body": ("str", True),
            "labels": ("str", False),
        },
    ),
    "gmail_label_modify": (
        "Add or remove existing USER labels (comma-separated names in add, remove) on one Gmail message or draft of the named account. System labels (INBOX, TRASH, SPAM, DRAFT, SENT) are refused. Read back.",
        {"account": ("str", True), "message_id": ("str", True), "add": ("str", False), "remove": ("str", False)},
    ),
    "drive_file_create": (
        "Create one text file in the named Drive account: name, mime_type (text/plain, text/markdown, text/csv or application/json), content (up to 20,000 characters), optional parent_id folder and request_id. A retry with the same inputs cannot create a second file. Never shares. Read back.",
        {
            "account": ("str", True),
            "name": ("str", True),
            "mime_type": ("str", True),
            "content": ("str", True),
            "parent_id": ("str", False),
            "request_id": ("str", False),
        },
    ),
    "drive_file_update": (
        "Rename and/or replace the text of one existing text file in the named Drive account. Sharing, ownership, trash and folder changes are refused. Read back.",
        {"account": ("str", True), "file_id": ("str", True), "name": ("str", False), "content": ("str", False)},
    ),
    "calendar_event_create": (
        "Create one event on the primary calendar of the named account: summary, start and end (RFC 3339 with an offset, at most 31 days apart), timezone (IANA name), optional description, location and request_id. attendees must be empty (no invites). A retry cannot create a second event. No email is sent. Read back.",
        {
            "account": ("str", True),
            "summary": ("str", True),
            "start": ("str", True),
            "end": ("str", True),
            "timezone": ("str", True),
            "description": ("str", False),
            "location": ("str", False),
            "attendees": ("str", False),
            "request_id": ("str", False),
        },
    ),
    "calendar_event_update": (
        "Update fields of one existing event on the primary calendar of the named account (summary, start with end and timezone, description, location). attendees must be empty; an event that has guests is refused. No email is sent. Read back.",
        {
            "account": ("str", True),
            "event_id": ("str", True),
            "summary": ("str", False),
            "start": ("str", False),
            "end": ("str", False),
            "timezone": ("str", False),
            "description": ("str", False),
            "location": ("str", False),
            "attendees": ("str", False),
        },
    ),
}


def run(op, args, state):
    if state["creds"] is None:
        raise GoogleError("not_configured")
    if op not in OPS:
        raise GoogleError("unknown_operation")
    given = dict(args)
    client = GoogleWrite(state["creds"], **({"opener": state["opener"]} if state.get("opener") else {}))
    return getattr(client, op)(given.pop("account"), **given)


def route(op, args, tenant):
    """-> (tenant, action, account, service) for the gate: action `write`, the same `buzz` service the reads use. An
    omitted or unknown account is refused before the gate and Google."""
    account = args.get("account")
    if account not in ("personal", "bytalos"):
        raise GoogleError("account_required" if account is None else "unknown_account")
    return account, "write", account, "buzz"
