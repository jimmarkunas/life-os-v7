"""Questions the workspace graph answers itself: lists, periods, counts and what has no link (LOS8-41, part A).

`plans` picks up to two kinds of question by fixed rules; each kind reads a few fixed, bounded statements through
`graph_workspace_read.Reader`, so the caller's live grants settle the workspaces before every read. Kinds: contacts at
companies by route, tier or industry; open tasks under a ticket or goal; skills no experience shows; goals with their open
tasks; people met in a period; open promises; experience that shows a skill or kind of work. Every fact carries its source
and date. A link or mark that is not there is named, never filled in. Off by default (GRAPH_QUESTIONS); it never breaks the
answer around it."""

import calendar
import re
from datetime import date, timedelta

from lifeos.platform import clock, memory_router
from lifeos.platform.gate import mcp_access
from lifeos.platform.graph import graph_index as gi, graph_proactive as gp, graph_workspace as gw
from lifeos.platform.graph import graph_workspace_read as gwr
from lifeos.platform.graph.graph_life_key import id_key, norm, term

SOURCE = "workspace_graph"
SECONDS = 5.0  # this part's own limit, from the start of the question
ROWS, MOST, SHOWN, NAMES, DEPTH = 2000, 2, 25, 10, 3

# ---------------------------------------------------------------------------------------------- statements

_IN = gwr._RECORD  # the area, the caller's workspaces and nothing hidden: the same wall as every other read
RECORDS = (
    f"MATCH (n:WsRecord) WHERE {_IN.format(v='n')} AND n.kind = $kind "
    "AND ($targets = [] OR n.source IN $targets OR n.visa_route IS NOT NULL OR n.search_tier IS NOT NULL) "
    "RETURN n.ws AS ws, properties(n) AS n ORDER BY n.id LIMIT $limit"
)
_TIE = " AND ".join(_IN.format(v=v) for v in "arb") + " AND a.ws = r.ws AND b.ws = r.ws"
_LINK = "RETURN type(r) AS type, r.ws AS ws, properties(r) AS r, properties(a) AS a, properties(b) AS b ORDER BY r.id"
TIES_OUT = (
    f"MATCH (a:WsRecord)-[r]->(b:WsRecord) WHERE a.id IN $ids AND {_TIE} AND type(r) IN $types {_LINK} LIMIT $limit"
)
TIES_IN = (
    f"MATCH (a:WsRecord)-[r]->(b:WsRecord) WHERE b.id IN $ids AND {_TIE} AND type(r) IN $types {_LINK} LIMIT $limit"
)
MET = (
    f"MATCH (a:WsRecord)-[r:ATTENDED]->(b:WsRecord) WHERE {_TIE} "
    "WITH a, r, b, CASE WHEN r.seen_on = 'unknown' THEN b.source_version ELSE r.seen_on END AS day "
    f"WHERE day >= $low AND day <= $high {_LINK} LIMIT $limit"
)
STATEMENTS = frozenset({RECORDS, TIES_OUT, TIES_IN, MET})


class Driver(gwr.Driver):
    """The reader's transport with this module's reads added. It cannot write."""

    def __init__(self, uri, user, password, **kw):
        super().__init__(uri, user, password, **kw)
        self._allowed = self._allowed | STATEMENTS


class Graph:
    """The reads of one question. A row from a source that is not approved is dropped; a full page refuses the answer."""

    def __init__(self, reader):
        self._reader = reader

    def _rows(self, text, parts, **params):
        scope = self._reader._scope()[1]
        rows = self._reader._read(text, scope, lambda r: r["ws"], limit=ROWS, **params)
        if len(rows) >= ROWS:
            raise gi.Refused("TOO_MANY_LINKS")  # a part of a list would look like all of it
        return [r for r in rows if all(gw.g2_approved(r["ws"], r[p].get("source")) for p in parts)]

    def records(self, kind, targets=()):
        return [r["n"] for r in self._rows(RECORDS, "n", kind=kind, targets=list(targets))]

    def ties(self, records, *types, into=False):
        ids = sorted({r["id"] for r in records})
        return self._rows(TIES_IN if into else TIES_OUT, "rab", ids=ids, types=list(types)) if ids else []

    def met(self, low, high):
        return self._rows(MET, "rab", low=low.isoformat(), high=high.isoformat())


# ---------------------------------------------------------------------------------------------- periods

_MONTHS = {m.lower(): n for names in (calendar.month_name, calendar.month_abbr) for n, m in enumerate(names) if m}
_MONTH = r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
_DATE = rf"(?:20\d\d-\d\d-\d\d|{_MONTH}\.? \d{{1,2}}(?:st|nd|rd|th)?(?:,? 20\d\d)?|{_MONTH}(?: 20\d\d)?)\b"
_COUNT = {w: n for n, w in enumerate("one two three four five six seven eight nine ten eleven twelve".split(), 1)}
_SPAN = r"(day|week|month|quarter|year)s?\b"


def _add(day, months):
    n = day.year * 12 + day.month - 1 + months
    return date(n // 12, n % 12 + 1, min(day.day, calendar.monthrange(n // 12, n % 12 + 1)[1]))


def _span(unit, day):
    """-> (first, last day) of the calendar unit that holds `day`; a week starts on Monday."""
    if unit in ("day", "week"):
        first = day - timedelta(days=day.weekday() if unit == "week" else 0)
        return first, first + timedelta(days=6 if unit == "week" else 0)
    size = {"month": 1, "quarter": 3, "year": 12}[unit]
    first = date(day.year, (day.month - 1) // size * size + 1, 1)
    return first, _add(first, size) - timedelta(days=1)


def _move(unit, day, n):
    return (
        day + timedelta(days=n * (7 if unit == "week" else 1))
        if unit in ("day", "week")
        else _add(day, n * {"month": 1, "quarter": 3, "year": 12}[unit])
    )


def _when(text, today, ahead):
    """-> (first, last day) of a written date or month, or None. With no year: the newest past one, or the next one."""
    if re.match(r"20\d\d-", text):
        try:
            return (date.fromisoformat(text),) * 2
        except ValueError:
            return None
    found = re.match(r"([a-z]+)\.? ?(\d{1,2}(?!\d))?(?:st|nd|rd|th)?,? ?(20\d\d)?", text)
    month = _MONTHS.get(found[1]) or _MONTHS[found[1][:3]]
    years = [int(found[3])] if found[3] else [today.year + n for n in ((0, 1) if ahead else (0, -1))]
    for year in years:
        try:
            low, high = (date(year, month, int(found[2])),) * 2 if found[2] else _span("month", date(year, month, 1))
        except ValueError:
            return None
        if found[3] or (high >= today if ahead else low <= today):
            return low, high
    return None


def period(question, today, ahead=False):
    """-> (first day, last day) the question names, or None. `ahead`: a due date, so a date with no year is the next one."""
    q = " ".join(question.lower().split())
    far = date(today.year + 5, 12, 31)
    if found := re.search(rf"\b(?:between|from) ({_DATE})(?: and | to | until | through )({_DATE})", q):
        low, high = _when(found[1], today, ahead), _when(found[2], today, ahead)
        return (low[0], high[1]) if low and high and low[0] <= high[1] else None
    if found := re.search(rf"\b(since|after|before|by|until) ({_DATE})", q):
        when = _when(found[2], today, ahead)
        if not when:
            return None
        if found[1] in ("since", "after"):
            return when[0] + timedelta(days=found[1] == "after"), far if ahead else today
        return date.min, when[1] - timedelta(days=found[1] == "before")
    if found := re.search(rf"\b(last|past|previous|next|coming) (\d{{1,3}}|{'|'.join(_COUNT)}) {_SPAN}", q):
        n = _COUNT.get(found[2]) or int(found[2])
        forward = found[1] in ("next", "coming")
        other = _move(found[3], today, n if forward else -n)
        return (today, other) if forward else (other, today)
    if found := re.search(rf"\b(since )?(?:the )?(this|current|last|past|previous|next|coming) {_SPAN}", q):
        if found[2] == "past":
            return _move(found[3], today, -1), today
        step = {"this": 0, "current": 0, "next": 1, "coming": 1}.get(found[2], -1)
        low, high = _span(found[3], _move(found[3], today, step))
        return (low, today) if found[1] else (low, high)
    if found := re.search(r"\bq([1-4])(?:,? (?:of )?(20\d\d))?\b", q):
        return _span("quarter", date(int(found[2] or today.year), int(found[1]) * 3, 1))
    if found := re.search(rf"\b(?:in|during|on|for|of) ({_DATE})", q):
        return _when(found[1], today, ahead)
    if found := re.search(r"\b(since )?(today|yesterday|tomorrow)\b", q):
        day = today + timedelta(days={"today": 0, "yesterday": -1, "tomorrow": 1}[found[2]])
        return day, today if found[1] else day
    return None


# ---------------------------------------------------------------------------------------------- the kind of question


def _any(words):
    return re.compile(rf"\b(?:{words})\b", re.I)


_PEOPLE = _any(r"who|whom|people|persons?|contacts?|anyone|everyone|everybody|somebody|someone")
_KNOW = _any(r"know|knows|contacts?|connections?|connected|network|refer(?:ral|rals)?|introduc(?:e|tion|tions)")
_COMPANIES = _any(r"companies|employers|firms|organi[sz]ations|target compan(?:y|ies)")
_TARGET = _any(r"targets?|target(?:ed)? (?:list|compan(?:y|ies))")
_ROUTE = _any(r"routes?|visas?|sponsor(?:s|ed|ing|ship)?|work permits?|immigration")
_TIER = _any(r"tiers?|tier[- ]?(?:\d|one|two|three|four|[a-d])")
_MET = _any(
    r"met|spoke|spoken|talked|(?:did|have|has|had)[^,;?]{1,20} (?:meet|see|speak|talk|meetings?)|"
    r"meetings? (?:since|last|in|between|from)"
)
_SKILLS = _any(r"skills?|tools?|technolog(?:y|ies)|competenc(?:y|ies)|abilit(?:y|ies)")
_NONE = _any(
    r"no|not|without|lacks?|lacking|missing|gaps?|unproven|unsupported|never|nothing|don't|doesn't|"
    r"isn't|aren't"
)
_PROOF = _any(
    r"experiences?|evidence|proofs?|proven|prove[sn]?|examples?|track record|back(?:ed|s|ing)?|"
    r"demonstrat(?:e|es|ed|ing)|shows?|shown|support(?:s|ed)?"
)
_JOBS = _any(r"projects?|work|jobs?|roles?")
_WORK = _any(
    r"experiences?|track record|case stud(?:y|ies)|past (?:work|jobs?|projects?|roles?)|"
    r"where (?:have|did) (?:i|jim)|(?:evidence|proof)\b[^,;?]* (?:i|my|jim|jim's)|"
    r"(?:i|my|jim|jim's)\b[^,;?]* (?:evidence|proof)"
)
_GOALS = _any(r"goals?|objectives?|epics?")
_TASKS = _any(r"tasks?|sub-?tasks?|to-?dos?|tickets?|steps?|work items?|action items?|work")
_OPEN = _any(
    r"open|left|remaining|remain|remains|outstanding|pending|unfinished|incomplete|not done|undone|"
    r"next|due|overdue|late|still|to do|in progress"
)
_PROMISES = _any(r"promise[sd]?|commitments?|committed|owes?|owed|follow-?ups?|waiting (?:on|for)")
_OWED = {
    "to_jim": re.compile(
        r"\b(?:owes?|promised) (?:me|jim)\b|\bowed to (?:me|jim)\b|\b(?:i|jim|we)\b[^,;?]{0,12} waiting (?:on|for)\b",
        re.I,
    ),
    "by_jim": re.compile(
        r"\b(?:i|jim|we) (?:still )?(?:owe|owes|promised|committed)\b|\b(?:do|did|does|have|has) (?:i|jim|we) (?:still )?(?:owe|promise)|\bmy (?:open )?(?:promises|commitments)\b",
        re.I,
    ),
}
_CODE = re.compile(r"\b(?:[EHLOP]-?\d[AB]?|EB-?\d|TN)\b")  # a visa route by its code
_TOP = re.compile(r"\btop[- ]tier\b", re.I)
_TICKET = re.compile(r"\b([A-Z][A-Z0-9]{1,9})-(\d{1,6})\b")


def kind_of(question, today):
    """-> the one kind of question a clause asks, or None. Fixed rules on the form of the question, never on a name."""

    def has(*patterns):
        return all(p.search(question) for p in patterns)

    tickets = _TICKET.findall(question)
    if has(_SKILLS, _NONE) and (has(_PROOF) or has(_JOBS)):
        return "skills"
    if has(_PROMISES) and (has(_OPEN) or any(p.search(question) for p in _OWED.values()) or period(question, today)):
        return "promises"
    if has(_PEOPLE, _MET) and (span := period(question, today)) and span[0] <= today:
        return "met"
    marked = has(_ROUTE) or has(_TIER)
    if (has(_COMPANIES) and (marked or has(_KNOW) or has(_PEOPLE, _TARGET))) or (has(_KNOW) and marked):
        return "contacts"
    if any(project == "JFM" for project, _ in tickets):
        return "tasks" if has(_TASKS) or has(_OPEN) else None
    if tickets:
        return None  # another project's ticket is not in this graph: Jira itself answers
    if has(_GOALS) and (has(_TASKS) or has(_NONE) or has(_OPEN)):
        return (
            "tasks"
            if re.search(r"\b(?:the|my|this|that) [^,;?]*\b(?:goal|objective|epic)\b(?!s)", question, re.I)
            else "goals"
        )
    if has(_WORK) and not has(_PEOPLE):
        return "experience"
    if has(_TASKS, _OPEN) and re.search(r"\b(?:under|for|toward|towards|in|on|of)\b", question, re.I):
        return "tasks"  # a goal may be named without the word; when none is, nothing is said
    return None


def plans(question, today):
    """-> [(kind, the words it is asked in)], at most two: the clauses one by one, else the question as a whole."""
    if not isinstance(question, str):
        return []
    found = {}
    for text in (*memory_router.split_parts(question), question):
        kind = kind_of(text, today)
        if kind and kind not in found and (text != question or not found):
            found[kind] = text
    return list(found.items())[:MOST]


# ---------------------------------------------------------------------------------------------- the answers

_SMALL = frozenset(
    "a about all an and any are as at been by did do does each every find for from give has have how i in is it its jim list "
    "me my of on or our show shows tell that the their them these they this those to was we were what when where which who "
    "with work worked working experience experiences evidence proof example examples demonstrate demonstrates demonstrated "
    "prove proves proven back backs support supports past job jobs project projects role roles skill skills kind type goal "
    "goals objective epic task tasks ticket tickets open left due order date dates under still remaining next track record "
    "week month quarter year last this case study studies used using use done can you strongest best".split()
)


def _tokens(text):
    """Words to compare, a plural and its singular alike; C, C++ and C# stay apart."""
    return {w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w for w in norm(term(text)).split()}


_LEFT = {t for w in _SMALL for t in _tokens(w)} | _SMALL


def _named(question, rows):
    """The records whose whole name stands in the question."""
    asked = _tokens(question)
    return [r for r in rows if (words := _tokens(r.get("name"))) and words <= asked]


def _fits(question, rows):
    """The records whose name shares the most of the question's own words, at least half of them."""
    asked = _tokens(question) - _LEFT
    scored = [(len(asked & _tokens(r.get("name"))), r) for r in rows]
    best = max((n for n, _ in scored), default=0)
    return [r for n, r in scored if n == best] if best and best * 2 >= len(asked) else []


def _day(row):
    day = gp._seen(row)
    return day.isoformat() if day else "unknown"


def _fact(subject, value, row, *more, aside=()):
    """One fact. `row` is the record or link that says it; `more` are the other links it rests on, each named as well.
    `aside`: links behind a detail that says itself when it is inferred, so they do not make the fact inferred."""
    cites = list(dict.fromkeys((r["source"], _day(r)) for r in (row, *more, *aside)))
    return {
        "subject": subject,
        "value": value,
        "source": SOURCE,
        "authority": "derived",
        "workspace": row["ws"],
        "basis": "inferred" if any(r.get("basis") == "inferred" for r in (row, *more)) else "confirmed",
        "seen": cites[0][1],
        "cite": {"source": cites[0][0], "revision": cites[0][1]},
        **({"also": [{"source": s, "revision": d} for s, d in cites[1:]]} if cites[1:] else {}),
    }


def _due(row):
    return f"due {row['due']}" if row.get("due") else "no due date recorded"


def _by_due(rows):
    return sorted(rows, key=lambda r: (r.get("due") or "9999", r.get("name") or "", r["id"]))


def _open(row):
    return str(row.get("status") or "").strip().lower() not in gp.DONE


def _now(tie, today):
    end = gp._day(tie["r"].get("true_until"))
    return end is None or end >= today


def _list(rows):
    names = list(dict.fromkeys(r["name"] for r in rows if r.get("name")))
    more = len({r.get("name") or r["id"] for r in rows}) - min(len(names), NAMES)
    return "; ".join(names[:NAMES]) + (f"; and {more} more" if more else "")


def _names(ties):
    """The names at the far end of some links; one that rests on a guess says so."""
    said = {}
    for tie in ties:
        name = tie["b"].get("name") or "unnamed"
        said[name] = said.get(name, True) and tie["r"].get("basis") == "inferred"
    return ", ".join(name + (" (inferred)" if guess else "") for name, guess in said.items())


def _industries(graph, companies):
    out = {}
    for tie in graph.ties(companies, "IN_INDUSTRY"):
        if tie["b"].get("name"):
            out.setdefault(tie["a"]["id"], []).append(tie)
    return out


def _source(row):
    """The plain name of a row's source on the approved list, and whether the tie is only a match by name or mail domain."""
    name = next(
        (n for items in gw.G2_LIST.values() for n, labels in items.items() if row["source"] in labels), "source"
    )
    return name + (", inferred" if row["source"].endswith(gp.NAME_MATCH) else "")


def _squeezed(text):
    return {re.sub(r"[^a-z0-9]", "", w) for w in re.split(r"[\s,;/()]+", str(text or "").lower())}


# the word a question uses -> the field the target list fills on a Company (graph_workspace.COMPANY_TARGET_FIELDS)
MARKS = {"route": "visa_route", "tier": "search_tier", "markets": "markets"}


def _mark(company, word):
    """What the target list says, as text: one value, or several with commas between them."""
    value = company.get(MARKS[word])
    return ", ".join(map(str, value)) if isinstance(value, list) else str(value or "")


def _carry(companies, field, question, exact):
    """The companies marked with the values asked for (`exact`), with a value the question names, else with any."""
    have = [c for c in companies if _mark(c, field)]
    if exact:
        return [c for c in have if exact & _squeezed(_mark(c, field))]
    said = f" {norm(question)} "
    values = {c["id"]: [norm(v) for v in re.split(r"[,;]", _mark(c, field))] for c in have}
    return [c for c in have if any(len(v) > 1 and f" {v} " in said for v in values[c["id"]])] or have


def _marks(question):
    """-> [(the mark a question asks for, the exact values it names)]: route, tier or both."""
    codes = {c.replace("-", "").lower() for c in _CODE.findall(question)}
    tiers = set(re.findall(r"\btier[- ](\d|one|two|three|four|[a-d])\b", question.lower()))
    tiers |= {str(_COUNT[t]) for t in tiers if t in _COUNT} | ({"1", "a"} if _TOP.search(question) else set())
    tiers |= {f"{word}{t}" for t in tiers for word in ("t", "tier")}  # written T1 or Tier1 in the list
    asked = (("route", _ROUTE, codes), ("tier", _TIER, tiers))
    return [(field, exact) for field, pattern, exact in asked if exact or pattern.search(question)]


def contacts(graph, question, today):
    companies = graph.records("Company", gwr.TARGETS)
    if not companies:
        return [], ["no target company is in the graph"]
    kept, said = companies, []
    for field, exact in _marks(question):
        unmarked = sum(not _mark(c, field) for c in companies)
        if unmarked == len(companies):
            return [], [f"no target company in the graph carries a {field}, so it cannot be filtered by {field}"]
        fits = {c["id"] for c in _carry(companies, field, question, exact)}
        kept = [c for c in kept if c["id"] in fits]
        said += [f"{unmarked} of {len(companies)} target companies carry no {field}"] if unmarked else []
    industries = _industries(graph, companies)
    wanted = {t["b"]["id"] for t in _wanted(question, industries)}
    if wanted:
        kept = [c for c in kept if wanted & {t["b"]["id"] for t in industries.get(c["id"], ())}]
    if not kept:
        return [], ["no target company fits what was asked", *said]
    how = {
        "WORKS_AT": "works at",
        "WORKED_FOR": "worked for",
        "CO_FOUNDER_OF": "co-founder of",
        "CONTACT_FOR": "contact for",
    }
    said.append(f"{len(kept)} target companies fit")
    facts, reached, unnamed = [], set(), 0
    for tie in graph.ties(kept, *how, into=True):
        person, company = tie["a"], tie["b"]
        if person["kind"] != "Person":
            continue
        if not person.get("name"):
            unnamed += 1
            continue
        reached.add(company["id"])
        line = industries.get(company["id"], ())
        words = how[tie["type"]] if _now(tie, today) else f"until {tie['r']['true_until']}: {how[tie['type']]}"
        marks = [f"{word} {_mark(company, word)}" for word in MARKS if _mark(company, word)]
        marks += [f"industry {_names(line)}"] if line else []
        value = "; ".join(
            [
                f"{words} {company.get('name') or 'a company with no name recorded'}",
                *marks,
                f"from the {_source(tie['r'])}",
            ]
        )
        facts.append(_fact(person["name"], value, tie["r"], company, aside=[t["r"] for t in line]))
    facts.sort(key=lambda f: (f["value"], f["subject"]))
    said += [f"{unnamed} contacts have no name recorded"] if unnamed else []
    alone = [c for c in kept if c["id"] not in reached]
    if alone:
        said.append(f"no contact recorded at {len(alone)} of {len(kept)} matching companies: {_list(alone)}")
    return facts, said


def _wanted(question, industries):
    """The industry links whose industry the question names."""
    ties = [t for found in industries.values() for t in found]
    names = {r["id"] for r in _named(question, [t["b"] for t in ties])}
    return [t for t in ties if t["b"]["id"] in names]


def _below(graph, tops):
    """-> [(top id, task, its parent, the link)] for every task under `tops`, at most DEPTH links down."""
    out, edge, top_of = [], tops, {t["id"]: t["id"] for t in tops}
    for _ in range(DEPTH):
        lower = []
        for tie in graph.ties(edge, "PART_OF", "SUPPORTS", into=True):
            row = tie["a"]
            if row["kind"] not in ("Task", "Project") or row["id"] in top_of:
                continue
            top_of[row["id"]] = top_of[tie["b"]["id"]]
            lower.append(row)
            if row["kind"] == "Task":
                out.append((top_of[row["id"]], row, tie["b"], tie["r"]))
        edge = lower
        if not edge:
            break
    return out


def tasks(graph, question, today):
    keys = [f"JFM-{number}" for project, number in _TICKET.findall(question) if project == "JFM"]
    goals = graph.records("Goal")
    if keys:
        ids = {f"Personal/{kind}:{id_key(kind.lower(), k)}" for k in keys for kind in ("Goal", "Project", "Task")}
        tops = [r for r in (*goals, *graph.records("Project"), *graph.records("Task")) if r["id"] in ids]
        if not tops:
            return [], [f"{', '.join(keys)} is not in the graph"]
    else:
        tops = _named(question, goals) or _fits(question, goals)
        if not tops:
            return [], ["no goal in the graph fits the words asked"] if _GOALS.search(question) else []
        if len(tops) > 1:
            return [], [f"{len(tops)} goals fit the words asked equally well: {_list(tops)}"]
    span = period(question, today, ahead=True)
    if re.search(r"\b(?:overdue|late)\b", question, re.I):
        span = (date.min, today - timedelta(days=1))
    under = _below(graph, tops)
    found = {task["id"]: (task, parent, link) for _, task, parent, link in under if _open(task)}
    dated = [t for t, _, _ in found.values() if t.get("due")]
    said = [f"{len(found)} open and {len(under) - len(found)} done under {_list(tops)}"]
    if span:
        keep = {t["id"] for t in dated if span[0].isoformat() <= t["due"] <= span[1].isoformat()}
        said += [f"{len(found) - len(dated)} open tasks have no due date"] if len(dated) < len(found) else []
        found = {i: row for i, row in found.items() if i in keep}
    facts = []
    for task in _by_due([t for t, _, _ in found.values()]):
        _, parent, link = found[task["id"]]
        value = f"{_due(task)}; {task.get('status') or 'status not recorded'}; under {parent.get('name') or 'an unnamed task'}"
        facts.append(_fact(_ticket(task), value, task, link))
    return facts, said


def _ticket(task):
    """A task's name, with its ticket when it is a Jira one."""
    ref = gp._ref(task)
    return (
        f"{ref} {task.get('name') or ''}".strip() if ref.startswith("JFM-") else task.get("name") or "an unnamed task"
    )


def goals(graph, question, today):
    span = period(question, today, ahead=True)
    rows = [g for g in graph.records("Goal") if _open(g)]
    said = []
    if span and re.search(r"\bquarter|\bq[1-4]\b", question, re.I):
        want = f"goals-{span[0].year}-q{(span[0].month + 2) // 3}"
        bare = sum(not g.get("quarter") for g in rows)
        said += [f"{bare} open goals have no quarter recorded"] if bare else []
        rows = [g for g in rows if g.get("quarter") == want]
    if not rows:
        return [], ["no open goal fits what was asked", *said]
    under = {}
    for top, task, _, link in _below(graph, rows):
        if _open(task):
            under.setdefault(top, []).append((task, link))
    if re.search(
        r"\b(?:without|no|have no|with no|lack\w*|nothing)\b", question, re.I
    ):  # asked for the goals nothing moves
        moved = [g for g in rows if g["id"] in under]
        said += [f"{len(moved)} of {len(rows)} open goals do have an open task"] if moved else []
        rows = [g for g in rows if g["id"] not in under]
    facts = []
    for goal in sorted(rows, key=lambda g: (g.get("quarter") or "9", g.get("name") or "", g["id"])):
        mine = _by_due([t for t, _ in under.get(goal["id"], ())])
        listed = "; ".join(f"{_ticket(t)} ({_due(t)})" for t in mine[:NAMES])
        more = f"; and {len(mine) - NAMES} more" if len(mine) > NAMES else ""
        value = f"{len(mine)} open tasks: {listed}{more}" if mine else "no open task in the graph"
        value += "" if not goal.get("quarter") else f" [{goal['quarter'].removeprefix('goals-')}]"
        facts.append(
            _fact(
                goal.get("name") or "a goal with no name recorded",
                value,
                goal,
                *(link for _, link in under.get(goal["id"], ())[:1]),
            )
        )
    return facts, said


def skills(graph, question, today):
    rows = graph.records("Skill")
    if not rows:
        return [], ["no skill is in the graph"]
    shown = {t["b"]["id"] for t in graph.ties(rows, "DEMONSTRATES", into=True)}
    used = {t["b"]["id"] for t in graph.ties(rows, "USES", into=True)}
    bare = [s for s in rows if s["id"] not in shown and s.get("name")]
    groups = {}
    for skill in sorted(bare, key=lambda s: s["name"].casefold()):
        groups.setdefault((skill["id"] in used, skill["source"], _day(skill)), []).append(skill)
    facts = []
    for (in_role, _, _), found in groups.items():
        subject = (
            "skill named in a job, with no experience that shows it" if in_role else "skill with no experience linked"
        )
        facts += [
            _fact(subject, "; ".join(s["name"] for s in found[n : n + NAMES]), found[n])
            for n in range(0, len(found), NAMES)
        ]
    return facts, [f"{len(bare)} of {len(rows)} skills in the graph have no experience linked"]


def met(graph, question, today):
    low, high = period(question, today)
    high = min(high, today)
    seen = {}
    for tie in graph.met(low, high):
        link = (
            tie["r"] if gp._day(tie["r"].get("seen_on")) else {**tie["r"], "seen_on": tie["b"]["source_version"][:10]}
        )
        if tie["a"].get("name"):
            seen.setdefault(tie["a"]["id"], (tie["a"], []))[1].append((link, tie["b"]))
    said = [f"period read: {low.isoformat()} to {high.isoformat()}"]
    if not seen:
        return [], ["no meeting with a named person in this period", *said]
    jobs = {}
    for tie in graph.ties([p for p, _ in seen.values()], "WORKS_AT"):
        if _now(tie, today):
            jobs.setdefault(tie["a"]["id"], []).append(tie)
    industries = _industries(graph, [t["b"] for ties in jobs.values() for t in ties])
    wanted = {t["b"]["id"] for t in _wanted(question, industries)}
    companies = list({t["b"]["id"]: t["b"] for ties in jobs.values() for t in ties}.values())
    fits = {c["id"] for c in companies}
    for field, exact in _marks(question):
        if not any(_mark(c, field) for c in companies):
            return [], [f"none of their companies carries a {field}, so they cannot be filtered by {field}", *said]
        fits &= {c["id"] for c in _carry(companies, field, question, exact)}
    facts, no_company, no_industry = [], 0, 0
    for ident, (person, times) in seen.items():
        times.sort(key=lambda t: t[0]["seen_on"], reverse=True)
        work = jobs.get(ident, [])
        lines = [t for w in work for t in industries.get(w["b"]["id"], ())]
        no_company, no_industry = no_company + (not work), no_industry + (bool(work) and not lines)
        if (wanted and not wanted & {t["b"]["id"] for t in lines}) or (
            _marks(question) and not fits & {w["b"]["id"] for w in work}
        ):
            continue
        link, meeting = times[0]
        value = "; ".join(
            [
                f"met {link['seen_on']}" + (f": {meeting['name']}" if meeting.get("name") else ""),
                *([f"{len(times)} meetings in this period"] if len(times) > 1 else []),
                "company " + (_names(work) if work else "not recorded"),
                "industry " + (_names(lines) if lines else "not recorded"),
            ]
        )
        facts.append(_fact(person["name"], value, link, aside=[t["r"] for t in (*work, *lines)]))
    facts.sort(key=lambda f: (f["seen"], f["subject"]), reverse=True)
    said.append(f"{len(seen)} people met, {len(facts)} fit what was asked")
    said += [f"company not recorded for {no_company} of them"] if no_company else []
    said += [f"industry not recorded for the company of {no_industry} of them"] if no_industry else []
    return facts, said


def promises(graph, question, today):
    rows = [c for c in graph.records("Commitment") if c.get("status") == "open"]
    way = [w for w, pattern in _OWED.items() if pattern.search(question)]
    said = []
    if len(way) == 1:
        unknown = sum(c.get("owed") not in _OWED for c in rows)
        said += [f"who owes whom is not recorded for {unknown} open promises"] if unknown else []
        rows = [c for c in rows if c.get("owed") == way[0]]
    span = period(question, today, ahead=True)
    if re.search(r"\b(?:overdue|late)\b", question, re.I):
        span = (date.min, today - timedelta(days=1))
    if span:
        undated = sum(not c.get("due") for c in rows)
        said += [f"{undated} open promises have no due date"] if undated else []
        rows = [c for c in rows if c.get("due") and span[0].isoformat() <= c["due"] <= span[1].isoformat()]
    who = {}
    for into in (True, False):
        for tie in graph.ties(rows, "OWES", into=into):
            promise, person = (tie["b"], tie["a"]) if into else (tie["a"], tie["b"])
            if person["kind"] == "Person" and person.get("name"):
                who.setdefault(promise["id"], []).append((person, tie["r"]))
    names = {norm(w) for w in re.findall(r"(?<=[a-z,] )[A-Z][a-z]+", question)} - _NOT_NAMES
    if names:
        rows = [c for c in rows if any(names & set(norm(p["name"]).split()) for p, _ in who.get(c["id"], ()))]
    facts = []
    for promise in _by_due(rows):
        found = who.get(promise["id"], [])
        names = ", ".join(dict.fromkeys(p["name"] for p, _ in found)) or "person not recorded"
        subject = {"by_jim": f"Jim owes: {names}", "to_jim": f"owed to Jim by: {names}"}.get(promise.get("owed"))
        guess = " (a guess, nobody wrote it down)" if promise.get("due") and promise.get("due_basis") == "guess" else ""
        facts.append(
            _fact(
                subject or f"open promise, who owes whom not recorded: {names}",
                f"open; {_due(promise)}{guess}",
                promise,
                *(r for _, r in found),
            )
        )
    missing = sum(c["id"] not in who for c in rows)
    said += [f"person not recorded for {missing} of {len(rows)} open promises"] if missing else []
    return facts, said if rows else ["no open promise fits what was asked", *said]


def experience(graph, question, today):
    work = graph.records("Experience")
    if not work:
        return [], ["no experience is in the graph"]
    by_id, why = {w["id"]: w for w in work}, {}
    known = graph.records("Skill")
    asked_skills = _named(question, known) or ([] if _fits(question, work) else _fits(question, known))
    for tie in graph.ties(asked_skills, "DEMONSTRATES", into=True):
        if tie["a"]["id"] in by_id:
            why.setdefault(tie["a"]["id"], []).append(tie)
    fits = [] if asked_skills else _fits(question, work)
    chosen = [by_id[i] for i in why] or fits or ([] if _tokens(question) - _LEFT else work)
    if not chosen:
        named = (
            f"no experience is linked to {_list(asked_skills)}"
            if asked_skills
            else "no skill or experience in the graph fits the words asked"
        )
        return [], [named]
    more = {}
    for tie in graph.ties(chosen, "SUPPORTED_BY", "LED_TO", "AT"):
        more.setdefault(tie["a"]["id"], {}).setdefault(tie["type"], []).append(tie)
    facts, bare = [], 0
    for row in chosen:
        ties = more.get(row["id"], {})
        bare += not ties.get("SUPPORTED_BY")
        value = "; ".join(
            [
                *([f"shows {', '.join(t['b']['name'] for t in why[row['id']])}"] if row["id"] in why else []),
                f"at {_names(ties.get('AT', ())) or 'a company not recorded'}",
                *([f"led to: {_names(ties.get('LED_TO', ()))}"] if ties.get("LED_TO") else []),
                f"evidence: {_names(ties.get('SUPPORTED_BY', ()))} (source links on its Career Evidence row)"
                if ties.get("SUPPORTED_BY")
                else "evidence not recorded",
            ]
        )
        links = [t["r"] for t in (*why.get(row["id"], ()), *(t for found in ties.values() for t in found))]
        facts.append(_fact(row.get("name") or "an experience with no name recorded", value, row, *links))
    return facts, [f"evidence not recorded for {bare} of {len(chosen)}"] if bare else []


_NOT_NAMES = {*_MONTHS, *(d.lower() for d in calendar.day_name), "jim", "bytalos", "personal"}
ANSWERS = {f.__name__: f for f in (contacts, tasks, skills, goals, met, promises, experience)}


# ---------------------------------------------------------------------------------------------- the gateway


def wire(environ, login):
    """-> what `for_caller` needs, or None: the switch is off, or the graph login is missing."""
    if not gp.enabled(environ.get("GRAPH_QUESTIONS")) or not all(login):
        return None
    return gw.AuraArea(Driver(*login, timeout=3)).run


def for_caller(run, client_id, asked, today, access=mcp_access.load):
    """-> [{kind, status, facts, notes, matched, left_out}] for one signed-in caller, or a fixed word: denied, unavailable."""
    for who in ({"credential": client_id}, {"oauth_client": client_id}):
        reader = gwr.Reader(run, gw.NS_REAL, "http", who, want=("Personal", "Bytalos"), access=access)
        try:
            reader._scope()
        except gi.Refused as error:
            if str(error) == "READER_UNKNOWN":
                continue
            return "denied"
        except Exception:  # noqa: BLE001  an unreadable grant file is a no
            return "denied"
        out = []
        try:
            for kind, text in asked:
                facts, notes = ANSWERS[kind](Graph(reader), text, today)
                if not facts and not notes:
                    continue  # the words were not about anything here
                left = max(0, len(facts) - SHOWN)
                out.append(
                    {
                        "kind": kind,
                        "status": "OK" if facts else "NO_RESULTS",
                        "facts": facts[:SHOWN],
                        "notes": notes,
                        "matched": len(facts),
                        "left_out": left,
                    }
                )
        except Exception:  # noqa: BLE001  never a message or a value; a part of an answer would look like all of it
            return "unavailable"
        return out
    return "denied"


def start(run, args, today=None):
    """Begin beside the rest of the answer -> a running call, or None: off, or not a question this graph answers."""
    if not run or not isinstance(args.get("_client"), str):
        return None
    today = today or clock.today_ct()
    asked = plans(args.get("question"), today)
    return memory_router._start(lambda _q: for_caller(run, args["_client"], asked, today), None) if asked else None


def _said(text):
    cite = {"source": f"AuraDB {gw.NS_REAL}", "revision": clock.today_ct().isoformat()}
    return {"subject": "workspace graph", "value": text, "source": SOURCE, "authority": "derived", "cite": cite}


def join(running, out, deadline):
    """The answer with what the graph found, first. Late, refused or unread is named and is never OK; nothing found is said."""
    found = memory_router._finish(running, deadline)
    if not isinstance(found, list):
        why = "timeout" if found is memory_router._LATE else found or "unavailable"
        status = "DEGRADED" if out.get("status") == "OK" else out.get("status")
        return {**out, "status": status, "skipped": {**out.get("skipped", {}), SOURCE: why}}
    if (out.get("commitments") or {}).get("shown"):  # the Followup list, where these promises come from, has answered
        found = [f for f in found if f["kind"] != "promises"]
    if not found:
        return out
    facts = []
    for part in found:
        cut = [f"showing {len(part['facts'])} of {part['matched']}"] if part["left_out"] else []
        notes = [*cut, *part["notes"]] if part["facts"] else ["nothing found", *part["notes"]]
        facts += [*part["facts"], *([_said("; ".join(notes))] if notes else [])]
    status = out.get("status")
    if any(p["facts"] for p in found) and status in ("UNKNOWN", "AMBIGUOUS"):
        status = "DEGRADED" if "parts" in out or not all(p["facts"] for p in found) else "OK"
    return {
        **out,
        "status": status,
        "facts": [*facts, *out.get("facts", [])],
        "used": [SOURCE, *out.get("used", [])],
        "plan": [SOURCE, *out.get("plan", [])],
        "graph_questions": [{k: v for k, v in p.items() if k not in ("facts", "notes")} for p in found],
        "untrusted_text": True,
    }
