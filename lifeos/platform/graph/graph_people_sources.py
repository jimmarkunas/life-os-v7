"""Jim's people as one hashed record each: iCloud contacts, Gmail, Calendar, Granola, the LinkedIn sheet and what Jim stated in chat.

Manual rows can come from one private local file (JSON lines, outside the repository, deleted after the load); approved live readers add bounded Gmail
header and structured memory rows in memory. A person row is (source, name, company, email, a day,
for an attendee the meeting) or a fact row (source "fact": a relationship conclusion, its evidence source, a pointer and a day; never the text read).
One Person per human: the same email, or the same full first-and-last name from different sources, is one record and its company changes are dated
history (WORKS_AT). Two records from one source, a one-word name or an initial stay apart. A name merge is tagged `name-match` on its source reference so
it can be reversed. A relationship (co-founder, worked for, advises) is written only when two independent sources agree or Jim said it; one inferred source
is a proposal for the Agent Inbox. Only the Personal workspace. Names stay in this process, the Inbox and Aura."""

import json
import re
from datetime import date, datetime, timedelta, timezone
from email.utils import getaddresses

from lifeos.platform.graph import graph_index as gi
from lifeos.platform.graph.graph_life_key import id_key, key, norm
from lifeos.platform.graph.graph_sources import SourceError

SOURCES = ("contacts", "linkedin", "gmail", "calendar", "granola", "memory")
PREFIX = {
    "contacts": "contacts",
    "linkedin": "drive",
    "gmail": "gmail",
    "calendar": "calendar",
    "granola": "granola",
    "memory": "memory",
}
LINKS = {"works_at": "WORKS_AT", "co_founder_of": "CO_FOUNDER_OF", "worked_for": "WORKED_FOR", "advises": "ADVISES"}
RUN = "people2"
GAP_DAYS = 183
_DAY = gi._PATTERN["start"]
_FIELDS = ("name", "company", "email", "day", "mid", "mtitle", "kind", "src", "rel", "stated", "up")
_MEMORY_RELATION = re.compile(
    r"^(?P<name>[A-Z][A-Za-z.'-]+(?:\s+[A-Z][A-Za-z.'-]+)+)\s+"
    r"(?P<verb>works|worked)\s+(?P<prep>at|for)\s+"
    r"(?P<company>[A-Z][A-Za-z0-9&.,'() -]{1,79})[.!]?$"
)


def _gmail_people(read, after, excluded):
    """-> bounded Gmail person rows from From/To only; the gateway operation never returns a message body."""
    if read is None:
        excluded["people_gmail_unavailable"] = 1
        return []
    try:
        reply = read("gmail_headers", {"account": "personal", "after": after, "limit": 100})
    except SourceError:
        excluded["people_gmail_unavailable"] = 1
        return []
    data = reply.get("data") if isinstance(reply, dict) else None
    messages = data.get("results") if isinstance(data, dict) else None
    if not isinstance(reply, dict) or reply.get("ok") is not True or not isinstance(messages, list):
        excluded["people_gmail_unavailable"] = 1
        return []
    excluded["people_gmail_truncated"] = int(bool(data.get("truncated")))
    rows = []
    for message in messages:
        if not isinstance(message, dict) or not isinstance(message.get("internal_date"), str):
            excluded["people_gmail_unavailable"] = 1
            return []
        try:
            day = datetime.fromtimestamp(int(message["internal_date"]) / 1000, timezone.utc).date().isoformat()
        except (ValueError, OverflowError, OSError):
            excluded["people_gmail_unavailable"] = 1
            return []
        for header in (message.get("from", ""), message.get("to", "")):
            if not isinstance(header, str):
                excluded["people_gmail_unavailable"] = 1
                return []
            for display, address in getaddresses([header]):
                address = address.strip().lower()
                if address.count("@") != 1 or any(c.isspace() for c in address):
                    continue
                local, domain = address.split("@", 1)
                if not local or not domain:
                    continue
                if local.casefold().replace("-", "") in {"noreply", "mailerdaemon"}:
                    continue
                name = " ".join(display.strip().strip('"').split())
                if not name:
                    name = re.sub(r"[._+-]+", " ", local).title()
                if len(name) >= 4:
                    rows.append({"s": "gmail", "name": name, "email": address, "day": day})
    excluded["people_gmail_messages"] = len(messages)
    excluded["people_gmail_rows"] = len(rows)
    return rows


def _memory_people(read, run_day, excluded):
    """-> memory person/fact rows only for explicit, structured employment statements; no prose is retained."""
    if read is None:
        excluded["people_memory_unavailable"] = 1
        return []
    try:
        reply = read(
            "memory_recall",
            {
                "workspace": "Personal",
                "query": "people and work relationships Jim explicitly stated: named people, who works or worked at which company",
                "top_k": 3,
            },
        )
    except SourceError:
        excluded["people_memory_unavailable"] = 1
        return []
    # the first-class memory tool replies flat ({"ok": true, "items": [...], ...}); memory_tools.unwrap lifts `data` to the top
    items = reply.get("items") if isinstance(reply, dict) else None
    if not isinstance(reply, dict) or reply.get("ok") is not True or not isinstance(items, list):
        excluded["people_memory_unavailable"] = 1
        return []
    rows = []
    for item in items:
        if not isinstance(item, dict) or not isinstance(item.get("text"), str):
            excluded["people_memory_unavailable"] = 1
            return []
        match = _MEMORY_RELATION.fullmatch(" ".join(item["text"].split()))
        if not match:
            continue
        name, verb, prep, company = match.group("name", "verb", "prep", "company")
        kind = "works_at" if verb == "works" else "worked_for"
        day = item.get("stored_at_ct", "")
        day = day[:10] if isinstance(day, str) and _DAY.match(day[:10]) else run_day
        rows.extend(
            (
                {"s": "memory", "name": name, "company": company, "day": day},
                {
                    "s": "fact",
                    "src": "memory",
                    "name": name,
                    "kind": kind,
                    "company": company,
                    "day": day,
                    "rel": f"{verb} {prep}",
                    "stated": "1",
                },
            )
        )
    excluded["people_memory_items"] = len(items)
    excluded["people_memory_rows"] = len(rows)
    return rows


def live_people_records(read, run_day, excluded=None):
    """-> graph records from approved live Gmail header and Personal memory reads inside the existing graph refresh."""
    excluded = {} if excluded is None else excluded
    after = (date.fromisoformat(run_day) - timedelta(days=GAP_DAYS)).isoformat()
    rows = [*_gmail_people(read, after, excluded), *_memory_people(read, run_day, excluded)]
    counts, proposals, info = {}, [], {}
    nodes, edges, people = people_records(rows, run_day, counts, proposals, info)
    excluded.update(counts)
    excluded["people_live_records"] = len(people)
    return nodes, edges


def load_rows(path):
    """-> the rows of the private file; any line of the wrong shape stops the load."""
    try:
        with open(path, encoding="utf-8") as handle:
            return [json.loads(line) for line in handle if line.strip()]
    except ValueError:
        raise SourceError("SOURCE_SHAPE") from None


def _row(raw):
    if not isinstance(raw, dict) or raw.get("s") not in (*SOURCES, "fact") or raw.get("src", "contacts") not in SOURCES:
        raise SourceError("SOURCE_SHAPE")
    if raw["s"] == "fact" and raw.get("kind") not in (*LINKS, "bytalos"):
        raise SourceError("SOURCE_SHAPE")
    if any(raw.get(f) is not None and not isinstance(raw[f], str) for f in _FIELDS):
        raise SourceError("SOURCE_SHAPE")
    row = {f: " ".join((raw.get(f) or "").split()) for f in _FIELDS}
    return {**row, "s": raw["s"], "email": row["email"].lower()}


def _full(name):
    """A first-and-last name: at least two words, none of them an initial."""
    words = norm(name).split()
    return len(words) > 1 and all(len(w) > 1 for w in words)


def _clusters(rows, counts):
    """-> (groups of row numbers, the rows a name match joined). Union-find: a shared email, the same name and company, or the same full name from different sources is one person."""
    parent = list(range(len(rows)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(marks):
        seen = {}
        for i, mark in marks:
            parent[find(i)] = find(seen.setdefault(mark, i))

    union([(i, ("e", r["email"])) for i, r in enumerate(rows) if r["email"]])
    union([(i, ("c", norm(r["name"]), norm(r["company"]))) for i, r in enumerate(rows) if norm(r["company"])])
    named, joined = {}, set()
    for i, r in enumerate(rows):
        named.setdefault(norm(r["name"]), []).append(i)
    for name, idx in named.items():
        roots = {find(i): {rows[j]["s"] for j in idx if find(j) == find(i)} for i in idx}
        if len(roots) < 2:
            continue
        if not _full(name):
            counts["people_apart_short_name"] = counts.get("people_apart_short_name", 0) + len(roots)
        elif sum(len(s) for s in roots.values()) != len(set().union(*roots.values())):
            counts["people_apart_same_source"] = counts.get("people_apart_same_source", 0) + len(roots)
        else:
            union([(i, "n") for i in idx])
            joined.update(idx)
            counts["people_name_match_merged"] = counts.get("people_name_match_merged", 0) + len(roots) - 1
    groups = {}
    for i in range(len(rows)):
        groups.setdefault(find(i), []).append(i)
    return list(groups.values()), joined


def people_records(raw_rows, run_day, excluded=None, proposals=None, info=None):
    """-> (nodes, edges, person ids). `excluded` receives counts only; `proposals` the low-confidence facts and `info` per person
    {name, links, last, upcoming} for the Inbox suggestions: both hold names and stay in the private run."""
    excluded = {} if excluded is None else excluded
    proposals, info = ([] if proposals is None else proposals), ({} if info is None else info)
    raw = [_row(r) for r in raw_rows]
    rows = [r for r in raw if r["s"] != "fact" and len(norm(r["name"])) >= 4]
    facts = [r for r in raw if r["s"] == "fact" and len(norm(r["name"])) >= 4]
    excluded.update(
        people_rows=len(rows), people_rows_no_name=len(raw) - len(facts) - len(rows), people_fact_rows=len(facts)
    )
    groups, joined = _clusters(rows, excluded)
    by_name = {}
    for group in groups:
        by_name.setdefault(norm(rows[group[0]]["name"]), []).append(group)
    nodes, edges, people, owner = {}, {}, set(), {}

    def node(kind, field, value, name=None, **more):
        who = f"{kind}:{value}"
        nodes[who] = {"kind": kind, field: value, **({"name": name[: gi.TEXT_LIMIT]} if name else {}), **more}
        return who

    def edge(etype, src, dst, ref, day, basis="confirmed"):
        edges[(etype, src, dst)] = dict(
            type=etype, src=src, dst=dst, ws="Personal", evidence_at=day, basis=basis, ref=ref
        )

    for name, same in sorted(by_name.items()):
        for group in same:
            members = [rows[i] for i in group]
            mark = next((m["email"] for m in members if m["email"]), "") or next(
                (norm(m["company"]) for m in members if norm(m["company"])), ""
            )
            ident = key(
                "person", name if len(same) == 1 else f"{name} {mark or '|'.join(sorted({m['s'] for m in members}))}"
            )
            who = f"Person:{ident}"
            people.add(who)
            owner.setdefault(name, []).append((who, {norm(m["company"]) for m in members}))
            names = {norm(m["name"]): m["name"] for m in members}
            alias = "; ".join(v for k, v in names.items() if k != name)[: gi.TEXT_LIMIT]
            sources = [s for s in SOURCES if any(m["s"] == s for m in members)]
            tag = "name-match-" if joined & set(group) else ""
            last = {"name": members[0]["name"], "links": set(), "last": "", "upcoming": any(m["up"] for m in members)}
            info[who] = last
            nodes[who] = {
                "kind": "Person",
                "person": ident,
                "name": members[0]["name"][: gi.TEXT_LIMIT],
                **({"alias": alias} if alias else {}),
            }
            for n, source in enumerate(sources):
                mine = [m for m in members if m["s"] == source]
                excluded[f"people_from_{source}"] = excluded.get(f"people_from_{source}", 0) + 1
                ref = f"{PREFIX[source]}:{RUN}-{tag if n else ''}{run_day}"
                days = sorted(m["day"] for m in mine if _DAY.match(m["day"]))
                day = days[-1] if days else run_day
                if source in ("gmail", "calendar", "granola"):
                    last["last"] = max(last["last"], day)
                node_ref = "SourceRef:" + ref
                nodes[node_ref] = {"kind": "SourceRef", "src": ref}
                edge("DOCUMENTED_IN", who, node_ref, ref, day)
                for m in mine:
                    if norm(m["company"]):
                        co = node("Company", "co", key("co", m["company"]), m["company"])
                        edge("WORKS_AT", who, co, ref, m["day"] if _DAY.match(m["day"]) else day)
                    if source in ("calendar", "granola") and m["mid"]:
                        meeting = node("Meeting", "meet", id_key("meet", m["mid"]), m["mtitle"] or None)
                        edge("ATTENDED", who, meeting, ref, m["day"] if _DAY.match(m["day"]) else day)
    written = {}
    for f in sorted(facts, key=lambda f: (f["name"], f["kind"], f["company"], f["src"])):
        mine = owner.get(norm(f["name"]), [])
        mine = [w for w, cos in mine if norm(f["company"]) in cos] if len(mine) > 1 else [w for w, _ in mine]
        if (
            f["kind"] == "bytalos" and not mine
        ):  # a Bytalos contact is only a proposal: no Person is written before Jim says yes
            mine = [f"Person:{key('person', f['name'])}"]
        if len(mine) != 1:
            excluded["people_facts_unmatched"] = excluded.get("people_facts_unmatched", 0) + 1
            continue
        written.setdefault((mine[0], f["kind"], norm(f["company"])), []).append(f)
    for (who, kind, co), fs in written.items():
        high = len({f["src"] for f in fs}) > 1 or any(f["stated"] for f in fs)
        day = max([f["day"] for f in fs if _DAY.match(f["day"])] or [run_day])
        name = info.get(who, fs[0])["name"]
        if kind == "bytalos" or not high:
            proposals.append(
                dict(
                    person=name,
                    kind=kind,
                    company=fs[0]["company"],
                    rel=fs[0]["rel"],
                    day=day,
                    key=key("fact", f"{who}|{kind}|{co}"),
                )
            )
            excluded["people_links_proposed"] = excluded.get("people_links_proposed", 0) + 1
            continue
        info[who]["links"].add(kind)
        co_name, ref = fs[0]["company"], f"{PREFIX[fs[0]['src']]}:{RUN}-{run_day}"
        if norm(co_name):
            edge(LINKS[kind], who, node("Company", "co", key("co", co_name), co_name), ref, day)
        nodes[who].update(rel=(fs[0]["rel"] or kind.replace("_", " "))[: gi.TEXT_LIMIT], relc="high")
        excluded[f"people_links_{kind}"] = excluded.get(f"people_links_{kind}", 0) + 1
    excluded.update(
        people_clusters=len(groups),
        people_merged=len(rows) - len(groups),
        people_name_shared=sum(len(g) > 1 for g in by_name.values()),
    )
    return list(nodes.values()), list(edges.values()), people


def carry(existing_nodes, existing_edges):
    """-> (nodes, edges) of the people records the graph already holds, so a refresh that has no private file keeps them."""
    edges = [
        {k: v for k, v in e.items() if k != "suppressed"}
        for e in existing_edges.values()
        if not e["suppressed"] and f":{RUN}-" in e.get("ref", "")
    ]
    ids = {e[end] for e in edges for end in ("src", "dst")}
    return [
        {k: v for k, v in existing_nodes[i].items() if k != "suppressed"} for i in sorted(ids) if i in existing_nodes
    ], edges


def suggestions(proposals, info, run_day, seen):
    """-> Agent Inbox items not in `seen`: at most 3 facts to confirm and at most 3 suggestions (a meeting in the next 24 hours, a relationship gone quiet)."""
    today, briefs = date.fromisoformat(run_day), []
    asks = [
        {
            "key": f"p2-{p['key']}",
            "urgency": "This week",
            "subject": f"Is {p['person']} {'a Bytalos contact' if p['kind'] == 'bytalos' else p['kind'].replace('_', ' ') + ' ' + p['company']}? Yes or no",
            "details": f"Reply 'yes {p['key'][:6]}' or 'no {p['key'][:6]}'. Seen {p['day']}.",
        }
        for p in proposals
    ]
    for who, i in sorted(info.items()):
        quiet = i["last"] and date.fromisoformat(i["last"]) < today - timedelta(days=GAP_DAYS)
        if i["upcoming"] or (i["links"] - {"works_at"} and quiet):
            why = "meeting in the next 24 hours" if i["upcoming"] else "no contact for 6 months"
            briefs.append(
                {
                    "key": f"p2-{key('fact', who + why + (run_day if i['upcoming'] else ''))}",
                    "urgency": "Today" if i["upcoming"] else "This week",
                    "subject": f"{i['name']}: {why}",
                    "details": f"Relationship: {', '.join(sorted(i['links'])) or 'not recorded'}. Last contact {i['last'] or 'unknown'}.",
                }
            )
    return [it for group in (asks, briefs) for it in [x for x in group if x["key"] not in seen][:3]]
