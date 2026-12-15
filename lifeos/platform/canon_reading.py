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
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

from lifeos.platform import source_lookup
from lifeos.platform.notion import notion_pages
from lifeos.platform.notion.notion_adapter import Client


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


def _read_route(client, row, fetch):
    """Read a routed Notion page or verify a repo canon file from the running checkout."""
    url = str(row.get("url") or "")
    parsed = urlparse(url)
    if parsed.hostname in ("app.notion.com", "www.notion.so", "notion.so"):
        return _read_complete(client, _page_id(url), fetch)
    if parsed.hostname not in ("github.com", "www.github.com"):
        raise CanonReadError("route_page_missing")
    parts = [part for part in parsed.path.split("/") if part]
    if len(parts) < 2 or parts[0] != "jimmarkunas" or parts[1] != "life-os-v7":
        raise CanonReadError("route_page_unknown")
    repo = Path(__file__).resolve().parents[2]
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
    try:
        raw = (repo / rel_path).read_bytes()
    except OSError:
        raise CanonReadError("canon_unavailable") from None
    if not raw:
        raise CanonReadError("canon_incomplete")
    digest = hashlib.sha256(raw).hexdigest()
    return {
        "page_id": "repo:life-os-v7/" + rel_path,
        "revision": digest,
        "completeness": "complete",
        "content_sha256": digest,
    }


def _live_status(client, source):
    """Return an explicit Notion status when present, else None for sources governed by the index."""
    try:
        page_id = _page_id(source.get("url"))
        page = client.get_page(page_id)
    except Exception:  # noqa: BLE001 - a status lookup failure is handled as unknown by the caller
        return None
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
            client, BOOTSTRAP_TITLE, "page", lambda _code: CanonReadError("routing_index_unavailable")
        )
    except CanonReadError:
        raise
    matches = [p for p in results if _plain_title(p) == BOOTSTRAP_TITLE and isinstance(p.get("id"), str)]
    if len(matches) != 1:
        raise CanonReadError("routing_index_missing_or_ambiguous")
    return matches[0]["id"].replace("-", "").lower()


def _current_index(environ=None):
    env = os.environ if environ is None else environ
    token = (env.get("NOTION_READONLY_TOKEN") or "").strip()
    if not token:
        raise CanonReadError("notion_read_denied")
    client = Client(
        {"NOTION_READONLY_TOKEN": token, "NATIVE_SOURCE": "canon_reading"},
        token_name="NOTION_READONLY_TOKEN",
        source_name="NATIVE_SOURCE",
    )
    fetch = source_lookup.notion_fetch(client)
    page_id = _find_bootstrap(client)
    got = _read_complete(client, page_id, fetch)
    content = fetch(page_id).get("text")
    if not isinstance(content, str):
        raise CanonReadError("routing_index_incomplete")
    return client, fetch, _index_text(content), got


def resolve_sources(ticket, text, environ=None):
    """Resolve the live index into stable source descriptors for the gateway's validator."""
    kind = task_type(text)
    _, _, index, bootstrap = _current_index(environ)
    routed = _route_pages(index, kind, str(text or ""))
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
    fetch = source_lookup.notion_fetch(client)
    result = bootstrap if stable == bootstrap["page_id"] else _read_route(client, source, fetch)
    status = (
        _live_status(client, source)
        if stable != bootstrap["page_id"]
        and urlparse(source["url"]).hostname in ("app.notion.com", "www.notion.so", "notion.so")
        else None
    )
    approved = source.get("approved") is True
    if status in ("proposed", "draft", "needs verification", "rejected", "superseded", "historical", "reference"):
        approved = False
    elif status in ("approved", "current", "active"):
        approved = True
    return {
        "stable_id": source.get("stable_id") or result["page_id"],
        "revision": result["revision"],
        "completeness": result["completeness"],
        "approved": approved,
        "canonical": source.get("canonical") is True,
    }


def _route_pages(index, kind, text):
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
            if not isinstance(row, dict) or not isinstance(row.get("component"), str):
                continue
            terms = [term for term in re.findall(r"[a-z0-9_]+", row["component"].lower()) if len(term) > 3]
            if any(term in lower for term in terms):
                matched.append(row)
                selected.append({"key": "component_owner:" + row["component"], "url": row.get("owner")})
        if not matched:
            if any(word in lower for word in ("gateway", "orchestrator", "dispatch", "runtime", "platform")):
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


def task_start_preface(agent, text, environ=None):
    """Return a current, complete routing receipt or fail closed before the dispatch is sent."""
    env = os.environ if environ is None else environ
    token = (env.get("NOTION_READONLY_TOKEN") or "").strip()
    if not token:
        raise CanonReadError("notion_read_denied")
    client = Client(
        {"NOTION_READONLY_TOKEN": token, "NATIVE_SOURCE": "canon_reading"},
        token_name="NOTION_READONLY_TOKEN",
        source_name="NATIVE_SOURCE",
    )
    fetch = source_lookup.notion_fetch(client)
    bootstrap_id = _find_bootstrap(client)
    bootstrap = _read_complete(client, bootstrap_id, fetch)
    index = _index_text(fetch(bootstrap_id)["text"])
    kind = task_type(text)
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
    pages = [bootstrap]
    if role.startswith("https://"):
        pages.append(_read_complete(client, _page_id(role), fetch))
    else:
        repo_path = role[len("repo:") :]
        repo_root = Path(__file__).resolve().parents[2]
        try:
            role_bytes = (repo_root / repo_path).read_bytes()
        except OSError:
            raise CanonReadError("role_page_missing") from None
        pages.append({"page_id": role, "revision": hashlib.sha256(role_bytes).hexdigest(), "completeness": "complete"})
    pages.append(_read_complete(client, memory_id, fetch))
    for key, url in _route_pages(index, kind, str(text or "")):
        route = {"url": url}
        row = _read_route(client, route, fetch)
        if row["page_id"] not in {item["page_id"] for item in pages}:
            row["route"] = key
            pages.append(row)
    proof = receipt(kind, role, memory_pointer, pages)
    return (
        "TASK-START CANON RECEIPT (pages read whole; bodies not injected):\n"
        + json.dumps(proof, sort_keys=True, separators=(",", ":"))
        + "\n\n"
    )
