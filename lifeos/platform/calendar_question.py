"""The calendar as a source of the question tool: a question about meetings or the schedule reads the events of the window it
names, for a caller who already holds the live calendar read grant of that account, and of no other.

The window comes from fixed words ("today", "this week", "last month", "this quarter"); a question in the past tense ("met",
"had") ends it now. Each event shows its title, Central times, how many were invited and the organizer's domain, as the
calendar tool already gives them to that caller: never an address, a description or an attendee's name. A title that names
client matter or holds a private line is counted, never shown."""

import datetime
import re

from lifeos.platform import ct_stamp
from lifeos.platform.clock import CT

ASKS = re.compile(
    r"\b(?:calendar|meetings?|met|meet|meeting with|scheduled?|appointments?|calls? with|events? on my)\b", re.I
)
_PAST = re.compile(r"\b(?:met|had|was|were|did|attended|last|ago|so far|since)\b", re.I)
WINDOW_DAYS = 62  # the most one calendar read may span (google_read.MAX_WINDOW_DAYS)
READS = 2  # windows read for one question: a quarter is longer than one read may be
SHOWN = 15  # events shown, the nearest to now first
PAGE = 25  # events one read brings (google_read.MAX_EVENTS)


def asks(question):
    return bool(ASKS.search(question if isinstance(question, str) else ""))


def _day(moment):
    return moment.replace(hour=0, minute=0, second=0, microsecond=0)


def _months(moment, step):
    """The first day of the month `step` months from `moment`'s."""
    index = moment.year * 12 + moment.month - 1 + step
    return moment.replace(year=index // 12, month=index % 12 + 1, day=1, hour=0, minute=0, second=0, microsecond=0)


def window(question, now):
    """-> (start, end) in Central Time for the words of the question; nothing named: a month either side of now. A question
    in the past tense ends at now."""
    text, here = question.casefold(), now.astimezone(CT).replace(microsecond=0)
    today, quarter = _day(here), _months(here, -((here.month - 1) % 3))
    named = (
        ("tomorrow", today + datetime.timedelta(days=1), today + datetime.timedelta(days=2)),
        ("yesterday", today - datetime.timedelta(days=1), today),
        ("today", today, today + datetime.timedelta(days=1)),
        (
            "last week",
            today - datetime.timedelta(days=today.weekday() + 7),
            today - datetime.timedelta(days=today.weekday()),
        ),
        (
            "next week",
            today + datetime.timedelta(days=7 - today.weekday()),
            today + datetime.timedelta(days=14 - today.weekday()),
        ),
        (
            "this week",
            today - datetime.timedelta(days=today.weekday()),
            today + datetime.timedelta(days=7 - today.weekday()),
        ),
        ("last month", _months(here, -1), _months(here, 0)),
        ("next month", _months(here, 1), _months(here, 2)),
        ("this month", _months(here, 0), _months(here, 1)),
        ("last quarter", _months(quarter, -3), quarter),
        ("next quarter", _months(quarter, 3), _months(quarter, 6)),
        ("this quarter", quarter, _months(quarter, 3)),
    )
    start, end = next(
        ((low, high) for words, low, high in named if words in text),
        (here - datetime.timedelta(days=31), here + datetime.timedelta(days=31)),
    )
    if _PAST.search(text) and start < here < end:
        end = here
    return start, end


def _pieces(start, end):
    """The window cut into at most READS reads of at most WINDOW_DAYS days; past them, the part nearest to now is kept."""
    out, low = [], start
    while low < end:
        high = min(end, low + datetime.timedelta(days=WINDOW_DAYS))
        out.append((low, high))
        low = high
    return out[-READS:]


def read(question, account, events, now):
    """-> {"facts", "freshness", "provenance"} or None when the calendar could not be read. `events(account, time_min,
    time_max, limit)` is the calendar tool's own reader, called only after the caller's grant was checked."""
    from lifeos.platform.graph import graph_workspace_exclude  # noqa: PLC0415  (only for a calendar question)

    start, end = window(question, now)
    found = []
    for low, high in _pieces(start, end):
        got = events(account, low.isoformat(), high.isoformat(), PAGE)
        if not isinstance(got, dict) or got.get("freshness") != "fresh":
            return None
        found += [e for e in got.get("results") or [] if isinstance(e, dict) and e.get("status") != "cancelled"]
    past = end <= now.astimezone(CT)
    # the nearest to now first: the latest of the past, the soonest of what comes
    found.sort(key=lambda e: str(e.get("start") or ""), reverse=past)
    facts, hidden = [], 0
    for event in found:
        title = str(event.get("summary") or "(no title)")
        if graph_workspace_exclude.TGP.search(title) or graph_workspace_exclude.shown_left_out(title, title):
            hidden += 1
            continue
        if len(facts) < SHOWN:
            who = f"; {event.get('attendee_count') or 0} invited"
            org = f"; organizer {event['organizer_domain']}" if event.get("organizer_domain") else ""
            facts.append(
                {
                    "subject": f"Calendar {event.get('start_ct') or event.get('start')}",
                    "value": f"{title} ({event.get('start_ct')} to {event.get('end_ct')}){who}{org}",
                }
            )
    more = len(found) - hidden - len(facts)
    window_said = f"{start.date()} to {end.date()}"
    return {
        "facts": facts,
        "freshness": "fresh",
        "provenance": {
            "source": "calendar",
            "account": account,
            "window": window_said,
            "events": len(found),
            **({"not_shown": hidden + more} if hidden + more else {}),
            "fetched_at": ct_stamp.stamp(now),
        },
    }
