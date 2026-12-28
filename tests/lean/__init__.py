"""The lean test layer (LOS8-33 pilot): one stand-in per outside system, one builder per kind of record, example data
as data, and row tables. It sits on top of tests/kit; the job and hiring tests in tests/jobs/lean and
tests/hiring/lean are written on it.

    from tests.lean import Notion, Db, Http, Jira, clock, make, props, rows
"""

from tests.kit.http import http_error
from tests.kit.notion import LANE_OPTIONS
from tests.lean.build import example, make, props
from tests.lean.stand import Broken, Db, Driver, Http, Jira, Ledger, Mail, Notion, Oracle, Racing, Rows, clock, no_sleep
from tests.lean.table import rows

# fmt: off
__all__ = [
    "Broken", "Db", "Driver", "Http", "Jira", "LANE_OPTIONS", "Ledger", "Mail", "Notion", "Oracle",
    "Racing", "Rows", "clock", "example", "http_error", "make", "no_sleep", "props", "rows",
]
# fmt: on
