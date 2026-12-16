"""Read-only delta readers for the Followup stage's six source families. Pure: no network, no store, no cache.

One call reads ONE source for ONE tenant and account since the last ACCEPTED checkpoint: validate, check the grant,
write the receipt, then read with the grant's credential NAME (the injected `fetch` is the host-broker side; the
caller never holds a credential). Evidence is minimal: source, native id, https link, kind, observed time, a title
cut to 120 characters. A failed, denied, incomplete or partly malformed read is DEGRADED with the last accepted time
and no next checkpoint. Asana is never read, TGP is excluded, and grants never share an identity, credential or cache.
"""

import re
from dataclasses import dataclass, replace
from datetime import datetime

SOURCES = ("gmail", "outlook", "calendar", "jira", "todoist", "notion", "interview_os")
TENANTS = ("personal", "bytalos")
KINDS = dict(zip(SOURCES, ("mail", "mail", "event", "issue", "task", "page", "interview"), strict=True))
TITLE_MAX = 120
MAX_ROWS = 500  # a larger answer is treated as truncated, never silently cut
SECRET = re.compile(
    r"(?i)(?:api[_-]?key|secret|password|token)\s*[:=]\s*\S{8,}|-----BEGIN [A-Z ]*PRIVATE KEY|\b(?:ghp_|sk-|xox[abprs]-)[A-Za-z0-9_-]{10,}"
)
LINK = re.compile(r"^https://[^\s]{4,500}$")
# a date the SOURCE itself holds (a due date): metadata, never read from a body
DUE = re.compile(r"^\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2})?(?:Z|[+-]\d{2}:?\d{2})?)?$")
RECEIPT = ("t", "source", "tenant", "account", "request_id", "outcome", "reason")
ROW_KEYS = {  # a fetcher row's keys for: native id, link, observed time, title[, due]
    "gmail": "id link at subject",
    "outlook": "id link at subject",
    "calendar": "id htmlLink updated summary",
    "todoist": "id url updated_at content due",
    "notion": "id url last_edited_time title",
    "interview_os": "id url at title",
}


@dataclass(frozen=True)
class Grant:
    source: str
    tenant: str
    account: str
    credential_ref: str  # a NAME, never a value
    expires: datetime
    revoked: bool = False


@dataclass(frozen=True)
class Delta:
    source: str
    tenant: str
    account: str
    status: str
    reason: str
    items: tuple = ()
    last_accepted: datetime | None = None
    next_checkpoint: datetime | None = None  # a candidate only: the store advances it after an accepted write


def _when(text):
    parsed = datetime.fromisoformat(text.replace("Z", "+00:00")) if isinstance(text, str) else None
    if parsed is None or parsed.tzinfo is None:
        raise ValueError("time")
    return parsed


def _item(source, native_id, link, observed, title, due=None):
    if not isinstance(native_id, str) or not native_id or not isinstance(link, str) or not LINK.match(link):
        raise ValueError("row")
    item = {"source": source, "native_id": native_id[:80], "link": link, "kind": KINDS[source]}
    item |= {"observed_at": _when(observed).isoformat(), "title": str(title or "")[:TITLE_MAX]}
    if isinstance(due, str) and DUE.match(due.strip()):
        item["due"] = due.strip()  # only when the source has one; an item without a due date has no `due` key
    return item


def _jira(row, base):
    key, fields = row["key"], row["fields"]
    link = f"{base.rstrip('/')}/browse/{key}"
    return _item("jira", key, link, fields["updated"], fields.get("summary"), fields.get("duedate"))


def _normalizer(source, keys):
    def normalize(row):
        item = _item(source, *(row.get(key) for key in keys.split()))
        labels = row.get("labels") if source == "todoist" else None
        return {**item, "labels": [str(x).lower()[:40] for x in labels][:10]} if labels else item

    return normalize


NORMALIZE = {source: _normalizer(source, keys) for source, keys in ROW_KEYS.items()}


def revoke(grants, source=None, tenant=None):
    return tuple(
        replace(g, revoked=True) if source in (None, g.source) and tenant in (None, g.tenant) else g for g in grants
    )


def read_delta(source, tenant, account, since, grants, fetch, audit, now, request_id, jira_base=None):
    """`since`: the last accepted checkpoint (aware datetime) or None for a first read. `fetch(credential_ref, since)`
    returns a list of raw rows; `audit(receipt)` raises when it cannot write. A refused or failed read never raises;
    an audit failure raises before any read.
    """

    def note(outcome, reason, src=source, ten=tenant):
        audit(dict(zip(RECEIPT, (now.isoformat(), src, ten, account, request_id, outcome, reason), strict=True)))

    valid = source in SOURCES and tenant in TENANTS
    grant = (
        next((g for g in grants if (g.source, g.tenant, g.account) == (source, tenant, account)), None)
        if valid
        else None
    )
    refusal = next(
        (
            reason
            for failed, reason in (
                (str(source).lower() == "asana", "asana_not_read"),
                (source not in SOURCES, "unknown_source"),
                (str(tenant).lower() == "tgp", "tenant_excluded"),
                (tenant not in TENANTS, "unknown_tenant"),
                (grant is None, "no_grant"),
                (grant is not None and grant.revoked, "grant_revoked"),
                (grant is not None and not grant.revoked and grant.expires <= now, "grant_expired"),
            )
            if failed
        ),
        None,
    )
    if refusal:
        note("deny", refusal, str(source)[:20], str(tenant)[:20])
        return Delta(str(source)[:20], str(tenant)[:20], account, "refused", refusal, last_accepted=since)
    note("allow", "ok")  # the receipt first: no receipt, no read
    try:
        rows = fetch(grant.credential_ref, since)
        reason = ("truncated" if len(rows) > MAX_ROWS else None) if isinstance(rows, list) else "listing_incomplete"
    except Exception:  # noqa: BLE001 - a connector failure is recorded by outcome only, never its message
        rows, reason = (), "fetch_failed"
    good, bad = [], 0
    for row in rows if reason is None else ():
        try:
            item = _jira(row, jira_base or "") if source == "jira" else NORMALIZE[source](row)
            if SECRET.search(repr(item)):
                raise ValueError("secret")
            when = _when(item["observed_at"])
        except (KeyError, TypeError, AttributeError, ValueError):
            bad += 1
            continue
        if since is None or when > since:
            good.append((when, item))
    good.sort(key=lambda pair: (pair[0], pair[1]["native_id"]))
    items = tuple(item for _, item in good)
    reason = reason or ("row_invalid" if bad else None)
    if reason:
        note("degraded", reason)
        return Delta(source, tenant, account, "degraded", reason, items, since)
    note("ok", "ok")
    return Delta(source, tenant, account, "ok", "ok", items, since, max((w for w, _ in good), default=since))


def read_all(requests, grants, fetchers, audit, now, since_by_key=None, jira_base=None):
    """`requests`: (source, tenant, account) triples; `fetchers`: {source: fetch}. Each source fails alone. Returns
    {(source, tenant, account): Delta}.
    """
    since_by_key, out = since_by_key or {}, {}
    for n, key in enumerate(requests):
        fetch, since = fetchers.get(key[0]), since_by_key.get(key)
        if fetch is None and key[0] in SOURCES:
            out[key] = Delta(*key, "degraded", "no_reader", last_accepted=since)
        else:
            out[key] = read_delta(*key, since, grants, fetch, audit, now, f"batch-{n}", jira_base)
    return out


__all__ = ["SOURCES", "TENANTS", "Grant", "Delta", "revoke", "read_delta", "read_all"]
