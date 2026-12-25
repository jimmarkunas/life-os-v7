"""WP7: shared evidence-backed current understanding of one subject.

Pure functions over facts the retrieval already returned (see memory_router.discover). A claim is kept only with a
citation; when two facts give the same subject different values the newest dated revision wins and the older one is
listed as superseded. `summary` turns those into what is true now, what changed lately and what is unknown about one
person, company or project (`graph_facts` shapes its links). Health and money are left out. Nothing is written to Notion here.
"""

import re
from datetime import date, timedelta

from lifeos.platform import memory_filter

RECENT_DAYS = 30
NOW_MAX, CHANGED_MAX = 10, 6
_MONEY = re.compile(memory_filter._MONEY, re.I)
# what a summary of each kind says it does not know when no fact fills the slot
_SLOTS = {"Person": ("works at", "relationship"), "Company": ("people",), "Project": ("status",)}
_PERSON = {
    "WORKED_FOR": "formerly worked for",
    "ADVISES": "advises",
    "CO_FOUNDER_OF": "co-founder of",
    "CONTACT_FOR": "contact for",
}


def synthesize(facts, as_of):
    """-> {"as_of", "claims": [{"subject", "value", "cite", "revised"}], "superseded": [...], "unsupported": n}."""
    best, superseded, unsupported = {}, [], 0
    for fact in facts or []:
        if not fact.get("cite") or not fact.get("subject") or "value" not in fact:
            unsupported += 1
            continue
        current = best.get(fact["subject"])
        if current is None or str(fact.get("revised") or "") > str(current.get("revised") or ""):
            if current is not None:
                superseded.append(current)
            best[fact["subject"]] = fact
        else:
            superseded.append(fact)
    claims = [
        {"subject": s, "value": f["value"], "cite": f["cite"], "revised": f.get("revised") or ""}
        for s, f in sorted(best.items())
    ]
    return {"as_of": as_of, "claims": claims, "superseded": superseded, "unsupported": unsupported}


def _day(edge):
    return str(edge.get("evidence_at") or "")[:10]


def graph_facts(start, nodes, edges):
    """The links of one active record as summary facts. A later employer replaces an earlier one, for the person asked and
    for everyone listed at the company asked; only the newest meeting is current."""
    name = lambda n: nodes.get(n, {}).get("name") or n.split(":", 1)[1]
    employed = {}  # person -> (newest day, companies of that day)
    for (kind, src, dst), edge in edges.items():
        if kind == "WORKS_AT":
            day, at = employed.get(src, ("", set()))
            if _day(edge) >= day:
                employed[src] = (_day(edge), (at if _day(edge) == day else set()) | {dst})
    facts, jobs = [], {}

    def add(subject, value, edge, **more):
        facts.append(
            {"subject": subject, "value": value, "revised": _day(edge), "ref": edge.get("ref") or "graph", **more}
        )

    for (kind, src, dst), edge in sorted(edges.items()):
        if start not in (src, dst) or kind == "DOCUMENTED_IN":
            continue
        other = dst if src == start else src
        if kind == "ATTENDED":
            add("last meeting", name(other), edge, quiet=True)
        elif kind == "WORKS_AT" and src == start:
            jobs.setdefault(_day(edge), []).append((name(dst), edge))
        elif kind == "WORKS_AT" and dst == start:
            day, at = employed[src]
            if start in at:
                add(f"works here: {name(src)}", "yes", edge, slot="people")
            else:
                now_at = ", ".join(sorted(name(c) for c in at))
                moved = {**edge, "evidence_at": day}
                add(f"no longer here: {name(src)}", f"now at {now_at}", moved, slot="people", gone=True)
        elif src == start and kind in _PERSON:
            add(f"{_PERSON[kind]} {name(other)}", "yes", edge)
        else:
            words = kind.lower().replace("_", " ")
            add(f"{name(src)} {words} {name(dst)}", "yes", edge, slot="people")
    for rows in jobs.values():  # one fact per day, so two jobs seen the same day are both current
        add("works at", "; ".join(n for n, _ in rows), rows[0][1])
    node = nodes.get(start, {})
    for field, subject in (("rel", "relationship"), ("status", "status")):
        if node.get(field):
            add(subject, node[field], {})
    return facts


def summary(facts, kind, as_of):
    """-> {"now", "changed", "unknown", "left_out"} of one subject. Each line carries its source and its day ("unknown"
    when the source gives none); a replaced fact appears under changed only, marked as no longer current."""
    text = lambda f: f["subject"] if f["value"] == "yes" else f"{f['subject']}: {f['value']}"
    safe = []
    for f in facts:
        said = f"{f['subject']} {f['value']}"
        if not memory_filter.patterns(said) and not _MONEY.search(said):
            safe.append({**f, "cite": f.get("ref") or f.get("source") or "unknown"})
    merged = synthesize(safe, as_of)
    of = {f["subject"]: f for f in safe}

    def line(f, prefix=""):
        src = of[f["subject"]].get("source")
        cite = f["cite"] if src in (None, f["cite"]) else f"{src}: {f['cite']}"
        return {"fact": prefix + text(f), "source": cite, "date": f.get("revised") or "unknown"}

    since = str(date.fromisoformat(as_of) - timedelta(days=RECENT_DAYS))
    claims = sorted(merged["claims"], key=lambda c: c["revised"], reverse=True)
    now = [line(c) for c in claims if not of[c["subject"]].get("gone")]
    changed = [line(c) for c in claims if c["revised"] >= since or of[c["subject"]].get("gone")]
    changed += [line(f, "no longer current: ") for f in merged["superseded"] if not f.get("quiet")]
    changed.sort(key=lambda row: row["date"] if row["date"] != "unknown" else "", reverse=True)
    filled = {f.get("slot") or f["subject"] for f in safe}
    return {
        "now": now[:NOW_MAX],
        "changed": changed[:CHANGED_MAX],
        "unknown": [slot for slot in _SLOTS.get(kind, ()) if slot not in filled],
        "left_out": max(0, len(now) - NOW_MAX) + max(0, len(changed) - CHANGED_MAX),
    }
