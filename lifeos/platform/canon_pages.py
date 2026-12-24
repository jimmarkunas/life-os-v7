"""Resolve stable Notion page names through the Agent Bootstrap index."""

import hashlib
import json
import os
import re
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

from lifeos.platform import source_lookup
from lifeos.platform.notion import notion_pages
from lifeos.platform.notion.notion_adapter import Client, NotionError
from lifeos.platform.notion.notion_ids import configured_id


BOOTSTRAP_TITLE = "LIFE OS — Agent Bootstrap"
_UUID = re.compile(r"^[0-9a-f]{32}$")
REPO_OWNER, REPO_NAME = "jimmarkunas", "life-os-v7"
NOTION_HOSTS = ("app.notion.com", "www.notion.so", "notion.so")
# Reuse the live Bootstrap index briefly between stable page-name lookups.
PAGE_TTL = 5
_LOCK = threading.Lock()
_CLIENTS = {}  # token digest -> (monotonic time, Notion client) shared by one check, at most PAGE_TTL seconds
_BOOTSTRAP = {}  # token digest -> the Agent Bootstrap page id (found or configured once, then checked by title)
_INDEX = {}  # token digest -> (page id, revision, parsed index, record): the body is re-read only when it changes
_PAGES = {}  # (token digest, page id) -> (monotonic time, page)
_CHILD = re.compile(r"^\[child_page ([0-9a-f-]{32,36}) (.+)\]$")
VISION_PATH = ("Jim & Matt V3", "Vision Master (Jim)")
NOTION_URL_ID = re.compile(r"([0-9a-f]{8}-?[0-9a-f]{4}-?[0-9a-f]{4}-?[0-9a-f]{4}-?[0-9a-f]{12})$")


class CanonReadError(ValueError):
    """A stable page name could not be resolved from the live Bootstrap index."""


def _plain_title(page):
    for prop in (page.get("properties") or {}).values():
        if isinstance(prop, dict) and prop.get("type") == "title":
            return "".join(part.get("plain_text", "") for part in prop.get("title", []) if isinstance(part, dict))
    return ""


def _index_text(content):
    match = re.search(r"```json\s*([\s\S]*?)\s*```", content)
    if not match:
        raise CanonReadError("routing_index_incomplete")
    try:
        index = json.loads(match.group(1))
    except (TypeError, ValueError):
        raise CanonReadError("routing_index_incomplete") from None
    if index.get("schema") != "lifeos.navigation.v1":
        raise CanonReadError("routing_index_stale")
    return index


def _page_id(url):
    parsed = urlparse(str(url or ""))
    candidate = (parsed.path.rstrip("/").split("/")[-1] or "").replace("-", "").lower()
    if not _UUID.fullmatch(candidate):
        raise CanonReadError("route_page_missing")
    return candidate


def _read_complete(client, page_id, fetch):
    try:
        got = fetch(page_id)
    except source_lookup.LookupError_ as exc:
        raise CanonReadError("canon_" + exc.reason) from None
    return _complete_record(page_id, got)


def _complete_record(page_id, got):
    text = got.get("text")
    revision = got.get("modified")
    if not isinstance(text, str) or not text.strip() or not revision:
        raise CanonReadError("canon_incomplete")
    if not isinstance(revision, datetime):
        raise CanonReadError("canon_stale")
    now = datetime.now(timezone.utc)
    if revision.tzinfo is None or (now - revision).total_seconds() > 90 * 86400:
        raise CanonReadError("canon_stale")
    return {
        "page_id": page_id,
        "revision": revision.isoformat(),
        "completeness": "complete",
        "content_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
        "title": got.get("title", ""),
    }


def _find_bootstrap(client):
    try:
        results = notion_pages.search_all(
            client,
            BOOTSTRAP_TITLE,
            "page",
            lambda _code: CanonReadError("routing_index_unavailable"),
            incomplete="routing_index_incomplete",
        )
    except CanonReadError:
        raise
    matches = [p for p in results if _plain_title(p) == BOOTSTRAP_TITLE and isinstance(p.get("id"), str)]
    if len(matches) != 1:
        raise CanonReadError("routing_index_missing_or_ambiguous")
    return matches[0]["id"].replace("-", "").lower()


def _digest(token):
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _client_for(token):
    """One client per check: a rate-limited call widens a client's call gap for good (up to 3.2 s), so a client kept
    for the gateway's life would slow every later dispatch after one 429."""
    key, now = _digest(token), time.monotonic()
    with _LOCK:
        held = _CLIENTS.get(key)
        if held is None or now - held[0] >= PAGE_TTL:
            _CLIENTS.clear()
            held = _CLIENTS[key] = (
                now,
                Client(
                    {"NOTION_READONLY_TOKEN": token, "NATIVE_SOURCE": "canon_reading"},
                    token_name="NOTION_READONLY_TOKEN",
                    source_name="NATIVE_SOURCE",
                ),
            )
    return held[1]


def _page(client, key, page_id):
    """One page's properties and last_edited_time (its revision), one GET; refused when missing, archived or in trash."""
    now = time.monotonic()
    with _LOCK:
        held = _PAGES.get((key, page_id))
    if held and now - held[0] < PAGE_TTL:
        return held[1]
    try:
        page = client.get_page(page_id)
    except NotionError:
        raise CanonReadError("canon_unavailable") from None
    if not isinstance(page, dict) or page.get("archived") or page.get("in_trash"):
        raise CanonReadError("canon_missing")
    with _LOCK:
        for old in [k for k, (at, _) in _PAGES.items() if now - at >= PAGE_TTL]:
            _PAGES.pop(old, None)
        _PAGES[(key, page_id)] = (now, page)
    return page


def _revision(page):
    """A page's revision, as the full reader reports it; older than 90 days is stale."""
    try:
        revision = datetime.fromisoformat(str(page.get("last_edited_time")).replace("Z", "+00:00"))
    except ValueError:
        raise CanonReadError("canon_stale") from None
    if revision.tzinfo is None or (datetime.now(timezone.utc) - revision).total_seconds() > 90 * 86400:
        raise CanonReadError("canon_stale")
    return revision.isoformat()


def _current_index(environ=None):
    """The live routing index. The Bootstrap is found by search once, then its revision is read live (one GET) on
    every call; its body is read again only when that revision changes."""
    env = os.environ if environ is None else environ
    token = (env.get("NOTION_READONLY_TOKEN") or "").strip()
    if not token:
        raise CanonReadError("notion_read_denied")
    key, client = _digest(token), _client_for(token)
    fetch = source_lookup.notion_fetch(client)
    page_id, page = _BOOTSTRAP.get(key), None
    if page_id:
        try:
            page = _page(client, key, page_id)
        except CanonReadError:
            page = None
        if page is None or _plain_title(page) != BOOTSTRAP_TITLE:
            page_id = None
    if page_id is None:
        page_id = configured_id("AGENT_BOOTSTRAP_PAGE", env) or None
        if page_id:
            try:
                page = _page(client, key, page_id)
            except CanonReadError:
                page = None
            if page is None or _plain_title(page) != BOOTSTRAP_TITLE:
                page_id = None
        if page_id is None:
            page_id = _find_bootstrap(client)
            page = _page(client, key, page_id)
        with _LOCK:
            _BOOTSTRAP.clear()
            _BOOTSTRAP[key] = page_id
    revision = _revision(page)
    held = _INDEX.get(key)
    if held and held[0] == page_id and held[1] == revision:
        return client, fetch, held[2], held[3]
    try:
        got = fetch(page_id)
    except source_lookup.LookupError_ as exc:
        raise CanonReadError("canon_" + exc.reason) from None
    record = _complete_record(page_id, got)
    index = _index_text(got.get("text") or "")
    with _LOCK:
        _INDEX.clear()
        _INDEX[key] = (page_id, record["revision"], index, record)
    return client, fetch, index, record


def notion_url_id(text):
    """The page id at the end of a Notion link (bare, dashed or after a title slug), or None."""
    parsed = urlparse(str(text or "").strip())
    if parsed.hostname not in NOTION_HOSTS:
        return None
    match = NOTION_URL_ID.search(parsed.path.rstrip("/").lower())
    return match.group(1).replace("-", "") if match else None


def _child(fetch, page_id, title):
    """The one child page of `page_id` whose title is `title` (case aside), from the page's own child markers."""
    try:
        text = fetch(page_id).get("text") or ""
    except source_lookup.LookupError_ as exc:
        raise CanonReadError("canon_" + exc.reason) from None
    found = [
        m.group(1).replace("-", "")
        for m in (_CHILD.match(line.strip()) for line in text.splitlines())
        if m and m.group(2).strip().casefold() == title.casefold()
    ]
    if len(found) != 1:
        raise CanonReadError("route_page_missing")
    return found[0]


def _repo_path(url):
    parts = [part for part in urlparse(url).path.split("/") if part]
    if parts[:2] != [REPO_OWNER, REPO_NAME] or "blob" not in parts:
        raise CanonReadError("route_page_missing")
    rel = "/".join(parts[parts.index("blob") + 2 :])
    if not rel or ".." in Path(rel).parts:
        raise CanonReadError("route_page_missing")
    return rel


def resolve_page(name, environ=None):
    """A source the routing index names -> {"source": "notion", "page_id"} or {"source": "github", "path"}.

    Accepted, case aside: a Notion link; the stable ids the task-start receipt cites (`component:<owner>`,
    `route:<key>`, `notion:MEMORY.md`, the Bootstrap); a route key, component, role (`role:<role>` or the role's name),
    `assistant_role`, `landing_page`; Vision Master by its documented path; or one child page of LIFE OS home by title.
    Anything else, or a name two pages share, is CanonReadError; nothing is searched or guessed."""
    text = str(name or "").strip()
    linked = notion_url_id(text)
    if linked:
        return {"source": "notion", "page_id": linked}
    _, fetch, index, bootstrap = _current_index(environ)
    want = text.casefold()
    for prefix in ("notion:", "page:"):
        if want.startswith(prefix):
            want = want[len(prefix) :].strip()
    url = None
    if want in ("agent bootstrap", BOOTSTRAP_TITLE.casefold(), "bootstrap", "cold_start_page"):
        return {"source": "notion", "page_id": bootstrap["page_id"]}
    role = index.get("assistant_role") or {}
    if want in ("memory.md", "memory", "memory_pointer"):
        url = role.get("memory_pointer")
    elif want in ("assistant_role", "central assistant configuration"):
        url = role.get("source")
    elif want in ("landing_page", "life os home", "home"):
        url = index.get("landing_page")
    elif want in ("vision master", "vision master (jim)", "vision"):
        page = _page_id(index.get("landing_page"))
        for title in VISION_PATH:
            page = _child(fetch, page, title)
        return {"source": "notion", "page_id": page}
    else:
        kind, _, rest = want.partition(":")
        rows = {
            "component": [
                (str(r.get("component", "")), r.get("owner"))
                for r in index.get("component_owners", [])
                if isinstance(r, dict)
            ],
            "route": [(str(r.get("key", "")), r.get("url")) for r in index.get("routes", []) if isinstance(r, dict)],
            "role": [
                (str(r.get("role", "")), r.get("url")) for r in index.get("role_pages", []) if isinstance(r, dict)
            ],
        }
        kinds = [kind] if rest and kind in rows else list(rows)
        key = rest.strip() if rest and kind in rows else want
        hits = {u for k in kinds for label, u in rows[k] if label.casefold() == key and u}
        if len(hits) > 1:
            raise CanonReadError("route_page_ambiguous")
        url = next(iter(hits), None)
        if url is None and not (rest and kind in rows):
            return {"source": "notion", "page_id": _child(fetch, _page_id(index.get("landing_page")), want)}
    if not isinstance(url, str) or not url:
        raise CanonReadError("route_page_missing")
    if urlparse(url).hostname in ("github.com", "www.github.com"):
        return {"source": "github", "path": _repo_path(url)}
    return {"source": "notion", "page_id": _page_id(url)}
