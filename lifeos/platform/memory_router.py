"""Route a question to one store (fixed graph questions) or to the fewest authorized sources (reasoning questions).

`route` and `answer` run one store behind an authorization check made before the provider is called and again before its output is returned; a graph answer that cannot be served falls back to the canonical source under the fallback rules. `plan` picks the fewest sources a question needs; `reason` asks only those, names any denied or failed source, flags conflicts, lets the canonical fact win, cites every fact and says UNKNOWN or DEGRADED when evidence is missing. Never a blind union, never a mandatory Jira step, never an invented grant. Fixed codes only."""

import contextvars
import re
import threading
import time

from lifeos.platform import calendar_question, ct_stamp

GRAPH, HONCHO, CANONICAL = "graph", "honcho", "canonical"
_GRAPH = re.compile(
    r"\b(blocks?|blocked|blocking|blockers?|depends? on|dependenc(?:y|ies)|upstream|downstream|at risk|slips?|slipped"
    r"|comes? from|derived from|delivered by|missing an? (?:pull request|acceptance check))\b",
    re.IGNORECASE,
)
_BEHAVIOR = re.compile(
    r"\b(do i (?:usually|tend to|normally)|did i (?:say|decide|mention|prefer)|my (?:preference|habit|routine)"
    r"|i (?:usually|prefer|tend to)|last time i|what do i like|how do i usually|remind me what i said)\b",
    re.IGNORECASE,
)
FRESH = "fresh"


def route(question):
    """-> "graph", "honcho" or "canonical". A question that matches both kinds, or neither, is canonical."""
    text = question if isinstance(question, str) else ""
    graph, behavior = bool(_GRAPH.search(text)), bool(_BEHAVIOR.search(text))
    if graph and not behavior:
        return GRAPH
    if behavior and not graph:
        return HONCHO
    return CANONICAL


def _call(provider, question):
    try:
        return provider(question)
    except Exception:  # noqa: BLE001  any provider failure is "unavailable", never a guess
        return None


def _complete(result):
    return (
        isinstance(result, dict)
        and bool(result.get("content") or result.get("data"))
        and result.get("freshness") == FRESH
        and _has_date_or_revision(result)
    )


def _has_date_or_revision(result):
    """A source label is not freshness evidence: require a revision or a dated provenance value."""
    if result.get("revision"):
        return True
    provenance = result.get("provenance")
    return isinstance(provenance, dict) and any(
        provenance.get(key)
        for key in ("fetched_at", "date", "updated_at", "last_edited_time", "revision", "commit_sha")
    )


def _one(store, provider, question, authorize):
    """Authorize, call, authorize again. -> ("ok", result) | ("denied", None) | ("unavailable", None)."""
    if not authorize(store, "before"):
        return "denied", None
    result = _call(provider, question)
    if result is None:
        return "unavailable", None
    return ("ok", result) if authorize(store, "after") else ("denied", None)


def answer(question, providers, authorize, chosen=None):
    """-> {"route", "store", "ok": True, "result", ["fallback": True, "reason"]} or {"ok": False, "status": "DEGRADED" | "denied"}.

    `providers` maps "graph", "honcho" and "canonical" to functions of the question; a graph provider that cannot be
    served returns None. `authorize(store, phase)` is the gate (fresh each call). `chosen` fixes the store when the caller already knows it."""
    chosen = chosen or route(question)
    state, result = _one(chosen, providers[chosen], question, authorize)
    if state == "ok" and (chosen != CANONICAL or _complete(result)):
        return {"ok": True, "route": chosen, "store": chosen, "result": result}
    if state == "denied":
        return {"ok": False, "route": chosen, "status": "denied"}
    if chosen != GRAPH:
        return {"ok": False, "route": chosen, "status": "DEGRADED"}
    # the graph was authorized but could not be served: the canonical source answers, only if it is authorized and complete now
    if not authorize(CANONICAL, "before"):
        return {"ok": False, "route": chosen, "status": "denied"}
    fallback = _call(providers[CANONICAL], question)
    if not _complete(fallback):
        return {"ok": False, "route": chosen, "status": "DEGRADED"}
    if not authorize(CANONICAL, "after"):
        return {"ok": False, "route": chosen, "status": "denied"}
    return {
        "ok": True,
        "route": chosen,
        "store": CANONICAL,
        "result": fallback,
        "fallback": True,
        "reason": "graph_unavailable",
    }


# Sources for a reasoning question. Derived stores (graph, Honcho) only point at or suggest; canonical sources (Notion, GitHub, Jira) decide.
DERIVED, CANONICAL_SOURCES = ("graph", "honcho"), ("notion", "github", "jira", "drive", "calendar")
SOURCES = (*DERIVED, *CANONICAL_SOURCES)
_INTENT = (
    ("graph", _GRAPH),
    (
        "graph",
        re.compile(
            r"\b(relevant|applies to|which (?:agents?|tools?|projects?|decisions?)|initiative|who can|routes?|affects?|owns?|uses?)\b",
            re.I,
        ),
    ),
    ("honcho", _BEHAVIOR),
    (
        "notion",
        re.compile(
            r"\b(requirements?|goals?|objectives?|decisions?|projects?|initiative|registry|registries|documented|spec)\b",
            re.I,
        ),
    ),
    (
        "github",
        re.compile(
            r"\b(procedures?|instructions?|skills?|capabilit(?:y|ies)|grants?|config(?:uration)?|code|implemented)\b",
            re.I,
        ),
    ),
    ("drive", re.compile(r"\b(?:drive|documents?|files?|spreadsheets?|presentations?)\b", re.I)),
    ("jira", re.compile(r"\b(status|assigned|ticket|in progress|due|work on)\b", re.I)),
    # the calendar is read only for a caller who already holds its grant (graph_tools asks the gate before and after)
    ("calendar", calendar_question.ASKS),
)


_ABOUT_JIM = re.compile(r"\bjim(?:'s)?\b", re.I)


def plan(question, named=True):
    """-> the sources a question needs, fewest first, in a fixed order; a question that matches nothing asks Notion and GitHub, never Jira alone.

    One rule for memory: a question the caller passes with `named` False (no named target), or any question about Jim, always includes memory (honcho)."""
    text = question if isinstance(question, str) else ""
    wanted = {source for source, pattern in _INTENT if pattern.search(text)}
    wanted = wanted or {"notion", "github"}
    if not named or _ABOUT_JIM.search(text):
        wanted.add("honcho")
    return tuple(source for source in SOURCES if source in wanted)


_ASK = r"(?:what|who|whom|which|when|where|how|why|does|did|do|is|are|was|were|can|should|has|have|will)\b"
_ROLE = r"(?:owner|manager|lead|author|status|deadline|due date|cost|price)"
_PART_SPLIT = re.compile(
    rf"\s*[;?]\s+(?=\S)|,?\s+(?:and|plus|also|then)\s+(?={_ASK}|(?:the\s+)?{_ROLE}\s+(?:of|for)\s)", re.I
)
_LIST_SPLIT = re.compile(r",\s+(?:(?:and|plus|also|then)\s+)?", re.I)
_STARTS_ASK, _ENDS_ROLE = re.compile(_ASK, re.I), re.compile(rf"\b{_ROLE}$", re.I)
_POINTS_BACK = re.compile(r"\b(?:he|she|they|him|her|his|hers|them|their|theirs|it|its)\b", re.I)
MAX_PARTS = 4
MIN_PART_WORDS = 3
# fixed rules for the kinds of part a question can have; none of them names a question, person or page
_PART_RULES = (
    (
        "graph",
        r"who|whom|person|people|role|relationship|owner|manager|reports? to|works? with|colleague|team",
    ),
    ("notion", r"decid\w*|decisions?|polic(?:y|ies)|rules?|principles?|standards?"),
    ("jira", r"blocked|open|done|next steps?|working on|in progress|status"),
)
_NAMES_CODE = re.compile(r"\b(?:github|repo(?:s|sitory|sitories)?|files?|prs?|pull requests?|code)\b", re.I)


def split_parts(question, most=MAX_PARTS):
    """-> the question cut into at most `most` clauses by fixed rules: `;`, `?` then more text, `and/plus/also/then` before a
    question word or "the owner of", and a list of three or more questions with commas. When unsure it stays one part: a
    clause that points back ("and what does she do") or has under MIN_PART_WORDS words joins the one before it."""
    text = question.strip() if isinstance(question, str) else ""
    pieces = []
    for clause in re.split(r"\s*[;?]\s+(?=\S)", text):
        listed = _LIST_SPLIT.split(clause)
        if len(listed) > 2 and all(_STARTS_ASK.match(x) for x in listed):
            pieces += [y for x in listed for y in _PART_SPLIT.split(x)]
        else:
            pieces += _PART_SPLIT.split(clause)
    parts = []
    for piece in (p.strip(" ,;?") for p in pieces):
        if not piece:
            continue
        short = len(piece.split()) < MIN_PART_WORDS
        if parts and (
            short
            or _POINTS_BACK.search(piece)
            or _ENDS_ROLE.search(parts[-1])
            or len(parts[-1].split()) < MIN_PART_WORDS
        ):
            parts[-1] = f"{parts[-1]} and {piece}"
        else:
            parts.append(piece)
    if most and len(parts) > most:
        parts = [*parts[: most - 1], " and ".join(parts[most - 1 :])]
    return parts if len(parts) > 1 else [text]


def plan_part(part):
    """-> the sources one part of a question needs: what `plan` gives and the fixed part rules; GitHub only when the part names a
    repository, file, pull request or code."""
    got = set(plan(part, named=False))
    got |= {source for source, words in _PART_RULES if re.search(rf"\b(?:{words})\b", part, re.I)}
    if not _NAMES_CODE.search(part):
        got.discard("github")
    return tuple(source for source in SOURCES if source in got)


BUDGET = 8.0  # seconds one reasoning call may spend reading sources; the gateway answers within 10 s (graph_tools.run)
_LATE = object()


def _start(provider, question):
    """-> (thread, box) of one provider call, already running."""
    box, context = {}, contextvars.copy_context()
    worker = threading.Thread(
        target=context.run, args=(lambda: box.update(result=_call(provider, question)),), daemon=True
    )
    worker.start()
    return worker, box


def _finish(running, deadline):
    """-> the provider's result (None when it failed), or _LATE when it did not finish before `deadline` (monotonic seconds)."""
    worker, box = running
    worker.join(max(0.0, deadline - time.monotonic()))
    return _LATE if worker.is_alive() else box["result"]


def _facts(result):
    """-> the cited facts of a complete provider result, or None. A fact is {subject, value}; the result needs fresh data and provenance."""
    if not isinstance(result, dict) or result.get("freshness") != FRESH or not _has_date_or_revision(result):
        return None
    facts = [
        f
        for f in result.get("facts") or []
        if isinstance(f, dict) and f.get("subject") and "value" in f and _current_fact(f)
    ]
    return facts or None


def _read_no_match(result):
    """True for a fresh, dated read of a source that returned no rows at all: "read, no match", not "incomplete"."""
    return (
        isinstance(result, dict)
        and result.get("freshness") == FRESH
        and _has_date_or_revision(result)
        and isinstance(result.get("facts"), list)
        and not result["facts"]
    )


def _stale_fact(fact):
    return fact.get("freshness") == "stale" or fact.get("stale") is True


def _current_fact(fact):
    return fact.get("freshness", FRESH) == FRESH and fact.get("stale") is not True


INFERRED_BASES = ("inferred", "derived")  # authority follows an edge's evidence basis: these are never canonical


def _collapse(facts):
    """One fact per (subject, value): the canonical one is kept with its citation, else the first; order is the first seen."""
    best = {}
    for fact in facts:
        key = (fact["subject"], repr(fact["value"]))
        if key not in best:
            best[key] = fact
        elif best[key]["authority"] != "canonical" and fact["authority"] == "canonical":
            best[key] = fact
    return list(best.values())


_STAMP = re.compile(r"([A-Z][a-z]{2}) (\d{1,2}) (\d{4}), (\d{1,2}):(\d{2}) ([AP])M CT")


def _fetched(fact):
    """Sort key of when a fact was read: the CT stamp of its citation (`Dec 12 2026, 3:40 AM CT`); an unreadable stamp is the oldest."""
    cite = fact.get("cite")
    found = _STAMP.fullmatch(str(cite.get("fetched_at") if isinstance(cite, dict) else ""))
    if not found or found[1] not in ct_stamp.MONTHS:
        return (0,)
    month, day, year, hour, minute, half = found.groups()
    return (int(year), ct_stamp.MONTHS.index(month), int(day), int(hour) % 12 + (12 if half == "P" else 0), int(minute))


def reason(question, providers, authorize, sources=None, budget=BUDGET):
    """-> {"status": OK | DEGRADED | UNKNOWN | denied, "facts", "conflicts", "used", "skipped"}.

    `providers` maps a source name to a function of the question returning {"facts": [{"subject", "value"}], "freshness", "provenance"}.
    Each planned source is authorized before and after its call; a denied or failed source is listed in `skipped` and contributes nothing.
    When a derived fact and a canonical fact give the same subject different values, the canonical one stays, the derived one is
    removed and the pair is listed in `conflicts`. Every kept fact carries its source and authority."""
    chosen = tuple(sources) if sources is not None else plan(question)
    kept, skipped, used, no_match = [], {}, [], []
    deadline = time.monotonic() + budget
    asked = []  # every allowed source is asked at once, so a slow one does not use up the others' time
    for source in chosen:
        provider = providers.get(source)
        allowed = provider is not None and authorize(source, "before")
        asked.append((source, provider, _start(provider, question) if allowed else None))
    for source, provider, running in asked:
        if running is None:
            skipped[source] = "denied" if provider is not None else "unavailable"
            continue
        result = _finish(running, deadline)
        if result is _LATE:  # out of time: keep what was gathered and name this source
            skipped[source] = "timeout"
            continue
        if not authorize(source, "after"):
            skipped[source] = "denied"
            continue
        facts = _facts(result)
        rows = result.get("facts") or [] if isinstance(result, dict) else []
        has_stale = isinstance(result, dict) and any(isinstance(f, dict) and _stale_fact(f) for f in rows)
        if facts is None and _read_no_match(result):  # a complete, dated read that found nothing is not a gap
            no_match.append(source)
            continue
        if facts is None:
            is_stale = isinstance(result, dict) and (
                result.get("freshness") in ("stale", "historical")
                or (rows and all(isinstance(f, dict) and _stale_fact(f) for f in rows))
            )
            skipped[source] = "unavailable" if result is None else "stale" if is_stale else "incomplete"
            continue
        if has_stale:
            skipped[source] = "stale"
        used.append(source)
        label = (
            result.get("as_source") if result.get("as_source") in CANONICAL_SOURCES else source
        )  # a provider that read the owner just now says so
        kept += [
            {
                **f,
                "source": label,
                "authority": "derived" if label in DERIVED or f.get("basis") in INFERRED_BASES else "canonical",
                "cite": result.get("revision") or result.get("provenance"),
                "_via": source,
            }
            for f in facts
        ]
    # a fact the graph path served is never canonical when a non-graph source gave the same subject
    owned = {f["subject"] for f in kept if f["_via"] not in DERIVED}
    for fact in kept:
        if fact["_via"] in DERIVED and fact["subject"] in owned:
            fact["authority"] = "derived"
    canonical = {}
    for fact in kept:  # the newest fetch of a subject is the answer; a later source breaks a tie
        if fact["authority"] == "canonical" and (
            fact["subject"] not in canonical or _fetched(fact) >= _fetched(canonical[fact["subject"]])
        ):
            canonical[fact["subject"]] = fact
    conflicts, final = [], []
    for fact in kept:
        owner = canonical.get(fact["subject"])
        if owner is not None and owner is not fact and owner["value"] != fact["value"]:
            conflicts.append(
                {
                    "subject": fact["subject"],
                    "derived_source" if fact["authority"] == "derived" else "older_source": fact["source"],
                    "canonical_source": owner["source"],
                    **(
                        {"correct": "the wrong fact is in Notion: correct that page"}
                        if owner["source"] == "notion"
                        else {}
                    ),
                }
            )
        else:
            final.append(fact)
    for fact in final:
        del fact["_via"]
    final = _collapse(final)
    if "timeout" in skipped.values():
        status = "PARTIAL"
    elif not final:
        status = "denied" if skipped and set(skipped.values()) == {"denied"} else "DEGRADED" if skipped else "UNKNOWN"
    else:
        status = "DEGRADED" if skipped else "OK"
    return {
        "status": status,
        "facts": final,
        "conflicts": conflicts,
        "used": used,
        "skipped": skipped,
        "read_no_match": no_match,
    }


# WP1 discovery: bounded retrieval over the sources a question needs, exact targets first, UNKNOWN when a target is ambiguous.
MAX_RESULTS = 3
EXCLUDED = ("stale", "denied", "revoked", "wrong_workspace")


def _usable(fact, workspace):
    """A fact counts only when it is fresh, cited, not revoked and from the asked workspace."""
    return (
        isinstance(fact, dict)
        and fact.get("subject")
        and "value" in fact
        and not fact.get("revoked")
        and fact.get("freshness", FRESH) == FRESH
        and (workspace is None or fact.get("workspace") in (None, workspace))
        and bool(fact.get("cite"))
    )


def discover(question, providers, authorize, targets=None, workspace=None, limit=MAX_RESULTS, sources=None):
    """-> {"status": OK | UNKNOWN | AMBIGUOUS | DEGRADED | denied, "facts" (at most `limit`), "excluded", "reason"}.

    `targets` are exact identifiers the caller already holds ({"kind", "text"} or a graph key); two or more distinct
    targets for one asked name make the answer AMBIGUOUS, never a guess. Retrieval is `reason` over the planned sources, so
    every source is authorized before and after its call; canonical evidence wins over a derived fact. Stale, revoked,
    denied and wrong-workspace facts are dropped and counted, never shown."""
    targets = [t for t in (targets or []) if t]
    if len({repr(t) for t in targets}) > 1:
        return {"status": "AMBIGUOUS", "facts": [], "excluded": {}, "reason": "several_targets"}
    out = reason(question, providers, authorize, sources)
    excluded = {name: 0 for name in EXCLUDED}
    kept = []
    for fact in out["facts"]:
        if _usable(fact, workspace):
            kept.append(fact)
        elif fact.get("revoked"):
            excluded["revoked"] += 1
        elif workspace is not None and fact.get("workspace") not in (None, workspace):
            excluded["wrong_workspace"] += 1
        else:
            excluded["stale"] += 1
    excluded["denied"] = sum(1 for v in out["skipped"].values() if v == "denied")
    kept.sort(key=lambda f: (f["authority"] != "canonical", str(f["subject"])))
    if not kept:
        failed = {
            v for v in out["skipped"].values() if v != "incomplete"
        }  # an empty answer from a working source is UNKNOWN
        status = (
            "PARTIAL"
            if "timeout" in failed
            else "denied"
            if failed == {"denied"}
            else "DEGRADED"
            if failed
            else "UNKNOWN"
        )
        return {"status": status, "facts": [], "excluded": excluded, "reason": "no_evidence"}
    return {"status": out["status"], "facts": kept[: max(0, int(limit))], "excluded": excluded, "reason": ""}
