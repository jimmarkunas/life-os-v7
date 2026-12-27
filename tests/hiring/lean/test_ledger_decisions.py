"""The Hiring Decision on a Job Ledger row: the hourly sync of a decision set by hand, and the close / reopen rule."""

import unittest
from datetime import datetime
from zoneinfo import ZoneInfo

from lifeos.hiring import decision as D, decision_sync as S
from tests.hiring.lean.ledger import COMPANY, ROLE, TARGET, ledger, read
from tests.lean import props, rows

NOW = datetime(2026, 11, 25, 10, 0, tzinfo=ZoneInfo("America/Chicago"))


class LedgerDecision(unittest.TestCase):
    def test_a_hand_set_decision_that_cannot_be_written_or_read_back_is_counted_failed(self):
        def check(case, history, lost, writes):
            notion = ledger((TARGET, {"decision": "Rejected", "history": history}))
            unset, notion.lose = {S.DECISION_ON: {"type": "date", "date": None}, S.FRESHNESS: ("select", "Fresh")}, lost
            notion.pages[TARGET]["properties"] |= props(**unset)
            counts = S.run(notion, True, NOW)
            self.assertEqual((counts["synced"], counts["failed"], len(notion.writes()) > 0), (0, 1, writes))

        rows(self, [("write lost", "", {"/pages/"}, True), ("history not json", "not json", set(), False)], check)

    def test_a_line_for_this_operation_followed_by_another_decision_is_never_overwritten(self):
        notion = ledger((TARGET, {}))
        close = {"action": D.ACTION, "confirmed": True, "id": TARGET, "company": COMPANY, "role": ROLE}
        close |= {"reason": "Employer rejection email confirmed", "op": "op-0123456789"}
        D.confirm_rejected(notion, close, True, NOW)
        D.confirm_rejected(notion, {**close, "action": D.REOPEN, "reason": "Mistake", "op": "op-9876543210"}, True, NOW)
        with self.assertRaises(D.DecisionError) as error:
            D.confirm_rejected(notion, close, True, NOW)  # the old close replayed after the reopen
        self.assertEqual((str(error.exception), read(notion, D.DECISION)), ("DECISION_CONFLICT", None))
