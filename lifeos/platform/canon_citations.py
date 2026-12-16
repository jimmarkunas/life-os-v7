"""Fail-closed validation of canon citations before gateway dispatch.

Callers provide page identifiers and the revisions they read. The gateway resolves
every identifier against its own live Notion reader and the task route's required
source set; caller-supplied revision strings are never treated as proof by themselves.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable, Mapping
from datetime import datetime

REVISION = re.compile(
    r"^(?:\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,9})?(?:Z|[+-]\d{2}:\d{2})|[0-9a-fA-F]{40}|[0-9a-fA-F]{64})$"
)
MAX_CITATIONS = 20
MAX_BYTES = 12_000


class CitationError(ValueError):
    """A fixed refusal reason safe to return to a caller."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def parse(raw: object) -> tuple[dict[str, str], ...]:
    """Parse a JSON array of {source, revision}; reject duplicates and unknown fields."""
    if not isinstance(raw, str) or not raw or len(raw.encode("utf-8")) > MAX_BYTES:
        raise CitationError("canon_citations_missing")
    try:
        values = json.loads(raw)
    except (TypeError, ValueError):
        raise CitationError("canon_citations_invalid") from None
    if not isinstance(values, list) or not 1 <= len(values) <= MAX_CITATIONS:
        raise CitationError("canon_citations_incomplete")
    out, seen = [], set()
    for item in values:
        if not isinstance(item, dict) or set(item) != {"source", "revision"}:
            raise CitationError("canon_citations_invalid")
        source, revision = item.get("source"), item.get("revision")
        if (
            not isinstance(source, str)
            or not source.strip()
            or len(source) > 128
            or any(ord(char) < 32 for char in source)
            or not isinstance(revision, str)
            or not REVISION.fullmatch(revision)
        ):
            raise CitationError("canon_citations_invalid")
        source = source.strip()
        if source in seen:
            raise CitationError("canon_citations_invalid")
        seen.add(source)
        out.append({"source": source, "revision": revision})
    return tuple(out)


def same_revision(cited: str, current: str) -> bool:
    """Exact match; two timestamps match when they name the same instant (".000Z" and "+00:00" are one revision)."""
    if cited == current:
        return True
    try:
        a = datetime.fromisoformat(cited.replace("Z", "+00:00"))
        b = datetime.fromisoformat(current.replace("Z", "+00:00"))
    except ValueError:
        return False
    return a.tzinfo is not None and b.tzinfo is not None and a == b


def verify(
    raw: object,
    required_sources: Iterable[str | Mapping[str, object]] | None,
    read_source: Callable[[str, Mapping[str, object] | None], Mapping[str, object]],
) -> tuple[dict[str, str], ...]:
    """Verify completeness, canon status, and exact current revision for each citation."""
    if required_sources is None:
        raise CitationError("canon_routes_unavailable")
    route_sources: dict[str, Mapping[str, object] | None] = {}
    for item in required_sources:
        if isinstance(item, str) and item.strip():
            route_sources[item.strip()] = None
        elif isinstance(item, Mapping):
            stable_id = item.get("stable_id")
            if isinstance(stable_id, str) and stable_id.strip():
                route_sources[stable_id] = item
    if not route_sources:
        raise CitationError("canon_routes_unavailable")
    citations = parse(raw)
    by_source = {item["source"]: item for item in citations}
    verified = []  # each citation at the revision the gateway read, the one form the receiving agent is shown
    if not set(route_sources).issubset(by_source):
        raise CitationError("canon_citations_incomplete")
    for citation in citations:
        try:
            current = read_source(citation["source"], route_sources.get(citation["source"]))
        except Exception:  # noqa: BLE001 - source errors fail closed without leaking details
            raise CitationError("canon_source_unavailable") from None
        if not isinstance(current, Mapping):
            raise CitationError("canon_source_unavailable")
        if current.get("stable_id", citation["source"]) != citation["source"]:
            raise CitationError("canon_source_unverified")
        if current.get("approved") is not True or current.get("canonical") is not True:
            raise CitationError("canon_source_unverified")
        if current.get("completeness", True) is not True:
            raise CitationError("canon_source_unverified")
        revision = current.get("revision")
        if not isinstance(revision, str) or not REVISION.fullmatch(revision):
            raise CitationError("canon_source_unavailable")
        if not same_revision(citation["revision"], revision):
            raise CitationError("canon_revision_stale")
        verified.append({"source": citation["source"], "revision": revision})
    return tuple(verified)


def render(citations: Iterable[Mapping[str, str]]) -> str:
    """A compact, deterministic source list for the receiving agent's task context."""
    rows = sorted((str(item["source"]), str(item["revision"])) for item in citations)
    return "Canon citations (validated by the gateway):\n" + "\n".join(
        f"- {source} @ {revision}" for source, revision in rows
    )
