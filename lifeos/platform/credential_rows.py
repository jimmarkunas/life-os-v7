"""One row per credential in the Notion list Token Expiry: names and dates only, never a value.

    python -m lifeos.platform.credential_rows       env: DOPPLER_NAMES_FILE, NOTION_API_TOKEN

Names come from the Bitwarden items the daily parity job loads (the `parity` set: the job runs this only when every one of
them loaded, and a runner cannot list the rest, so that project gets a `partial list` row) and from the names file the compare step writes for Doppler, so this step
holds no Doppler token and never sees a value. The EDGE/OPENCLAW project cannot be read here, so it gets one `not readable` row. An existing row keeps every text it has: the
job writes only its own columns (Last checked, Found in, Gap) and fills empty ones. No row is removed. The log carries
counts, place names and a fixed code.
"""

import datetime as dt
import json
import os
import re
import sys
from pathlib import Path

from lifeos.platform import clock, credentials
from lifeos.platform.notion.notion_adapter import Client

ROOT = Path(__file__).resolve().parents[2]
SETS = Path(__file__).resolve().parents[2] / ".github" / "actions" / "bws-load" / "sets.yml"
TITLE = "Token Expiry"
ACTIONS, DOPPLER = "Bitwarden github-actions", "Doppler"
ALERTS = "Bitwarden LIFE OS ALERTS"
EDGE = "Bitwarden LIFE OS EDGE/OPENCLAW"
DOPPLER_OWN = frozenset("DOPPLER_" + part for part in ("PROJECT", "CONFIG", "ENVIRONMENT"))
JOB_COLUMNS = ("Found in", "Gap")
# inventory label -> the title the hand-written row already has
VAULT = {  # a vault project's own row: it holds names, and has no date
    "purpose": "vault project: the names this job can list from it",
    "reader": "lifeos/platform/credential_rows.py (daily parity job)",
    "source": "No expiry exposed",
}
ALIASES = {"Alert settings Bitwarden token": "Alert settings variables token"}
RENAMED = {"IMESSAGE_ALERTS_HOST": "ORACLE_EDGE_HOST"}  # old item name -> its name now: one item, one row


def parity_names(path=SETS):
    """The item names of the `parity` set, read from the file the loader reads (ids are dropped)."""
    block = re.search(r"^parity: \|\n((?:  .*\n)+)", Path(path).read_text(), re.M)
    return {line.split(">", 1)[1].strip() for line in block.group(1).splitlines()} if block else set()


def doppler_names(environ):
    """-> the names the compare step read from Doppler, or None when it wrote none."""
    path = Path(environ.get("DOPPLER_NAMES_FILE", ""))
    try:
        names = set(path.read_text().split())
        path.unlink()
    except OSError:
        return None
    return names - DOPPLER_OWN or None


def alerts_names(environ):
    """Names returned by the existing fixed-ID ALERTS reader, or None when it returned none."""
    names = {name for name in environ.get("BWS_ALERTS_NAMES", "").split(",") if name}
    return names or None


def mentions(text, name):
    return re.search(rf"(?<![\w-]){re.escape(name)}(?![\w-])", text, re.I) is not None


def claims(entry, name):
    return name.rsplit("/", 1)[-1].lower() == entry["key"] or mentions(f"{entry['label']} {entry['read_in']}", name)


def merge(found, inventory, today, incomplete=()):
    """found: {place: set of names, or None for a place that cannot be read}; inventory: credentials.load().
    -> one row per credential: each inventory entry (with every found name it claims), each other name once, and one row
    for each unreadable or partially readable place.
    """
    places = {}
    for place, names in found.items():
        for name in names or ():
            places.setdefault(name, []).append(place)
    row = {
        "purpose": "unknown",
        "reader": "",
        "expiry": None,
        "source": "",
        "provider": "",
        "last_check": today,
        "gap": "",
    }
    searched = ", ".join(place for place, names in found.items() if names is not None) or "nothing"
    missing = "not readable" if None in found.values() else "not found"  # an unread place may hold it
    out, taken = [], set()
    for entry in inventory:
        names = sorted(n for n in places if n not in taken and claims(entry, n))
        taken.update(names)
        out.append(
            {
                **row,
                "name": entry["label"],
                "names": names,
                "place": ", ".join(sorted({p for n in names for p in places[n]})),
                "purpose": entry["used_for"],
                "reader": entry["read_in"],
                "expiry": entry["expires"],
                "source": credentials.SOURCES[entry["expiry_source"]],
                "provider": entry["provider"],
                "gap": "" if names else f"{missing} (searched {searched})",
            }
        )
    old = {RENAMED[n]: n for n in places if n in RENAMED}
    for new, name in old.items():
        places[new] = sorted({*places.get(new, ()), *places.pop(name)})
    known = {r["name"]: r for r in credentials.config()["names"]}  # the name registry: what the code proves for a name
    for name in sorted(set(places) - taken):
        out.append(
            {**row, "name": name, "names": [name], "place": ", ".join(places[name]), "gap": "not in the inventory"}
            | ({"gap": f"not in the inventory; also held under its old name {old[name]}"} if name in old else {})
            | proven(known.get(name))
        )
    for place in sorted(p for p, names in found.items() if names is None):
        out.append({**row, "name": place, "names": [], "place": place, "gap": "not readable", **VAULT})
    for place in sorted(set(incomplete) - {p for p, names in found.items() if names is None}):
        out.append({**row, "name": place, "names": [], "place": place, "gap": "partial list", **VAULT})
    return out


def proven(entry):
    """What the code proves for a name outside the inventory: its purpose and reader from the name registry, and that it has
    no date (`No expiry exposed`: the reason an empty expiry needs). An unregistered name keeps `unknown`.
    """
    if entry is None:
        return {"source": credentials.SOURCES["none"]}
    path = ".github/workflows" if entry["kind"] == "workflow_only" else f"lifeos/{entry['owner']}"
    reader = path if ROOT.joinpath(path).is_dir() else ""  # a folder that exists, or nothing
    return {"purpose": entry["purpose"], "reader": reader, "source": credentials.SOURCES["none"]}


def text(value):
    return [{"text": {"content": value[:2000]}}] if value else []


def title_of(page):
    return "".join(part.get("plain_text", "") for part in page["properties"]["Credential"]["title"]).strip()


def empty(page, column):
    prop = page["properties"].get(column) or {}
    said = "".join(part.get("plain_text", "") for part in prop.get("rich_text") or ()).strip()
    return not (
        said not in ("", "unknown") or prop.get("date") or prop.get("select")
    )  # "unknown" is what this job wrote


def match(row, pages):
    """The existing page for a row: the same title (or its alias), else a title that names one of the row's items or the
    upper-case name in the label's parentheses.
    """
    wanted = {value.casefold() for value in (row["name"], ALIASES.get(row["name"], row["name"]), *row["names"])}
    for page in pages:
        if title_of(page).casefold() in wanted:
            return page
    items = [*row["names"], *re.findall(r"\(([A-Z][A-Z0-9_]+)\)", row["name"])]
    return next((p for p in pages if any(mentions(title_of(p), n) for n in items)), None)


def properties(row, page=None):
    """A new page gets every column. An existing page gets the job's own columns and any empty one that is known."""
    typed = {
        "Used for": {"rich_text": text(row["purpose"])},
        "Where it is read": {"rich_text": text(row["reader"])},
        "Provider": {"rich_text": text(row["provider"])},
    }
    if row["expiry"]:
        typed["Expiry date"] = {"date": {"start": row["expiry"]}}
    dated = bool(row["expiry"]) or (page is not None and not empty(page, "Expiry date"))
    if row["source"] and not (
        dated and row["source"] == credentials.SOURCES["none"]
    ):  # "No expiry exposed" never beside a date
        typed["Expiry source"] = {"select": {"name": row["source"]}}
    if page is not None:
        typed = {
            column: value
            for column, value in typed.items()
            if empty(page, column) and value.get("rich_text") != [] and value.get("rich_text") != text("unknown")
        }
    else:
        typed["Credential"] = {"title": text(row["name"])}
    return {
        **typed,
        "Last checked": {"date": {"start": row["last_check"]}},
        "Found in": {"rich_text": text(row["place"])},
        "Gap": {"rich_text": text(row["gap"])},
    }


def write(client, rows):
    """Update Token Expiry by name. -> (created, updated)."""
    reply = client.call("POST", "/search", {"query": TITLE, "filter": {"property": "object", "value": "data_source"}})
    sources = [
        item["id"]
        for item in reply.get("results", [])
        if "".join(part.get("plain_text", "") for part in item.get("title", [])) == TITLE
    ]
    if len(sources) != 1:
        raise LookupError("token_expiry_not_found")
    source = sources[0]
    have = client.call("GET", f"/data_sources/{source}").get("properties", {})
    missing = {column: {"rich_text": {}} for column in JOB_COLUMNS if column not in have}
    if missing:
        client.call("PATCH", f"/data_sources/{source}", {"properties": missing})
    pages, body = [], {"page_size": 100}
    while True:
        reply = client.query_data_source(source, body)
        pages += reply.get("results", [])
        if not reply.get("has_more"):
            break
        body = {"page_size": 100, "start_cursor": reply["next_cursor"]}
    created = updated = 0
    for row in rows:
        page = match(row, pages)
        if page is None:
            parent = {"type": "data_source_id", "data_source_id": source}
            client.call_once("POST", "/pages", {"parent": parent, "properties": properties(row)})
            created += 1
        else:
            pages.remove(page)
            client.update_page_properties(page["id"], properties(row, page))
            updated += 1
    return created, updated


def main(environ=os.environ, client=None, today=None, out=print):
    today = today or dt.datetime.now(clock.CT).date().isoformat()
    found = {
        ACTIONS: parity_names() or None,
        DOPPLER: doppler_names(environ),
        ALERTS: alerts_names(environ),
        EDGE: None,
    }
    rows = merge(found, credentials.load(), today, incomplete=(ACTIONS, ALERTS))
    result = {
        "code": "ok",
        "rows": len(rows),
        "created": 0,
        "updated": 0,
        "names": {place: len(names) for place, names in found.items() if names is not None},
        "not_readable": [place for place, names in found.items() if names is None],
    }
    try:
        client = client or Client(environ, token_name="NOTION_API_TOKEN", allow_missing_source=True)
        result["created"], result["updated"] = write(client, rows)
    except LookupError:
        result["code"] = "token_expiry_not_found"
    except Exception:  # noqa: BLE001 - an error text could echo a request or a reply; only a fixed code is printed
        result["code"] = "notion_failed"
    out("credential-rows: " + json.dumps(result, sort_keys=True))
    return 0 if result["code"] == "ok" else 1


if __name__ == "__main__":
    sys.exit(main())
