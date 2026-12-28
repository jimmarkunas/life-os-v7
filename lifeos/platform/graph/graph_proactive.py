"""Proactive intelligence (step 58, with step 45): up to three signals Jim did not ask about, each with its evidence.

Off by default behind one switch (GRAPH_PROACTIVE). It reads nothing itself: the caller gives the records and links that
`graph_workspace_read.Reader` already allowed, and this module only works on them. It stores nothing: what Jim answered
(`memory`) comes in and goes out as a plain dict for the existing approved mechanism to keep. It sends nothing. The result
is text for a briefing that already exists; which briefing is the owner's choice and nothing here is wired to one.

A signal needs a source on its records and links, or it is dropped. A signal Jim dismissed, marked known or incorrect, or
that was shown with the same evidence, is not shown again until the evidence changes. A snoozed one waits for its date.
Analytics (step 57) may add candidates through `hints`; if it gives nothing, or fails, the rest is unchanged."""

import hashlib
from datetime import date, timedelta

LIFE, BUILD = ("Personal", "Bytalos", "TGP"), "Build"
MAX_SHOWN, SOON, STALE = 3, 14, 45
DISPOSITIONS = ("pursue", "dismiss", "snooze", "known", "incorrect")
WEIGHT = {"risk": 5, "prerequisite": 4, "opportunity": 4, "decision": 3, "connection": 3, "neglected": 2}
EFFORT = {"low": 0, "medium": 1, "high": 2}


def enabled(value):
    return (value or "").strip().lower() in ("on", "1", "true", "yes")


def _day(text):
    try:
        return date.fromisoformat(str(text)[:10])
    except ValueError:
        return None


def _scope(allowed):
    """Build is a view of its own: never mixed with the life workspaces."""
    allowed = set(allowed or ())
    return {BUILD} if allowed == {BUILD} else allowed - {BUILD, "TGP"}  # TGP never comes out, whatever is asked


def _sourced(item):
    return bool(item.get("src")) and _day(item.get("seen")) is not None


def _evidence(*items):
    return [{"source": i["src"], "seen": str(i["seen"])[:10]} for i in items]


def _signal(kind, ids, title, why, items, effort, ws, today, due=None, confirmed=True, next_step=""):
    items = [i for i in items if i]
    key = kind + ":" + ",".join(sorted(ids))
    return {
        "key": key,
        "kind": kind,
        "title": title,
        "why_now": why,
        "evidence": _evidence(*items) if all(_sourced(i) for i in items) else [],
        "due": due.isoformat() if due else None,
        "effort": effort,
        "workspaces": sorted(ws),
        "confirmed": confirmed,
        "next": next_step,
        "score": WEIGHT[kind]
        + (3 if due and (due - today).days <= 7 else 1 if due and (due - today).days <= 30 else 0)
        + (1 if confirmed else 0)
        - EFFORT[effort],
    }


def detect(nodes, links, allowed, today):
    """Every candidate, before ranking. The workspace limit is applied first, to records and links alike."""
    scope = _scope(allowed)
    by_id = {n["id"]: n for n in nodes if n.get("ws") in scope}
    link = [
        k
        for k in links
        if k.get("ws") in scope
        and k.get("a") in by_id
        and k.get("b") in by_id
        and by_id[k["a"]]["ws"] == by_id[k["b"]]["ws"] == k["ws"]
    ]
    out = []

    def of(kind, a=None, b=None):
        return [
            k
            for k in link
            if k["type"] == kind
            and (a is None or by_id[k["a"]]["kind"] in a)
            and (b is None or by_id[k["b"]]["kind"] in b)
        ]

    supported = {k["b"] for k in of("SUPPORTED_BY")} | {k["a"] for k in of("SUPPORTED_BY")}
    for k in of("REQUIRES"):  # what a goal, project or role needs and nothing yet supports
        a, b = by_id[k["a"]], by_id[k["b"]]
        if a["kind"] in ("Goal", "Project") and b.get("state") == "open" and b["id"] not in supported:
            out.append(
                _signal(
                    "prerequisite",
                    [a["id"], b["id"]],
                    f"{a['name']} still needs {b['name']}",
                    "required, and nothing supports it yet",
                    [k, b],
                    "medium",
                    {a["ws"]},
                    today,
                    next_step=f"Decide how {b['name']} gets covered",
                )
            )
        elif a["kind"] in ("Role", "Company") and a.get("state") == "open" and b["kind"] == "Skill":
            proof = [e for e in of("SUPPORTED_BY") if e["a"] == b["id"] or e["b"] == b["id"]]
            if proof and a.get("due") and 0 <= (_day(a["due"]) - today).days <= 30:
                out.append(
                    _signal(
                        "opportunity",
                        [a["id"], b["id"]],
                        f"{a['name']} fits {b['name']}",
                        "closes soon and your evidence matches",
                        [k, proof[0], a],
                        "low",
                        {a["ws"]},
                        today,
                        due=_day(a["due"]),
                        next_step=f"Look at {a['name']} before it closes",
                    )
                )
    for k in of("DUE_BEFORE", {"Commitment"}, {"Goal", "Project"}):
        c, g = by_id[k["a"]], by_id[k["b"]]
        d = _day(c.get("due"))
        if c.get("state") == "open" and d and (d - today).days <= SOON:
            late = "overdue" if d < today else f"due {d.isoformat()}"
            out.append(
                _signal(
                    "risk",
                    [c["id"], g["id"]],
                    f"{c['name']} is {late} and {g['name']} depends on it",
                    "it must come first",
                    [k, c],
                    "medium",
                    {c["ws"]},
                    today,
                    due=d,
                    next_step=f"Do or move {c['name']}",
                )
            )
    for k in of("BLOCKS"):
        a, b = by_id[k["a"]], by_id[k["b"]]
        if a["ws"] == BUILD and a.get("state") != "done":
            out.append(
                _signal(
                    "risk",
                    [a["id"], b["id"]],
                    f"{a['name']} blocks {b['name']}",
                    "blocked in the build area",
                    [k, a],
                    "medium",
                    {BUILD},
                    today,
                    next_step=f"Unblock {a['name']}",
                )
            )
    for g in (n for n in by_id.values() if n["kind"] == "Goal" and n.get("state") == "active"):
        seen = [_day(k["seen"]) for k in link if g["id"] in (k["a"], k["b"]) and _day(k.get("seen"))]
        if seen and (today - max(seen)).days > STALE:
            top = max((k for k in link if g["id"] in (k["a"], k["b"])), key=lambda k: k["seen"])
            out.append(
                _signal(
                    "neglected",
                    [g["id"]],
                    f"{g['name']} has had no activity for {STALE}+ days",
                    "nothing linked has moved",
                    [top, g],
                    "low",
                    {g["ws"]},
                    today,
                    next_step=f"Decide whether {g['name']} is still a goal",
                )
            )
    for d in (n for n in by_id.values() if n["kind"] == "Decision"):
        for k in (k for k in of("DOCUMENTED_IN", {"Decision"}) if k["a"] == d["id"]):
            page = by_id[k["b"]]
            if _day(page.get("changed")) and _day(d.get("seen")) and _day(page["changed"]) > _day(d["seen"]):
                out.append(
                    _signal(
                        "decision",
                        [d["id"], page["id"]],
                        f"Revisit {d['name']}",
                        f"{page['name']} changed after you decided",
                        [k, page, d],
                        "low",
                        {d["ws"]},
                        today,
                        next_step=f"Re-read {page['name']} against {d['name']}",
                    )
                )
    topics = {}
    for n in by_id.values():
        if n["kind"] == "Concept" and n.get("topic"):
            topics.setdefault(n["topic"], []).append(n)
    for topic, group in topics.items():
        if len({n["ws"] for n in group}) > 1:  # Jim's own view only: it takes two life workspaces
            out.append(
                _signal(
                    "connection",
                    [n["id"] for n in group],
                    f"{topic} appears in {' and '.join(sorted({n['ws'] for n in group}))}",
                    "the same idea in two areas of your life",
                    group,
                    "low",
                    {n["ws"] for n in group},
                    today,
                    confirmed=False,
                    next_step=f"Check whether {topic} work can be shared",
                )
            )
    return [s for s in out if s["evidence"]]  # nothing without a source


def hints(fn, nodes, links, allowed, today):
    """Candidates from analytics (step 57), kept only if they look like signals. None, nothing or a failure gives nothing."""
    try:
        found = fn(nodes, links, allowed, today) if fn else None
    except Exception:  # analytics must never stop the briefing
        return []
    scope = _scope(allowed)
    return [s for s in (found or []) if _fit(s, scope)]


def _fit(s, scope):
    """A hint is kept only if it has the shape of a signal, a source on every evidence item, and only allowed workspaces."""
    if not (isinstance(s, dict) and s.get("key") and s.get("kind") in WEIGHT and type(s.get("score")) in (int, float)):
        return False
    proof, spaces = s.get("evidence"), s.get("workspaces")
    return (
        isinstance(proof, list)
        and bool(proof)
        and all(isinstance(e, dict) and e.get("source") for e in proof)
        and isinstance(spaces, list)
        and bool(spaces)
        and set(spaces) <= scope
    )


def _print(signal):
    return hashlib.sha256(repr(signal["evidence"]).encode()).hexdigest()[:12]


def brief(candidates, memory, today, degraded=()):
    """-> (the signals to show, at most three; the new `memory`; the text). `memory` maps key to what Jim answered, or to
    what was shown: {"disp", "print", "until"}. Nothing is shown without a source or twice with the same evidence."""
    memory, shown = dict(memory or {}), []
    for s in sorted(candidates, key=lambda s: (-s["score"], s["key"])):
        if not s["evidence"] or s["score"] < 3:
            continue
        old = memory.get(s["key"])
        if old and old.get("print") == _print(s):
            until = _day(old.get("until"))
            if old.get("disp") != "snooze" or (until and until > today):
                continue  # dismissed, known, incorrect, pursued or already shown: quiet until the evidence changes
        if len(shown) < MAX_SHOWN:
            shown.append(s)
            memory[s["key"]] = {"disp": "shown", "print": _print(s), "until": None}
    return shown, memory, text(shown, degraded)


def answer(memory, key, disp, today, days=14):
    """Jim's reply to one signal. Returns the new `memory`; `snooze` holds it back `days` days."""
    if disp not in DISPOSITIONS or key not in memory:
        return dict(memory)
    until = (today + timedelta(days=days)).isoformat() if disp == "snooze" else None
    return {**memory, key: {**memory[key], "disp": disp, "until": until}}


def text(shown, degraded=()):
    """The lines for the briefing. A quiet day is empty; a day with sources down says so, so it is not read as quiet."""
    lines = [
        f"{i}. {s['title']} ({'confirmed' if s['confirmed'] else 'inferred'}): {s['why_now']}. "
        f"{'By ' + s['due'] + '. ' if s['due'] else ''}Effort {s['effort']}. Next: {s['next']}. "
        "Sources: " + "; ".join(f"{e['source']} ({e['seen']})" for e in s["evidence"])
        for i, s in enumerate(shown, 1)
    ]
    if degraded:
        lines.append("Not checked, so quiet does not mean nothing: " + ", ".join(sorted(degraded)))
    return "\n".join(lines)
