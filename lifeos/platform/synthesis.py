"""WP7: shared evidence-backed current understanding of one subject.

Pure functions over facts the retrieval already returned (see memory_router.discover). A claim is kept only with a
citation; when two facts give the same subject different values the newest dated revision wins and the older one is
listed as superseded. `summary` turns those into what is true now, what changed lately and what is unknown about one
person, company or project (`graph_facts` shapes its links). Health and money are left out. Nothing is written to Notion here.
"""

import re
from datetime import date, datetime, timedelta, timezone

from lifeos.platform import ct_stamp, memory_filter

RECENT_DAYS = 30
NOW_MAX, CHANGED_MAX, NOTES_MAX = 10, 6, 5
_MONEY = re.compile(memory_filter._MONEY, re.I)
# Free text (notes, file names, meeting titles, record fields) passed no model filter on its way here, so words that only
# suggest health or money are enough to leave a line out. A link between two named records is not free text.
_PRIVATE = re.compile(
    r"\b(?:hospital\w*|emergency (?:room|department)|admit\w*|admission\w*|bonus\w*|severance|laid[- ]?off|lay[- ]?offs?|stroke|heart attack|clinic\w*|doctor\w*|disease|disorder|sick|ill|rehab\w*|sober|disab\w*|mental health"
    r"|health|treatment|earn(?:s|ed|ing|ings)?|salar\w*|wages?|paid|pays?|payments?|incomes?|debts?|loans?|mortgage|rent"
    r"|revenue|invoic\w*|net worth|compensation|savings)\b"
    r"|\b\d{1,3}(?:,\d{3})+\b|\b\d+(?:\.\d+)?\s?k\b",
    re.I,
)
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


def _held(edge, today, moment):
    """Whether a meeting has happened: a day before today; a day after today never; today only with a time on its link
    that is not later than `moment` (a meeting on the calendar for later today has only its day)."""
    day = _day(edge)
    if not today or day < today:
        return True
    at = str(edge.get("evidence_at") or "")
    if day > today or moment is None or len(at) <= 10:
        return False
    try:
        when = datetime.fromisoformat(at.replace("Z", "+00:00"))
    except ValueError:
        return False
    return when.tzinfo is not None and when <= moment


def graph_facts(start, nodes, edges, today=None):
    """The links of one active record as summary facts. A later employer replaces an earlier one, for the person asked and
    for everyone listed at the company asked; only the newest meeting is current. `today` is Jim's day (Chicago) as
    YYYY-MM-DD, or the moment now, from which the day is taken."""
    moment = None
    if isinstance(today, datetime):
        moment = today if today.tzinfo else today.replace(tzinfo=timezone.utc)
        today = moment.astimezone(ct_stamp.CENTRAL).date().isoformat()
    name = lambda n: nodes.get(n, {}).get("name") or n.split(":", 1)[1]
    left = {(src, dst): _day(edge) for (kind, src, dst), edge in edges.items() if kind == "WORKED_FOR"}
    # leaving a company ends the job there, unless a newer source says the person works there again
    edges = {
        key: edge
        for key, edge in edges.items()
        if key[0] != "WORKS_AT" or key[1:] not in left or left[key[1:]] < _day(edge)
    }
    employed = {}  # person -> (newest day, companies of that day)
    for (kind, src, dst), edge in edges.items():
        if kind == "WORKS_AT":
            day, at = employed.get(src, ("", set()))
            if _day(edge) >= day:
                employed[src] = (_day(edge), (at if _day(edge) == day else set()) | {dst})
    facts, jobs, meetings = [], {}, []

    def add(subject, value, edge, **more):
        facts.append(
            {
                "subject": subject,
                "value": value,
                "revised": _day(edge),
                "ref": edge.get("ref") or "graph",
                "link": True,
                **more,
            }
        )

    for (kind, src, dst), edge in sorted(edges.items()):
        if start not in (src, dst) or kind == "DOCUMENTED_IN":
            continue
        other = dst if src == start else src
        if kind == "ATTENDED":
            meetings.append((_day(edge), other, edge))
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
        elif edge.get("ended_only"):
            continue  # the end of a job memory stated, kept only so the job is not current again; never shown
        elif src == start and kind in _PERSON:
            add(f"{_PERSON[kind]} {name(other)}", "yes", edge)
        else:
            words = kind.lower().replace("_", " ")
            add(f"{name(src)} {words} {name(dst)}", "yes", edge, slot="people")
    # the newest meeting that has happened, by its title from the graph: of two on one day the one with a title wins; a
    # future meeting is never the last one; never the internal key, and no title leaves the line out
    held = [m for m in meetings if _held(m[2], today, moment)]
    if held:
        _, other, edge = max(held, key=lambda m: (m[0], bool(nodes.get(m[1], {}).get("name"))))
        if nodes.get(other, {}).get("name"):
            add("last meeting", nodes[other]["name"], edge, quiet=True, link=False)
    for rows in jobs.values():  # one fact per day, so two jobs seen the same day are both current
        add("works at", "; ".join(n for n, _ in rows), rows[0][1])
    node = nodes.get(start, {})
    for field, subject in (("rel", "relationship"), ("status", "status")):
        if node.get(field):
            add(subject, node[field], {}, link=False)
    return facts


def summary(facts, kind, as_of):
    """-> {"now", "changed", "notes", "unknown", "left_out"} of one subject. Each line carries its source and its day
    ("unknown" when the source gives none); a replaced fact appears under changed only, marked as no longer current.
    A memory note says what was true on its day, so notes are listed apart and never as what is true now."""
    text = lambda f: f["subject"] if f["value"] == "yes" else f"{f['subject']}: {f['value']}"
    safe = []
    for f in facts:
        said = f"{f['subject']} {f['value']}"
        private = memory_filter.patterns(said) or _MONEY.search(said) or (not f.get("link") and _PRIVATE.search(said))
        if not private:
            safe.append({**f, "cite": f.get("ref") or f.get("source") or "unknown"})
    merged = synthesize(safe, as_of)
    of = {f["subject"]: f for f in safe}

    def line(f, prefix=""):
        src = of[f["subject"]].get("source")
        cite = f["cite"] if src in (None, f["cite"]) else f"{src}: {f['cite']}"
        return {"fact": prefix + text(f), "source": cite, "date": f.get("revised") or "unknown"}

    since = str(date.fromisoformat(as_of) - timedelta(days=RECENT_DAYS))
    claims = sorted(merged["claims"], key=lambda c: c["revised"], reverse=True)
    notes = [line(c) for c in claims if of[c["subject"]].get("note")]
    claims = [c for c in claims if not of[c["subject"]].get("note")]
    now = [line(c) for c in claims if not of[c["subject"]].get("gone")]
    changed = [line(c) for c in claims if c["revised"] >= since or of[c["subject"]].get("gone")]
    changed += [line(f, "no longer current: ") for f in merged["superseded"] if not f.get("quiet")]
    changed.sort(key=lambda row: row["date"] if row["date"] != "unknown" else "", reverse=True)
    filled = {f.get("slot") or f["subject"] for f in safe if not f.get("note")}
    return {
        "now": now[:NOW_MAX],
        "changed": changed[:CHANGED_MAX],
        "notes": notes[:NOTES_MAX],
        "unknown": [slot for slot in _SLOTS.get(kind, ()) if slot not in filled],
        "left_out": max(0, len(now) - NOW_MAX) + max(0, len(changed) - CHANGED_MAX) + max(0, len(notes) - NOTES_MAX),
    }
