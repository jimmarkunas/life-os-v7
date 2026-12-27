"""The lean test layer (LOS8-33 pilot): one stand-in per outside system, one builder per kind of record, example data
as data, and row tables. It sits on top of tests/kit; the job and hiring tests in tests/jobs/lean and
tests/hiring/lean are written on it.

    from tests.lean import Notion, Db, Http, Jira, clock, make, props, rows
"""

from tests.lean.build import example, make, props
from tests.lean.stand import Db, Http, Jira, Ledger, Notion, Rows, clock, no_sleep
from tests.lean.table import rows

__all__ = ["Db", "Http", "Jira", "Ledger", "Notion", "Rows", "clock", "example", "make", "no_sleep", "props", "rows"]
