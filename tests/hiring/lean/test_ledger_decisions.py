"""The Hiring Decision on a Job Ledger row: the hourly sync of a decision set by hand, and the close / reopen rule that
a replayed operation never overwrites a later decision.
"""

import unittest
from datetime import datetime
from zoneinfo import ZoneInfo

from lifeos.hiring import decision as D, decision_sync as S
from tests.hiring.lean.ledger import COMPANY, ROLE, TARGET, Ledger
from tests.lean import props

NOW = datetime(2026, 11, 25, 10, 0, tzinfo=ZoneInfo("America/Chicago"))


def decided(history=""):
    """A Ledger row whose Hiring Decision Jim set by hand, without its date, history line or Closed freshness."""
    notion = Ledger()
    notion.row(TARGET, decision="Rejected", history=history)
    notion.pages[TARGET]["properties"] |= props(
        **{S.DECISION_ON: {"type": "date", "date": None}, S.FRESHNESS: ("select", "Fresh")}
    )
    return notion


class DecisionSync(unittest.TestCase):
    def test_a_write_that_does_not_read_back_is_counted_failed(self):
        notion = decided()
        notion.lose.add("/pages/")
        counts = S.run(notion, True, NOW)
        self.assertEqual((counts["synced"], counts["failed"]), (0, 1))

    def test_an_unreadable_history_is_refused_not_overwritten(self):
        notion = decided(history="not json")
        counts = S.run(notion, True, NOW)
        self.assertEqual((counts["failed"], notion.writes()), (1, []))


class CloseAndReopen(unittest.TestCase):
    def test_a_line_for_this_operation_followed_by_another_decision_is_never_overwritten(self):
        notion = Ledger()
        notion.row(TARGET)
        close = {"action": D.ACTION, "confirmed": True, "id": TARGET, "company": COMPANY, "role": ROLE}
        close |= {"reason": "Employer rejection email confirmed", "op": "op-0123456789"}
        D.confirm_rejected(notion, close, True, NOW)
        D.confirm_rejected(
            notion, {**close, "action": D.REOPEN, "reason": "A mistake", "op": "op-9876543210"}, True, NOW
        )
        with self.assertRaises(D.DecisionError) as error:
            D.confirm_rejected(notion, close, True, NOW)  # the old close replayed after the reopen
        self.assertEqual((str(error.exception), notion.decision()), ("DECISION_CONFLICT", None))


if __name__ == "__main__":
    unittest.main()
