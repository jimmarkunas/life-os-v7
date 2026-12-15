"""The one clock. `utcnow` is the stored-time clock; `now_ct`, `today_ct` and `date_ct` are the only way to ask what day it is for Jim.
The zone is ONE setting, the Oracle file /etc/lifeos/timezone.env (`TZ=<IANA name>`): the services on Oracle get it as their environment, and this module reads the same
variable, then the same file, before it falls back to DEFAULT_ZONE (the Mac and the CI runners, which have no such file). A bad name falls back too and is never fatal.
A stage keeps the clock it uses under its own name (`_now = clock.utcnow`) so a test can pin that stage alone."""

import os
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

SETTING_FILE = "/etc/lifeos/timezone.env"
DEFAULT_ZONE = "America/Chicago"


def _from_file(path):
    try:
        with open(path, encoding="utf-8") as handle:
            for line in handle:
                key, _, value = line.strip().partition("=")
                if key == "TZ" and value.strip():
                    return value.strip().strip("\"'")
    except OSError:
        pass
    return ""


def zone_name(environ=None, path=SETTING_FILE):
    """-> the IANA name of Jim's zone: the TZ variable, else the setting file, else DEFAULT_ZONE."""
    env = os.environ if environ is None else environ
    for candidate in (env.get("TZ", "").strip().lstrip(":"), _from_file(path)):
        if candidate:
            try:
                ZoneInfo(candidate)
                return candidate
            except Exception:
                continue
    return DEFAULT_ZONE


NAME = zone_name()
CT = ZoneInfo(NAME)


def utcnow():
    return datetime.now(timezone.utc)


def now_ct():
    return datetime.now(CT)


def today_ct() -> date:
    return now_ct().date()


def date_ct(moment) -> date:
    """The Central calendar day of a moment; a naive moment is read as UTC, the way every stored time here is written."""
    return (moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)).astimezone(CT).date()
