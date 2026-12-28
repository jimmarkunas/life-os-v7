"""Next steps of meeting notes as Followup evidence: who owes whom, what, the date if stated, the source.

Pure parsing plus one reader for the Granola helper the gateway already holds. A step that names no owner is skipped.
The owner Jim means Jim owes; any other named person means Jim is owed. Personal only; nothing is stored here: the
evidence goes to the existing Followup intake, which dedupes the same promise by its outcome text. Each read prints
one count-only line (meetings listed, left out, read, empty summaries, steps), so a run that finds nothing says why."""

from datetime import date, datetime, timedelta
import re

from lifeos.inbox import followup
from lifeos.platform import canon_pages, granola_read, socket_exchange
from lifeos.platform.graph import graph_workspace_exclude as exclude

LOOKBACK_DAYS, MAX_MEETINGS, MAX_STEPS = 14, 20, 8
PORT = 47341  # the helper's private endpoint on Oracle, the one the Granola job uses
OWNER_NAMES = (
    "jim",
    canon_pages.REPO_OWNER,
)  # the first name alone, or the full name written together; "Jim Sample" is not Jim
_HEADING = re.compile(r"^\s*(?:#{1,6}\s*|\*\*)?\s*(next steps?|action items?|follow[\s-]?ups?)\b[^\n]*$", re.I)
_OTHER_HEADING = re.compile(r"^\s*(?:#{1,6}\s+\S|\*\*[^*]+\*\*\s*$)")
_BULLET = re.compile(r"^\s*(?:[-*\u2022]|\d+[.)])\s+(.*\S)\s*$")
_NAME = r"[A-Z][A-Za-z'\-]+(?: [A-Z][A-Za-z'\-]+){0,2}"
_OWNED = (
    re.compile(rf"^\*{{0,2}}(?P<who>{_NAME})\*{{0,2}}\s*(?::|\u2013|\u2014|-)\s*(?P<what>.+)$"),
    re.compile(rf"^\*{{0,2}}(?P<who>{_NAME})\*{{0,2}}\s+(?:to|will|should|needs to|agreed to)\s+(?P<what>.+)$"),
)
# The owner in brackets at the end, as Granola writes it: "- **Send the report** (Pat)", "(Jim, Alex)", "(Jim and Alex)".
# Each name needs a small letter, so a code or a label in brackets ("(ABC-150)", "(Q1)", "(TBD)", "(optional)") is no owner.
_PERSON = r"[A-Z][a-z][A-Za-z'\-]*(?: [A-Z][a-z][A-Za-z'\-]*){0,2}"
_TRAILING = re.compile(rf"^(?P<what>.+?)\s*\((?P<who>{_PERSON}(?:\s*(?:,|&|\band\b)\s*{_PERSON})*)\)\s*[.;]?\s*$")
_SPLIT = re.compile(r"\s*(?:,|&|\band\b)\s*")
_NOT_OWNER = frozenset(
    (
        "Somebody Someone Everyone Team We Next Action Follow Note Notes Task Todo Update Decision Question Open Risk Summary "
        "Feedback Timeline Deadline Budget Status Goal Goals Owner Owners Context Agenda Outcome Outcomes Result Results Call "
        "Meeting Topic Plan Scope Cost Price Pricing Turnaround Optional Draft Done Pending Urgent Important Ongoing Tentative "
        "Maybe Later Tbd Tbc Both All Others Rest Group"
    ).split()
)
_ISO = re.compile(r"\b(\d{4}-\d{2}-\d{2})\b")
_MONTHS = {m: n for n, m in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split(), 1)}
_MONTH_DAY = re.compile(
    r"\b(?:by |on |before )?(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.? (\d{1,2})\b", re.I
)
_WEEKDAYS = "monday tuesday wednesday thursday friday saturday sunday".split()
_WEEKDAY = re.compile(r"\b(?:by|on|before|next)\s+(" + "|".join(_WEEKDAYS) + r")\b", re.I)
_TAIL = re.compile(r"\s*(?:\(|,)?\s*(?:by|on|before|due)?\s*$", re.I)


def _due(text, meeting_day):
    """-> (text without the date words, YYYY-MM-DD or None). Only a date the note states: ISO, month and day, or a weekday."""
    found = _ISO.search(text)
    if found:
        return _clean(text.replace(found.group(0), "")), found.group(1)
    found = _MONTH_DAY.search(text)
    if found:
        month, day = _MONTHS[found.group(1).casefold()], int(found.group(2))
        year = meeting_day.year + (1 if (month, day) < (meeting_day.month, meeting_day.day) else 0)
        try:
            return _clean(text.replace(found.group(0), "")), date(year, month, day).isoformat()
        except ValueError:
            return text, None
    found = _WEEKDAY.search(text)
    if found:
        ahead = (_WEEKDAYS.index(found.group(1).casefold()) - meeting_day.weekday()) % 7 or 7
        return _clean(text.replace(found.group(0), "")), (meeting_day + timedelta(days=ahead)).isoformat()
    return text, None


def _clean(text):
    text = re.sub(r"\*+", "", text)
    text = re.sub(r"\s+", " ", text).strip()
    for _ in range(2):
        text = _TAIL.sub("", text).strip(" .,;:-")
    return text


def _owner(body):
    """-> (who, what) for a bullet that names its owner at the start ("Pat: ...", "Pat to ...") or in brackets at the
    end ("... (Pat)"), else None. The brackets, when they name a person, win: they are the owner Granola wrote down.
    Several bracketed names stay together ("Jim and Alex")."""
    found = _TRAILING.match(body)
    if found:
        names = [n for n in _SPLIT.split(found["who"]) if n]
        if names and not any(set(n.split()) & _NOT_OWNER for n in names):
            return " and ".join(names), found["what"]
    for pattern in _OWNED:
        found = pattern.match(body)
        if found and not set(found["who"].split()) & _NOT_OWNER:
            return found["who"], found["what"]
    return None


def steps(text, meeting_day, owner_names=OWNER_NAMES):
    """-> [{owner: "jim"|"external", who, outcome, due}] for the owned bullets under a Next steps heading. An indented line
    under a step is its detail: never a step of its own, and its date counts only when the step states none."""
    out, inside, last = [], False, None
    for line in str(text or "").splitlines():
        if _HEADING.match(line):
            inside, last = True, None
            continue
        if inside and _OTHER_HEADING.match(line):
            inside, last = False, None
        if not inside or not line.strip():
            continue
        if line[:1].isspace():
            if last is not None and last["due"] is None:
                last["due"] = _due(line, meeting_day)[1]
            continue
        last = None
        bullet = _BULLET.match(line)
        owned = _owner(bullet.group(1).strip()) if bullet else None
        if owned is None:
            continue  # no named owner: skipped
        who, what = owned
        what, due = _due(what, meeting_day)
        what = _clean(what)
        names = [n.replace(" ", "").casefold() for n in who.split(" and ")]
        mine = any(n in owner_names for n in names)
        # The store keeps the words only, so another person's name stays in them, as "Waiting on Pat: review the draft" does
        outcome = followup.outcome_of(what[:1].upper() + what[1:] if mine else f"{who}: {what}")
        if outcome is None:
            continue
        last = {"owner": "jim" if mine else "external", "who": who, "outcome": outcome, "due": due}
        out.append(last)
    return out[:MAX_STEPS]


def evidence(meeting, text, workspace="personal", owner_names=OWNER_NAMES):
    """Followup evidence rows for one meeting. A meeting or step the graph loader would leave out gives nothing."""
    start = str(meeting.get("start") or "")
    try:
        when = datetime.fromisoformat(start.replace("Z", "+00:00"))
    except ValueError:
        return []
    link = f"https://notes.granola.ai/d/{meeting['id']}"
    title = str(meeting.get("title") or "")
    if exclude.left_out([title]) or exclude.names_bytalos([title]):
        return []
    rows = []
    for step in steps(text, when.date(), owner_names):
        words = [step["outcome"], step["who"]]
        if exclude.left_out(words) or exclude.names_bytalos(words):
            continue
        rows.append(
            {
                "kind": "promise" if step["owner"] == "jim" else "waiting_on",
                "outcome_key": step["outcome"],
                "workspace": workspace,
                "owner": step["owner"],
                "who": step["who"],
                "title": step["outcome"],
                "link": link,
                "checkpoint": step["due"],
                "checkpoint_source": "source" if step["due"] else "suggested",
                "observed_at": when.isoformat(),
            }
        )
    return rows


def _send(host, data):
    def failed():
        return granola_read.GranolaError("source_unavailable")

    return socket_exchange.exchange(
        host, data, PORT, granola_read.WAIT, granola_read.MAX_REPLY, failed, failed, chunk=1 << 20
    )


def reader(environ, now, owner_names=OWNER_NAMES):
    """-> captures(workspace, account) for the Followup stage: the last two weeks of meetings the Granola helper holds.
    The helper answers on its own socket on Oracle, or at its private address from a runner on the tailnet. No helper, or a
    read that fails, gives nothing but one fixed log line (the stage reads its other sources as before)."""
    state = {}  # the Granola helper's private address, the one the Granola job reads (Jim, Dec 28 2026)
    granola_read.wire(environ, state)
    if not state.get("path"):
        state.update(path=(environ.get("ORACLE_EDGE_HOST") or "").strip() or None, send=_send)

    def captures(workspace, account):
        if workspace != "personal":
            return []
        if not state.get("path"):
            print("followup: meeting steps not read (not_configured)")
            return []
        today = now()
        state["now"] = lambda: today
        first = (today - timedelta(days=LOOKBACK_DAYS)).date().isoformat()
        try:
            # a client or work-side meeting (by title or attendee), or one whose attendees cannot be read, is left out
            # before any of its notes are read: the rule the summaries' meetings use (granola_read.client_meeting)
            recent = [
                m
                for m in granola_read.call(state, "list").get("meetings") or []
                if isinstance(m, dict) and isinstance(m.get("id"), str) and str(m.get("start") or "")[:10] >= first
            ]
            kept = [m for m in recent if not granola_read.client_meeting(m)]
            listed = sorted(kept, key=lambda m: str(m.get("start") or ""), reverse=True)[:MAX_MEETINGS]
            rows, empty = [], 0
            for meeting in listed:
                read = granola_read.read({"id": meeting["id"], "part": "summary"}, state)
                empty += not str(read.get("text") or "").strip()
                rows += evidence(meeting, read["text"], workspace, owner_names)
            # counts only, so a run that finds nothing says so in numbers instead of looking like success
            print(
                f"followup: meeting steps listed {len(recent)}, left out {len(recent) - len(kept)},"
                f" read {len(listed)}, empty summaries {empty}, steps {len(rows)}"
            )
            return rows
        except (granola_read.GranolaError, KeyError, TypeError, AttributeError, OSError):
            print("followup: meeting steps not read (source_unavailable)")
            return []

    return captures
