"""Value-blind Notion credential detection helpers.

All matches are transient. Public results contain only category and location metadata; never values or excerpts.
"""

from __future__ import annotations

import hashlib
import os
import re
import json
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timedelta, timezone
from typing import Any, Iterator

from lifeos.platform import limits
from lifeos.platform.notion import notion_pages
from lifeos.platform.notion.notion_adapter import Client, NotionError


@dataclass(frozen=True)
class Detection:
    category: str
    location: str


_ASSIGNMENT = re.compile(
    r"(?i)\b(password|passwd|passphrase|api[_-]?key|client[_-]?secret|access[_-]?token|refresh[_-]?token|secret|token)"
    r"\b\s*[:=]\s*(?:\"([^\"\n]+)\"|'([^'\n]+)'|([^\s,;]+))"
)
_SIGNED_URL = re.compile(r"https?://[^\s]*[?&]X-Amz-Expires=[^\s]*", re.I)
_PRIVATE_KEY = re.compile(r"-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----")
_URL_CREDENTIALS = re.compile(r"(?i)\b[a-z][a-z0-9+.-]*://[^\s/@:]+:[^\s/@]+@[^\s/]+")
_TOKEN_PATTERNS = (
    ("token", re.compile(r"\bghp_[A-Za-z0-9]{20,}\b")),
    ("token", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b")),
    ("token", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{16,}\b")),
    ("token", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("token", re.compile(r"\bsk-[A-Za-z0-9_-]{20,}\b")),
)
_RECOVERY_CONTEXT = re.compile(r"(?i)\b(recovery|backup)\s+codes?\b")
_RECOVERY_CODE = re.compile(r"\b(?:\d{4}[- ]?){1,3}\d{4}\b")
_PLACEHOLDER = re.compile(
    r"(?i)^(?:<[^>]*>|\{[^}]*\}|your[_ -].*|example.*|sample.*|replace[_ -].*|change[_ -]?me|dummy.*|"
    r"placeholder.*|redacted.*|test(?:[_ -].*)?|none|null|not[_ -]?set|x{3,}|\.\.\.)$"
)
_ATTACHMENT_TYPES = {"file", "image", "pdf", "audio", "video"}


@dataclass(frozen=True)
class Finding:
    finding_id: str
    source_title: str
    source_url: str
    location: str
    category: str
    activity_status: str = "unknown"
    bitwarden_status: str = "unknown"
    confidence: str = "suspected"
    recommended_action: str = "review"
    remediation_status: str = "pending"


@dataclass
class Coverage:
    complete: bool = False
    pages_scanned: int = 0
    pages_unchanged: int = 0
    archived_pages_seen: int = 0
    trashed_pages_seen: int = 0
    data_sources_scanned: int = 0
    blocks_scanned: int = 0
    attachments_unverified: int = 0
    api_calls: int = 0
    elapsed_seconds: float = 0.0
    unverified: list[str] = field(default_factory=list)

    def mark(self, reason: str) -> None:
        if reason not in self.unverified:
            self.unverified.append(reason)


@dataclass(frozen=True)
class AuditReport:
    findings: tuple[Finding, ...]
    coverage: Coverage
    manifest: dict[str, Any] = field(default_factory=dict, compare=False)

    def as_dict(self) -> dict[str, Any]:
        return {"findings": [asdict(item) for item in self.findings], "coverage": asdict(self.coverage)}


class AuditError(RuntimeError):
    """Fixed audit failure codes only; never include request bodies or source content."""


class ClientPool:
    """Several Notion clients (one per integration token) used as one. Each call goes to a token that is free, and holds that token's lock for the whole
    call, so a token never exceeds its own rate (its Client paces itself) while the tokens work side by side."""

    def __init__(self, clients: list[Any]) -> None:
        self._lanes = [(client, threading.Lock()) for client in clients]
        self._turn = 0
        self._pick = threading.Lock()

    def _use(self, name: str, *args: Any) -> Any:
        with self._pick:
            start, self._turn = self._turn, self._turn + 1
        lanes = self._lanes[start % len(self._lanes) :] + self._lanes[: start % len(self._lanes)]
        for client, lock in lanes:
            if lock.acquire(blocking=False):
                break
        else:
            client, lock = lanes[0]
            lock.acquire()
        try:
            return getattr(client, name)(*args)
        finally:
            lock.release()

    def call(self, method: str, path: str, body: Any = None) -> Any:
        return self._use("call", method, path, body)

    def call_once(self, method: str, path: str, body: Any = None) -> Any:
        return self._use("call_once", method, path, body)

    def get_page(self, page_id: Any) -> Any:
        return self._use("get_page", page_id)

    def query_data_source(self, source_id: str | None = None, body: dict[str, Any] | None = None) -> Any:
        return self._use("query_data_source", source_id, body)

    @property
    def calls(self) -> int:
        return sum(getattr(client, "calls", 0) for client, _ in self._lanes)


SCAN_TOKEN_NAMES = ("NOTION_SCAN_TOKEN_1", "NOTION_SCAN_TOKEN_2", "NOTION_SCAN_TOKEN_3", "NOTION_SCAN_TOKEN_4")


def scan_clients(environ=os.environ) -> list[Any]:
    """One Client per scan token present, else the one existing token. Only a count of tokens is ever reported."""
    names = [name for name in SCAN_TOKEN_NAMES if (environ.get(name) or "").strip()]
    if not names:
        return [Client(environ, allow_missing_source=True)]
    return [Client(environ, token_name=name, allow_missing_source=True) for name in names]


class _Audit:
    def __init__(
        self,
        client: Any,
        workers: int = 1,
        progress=None,
        state: dict | None = None,
        since: str = "",
        max_calls: int = 0,
        max_seconds: float = 0,
    ) -> None:
        self.client = client
        self.old = (state or {}).get("pages", {}) if isinstance((state or {}).get("pages", {}), dict) else {}
        sources = (state or {}).get("data_sources")
        self.old_sources = sources if isinstance(sources, dict) else {}
        # since: read only what was edited after this time (search newest first, rows filtered); "" reads everything
        self.since, self.max_calls, self.max_seconds = since, max_calls, max_seconds
        self.new: dict[str, dict] = {}
        self.sources: dict[str, dict] = {}
        self.gaps: list[list[str]] = []
        self.local = threading.local()
        self.workers, self.progress = max(1, workers), progress
        self.lock = threading.RLock()
        self.pending, self.done = 0, threading.Condition(self.lock)
        self.pool = ThreadPoolExecutor(max_workers=self.workers)
        self.started = time.monotonic()
        self.finished = threading.Event()
        self.coverage = Coverage()
        self._mark("notion_search_cannot_prove_complete_inventory")
        self._mark("search_index_may_change_during_pagination")
        self._mark("downstream_stores_and_page_history_not_scanned")
        self.seen_pages: set[str] = set()
        self.seen_blocks: set[str] = set()
        self.seen_sources: set[str] = set()
        self.findings: dict[tuple[str, str, str], Finding] = {}
        self.refill = links_fill(self.old)

    @staticmethod
    def _parent(item: dict[str, Any]) -> list[str]:
        """-> [type, id] of an item's parent, ids only (`workspace` has none)."""
        parent = item.get("parent") if isinstance(item.get("parent"), dict) else {}
        kind = str(parent.get("type") or "unknown")
        found = parent.get(kind)
        return [kind[:30], found if isinstance(found, str) and re.fullmatch(r"[0-9a-fA-F-]{32,36}", found) else ""]

    def _gap(self, kind: str, ident: str) -> None:
        with self.lock:
            self.gaps.append([kind, ident])

    def _mark(self, reason: str) -> None:
        with self.lock:
            self.coverage.mark(reason)

    def _count(self, name: str, amount: int = 1) -> None:
        with self.lock:
            setattr(self.coverage, name, getattr(self.coverage, name) + amount)

    def _submit(self, work, *args) -> None:
        with self.lock:
            self.pending += 1

        def run() -> None:
            try:
                work(*args)
            except Exception:
                self._mark("scan_task_failed_unverified")
            finally:
                with self.done:
                    self.pending -= 1
                    self.done.notify_all()

        self.pool.submit(run)

    def _report(self) -> None:
        if self.progress:
            self.progress(
                self.coverage.pages_scanned,
                self.coverage.blocks_scanned,
                getattr(self.client, "calls", 0),
                time.monotonic() - self.started,
                self.pending,
            )

    def _tick(self) -> None:
        """Counts-only progress every 15 seconds while the scan runs, so a slow or stuck run is visible from the first minute."""
        while self.pool is not None and not self.finished.wait(15):
            self._report()

    def _wait(self) -> None:
        with self.done:
            while not self.done.wait_for(lambda: self.pending == 0, timeout=15):
                self._report()
        self._report()

    @staticmethod
    def _fail(code: str) -> AuditError:
        return AuditError(code)

    def _page_stream(self, fetch):
        return notion_pages.pages(
            fetch,
            self._fail,
            "pagination_incomplete",
            repeat="pagination_cursor_repeated",
            capped="pagination_capped",
            limit=None,
            read="notion_read_failed",
        )

    def _request_coverage(self, response: dict[str, Any], kind: str) -> None:
        status = response.get("request_status")
        if status is None:
            return
        if not isinstance(status, dict) or status.get("type") != "complete" or status.get("incomplete_reason"):
            self._mark(f"{kind}_results_incomplete")

    def _metadata(self, value: Any, fallback: str) -> str:
        if not isinstance(value, str) or not value:
            return fallback
        return "[redacted metadata]" if scan_text(value, "metadata") else value

    def _title(self, page: dict[str, Any]) -> str:
        return page_title(page)

    def _add(self, page_id: str, title: str, url: str, detection: Detection) -> None:
        # Titles and raw URLs are content fields; never echo them, even when no pattern matched.
        normalized_id = page_id.replace("-", "")
        safe_url = (
            f"https://www.notion.so/{normalized_id}"
            if re.fullmatch(r"[0-9a-fA-F]{32}", normalized_id)
            else "[source link unavailable]"
        )
        safe_location = self._metadata(detection.location, "[location redacted]")
        key = (page_id, detection.location, detection.category)
        found = getattr(self.local, "found", None)
        if found is not None:
            found.append((detection.location, detection.category))
        self.findings.setdefault(
            key,
            Finding(
                finding_id="",
                source_title="[page title withheld]",
                source_url=safe_url,
                location=safe_location,
                category=detection.category,
            ),
        )

    def _scan_value(self, page_id: str, title: str, url: str, location: str, text: str) -> None:
        for detection in scan_text(text, location):
            self._add(page_id, title, url, detection)

    def _scan_fields(self, page_id: str, title: str, url: str, value: Any, location: str) -> None:
        for field_location, text in _iter_text_fields(value, location):
            self._scan_value(page_id, title, url, field_location, text)

    def _scan_page(self, page_hint: dict[str, Any]) -> None:
        page_id = page_hint.get("id")
        if not isinstance(page_id, str) or not page_id:
            self._mark("page_without_identifier_unverified")
            return
        with self.lock:
            if page_id in self.seen_pages:
                return
            self.seen_pages.add(page_id)
        if page_hint.get("in_trash") or page_hint.get("is_archived"):
            self._gone(page_id, page_hint)
            return
        self._submit(self._scan_page_now, page_hint, page_id)

    def _gone(self, page_id: str, page_hint: dict[str, Any]) -> None:
        # Jim, Dec 1 2026: trashed and archived pages are counted, not read (their content is not live, and Notion refuses their blocks)
        self._count("trashed_pages_seen" if page_hint.get("in_trash") else "archived_pages_seen")
        with self.lock:
            self.new[page_id] = {
                "edited": str(page_hint.get("last_edited_time") or "")[:30],
                "ok": False,
                "findings": [],
                "children": [],
                "parent": self._parent(page_hint),
                "created": str(page_hint.get("created_time") or "")[:30],
                "blocks": 0,
                "chars": 0,
                "depth": 0,
                "trashed": bool(page_hint.get("in_trash")),
                "archived": bool(page_hint.get("is_archived")),
            }
        self._mark("trashed_and_archived_page_content_not_read")

    def _over_budget(self) -> bool:
        calls = int(getattr(self.client, "calls", 0) or 0)
        late = self.max_seconds and time.monotonic() - self.started > self.max_seconds
        if (self.max_calls and calls >= self.max_calls) or late:
            self._mark("budget_exceeded_unverified")
            return True
        return False

    def _room(self) -> bool:
        """A page read again only to fill the web-link marker waits while the run has used half its calls or time, so
        the fill never pushes a run over its limits (a run over them saves nothing)."""
        calls = int(getattr(self.client, "calls", 0) or 0)
        if self.max_calls and calls >= self.max_calls / 2:
            return False
        return not (self.max_seconds and time.monotonic() - self.started >= self.max_seconds / 2)

    def _keep(self, page_id: str, before: dict, tried: bool = False) -> None:
        """Keep an unchanged page's saved record and its findings. A fill read that failed counts a try, so a page that
        always fails moves behind the others instead of holding its place in the first LINKS_FILL_PER_RUN."""
        self._count("pages_scanned")
        self._count("pages_unchanged")
        for location, category in before.get("findings", []):
            self._add(page_id, "", "", Detection(category, location))
        with self.lock:
            self.new[page_id] = {**before, "fill_tries": int(before.get("fill_tries") or 0) + 1} if tried else before

    def _scan_page_now(self, page_hint: dict[str, Any], page_id: str) -> None:
        before = self.old.get(page_id)
        refill = page_id in self.refill and isinstance(before, dict)
        if refill and not isinstance(page_hint.get("properties"), dict) and not self._room():
            self._keep(page_id, before)  # no room left for the fill: the old record stays, the run still saves
            return
        if self._over_budget():
            return
        if isinstance(
            page_hint.get("properties"), dict
        ):  # a search or data-source result is already the whole page object: no second read
            page = page_hint
        else:
            try:
                page = self.client.get_page(page_id)
            except Exception:
                page = page_hint
                self._mark("page_fetch_failed_unverified")
                self._gap("page_fetch_failed", page_id)
                if refill:
                    self._keep(page_id, before, tried=True)
                    return
        if not isinstance(page, dict):
            self._mark("page_response_unverified")
            return
        if page.get("in_trash") or page.get("is_archived"):  # trashed or archived since its record was saved
            self._gone(page_id, page)
            return

        edited = page.get("last_edited_time") if isinstance(page.get("last_edited_time"), str) else ""
        if (
            edited
            and isinstance(before, dict)
            and before.get("edited") == edited
            and before.get("ok") is True
            and not remeasure(before)
            and not (page_id in self.refill and self._room())
        ):
            self._keep(page_id, before)
            for child in [] if self.since else before.get("children", []):  # an edited child is found by search itself
                if isinstance(child, str):
                    self._scan_page({"id": child})
            return
        self.local.found, self.local.children, self.local.ok, self.local.links = [], [], True, []
        self.local.blocks, self.local.chars, self.local.depth = 0, 0, 0
        self.local.chars = char_count(page.get("properties", {}), "properties")
        self._count("pages_scanned")
        if page.get("is_archived"):
            self._count("archived_pages_seen")
        if page.get("in_trash"):
            self._count("trashed_pages_seen")
        title = self._title(page)
        url = page.get("url") if isinstance(page.get("url"), str) else ""
        self._scan_value(page_id, title, url, "title", title)
        self._scan_value(page_id, title, url, "source_url", url)
        self._scan_fields(page_id, title, url, page.get("properties", {}), "properties")
        self._scan_fields(page_id, title, url, page.get("title", []), "title")
        self._scan_attachments(page.get("properties", {}))
        self._scan_blocks(page_id, title, url)
        if refill and not self.local.ok and before.get("edited") == edited:
            self._keep(page_id, before, tried=True)  # not read completely: the old record stays, without the marker
            self._gap("blocks_incomplete", page_id)
            return
        if edited:
            with self.lock:
                self.new[page_id] = {
                    "edited": edited,
                    "ok": bool(self.local.ok),
                    "findings": sorted(set(self.local.found)),
                    "children": sorted(set(self.local.children)),
                    "parent": self._parent(page),
                    "created": str(page.get("created_time") or "")[:30],
                    "blocks": self.local.blocks,
                    "chars": self.local.chars,
                    "chars_v": CHARS_VERSION,
                    "depth": self.local.depth,
                    "trashed": bool(page.get("in_trash")),
                    "archived": bool(page.get("is_archived")),
                    "title_key": title_key(title),
                    "title_v": TITLE_VERSION,
                    "links_v": LINKS_VERSION,
                    "links": sorted(set(self.local.links) - {page_id.replace("-", "").lower()}),
                }
        if not self.local.ok:
            self._gap("blocks_incomplete", page_id)

    def _scan_attachments(self, value: Any) -> None:
        if isinstance(value, dict):
            if value.get("type") in _ATTACHMENT_TYPES or isinstance(value.get("files"), list):
                self._count("attachments_unverified")
                self._mark("attachment_content_not_extracted")
            for child in value.values():
                self._scan_attachments(child)
        elif isinstance(value, list):
            for child in value:
                self._scan_attachments(child)

    def _scan_blocks(self, parent_id: str, title: str, url: str, depth: int = 1) -> None:
        try:
            for response in notion_pages.children(
                self.client,
                parent_id,
                self._fail,
                incomplete="pagination_incomplete",
                repeat="pagination_cursor_repeated",
                read="notion_read_failed",
            ):
                self._request_coverage(response, "block")
                for index, block in enumerate(response["results"]):
                    if not isinstance(block, dict):
                        self._mark("malformed_block_unverified")
                        continue
                    block_id = block.get("id")
                    with self.lock:
                        if isinstance(block_id, str) and block_id in self.seen_blocks:
                            continue
                        if isinstance(block_id, str):
                            self.seen_blocks.add(block_id)
                    self._count("blocks_scanned")
                    if getattr(self.local, "blocks", None) is not None:
                        self.local.blocks += 1
                        self.local.chars += char_count(block, "blocks")
                        self.local.depth = max(self.local.depth, depth)
                    block_type = block.get("type")
                    if block_type in _ATTACHMENT_TYPES:
                        self._count("attachments_unverified")
                        self._mark("attachment_content_not_extracted")
                    self._scan_fields(parent_id, title, url, block, f"blocks[{index}]")
                    if getattr(self.local, "links", None) is not None:
                        self.local.links.extend(page_links(block))
                    if block_type == "child_page" and isinstance(block_id, str):
                        if getattr(self.local, "children", None) is not None:
                            self.local.children.append(block_id)
                        self._scan_page({"id": block_id})
                    elif block_type == "child_database" and isinstance(block_id, str):
                        self._discover_database(block_id)
                    elif block.get("has_children") and isinstance(block_id, str):
                        self._scan_blocks(block_id, title, url, depth + 1)
        except Exception:
            if getattr(self.local, "ok", None) is not None:
                self.local.ok = False
            self._mark("block_tree_incomplete_unverified")

    def _discover_database(self, database_id: str) -> None:
        if not re.fullmatch(r"[0-9a-fA-F-]{32,36}", database_id):
            self._mark("database_identifier_invalid_unverified")
            return
        try:
            database = self.client.call("GET", f"/databases/{database_id.replace('-', '')}")
        except Exception:
            self._mark("database_schema_unavailable_unverified")
            return
        if not isinstance(database, dict):
            self._mark("database_schema_unavailable_unverified")
            return
        data_sources = database.get("data_sources")
        if not isinstance(data_sources, list) or not data_sources:
            self._mark("database_data_sources_unavailable_unverified")
            return
        for source in data_sources:
            if isinstance(source, dict):
                self._scan_data_source(source)

    def _scan_data_source(self, source: dict[str, Any]) -> None:
        source_id = source.get("id")
        if not isinstance(source_id, str) or not source_id:
            self._mark("data_source_without_identifier_unverified")
            return
        with self.lock:
            if source_id in self.seen_sources:
                return
            self.seen_sources.add(source_id)
        self._count("data_sources_scanned")
        source_title = "".join(text for _, text in _iter_text_fields(source.get("title", []), "title"))
        self._scan_fields(source_id, source_title, "", source, "schema")
        if source.get("in_trash") or source.get("is_archived"):  # Notion refuses a trashed source's rows: listed only
            with self.lock:
                self.sources[source_id] = {"parent": self._parent(source), "rows": 0, "ok": True, "trashed": True}
            return

        def fetch(cursor):
            body: dict[str, Any] = {"page_size": limits.NOTION_PAGE_SIZE}
            if self.since:
                body["filter"] = {"timestamp": "last_edited_time", "last_edited_time": {"on_or_after": self.since}}
            if cursor:
                body["start_cursor"] = cursor
            return self.client.query_data_source(source_id, body)

        record = {"parent": self._parent(source), "rows": 0, "ok": True}
        try:
            for response in self._page_stream(fetch):
                self._request_coverage(response, "data_source")
                for row in response["results"]:
                    if isinstance(row, dict):
                        record["rows"] += 1
                        self._scan_page(row)
                    else:
                        self._mark("malformed_data_source_row_unverified")
        except Exception:
            record["ok"] = False
            self._gap("data_source_rows_incomplete", source_id)
            self._mark("data_source_rows_incomplete_unverified")
        with self.lock:
            self.sources[source_id] = record

    def _search(self, kind: str, in_trash: bool) -> None:
        body = {
            "page_size": limits.NOTION_PAGE_SIZE,
            "filter": {"property": "object", "value": kind},
        }
        if in_trash:
            body["filter"]["in_trash"] = True
        # every data source is still listed (its rows are filtered), and so is all of the trash: trashing a page leaves
        # its last-edited time alone, so a trash list cut at the checkpoint would miss pages trashed since the last run
        newest_first = bool(self.since) and kind == "page" and not in_trash
        if newest_first:
            body["sort"] = {"direction": "descending", "timestamp": "last_edited_time"}

        def fetch(cursor):
            payload = dict(body)
            if cursor:
                payload["start_cursor"] = cursor
            return self.client.call("POST", "/search", payload)

        try:
            for response in self._page_stream(fetch):
                self._request_coverage(response, "search")
                older = False
                for item in response["results"]:
                    if newest_first and isinstance(item, dict) and str(item.get("last_edited_time") or "") < self.since:
                        older = True  # everything after this was edited before the checkpoint
                        break
                    if not isinstance(item, dict):
                        self._mark("malformed_search_item_unverified")
                    elif kind == "page":
                        self._scan_page(item)
                    else:
                        self._scan_data_source(item)
                if older or self._over_budget():
                    break
        except Exception:
            self._mark("search_results_incomplete_unverified")

    def run(self, seed_pages=(), seed_data_sources=()) -> AuditReport:
        for page in seed_pages:
            if isinstance(page, dict):
                self._scan_page(page)
            elif isinstance(page, str):
                self._scan_page({"id": page})
            else:
                self._mark("invalid_page_seed_unverified")
        for source in seed_data_sources:
            if isinstance(source, dict):
                self._scan_data_source(source)
            elif isinstance(source, str):
                self._scan_data_source({"id": source})
            else:
                self._mark("invalid_data_source_seed_unverified")

        ticker = threading.Thread(target=self._tick, daemon=True)
        ticker.start()
        for kind in ("page", "data_source"):
            for in_trash in (False, True):
                self._search(kind, in_trash)
        if self.since:  # a page that could not be read last time is tried again, edited or not
            for page_id, before in list(self.old.items()):
                if isinstance(before, dict) and (before.get("ok") is False or remeasure(before)):
                    if not before.get("trashed") and not before.get("archived"):
                        self._scan_page({"id": page_id})  # failed last time, or a large page counted the old way
        for page_id in sorted(self.refill):  # unchanged, but read before links by web address were counted
            self._scan_page({"id": page_id})
        self._wait()
        self.pool.shutdown(wait=True)
        self.finished.set()
        self.coverage.api_calls = int(getattr(self.client, "calls", 0) or 0)
        self.coverage.elapsed_seconds = round(time.monotonic() - self.started, 1)

        ordered = sorted(
            self.findings.values(),
            key=lambda item: (item.source_url, item.source_title, item.location, item.category),
        )
        numbered = tuple(replace(item, finding_id=f"F-{index:05d}") for index, item in enumerate(ordered, 1))
        self.coverage.unverified = sorted(set(self.coverage.unverified))
        if self.since:  # pages not edited since the checkpoint keep their last record
            self.new = {**{k: v for k, v in self.old.items() if k not in self.new}, **self.new}
            # search does not list every data source every time; one it skips keeps its record, so its rows keep
            # their parent (and with it any protection)
            self.sources = {**{k: v for k, v in self.old_sources.items() if k not in self.sources}, **self.sources}
        manifest = {
            "pages": self.new,
            "data_sources": self.sources,
            "gaps": sorted({tuple(g) for g in self.gaps}),
            "search_may_be_incomplete": True,
        }
        return AuditReport(numbered, self.coverage, manifest)


def checkpoint_of(state: dict | None) -> str:
    """Where an incremental run starts: the saved checkpoint, else the newest edit the saved records know of, less an
    hour for search-index lag. "" (read everything) when there is no record at all."""
    pages = (state or {}).get("pages") if isinstance((state or {}).get("pages"), dict) else {}
    mark = str((state or {}).get("checkpoint") or "") or max(
        (str(r.get("edited") or "") for r in pages.values() if isinstance(r, dict)), default=""
    )
    try:
        moment = datetime.fromisoformat(mark.replace("Z", "+00:00"))
    except ValueError:
        return ""
    return (moment - timedelta(hours=1)).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


INCOMPLETE = ("scanner_failed_unverified", "search_results_incomplete_unverified", "budget_exceeded_unverified")


def audit_workspace(
    client: Any,
    seed_pages=(),
    seed_data_sources=(),
    workers: int = 1,
    progress=None,
    state: dict | None = None,
    incremental: bool = False,
    max_calls: int = 0,
    max_seconds: float = 0,
) -> AuditReport:
    """Scan reachable Notion content in memory and return metadata only.

    Notion Search is not a complete inventory API, so coverage.complete remains false unless a future implementation
    accepts and verifies an independent inventory source. With incremental=True only pages edited since the state's
    checkpoint are read; the checkpoint moves forward only after a run that read everything it set out to.
    """
    try:
        started = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
        since = checkpoint_of(state) if incremental else ""
        audit = _Audit(client, workers, progress, state, since, max_calls, max_seconds)
        report = audit.run(seed_pages, seed_data_sources)
        if state is not None and not set(INCOMPLETE) & set(report.coverage.unverified):
            state["pages"] = audit.new
            state["data_sources"] = audit.sources
            state["checkpoint"] = started
        return report
    except Exception:
        coverage = Coverage()
        coverage.mark("scanner_failed_unverified")
        coverage.mark("notion_search_cannot_prove_complete_inventory")
        coverage.mark("downstream_stores_and_page_history_not_scanned")
        return AuditReport((), coverage)


def load_state(path: str) -> dict:
    """The last run's per-page record ({page id: edited time, whether it was read completely, finding categories and places, child ids}), or empty. Metadata only."""
    try:
        with open(path) as handle:
            state = json.load(handle)
        return state if isinstance(state, dict) and isinstance(state.get("pages"), dict) else {"pages": {}}
    except (OSError, ValueError, TypeError):
        return {"pages": {}}


def save_state(path: str, state: dict) -> None:
    """Replace the state file whole (owner-only), so an interrupted run never leaves half a file."""
    temporary = f"{path}.tmp"
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as handle:
        json.dump(state, handle, sort_keys=True)
    os.replace(temporary, path)


def main(client: Any | None = None, stdout=None) -> int:
    """Print metadata-only JSON; errors are fixed codes and raw source objects are never printed."""
    output = stdout or sys.stdout
    try:
        clients = [] if client is not None else scan_clients()
        active_client = client or (ClientPool(clients) if len(clients) > 1 else clients[0])

        def progress(pages: int, blocks: int, calls: int, seconds: float, pending: int = 0) -> None:
            print(
                f"progress pages={pages} blocks={blocks} calls={calls} pending={pending} seconds={seconds:.0f}",
                file=sys.stderr,
                flush=True,
            )

        state_path = (os.environ.get("NOTION_AUDIT_STATE") or "").strip()
        state = load_state(state_path)
        report = audit_workspace(
            active_client, workers=3 * max(1, len(clients)), progress=progress, state=state if state_path else None
        )
        if state_path:
            save_state(state_path, state)
        manifest_path = (os.environ.get("NOTION_AUDIT_MANIFEST") or "").strip()
        if manifest_path:
            save_state(
                manifest_path, report.manifest
            )  # same owner-only whole-file write; ids, times, counts and category names only
        output.write(json.dumps(report.as_dict(), ensure_ascii=False, sort_keys=True) + "\n")
        return 0 if report.coverage.complete else 2
    except NotionError:
        output.write('{"error":"notion_unavailable","findings":[],"coverage":{"complete":false}}\n')
        return 2
    except Exception:
        output.write('{"error":"audit_failed","findings":[],"coverage":{"complete":false}}\n')
        return 2


_ID = re.compile(r"[0-9a-fA-F]{8}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{12}")


def _title_text(items: Any) -> str | None:
    """A rich-text title read once per piece (plain_text, else text.content); Notion sends both, so reading every text
    field would print each title twice."""
    if not isinstance(items, list):
        return None
    pieces = []
    for item in items:
        if isinstance(item, dict):
            text = item.get("plain_text")
            if not isinstance(text, str):
                text = (item.get("text") or {}).get("content") if isinstance(item.get("text"), dict) else None
            if isinstance(text, str):
                pieces.append(text)
    return "".join(pieces) if pieces else None


# Characters are counted once per piece of text. Notion sends each rich-text piece twice (plain_text and text.content,
# plus the link URL), and counts before version 2 added them all up, about doubling every size.
CHARS_VERSION = 3  # 2: each piece once; 3: a split page's manifest is not content
REMEASURE_ABOVE = 36_000  # an old (doubled) count above this may hide a page over 20k: it is read again once
REMEASURE_V2_ABOVE = 20_000  # a version-2 count above this may include a manifest: it is read again once


def char_count(value: Any, location: str) -> int:
    if _is_manifest(value):
        return 0  # a split page's reconstruction manifest is bookkeeping, not the page's content
    return sum(len(text) for where, text in _iter_text_fields(value, location) if not _duplicate_text(where))


def _is_manifest(value: Any) -> bool:
    if not isinstance(value, dict) or value.get("type") != "code":
        return False
    pieces = (value.get("code") or {}).get("rich_text") or []
    return '"reconstruction/v1"' in "".join(str(p.get("plain_text") or "") for p in pieces if isinstance(p, dict))


def _duplicate_text(where: str) -> bool:
    return where.endswith(".text.content") or ".text.field[" in where


def remeasure(record: dict) -> bool:
    version, chars = record.get("chars_v"), int(record.get("chars") or 0)
    if version == CHARS_VERSION:
        return False
    return chars > (REMEASURE_V2_ABOVE if version == 2 else REMEASURE_ABOVE)


def chars_of(record: dict) -> int:
    """A record's size; an old count, read before characters were counted once, is halved."""
    chars = int(record.get("chars") or 0)
    return chars if record.get("chars_v") in (2, CHARS_VERSION) else chars // 2


def page_title(page: dict[str, Any]) -> str:
    properties = page.get("properties")
    if isinstance(properties, dict):
        for prop in properties.values():
            if isinstance(prop, dict) and prop.get("type") == "title":
                text = _title_text(prop.get("title"))
                if text is not None:
                    return text
    text = _title_text(page.get("title"))
    return text if text is not None else "[title unavailable]"


# The child pages a long page is split into, and the fixed pages a split leaves beside them ("01 — Section",
# "01 — Interview transcript — paragraphs 1–103", "R1 section 01", "Continuation 02", "Organization receipt"): the
# same names repeat under every split page by design, so they are never duplicate titles.
_D = "[—–·-]"
SECTION_TITLE = re.compile(
    rf"(?:\d{{1,3}} {_D} (?:[a-z]+ ){{0,3}}section"
    rf"|\d{{1,3}} {_D} .+ {_D} (?:paragraphs|source sections|rows|part) \d.*"
    r"|r\d{1,2} section \d{1,3}|section \d{1,3}|continuation \d{1,3}|part \d{1,3}(?: of \d{1,3})?)"
    rf"(?: {_D} .*)?"
)
SPLIT_PAGE_NAMES = frozenset(
    {
        "organization receipt",
        "supporting reference — continued",
        "supporting interview reference",
        "supporting text — original attachments retained",
        "original illustrations — preservation gallery",
        "archived report deltas and supporting text",
    }
)
TITLE_VERSION = 2  # titles read once per piece; records without it were fingerprinted from a doubled title


def title_words(title: str) -> str:
    return " ".join(str(title or "").split()).casefold()


def title_digest(words: str) -> str:
    return hashlib.sha256(words.encode()).hexdigest()[:16]


def title_key(title: str) -> str:
    """A short fingerprint of a page title, so duplicate titles can be found without keeping any title text: "" for a
    missing title, "withheld" when the title itself looks like a credential, "section" for a numbered section page."""
    words = title_words(title)
    if not words or words == "[title unavailable]":
        return ""
    if scan_text(words, "title"):
        return "withheld"
    if SECTION_TITLE.fullmatch(words) or words in SPLIT_PAGE_NAMES:
        return "section"
    return title_digest(words)


LINKS_VERSION = 2  # 2: a link by a Notion web address counts too; records without it may miss such links
LINKS_FILL_PER_RUN = 1_000  # unchanged pages without that marker read again per run, until every record has it


def links_fill(old: dict) -> set[str]:
    """The ids of up to LINKS_FILL_PER_RUN live pages last read completely before LINKS_VERSION, fewest failed fill tries
    first, then lowest id. Each run reads them
    again, edited or not, so the marker fills in over a few runs inside the run's own limits."""
    stale = sorted(
        (int(rec.get("fill_tries") or 0), key)
        for key, rec in old.items()
        if isinstance(rec, dict)
        and rec.get("ok") is True
        and not rec.get("trashed")
        and not rec.get("archived")
        and int(rec.get("links_v") or 0) < LINKS_VERSION
    )
    return {key for _, key in stale[:LINKS_FILL_PER_RUN]}


_NOTION_ADDRESS = re.compile(r"^https?://([a-z0-9-]+\.)?(notion\.so|notion\.site|notion\.com)/", re.I)


_ADDRESS_ID = re.compile(
    r"(?:^|[^0-9a-f])([0-9a-f]{32}|[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})$", re.I
)


def _address_id(address: str) -> str:
    """The page id a Notion web address opens (a ?p= peek, else the id that ends its path), dashes removed; "" when it
    is not a Notion address."""
    if not _NOTION_ADDRESS.match(address):
        return ""
    path, _, query = address.split("#", 1)[0].partition("?")
    peek = re.search(r"(?:^|&)p=([0-9a-fA-F]{32})(?:&|$)", query)
    found = peek or _ADDRESS_ID.search(path.rstrip("/"))
    return found.group(1).replace("-", "").lower() if found else ""


def page_links(value: Any) -> list[str]:
    """Ids of the pages a block points at (a link_to_page block, an @page mention, or a Notion web address in a link,
    bookmark or embed), dashes removed. An address's id is the last one before any "#" heading anchor."""
    found: list[str] = []
    if isinstance(value, dict):
        link, mention = value.get("link_to_page"), value.get("mention")
        ident = None
        if isinstance(link, dict) and link.get("type") == "page_id":
            ident = link.get("page_id")
        elif isinstance(mention, dict) and mention.get("type") == "page":
            ident = (mention.get("page") or {}).get("id")
        if isinstance(ident, str) and _ID.fullmatch(ident):
            found.append(ident.replace("-", "").lower())
        for name in ("url", "href"):
            address = value.get(name)
            ident = _address_id(address) if isinstance(address, str) else ""
            if ident:
                found.append(ident)
        for child in value.values():
            if isinstance(child, (dict, list)):
                found.extend(page_links(child))
    elif isinstance(value, list):
        for child in value:
            found.extend(page_links(child))
    return found


def _placeholder(value: str) -> bool:
    return bool(_PLACEHOLDER.fullmatch(value.strip().strip("\"'`")))


def scan_text(text: str, location: str) -> list[Detection]:
    """Return only credential category and location for likely secret-shaped text."""
    if not isinstance(text, str) or not text:
        return []

    found: set[str] = set()
    text = _SIGNED_URL.sub(" ", text)  # Notion's own expiring file links carry X-Amz-Security-Token, never a secret
    for match in _ASSIGNMENT.finditer(text):
        value = next((part for part in match.groups()[1:] if part is not None), "")
        if _placeholder(value):
            continue
        if value.isdigit() and text[max(0, match.start() - 1) : match.start()] in ("?", "&"):
            continue  # a numeric query value such as a job board's ?token=<job id>
        key = match.group(1).lower().replace("-", "_")
        if key in {"password", "passwd", "passphrase"}:
            found.add("password")
        elif key in {"api_key", "apikey"}:
            found.add("api_key")
        elif key == "client_secret":
            found.add("client_secret")
        elif key in {"secret"}:
            found.add("secret")
        else:
            found.add("token")

    if _PRIVATE_KEY.search(text):
        found.add("private_key")
    if _URL_CREDENTIALS.search(text):
        found.add("url_credentials")
    for category, pattern in _TOKEN_PATTERNS:
        if pattern.search(text):
            found.add(category)
    if _RECOVERY_CONTEXT.search(text) and _RECOVERY_CODE.search(text):
        found.add("recovery_code")

    return [Detection(category, location) for category in sorted(found)]


def _iter_text_fields(value: Any, location: str, *, _inside_file: bool = False) -> Iterator[tuple[str, str]]:
    """Yield Notion text-bearing fields; skip API-signed file URLs and non-content metadata."""
    if isinstance(value, dict):
        structural = {
            "properties",
            "rich_text",
            "title",
            "plain_text",
            "text",
            "content",
            "url",
            "email",
            "phone_number",
            "expression",
            "cells",
            "table_row",
            "paragraph",
            "heading_1",
            "heading_2",
            "heading_3",
            "callout",
            "bulleted_list_item",
            "numbered_list_item",
            "to_do",
            "quote",
            "code",
            "bookmark",
            "embed",
            "link_preview",
            "synced_block",
            "child_page",
            "child_database",
            "file",
            "image",
            "pdf",
            "audio",
            "video",
            "caption",
            "description",
            "data_sources",
            "parent",
            "select",
            "multi_select",
            "formula",
            "rollup",
            "number",
            "checkbox",
            "date",
            "people",
            "relation",
            "status",
        }
        for index, (key, child) in enumerate(value.items()):
            if key in {"id", "created_time", "last_edited_time", "created_by", "last_edited_by"}:
                continue
            inside_file = _inside_file or key == "file"
            component = key if key in structural else f"field[{index}]"
            child_location = f"{location}.{component}"
            if isinstance(child, str) and key in {
                "content",
                "plain_text",
                "expression",
                "email",
                "phone_number",
                "name",
                "description",
                "string",
            }:
                yield child_location, child
            elif isinstance(child, str) and key == "url" and not inside_file:
                yield child_location, child
            else:
                yield from _iter_text_fields(child, child_location, _inside_file=inside_file)
    elif isinstance(value, list):
        for index, child in enumerate(value):
            yield from _iter_text_fields(child, f"{location}[{index}]", _inside_file=_inside_file)
    elif isinstance(value, str) and location == "text":
        yield location, value


if __name__ == "__main__":
    raise SystemExit(main())
