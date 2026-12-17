"""Fail-closed task-start canon routes and receipts.

The Agent Bootstrap index is the source of route names. A gateway handoff contains
only source pointers and revision evidence; canon page bodies and MEMORY.md are
never inserted into a dispatch.
"""

import hashlib
import json
import os
import re
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

from lifeos.platform import figma_revision, source_lookup
from lifeos.platform.notion import notion_pages
from lifeos.platform.notion.notion_adapter import Client, NotionError


BOOTSTRAP_TITLE = "LIFE OS — Agent Bootstrap"
ROUTE_KEYS = {
    "assistant_design": (
        "shared_access_requirements",
        "platform_canon",
        "saturn_protocol",
        "external_resource_catalog",
        "figma_architecture",
    ),
    "ticket_writing": ("ticket_writing",),
    "coding": ("shared_access_requirements", "platform_canon", "development_policy", "implementation"),
    "operations": ("production_contract",),
}
_UUID = re.compile(r"^[0-9a-f]{32}$")
REPO_OWNER, REPO_NAME = "jimmarkunas", "life-os-v7"
NOTION_HOSTS = ("app.notion.com", "www.notion.so", "notion.so")
# A dispatch check reads one page for its route and again for its citation, and two routes can share a page: one GET
# serves them for PAGE_TTL seconds. Everything else is read live on every check.
PAGE_TTL = 5
_LOCK = threading.Lock()
_CLIENTS = {}  # token digest -> (monotonic time, Notion client) shared by one check, at most PAGE_TTL seconds
_BOOTSTRAP = {}  # token digest -> the Agent Bootstrap page id (found once by search, then checked by title)
_INDEX = {}  # token digest -> (page id, revision, parsed index, record): the body is re-read only when it changes
_PAGES = {}  # (token digest, page id) -> (monotonic time, page)
_WHOLE = {}  # (token digest, page id) -> (revision, the page read whole then): read again only when the revision changes


class CanonReadError(ValueError):
    """A required route, page, or complete live revision could not be proved."""


def task_type(text):
    """Classify common task language into the narrow task route in the index."""
    value = str(text or "").lower()
    if re.search(r"\b(write|draft|create)\b.{0,48}\b(ticket|jira issue)\b", value):
        return "ticket_writing"
    if re.search(r"\b(design|architect|configure)\b.{0,48}\b(assistant|agent)\b", value):
        return "assistant_design"
    if re.search(r"\b(deploy|operate|incident|runtime|production)\b", value):
        return "operations"
    if re.search(r"\b(code|coding|implement|fix|build|test|gateway|repo|repository|pr)\b", value):
        return "coding"
    raise CanonReadError("task_type_missing")


def receipt(kind, role_page, memory_pointer, pages):
    """Validate and shape task-start revision evidence; no content is accepted here."""
    if kind not in ROUTE_KEYS or not isinstance(role_page, str) or not role_page.strip():
        raise CanonReadError("role_or_task_type_missing")
    if not isinstance(memory_pointer, str) or not memory_pointer.strip():
        raise CanonReadError("memory_pointer_missing")
    if not isinstance(pages, list) or not pages:
        raise CanonReadError("canon_missing")
    canon = []
    seen = set()
    for page in pages:
        if not isinstance(page, dict):
            raise CanonReadError("canon_incomplete")
        stable_id = page.get("page_id")
        revision = page.get("revision")
        complete = page.get("completeness")
        if not isinstance(stable_id, str) or not stable_id.strip() or stable_id in seen:
            raise CanonReadError("canon_missing")
        if not isinstance(revision, str) or not revision.strip():
            raise CanonReadError("canon_stale")
        if complete != "complete":
            raise CanonReadError("canon_" + str(complete or "incomplete"))
        seen.add(stable_id)
        canon.append({"page_id": stable_id, "revision": revision, "completeness": complete})
    return {
        "task_type": kind,
        "role_page": role_page,
        "memory_page_pointer": memory_pointer,
        "canon": canon,
        "completeness": "complete",
    }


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


def _blob_sha(raw):
    """The git blob id of these bytes: the same revision GitHub reports as blob_sha."""
    return hashlib.sha1(b"blob %d\0" % len(raw) + raw).hexdigest()


def _read_github(github, path):
    try:
        return github(path, "main")
    except source_lookup.LookupError_ as exc:
        raise CanonReadError("canon_" + exc.reason) from None
    except Exception:  # noqa: BLE001 - a failed live read fails closed
        raise CanonReadError("canon_unavailable") from None


def _read_route(client, row, fetch, github=None):
    """Read a routed Notion page, or a repo canon file: live from GitHub main when `github` is given (a gateway release
    has no checkout), else from the running checkout. A repo file's revision is its git blob id, the repository's
    is the commit; both are what source_lookup reports."""
    url = str(row.get("url") or "")
    parsed = urlparse(url)
    if parsed.hostname in ("app.notion.com", "www.notion.so", "notion.so"):
        return _read_complete(client, _page_id(url), fetch)
    if parsed.hostname not in ("github.com", "www.github.com"):
        raise CanonReadError("route_page_missing")
    parts = [part for part in parsed.path.split("/") if part]
    if len(parts) < 2 or parts[0] != REPO_OWNER or parts[1] != REPO_NAME:
        raise CanonReadError("route_page_unknown")
    repo = Path(__file__).resolve().parents[2]
    if len(parts) == 2 and github is not None:
        revision = _read_github(github, "AGENTS.md").get("commit")
        if not isinstance(revision, str) or not revision:
            raise CanonReadError("canon_revision_unavailable")
        return {
            "page_id": "repo:life-os-v7",
            "revision": revision,
            "completeness": "complete",
            "content_sha256": revision,
        }
    if len(parts) == 2:
        try:
            revision = subprocess.run(
                ["git", "-C", str(repo), "rev-parse", "HEAD"], check=True, capture_output=True, text=True, timeout=3
            ).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            raise CanonReadError("canon_revision_unavailable") from None
        if not revision:
            raise CanonReadError("canon_revision_unavailable")
        return {
            "page_id": "repo:life-os-v7",
            "revision": revision,
            "completeness": "complete",
            "content_sha256": revision,
        }
    try:
        blob_index = parts.index("blob")
        path_parts = parts[blob_index + 2 :]
    except (ValueError, IndexError):
        raise CanonReadError("route_page_missing") from None
    rel_path = "/".join(path_parts)
    if not rel_path or ".." in Path(rel_path).parts:
        raise CanonReadError("route_page_missing")
    if github is not None:
        got = _read_github(github, rel_path)
        blob, text = got.get("blob"), got.get("text")
        if not isinstance(blob, str) or not blob or not isinstance(text, str) or not text:
            raise CanonReadError("canon_incomplete")
        return {
            "page_id": "repo:life-os-v7/" + rel_path,
            "revision": blob,
            "completeness": "complete",
            "content_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
        }
    try:
        raw = (repo / rel_path).read_bytes()
    except OSError:
        raise CanonReadError("canon_unavailable") from None
    if not raw:
        raise CanonReadError("canon_incomplete")
    return {
        "page_id": "repo:life-os-v7/" + rel_path,
        "revision": _blob_sha(raw),
        "completeness": "complete",
        "content_sha256": hashlib.sha256(raw).hexdigest(),
    }


def _status_of(page):
    for name, value in (page.get("properties") or {}).items():
        if str(name).lower() not in {"status", "decision", "record role"} or not isinstance(value, dict):
            continue
        status = value.get("select") or value.get("status")
        if isinstance(status, dict) and isinstance(status.get("name"), str):
            return status["name"].strip().lower()
        rich = value.get("rich_text") or value.get("title") or []
        if rich:
            joined = " ".join(item.get("plain_text", "") for item in rich if isinstance(item, dict)).strip().lower()
            if joined:
                return joined
    return None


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


def warm(environ=None):
    """Find the Agent Bootstrap and read the index once, off the request path, so the first dispatch after a restart
    pays no search; a failure here changes nothing (the dispatch reads it again and fails closed itself)."""
    try:
        _current_index(environ)
    except Exception:  # noqa: BLE001 - warming is best effort; every dispatch check is still live and fail-closed
        pass


def _github_revision(url, env):
    """A repo canon source's revision live from GitHub main, one call: a file's blob id, the repository's head commit."""
    parts = [part for part in urlparse(url).path.split("/") if part]
    if len(parts) < 2 or parts[0] != REPO_OWNER or parts[1] != REPO_NAME:
        raise CanonReadError("route_page_unknown")
    base = f"https://api.github.com/repos/{REPO_OWNER}/{REPO_NAME}"
    if len(parts) == 2:
        target, accept = base + "/commits/main", "application/vnd.github.sha"
    else:
        try:
            rel = "/".join(parts[parts.index("blob") + 2 :])
        except ValueError:
            raise CanonReadError("route_page_missing") from None
        if not rel or ".." in Path(rel).parts:
            raise CanonReadError("route_page_missing")
        target, accept = f"{base}/contents/{urllib.parse.quote(rel)}?ref=main", "application/vnd.github.object+json"
    headers = {"Accept": accept, "User-Agent": "life-os-canon-check"}
    token = (env.get("GITHUB_READ_TOKEN") or "").strip()
    if token:
        headers["Authorization"] = "Bearer " + token
    try:
        with urllib.request.urlopen(urllib.request.Request(target, headers=headers), timeout=10) as reply:
            body = reply.read()
    except (OSError, urllib.error.URLError):
        raise CanonReadError("canon_unavailable") from None
    if len(parts) == 2:
        revision = body.decode("ascii", "replace").strip()
    else:
        try:
            got = json.loads(body)
        except ValueError:
            raise CanonReadError("canon_unavailable") from None
        if not isinstance(got, dict) or got.get("type") != "file":
            raise CanonReadError("route_page_missing")
        revision = str(got.get("sha") or "")
    if not re.fullmatch(r"[0-9a-f]{40}", revision):
        raise CanonReadError("canon_revision_unavailable")
    return revision


def resolve_sources(ticket, text, environ=None):
    """Resolve the live index into stable source descriptors for the gateway's validator. A dispatch goes to a coding
    agent, so task language that names no other task type takes the coding route."""
    try:
        kind = task_type(text)
    except CanonReadError:
        kind = "coding"
    _, _, index, bootstrap = _current_index(environ)
    routed = _route_pages(index, kind, str(text or ""), dispatch=True)
    descriptors = [{"stable_id": bootstrap["page_id"], "url": "Agent Bootstrap", "approved": True, "canonical": True}]
    for key, url in routed:
        if key.startswith("component_owner:"):
            owner = next(
                (
                    row
                    for row in index.get("component_owners", [])
                    if isinstance(row, dict) and "component_owner:" + str(row.get("component")) == key
                ),
                {},
            )
            canonical = bool(owner.get("owner"))
            approved = owner.get("approved", True) is True
            stable = "component:" + str(owner.get("component") or "unknown")
        else:
            route = next(
                (row for row in index.get("routes", []) if isinstance(row, dict) and row.get("key") == key), {}
            )
            availability = route.get("availability")
            canonical = availability in (
                "approved_canon",
                "current_document",
                "verify_current_file",
                "requirements_only",
                "check_current_main",
            )
            approved = availability in (
                "approved_canon",
                "current_document",
                "verify_current_file",
                "check_current_main",
            )
            if availability == "requirements_only":
                approved = True  # resolved against the live page's Status property below
            stable = "route:" + key
        descriptors.append({"stable_id": stable, "url": url, "approved": approved, "canonical": canonical})
    return {"ticket": ticket, "task_type": kind, "sources": descriptors}


def read_live_source(source, environ=None):
    """Read one resolved pointer and return live revision/completeness plus its authority flags."""
    if not isinstance(source, dict) or not isinstance(source.get("url"), str):
        raise CanonReadError("route_page_missing")
    env = os.environ if environ is None else environ
    token = (env.get("NOTION_READONLY_TOKEN") or "").strip()
    if not token:
        raise CanonReadError("notion_read_denied")
    client, fetch, index, bootstrap = _current_index(env)
    stable = source.get("stable_id")
    current = None
    if stable == bootstrap["page_id"]:
        current = {"url": "Agent Bootstrap", "approved": True, "canonical": True}
    elif isinstance(stable, str) and stable.startswith("route:"):
        key = stable[len("route:") :]
        current = next(
            (row for row in index.get("routes", []) if isinstance(row, dict) and row.get("key") == key), None
        )
        if current:
            availability = current.get("availability")
            current = {
                **current,
                "approved": availability
                in (
                    "approved_canon",
                    "current_document",
                    "verify_current_file",
                    "check_current_main",
                    "requirements_only",
                ),
                "canonical": availability
                in (
                    "approved_canon",
                    "current_document",
                    "verify_current_file",
                    "check_current_main",
                    "requirements_only",
                ),
            }
    elif isinstance(stable, str) and stable.startswith("component:"):
        name = stable[len("component:") :]
        current = next(
            (
                row
                for row in index.get("component_owners", [])
                if isinstance(row, dict) and row.get("component") == name
            ),
            None,
        )
        if current:
            current = {
                "url": current.get("owner"),
                "approved": current.get("approved", True) is True,
                "canonical": bool(current.get("owner")),
            }
    if current is None or current.get("url") != source.get("url"):
        raise CanonReadError("route_changed")
    source = {**source, **current, "stable_id": stable}
    # The revision is all a citation is checked against: one GET for a Notion page (its last_edited_time, the same
    # value the full reader reports, and its status from the same read), one GitHub call for a repo source.
    status = None
    if stable == bootstrap["page_id"]:
        revision = bootstrap["revision"]
    elif urlparse(source["url"]).hostname in NOTION_HOSTS:
        page = _page(client, _digest(token), _page_id(source["url"]))
        revision, status = _revision(page), _status_of(page)
    elif urlparse(source["url"]).hostname in ("github.com", "www.github.com"):
        revision = _github_revision(source["url"], env)
    elif urlparse(source["url"]).hostname in figma_revision.HOSTS:
        revision = _figma_revision(source["url"], env)
    else:
        raise CanonReadError("route_page_missing")
    approved = source.get("approved") is True
    if status in ("proposed", "draft", "needs verification", "rejected", "superseded", "historical", "reference"):
        approved = False
    elif status in ("approved", "current", "active"):
        approved = True
    return {
        "stable_id": stable,
        "revision": revision,
        "completeness": True,
        "approved": approved,
        "canonical": source.get("canonical") is True,
    }


def _figma_revision(url, env):
    """A Figma canon source's revision live from Figma: the file's current version id. A missing key, file, token or answer fails closed."""
    try:
        return figma_revision.fetch(url, env)["revision"]
    except figma_revision.FigmaError as error:
        raise CanonReadError(
            "canon_" + {"not_configured": "unavailable", "denied": "denied"}.get(error.reason, error.reason)
        ) from None


def _route_pages(index, kind, text, dispatch=False):
    """The must-read (key, url) pairs for one task. A component owner comes from the components the text names; with
    none named, work about the platform, and every gateway dispatch (`dispatch`), takes the platform/runtime owner.
    A route requires only approved canon: a component whose owner the index marks approved: false (a research page)
    is never required, so a task naming it takes the same fallback."""
    routes = {row.get("key"): row for row in index.get("routes", []) if isinstance(row, dict)}
    task_route = next(
        (row for row in index.get("task_type_routes", []) if isinstance(row, dict) and row.get("task_type") == kind),
        None,
    )
    route_keys = task_route.get("must_read") if task_route else None
    sentinels = {"component_owner", "assistant_role"}
    if not route_keys or any(key not in sentinels and key not in routes for key in route_keys):
        raise CanonReadError("task_route_missing")
    selected = [routes[key] for key in route_keys if key not in sentinels]
    if "component_owner" in route_keys:
        lower = text.lower()
        matched = []
        for row in index.get("component_owners", []):
            if not isinstance(row, dict) or not isinstance(row.get("component"), str) or row.get("approved") is False:
                continue
            terms = [term for term in re.findall(r"[a-z0-9_]+", row["component"].lower()) if len(term) > 3]
            if any(term in lower for term in terms):
                matched.append(row)
                selected.append({"key": "component_owner:" + row["component"], "url": row.get("owner")})
        if not matched:
            if dispatch or any(
                word in lower for word in ("gateway", "orchestrator", "dispatch", "runtime", "platform")
            ):
                fallback = next(
                    (
                        row
                        for row in index.get("component_owners", [])
                        if isinstance(row, dict) and "platform/runtime" in str(row.get("component", "")).lower()
                    ),
                    None,
                )
                if fallback:
                    selected.append({"key": "component_owner:" + fallback["component"], "url": fallback.get("owner")})
                    matched.append(fallback)
            if not matched:
                raise CanonReadError("component_owner_missing")
    deduped = {}
    for row in selected:
        key = row.get("key")
        if not isinstance(key, str) or not key or key in deduped:
            continue
        url = row.get("url")
        if not isinstance(url, str) or not url:
            raise CanonReadError("route_page_missing")
        deduped[key] = url
    return list(deduped.items())


_CHILD = re.compile(r"^\[child_page ([0-9a-f-]{32,36}) (.+)\]$")
# the documented path to Jim's vision (assistant rules, Goals and vision): LIFE OS home, Jim & Matt V3, Vision Master (Jim)
VISION_PATH = ("Jim & Matt V3", "Vision Master (Jim)")
NOTION_URL_ID = re.compile(r"([0-9a-f]{8}-?[0-9a-f]{4}-?[0-9a-f]{4}-?[0-9a-f]{4}-?[0-9a-f]{12})$")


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


def _role_page(agent, index):
    name = str(agent or "").lower()
    if any(tag in name for tag in ("codex", "orca-", "app-cc", "vsc-", "claude-code")):
        # The repository's scoped agent instructions are the role master for coding agents.
        return "repo:AGENTS.md"
    role_aliases = {
        "chatgpt": "ChatGPT",
        "claude": "Claude",
        "muse": "Muse",
        "duet": "Duet (Claude preferences)",
        "openclaw": "OpenClaw",
        "hermes": "Hermes main",
        "writer": "Hermes writer",
        "librarian": "Hermes librarian",
    }
    wanted = next((role for token, role in role_aliases.items() if token in name), None)
    if not wanted:
        raise CanonReadError("role_page_missing")
    for row in index.get("role_pages", []):
        if isinstance(row, dict) and row.get("role") == wanted:
            return row.get("url")
    raise CanonReadError("role_page_missing")


def _whole(client, key, page_id, fetch):
    """A Notion page read whole at its current revision (one GET for the revision). A revision's body never changes,
    so the body is read again only when the page's revision does."""
    revision = _revision(_page(client, key, page_id))
    with _LOCK:
        held = _WHOLE.get((key, page_id))
    if held and held[0] == revision:
        return held[1]
    record = _read_complete(client, page_id, fetch)
    with _LOCK:
        _WHOLE[(key, page_id)] = (revision, record)
    return record


def _repo_record(page_id, url, env):
    """A repo canon source live from GitHub main, one call: a gateway release has no checkout to read. A file's
    revision is its blob id and the repository's its head commit; both name the whole content."""
    return {"page_id": page_id, "revision": _github_revision(url, env), "completeness": "complete"}


def _receipt_page(client, key, url, fetch, env):
    if urlparse(url).hostname in NOTION_HOSTS:
        return _whole(client, key, _page_id(url), fetch)
    if urlparse(url).hostname in ("github.com", "www.github.com"):
        parts = [part for part in urlparse(url).path.split("/") if part]
        rel = "/".join(parts[parts.index("blob") + 2 :]) if "blob" in parts else ""
        return _repo_record("repo:life-os-v7" + ("/" + rel if rel else ""), url, env)
    if urlparse(url).hostname in figma_revision.HOSTS:
        revision = _figma_revision(url, env)
        return {"page_id": "figma:" + figma_revision.file_key(url), "revision": revision, "completeness": "complete"}
    raise CanonReadError("route_page_missing")


def task_start_preface(agent, text, environ=None):
    """Return a current, complete routing receipt or fail closed before the dispatch is sent. Every page is current
    and whole; a page unchanged since the last dispatch costs one revision read, never its body again."""
    env = os.environ if environ is None else environ
    token = (env.get("NOTION_READONLY_TOKEN") or "").strip()
    if not token:
        raise CanonReadError("notion_read_denied")
    client, fetch, index, bootstrap = _current_index(env)
    key = _digest(token)
    try:
        kind = task_type(text)
    except CanonReadError:
        kind = "coding"  # a dispatch goes to a coding agent, as resolve_sources routes it
    role = _role_page(agent, index)
    memory_route = next(
        (
            row
            for row in index.get("routes", [])
            if isinstance(row, dict) and row.get("key") == "shared_access_requirements"
        ),
        None,
    )
    if not memory_route:
        raise CanonReadError("memory_pointer_missing")
    memory_pointer = "notion:MEMORY.md"
    # Validate MEMORY.md and the per-role page live, but never include their bodies.
    memory_id = _page_id(index.get("assistant_role", {}).get("memory_pointer"))
    pages = [{k: bootstrap[k] for k in ("page_id", "revision", "completeness")}]
    if role.startswith("https://"):
        pages.append(_whole(client, key, _page_id(role), fetch))
    else:
        repo_path = role[len("repo:") :]
        if not repo_path or ".." in Path(repo_path).parts:
            raise CanonReadError("role_page_missing")
        pages.append(_repo_record(role, f"https://github.com/{REPO_OWNER}/{REPO_NAME}/blob/main/{repo_path}", env))
    pages.append(_whole(client, key, memory_id, fetch))
    for route_key, url in _route_pages(
        index, kind, str(text or ""), dispatch=True
    ):  # every receipt is for a gateway dispatch: no component named takes platform/runtime
        row = dict(_receipt_page(client, key, url, fetch, env))
        if row["page_id"] not in {item["page_id"] for item in pages}:
            row["route"] = route_key
            pages.append(row)
    proof = receipt(kind, role, memory_pointer, pages)
    return (
        "TASK-START CANON RECEIPT (pages read whole; bodies not injected):\n"
        + json.dumps(proof, sort_keys=True, separators=(",", ":"))
        + "\n\n"
    )
