"""Production target guard: before any Notion write, verify the configured data source really is the Job Ledger.

Applies to publish, audit trash and retention trash. Checks the properties this code reads and writes and their types,
once per client. Wrong or unreadable target = no write.
"""

from datetime import timezone

from lifeos.platform.notion.notion_adapter import NotionError
from lifeos.platform.clock import CT as CENTRAL_ZONE

REQUIRED = {
    "Job": "title",
    "Apply URL": "url",
    "Stable Job Key": "rich_text",
    "Applied": "checkbox",
    "Applied On": "date",
    "Saturn Decision": "select",
    "Visible Lane": "select",
    "Admission Status": "select",
    "Posting Date": "date",
    "First Surfaced": "date",
    "LIFE OS Fit": "number",
}
OK, UNREADABLE, MISMATCH = "ok", "target_unreadable", "target_mismatch"
CT = CENTRAL_ZONE


def ct_day(moment):
    """The Ledger's day stamps (First Surfaced, Last Seen) are the owner's calendar day in US Central, so "today" turns
    over at midnight CT, not UTC. Jobs OS stores naive UTC instants; a date (or None) passes through unchanged.
    """
    if not hasattr(moment, "hour"):
        return moment
    return (moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)).astimezone(CT).date()


def verify(client):
    """-> 'ok' | 'target_unreadable' | 'target_mismatch'. Cached on the client, so each run asks Notion once."""
    cached = getattr(client, "_ledger_target", None)
    if cached:
        return cached
    try:
        props = client.call("GET", f"/data_sources/{client.source}").get("properties") or {}
    except NotionError:
        result = UNREADABLE
    else:
        result = OK if all((props.get(name) or {}).get("type") == kind for name, kind in REQUIRED.items()) else MISMATCH
    try:
        client._ledger_target = result
    except AttributeError:
        pass
    return result


def page_state(client, page_id):
    """'gone' | 'open' | 'unreadable': whether Notion still holds this page. Read only.

    A trashed or archived page answers a read but refuses every property write, which is how a hand-deleted page stays
    'due' and 'failed' on every run.
    """
    try:
        page = client.call("GET", f"/pages/{page_id}")
    except NotionError:
        return "unreadable"
    if not isinstance(page, dict):
        return "unreadable"
    return "gone" if page.get("archived") or page.get("in_trash") else "open"


def missing(client):
    """Names of required properties that are absent or the wrong type (counts-only: names are schema, not content)."""
    props = client.call("GET", f"/data_sources/{client.source}").get("properties") or {}
    return sorted(n for n, k in REQUIRED.items() if (props.get(n) or {}).get("type") != k)


def select_options(client, prop):
    """The option names of one select property, as the Ledger spells them (a filter naming a missing option is refused
    with HTTP 400).
    """
    props = client.call("GET", f"/data_sources/{client.source}").get("properties") or {}
    return [
        option["name"]
        for option in ((props.get(prop) or {}).get("select") or {}).get("options") or []
        if option.get("name")
    ]
