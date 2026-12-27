"""See the graph (step 61): one goal, then its links one step at a time, each with its source and date.

Only a reader's own `links_of` is used, so the walls are the reader's: what it may not see is never read, and Build is
never mixed in. A step shows at most `FEW` links, the confirmed and Evidence ones first, then the surest and newest, and says how many more there are; the next
step starts from one record the reader picks. A link that only may be true is not shown. Nothing writes, nothing is wired
to a tool or a screen, and no real record is read until the reader is given a real area."""

from lifeos.platform.graph import graph_index as gi, graph_workspace as gw

FEW = 3
_CONFIDENCE = {"high": 0, "medium": 1, "low": 2}


def goals(reader, word=""):
    """-> [{id, ws, name}]: the goals the reader may see whose short name holds `word`."""
    return [{"id": gw.record_id(r), "ws": r["ws"], "name": r.get("name", "")} for r in reader.search("Goal", word)]


def see(reader, record, only=None, few=FEW):
    """One step from `record`: {"at", "links", "more"}. Each link: what it is, the record it reaches (kind, workspace, short
    name where the kind keeps one), its source and the day it was seen, `confirmed` or `inferred`, and its confidence."""
    if not isinstance(record, str) or "/" not in record or not 1 <= few <= 10:
        raise gi.Refused("VALUE_NOT_ALLOWED")
    rows = reader.links_of([record], only)
    rows.sort(key=lambda r: str(r["seen_on"]) if str(r["seen_on"])[:1].isdigit() else "", reverse=True)
    rows.sort(key=lambda r: (r["basis"] != "confirmed", r["kind"] != "Evidence", _CONFIDENCE.get(r["confidence"], 3)))
    links = [
        {
            "link": r["type"],
            "direction": "out" if r["out"] else "in",
            "to": r["to"],
            "kind": r["kind"],
            "ws": r["ws"],
            **({"name": r["name"]} if r.get("name") else {}),
            "source": r["source"],
            "seen_on": r["seen_on"],
            "basis": r["basis"],
            "confidence": r["confidence"],
        }
        for r in rows[:few]
    ]
    return {"at": record, "links": links, "more": max(0, len(rows) - few)}
