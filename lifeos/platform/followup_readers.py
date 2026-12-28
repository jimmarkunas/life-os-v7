"""Followup delta readers. Pure: no network, store or cache. One call reads ONE source, tenant and account since the last
ACCEPTED checkpoint (grant check, receipt, read by credential NAME) into items of id, https link, kind, time and short
title; a failed, denied or partly malformed read is DEGRADED, with no next checkpoint. No Asana, no TGP, no shared grants."""

import re
from dataclasses import make_dataclass, replace
from datetime import datetime

SOURCES = ("gmail", "outlook", "calendar", "jira", "todoist", "notion", "interview_os")
TENANTS = ("personal", "bytalos")
KINDS = dict(zip(SOURCES, ("mail", "mail", "event", "issue", "task", "page", "interview"), strict=True))
TITLE_MAX, MAX_ROWS = 120, 500  # a larger answer than MAX_ROWS is treated as truncated, never silently cut
_SECRET_KEYS = r"(?i)(?:api[_-]?key|secret|password|token)\s*[:=]\s*\S{8,}|-----BEGIN [A-Z ]*PRIVATE KEY"
SECRET = re.compile(_SECRET_KEYS + r"|\b(?:ghp_|sk-|xox[abprs]-)[A-Za-z0-9_-]{10,}")
LINK = re.compile(r"^https://[^\s]{4,500}$")
DUE = re.compile(r"^\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2})?(?:Z|[+-]\d{2}:?\d{2})?)?$")
RECEIPT = tuple("t source tenant account request_id outcome reason".split())
REFUSALS = "asana_not_read unknown_source tenant_excluded unknown_tenant no_grant grant_revoked grant_expired".split()
# a fetcher row's keys for: native id, link, observed time, title[, due]
ROW_KEYS = dict.fromkeys(("gmail", "outlook"), "id link at subject") | {"calendar": "id htmlLink updated summary"}
ROW_KEYS |= {"todoist": "id url updated_at content due", "notion": "id url last_edited_time title"}
ROW_KEYS |= {"interview_os": "id url at title"}
_KEY = ("source", "tenant", "account")
# a Grant's credential_ref is a NAME, never a value; a Delta's next_checkpoint is a candidate the store advances
Grant = make_dataclass("Grant", [*_KEY, "credential_ref", "expires", ("revoked", bool, False)], frozen=True)
_LATER = [("items", tuple, ()), ("last_accepted", datetime | None, None), ("next_checkpoint", datetime | None, None)]
Delta = make_dataclass("Delta", [*_KEY, "status", "reason", *_LATER], frozen=True)


def _when(text):
    if not isinstance(text, str) or (parsed := datetime.fromisoformat(text.replace("Z", "+00:00"))).tzinfo is None:
        raise ValueError("time")
    return parsed


def _item(source, native_id, link, observed, title, due=None):  # `due`: a date the source holds, never one from a body
    if not isinstance(native_id, str) or not native_id or not isinstance(link, str) or not LINK.match(link):
        raise ValueError("row")
    item = {"source": source, "native_id": native_id[:80], "link": link, "kind": KINDS[source]}
    item |= {"observed_at": _when(observed).isoformat(), "title": str(title or "")[:TITLE_MAX]}
    return item | ({"due": due.strip()} if isinstance(due, str) and DUE.match(due.strip()) else {})


def _jira(row, base):
    key, fields = row["key"], row["fields"]
    link = f"{base.rstrip('/')}/browse/{key}"
    item = _item("jira", key, link, fields["updated"], fields.get("summary"), fields.get("duedate"))
    return {**item, "ended": True} if fields.get("ended") is True else item  # finished: Done, Cancelled, resolved


def _normalize(source, row):
    item = _item(source, *(row.get(key) for key in ROW_KEYS[source].split()))
    labels = row.get("labels") if source == "todoist" else None
    return {**item, "labels": [str(x).lower()[:40] for x in labels][:10]} if labels else item


NORMALIZE = {source: lambda row, source=source: _normalize(source, row) for source in ROW_KEYS}


def revoke(grants, source=None, tenant=None):
    hit = lambda g: source in (None, g.source) and tenant in (None, g.tenant)  # noqa: E731
    return tuple(replace(g, revoked=True) if hit(g) else g for g in grants)


def read_delta(source, tenant, account, since, grants, fetch, audit, now, request_id, jira_base=None):
    """`since`: last accepted checkpoint or None. Refused and failed reads never raise; a failed audit raises first."""

    def note(outcome, reason, src=source, ten=tenant):
        audit(dict(zip(RECEIPT, (now.isoformat(), src, ten, account, request_id, outcome, reason), strict=True)))

    want, valid = (source, tenant, account), source in SOURCES and tenant in TENANTS
    grant = next((g for g in grants if (g.source, g.tenant, g.account) == want), None) if valid else None
    live = grant is not None and not grant.revoked
    flags = (str(source).lower() == "asana", source not in SOURCES, str(tenant).lower() == "tgp", tenant not in TENANTS)
    flags += (grant is None, grant is not None and not live, live and grant.expires <= now)
    refusal = next((reason for reason, bad in zip(REFUSALS, flags, strict=True) if bad), None)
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
    items, reason = tuple(item for _, item in good), reason or ("row_invalid" if bad else None)
    if reason:
        note("degraded", reason)
        return Delta(source, tenant, account, "degraded", reason, items, since)
    note("ok", "ok")
    return Delta(source, tenant, account, "ok", "ok", items, since, max((w for w, _ in good), default=since))


def read_all(requests, grants, fetchers, audit, now, since_by_key=None, jira_base=None):
    """{(source, tenant, account): Delta} for `requests` (such triples); `fetchers`: {source: fetch}. Each fails alone."""
    since_by_key, out = since_by_key or {}, {}
    for n, key in enumerate(map(tuple, requests)):
        fetch, since = fetchers.get(key[0]), since_by_key.get(key)
        if fetch is None and key[0] in SOURCES:
            out[key] = Delta(*key, "degraded", "no_reader", last_accepted=since)
        else:
            out[key] = read_delta(*key, since, grants, fetch, audit, now, f"batch-{n}", jira_base)
    return out
