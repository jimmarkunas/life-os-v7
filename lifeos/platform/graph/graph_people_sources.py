"""Jim's people as hashed graph records: iCloud contacts, Gmail correspondents, Calendar and Granola attendees and the LinkedIn sheet.

Rows come from one private local file (JSON lines, outside the repository, deleted after the load): source, name, company, email, a day and, for an
attendee, the meeting. A Person is the same one only on a strong key: the same email, or the exact same normalized name plus company. A name that
sits on two people stays two Persons, each keyed by its name plus its own email or company, so a name alone resolves to UNKNOWN. A Person links to a
Company (CONTACT_FOR) and to the meetings attended (ATTENDED); nothing links a Person to a goal directly, so a person with no meeting that names a goal is
untraced. No title, phone, address, note or message text is read. Only the Personal workspace. Names stay in this process and in Aura."""

import json
import re

from lifeos.platform.graph import graph_index as gi
from lifeos.platform.graph.graph_life_key import id_key, key, norm
from lifeos.platform.graph.graph_sources import SourceError

SOURCES = ("contacts", "linkedin", "gmail", "calendar", "granola")
PREFIX = {"contacts": "contacts", "linkedin": "drive", "gmail": "gmail", "calendar": "calendar", "granola": "granola"}
MIN_NAME = 4
_DAY = re.compile(r"^20[0-9]{2}-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])$")
_FIELDS = ("name", "company", "email", "day", "mid", "mtitle")


def load_rows(path):
    """-> the rows of the private file; any line of the wrong shape stops the load."""
    rows = []
    with open(path, encoding="utf-8") as handle:
        for line in handle:
            if line.strip():
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    raise SourceError("SOURCE_SHAPE") from None
    return rows


def _row(raw):
    if not isinstance(raw, dict) or raw.get("s") not in SOURCES:
        raise SourceError("SOURCE_SHAPE")
    row = {f: raw.get(f) for f in _FIELDS}
    if any(v is not None and not isinstance(v, str) for v in row.values()):
        raise SourceError("SOURCE_SHAPE")
    row = {f: " ".join((v or "").split()) for f, v in row.items()}
    row["s"], row["email"] = raw["s"], row["email"].lower()
    return row


def _clusters(rows):
    """Union-find over the rows: a shared email, or the same normalized name and company, is the same person."""
    parent = list(range(len(rows)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    seen = {}
    for i, row in enumerate(rows):
        marks = ([("e", row["email"])] if row["email"] else []) + (
            [("n", norm(row["name"]), norm(row["company"]))] if norm(row["company"]) else []
        )
        for mark in marks:
            j = seen.setdefault(mark, i)
            parent[find(i)] = find(j)
    groups = {}
    for i in range(len(rows)):
        groups.setdefault(find(i), []).append(i)
    return list(groups.values())


def people_records(raw_rows, run_day, excluded=None):
    """-> (nodes, edges, person ids). `excluded` receives counts only."""
    excluded = {} if excluded is None else excluded
    rows, skipped = [], 0
    for raw in raw_rows:
        row = _row(raw)
        if len(norm(row["name"])) < MIN_NAME:
            skipped += 1
        else:
            rows.append(row)
    excluded.update(people_rows=len(rows), people_rows_no_name=skipped)
    groups = _clusters(rows)
    by_name = {}
    for group in groups:
        by_name.setdefault(norm(rows[group[0]]["name"]), []).append(group)
    nodes, edges, people = {}, {}, set()

    def node(kind, field, value, name=None):
        who = f"{kind}:{value}"
        nodes[who] = {"kind": kind, field: value, **({"name": name[: gi.TEXT_LIMIT]} if name else {})}
        return who

    def edge(etype, src, dst, ref, day, basis):
        edges[(etype, src, dst)] = {
            "type": etype,
            "src": src,
            "dst": dst,
            "ws": "Personal",
            "evidence_at": day,
            "basis": basis,
            "ref": ref,
        }

    ambiguous = 0
    for name, same in sorted(by_name.items()):
        for group in same:
            members = [rows[i] for i in group]
            first = members[0]
            if len(same) == 1:
                ident = key("person", name)
            else:
                ambiguous += 1
                mark = (
                    next((m["email"] for m in members if m["email"]), "")
                    or next((norm(m["company"]) for m in members if norm(m["company"])), "")
                    or "|".join(sorted({m["s"] for m in members}))
                )
                ident = key("person", f"{name} {mark}")
            person = node("Person", "person", ident, first["name"])
            people.add(person)
            for source in SOURCES:
                mine = [m for m in members if m["s"] == source]
                if not mine:
                    continue
                excluded[f"people_from_{source}"] = excluded.get(f"people_from_{source}", 0) + 1
                ref = f"{PREFIX[source]}:people-{run_day}"
                days = sorted(m["day"] for m in mine if _DAY.match(m["day"]))
                day = days[-1] if days else run_day
                node_ref = "SourceRef:" + ref
                nodes[node_ref] = {"kind": "SourceRef", "src": ref}
                edge("DOCUMENTED_IN", person, node_ref, ref, day, "confirmed")
                for m in mine:
                    if norm(m["company"]):
                        co = node("Company", "co", key("co", m["company"]), m["company"])
                        edge("CONTACT_FOR", person, co, ref, day, "confirmed")
                    if source in ("calendar", "granola") and m["mid"]:
                        meeting = node("Meeting", "meet", id_key("meet", m["mid"]), m["mtitle"] or None)
                        edge("ATTENDED", person, meeting, ref, m["day"] if _DAY.match(m["day"]) else day, "confirmed")
    excluded.update(people_clusters=len(groups), people_merged=len(rows) - len(groups), people_name_shared=ambiguous)
    return list(nodes.values()), list(edges.values()), people


def goal_links(people, edges):
    """-> ({goal id: people}, untraced): a person is linked to a goal only through a meeting they attended that is about it."""
    about = {}
    for e in edges:
        if e["type"] == "ABOUT" and e["dst"].startswith("Goal:"):
            about.setdefault(e["src"], set()).add(e["dst"])
    linked = {}
    for e in edges:
        if e["type"] == "ATTENDED" and e["src"] in people:
            for goal in about.get(e["dst"], ()):
                linked.setdefault(goal, set()).add(e["src"])
    traced = set().union(*linked.values()) if linked else set()
    return {g: len(p) for g, p in sorted(linked.items())}, len(set(people) - traced)
