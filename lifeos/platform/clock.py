"""The one clock. `utcnow` is the stored-time clock; `now_ct` and `today_ct` are the only way to ask what day it is for Jim.
A stage keeps the one it uses under its own name (`_now = clock.utcnow`) so a test can pin that stage alone."""

from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

CT = ZoneInfo("America/Chicago")


def utcnow():
    return datetime.now(timezone.utc)


def now_ct():
    return datetime.now(CT)


def today_ct() -> date:
    return now_ct().date()


def date_ct(moment) -> date:
    """The Central calendar day of a moment; a naive moment is read as UTC, the way every stored time here is written."""
    return (moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)).astimezone(CT).date()
