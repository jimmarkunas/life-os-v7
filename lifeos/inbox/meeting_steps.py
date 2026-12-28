"""Next steps of meeting notes as Followup evidence: who owes whom, what, the date if stated, the source.

Pure parsing plus one reader for the Granola helper the gateway already holds. A step that names no owner is skipped.
The owner Jim means Jim owes; any other named person means Jim is owed. Personal only; nothing is stored here: the
evidence goes to the existing Followup intake, which dedupes the same promise by its outcome text."""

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
_NOT_OWNER = frozenset(
    "Somebody Someone Everyone Team We Next Action Follow Note Notes Task Todo Update Decision Question Open Risk Summary".split()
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


def steps(text, meeting_day, owner_names=OWNER_NAMES):
    """-> [{owner: "jim"|"external", who, outcome, due}] for the owned bullets under a Next steps heading."""
    out, inside = [], False
    for line in str(text or "").splitlines():
        if _HEADING.match(line):
            inside = True
            continue
        if inside and _OTHER_HEADING.match(line):
            inside = False
        bullet = _BULLET.match(line) if inside else None
        if not bullet:
            continue
        body = bullet.group(1).strip()
        for pattern in _OWNED:
            found = pattern.match(body)
            if found and not set(found["who"].split()) & _NOT_OWNER:
                break
        else:
            continue  # no named owner: skipped
        what, due = _due(found["what"], meeting_day)
        mine = found["who"].replace(" ", "").casefold() in owner_names
        # The store keeps the words only, so another person's name stays in them, as "Waiting on Pat: review the draft" does
        outcome = followup.outcome_of(what[:1].upper() + what[1:] if mine else f"{found['who']}: {what}")
        if outcome is None:
            continue
        out.append({"owner": "jim" if mine else "external", "who": found["who"], "outcome": outcome, "due": due})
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
    state = {}  # Jim allowed MEETING_STEPS_HOST for the hourly followup job only (Dec 28 2026); list and show, nothing else
    granola_read.wire(environ, state)
    if not state.get("path"):
        state.update(path=(environ.get("MEETING_STEPS_HOST") or "").strip() or None, send=_send)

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
            listed = sorted(
                (
                    m
                    for m in granola_read.call(state, "list").get("meetings") or []
                    if isinstance(m, dict)
                    and isinstance(m.get("id"), str)
                    and str(m.get("start") or "")[:10] >= first
                    and not granola_read.client_meeting(m)
                ),
                key=lambda m: str(m.get("start") or ""),
                reverse=True,
            )[:MAX_MEETINGS]
            rows = []
            for meeting in listed:
                read = granola_read.read({"id": meeting["id"], "part": "summary"}, state)
                rows += evidence(meeting, read["text"], workspace, owner_names)
            return rows
        except (granola_read.GranolaError, KeyError, TypeError, AttributeError, OSError):
            print("followup: meeting steps not read (source_unavailable)")
            return []

    return captures
