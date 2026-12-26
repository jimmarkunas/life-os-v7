import unittest
from decimal import Decimal
from pathlib import Path

from lifeos.platform import money_summary as money

ROOT = Path(__file__).resolve().parents[2]
SKILL = (ROOT / "skills/money-answers/SKILL.md").read_text(encoding="utf-8")


def row(workspace, *, category="expense", status="posted", amount=1, transfer_id=None, currency="USD"):
    return {
        "workspace": workspace,
        "currency": currency,
        "kind": "transaction",
        "status": status,
        "category": category,
        "amount": amount,
        "transfer_id": transfer_id,
    }


class MoneySummaryTests(unittest.TestCase):
    def test_posted_spending_excludes_pending_and_counts_own_transfer_once(self):
        result = money.summarize_transactions(
            [
                row("Personal", amount="12.50"),
                row("Personal", status="pending", amount="90"),
                row("Personal", category="own_transfer", amount="40", transfer_id="move-a"),
                row("Personal", category="own_transfer", amount="-40", transfer_id="move-a"),
            ],
            as_of="2026-12-26",
            source="fixture",
            coverage="Personal; 2026-12-01 through 2026-12-26",
            complete=True,
        )
        personal = result["Personal"]["USD"]
        self.assertEqual(personal["posted_spending"], Decimal("12.50"))
        self.assertEqual(personal["own_transfers"], Decimal("40"))
        self.assertEqual(personal["pending_count"], 1)

    def test_workspaces_and_currencies_stay_separate_and_every_answer_has_provenance(self):
        result = money.summarize_transactions(
            [row("Personal", amount=10), row("Bytalos", amount=30), row("Personal", amount=5, currency="CAD")],
            as_of="2026-12-26",
            source="fixture",
            coverage="synthetic complete month",
            complete=True,
        )
        self.assertEqual(set(result), {"Personal", "Bytalos"})
        self.assertEqual(result["Personal"]["USD"]["posted_spending"], Decimal("10"))
        self.assertEqual(result["Personal"]["CAD"]["posted_spending"], Decimal("5"))
        self.assertEqual(result["Bytalos"]["USD"]["posted_spending"], Decimal("30"))
        for currencies in result.values():
            for answer in currencies.values():
                self.assertEqual(
                    (answer["as_of"], answer["source"], answer["coverage"]),
                    ("2026-12-26", "fixture", "synthetic complete month"),
                )

    def test_missing_amount_and_incomplete_empty_period_are_not_zero(self):
        result = money.summarize_transactions(
            [row("Personal", amount=None), row("Bytalos", amount=0)],
            as_of="2026-12-26",
            source="fixture",
            coverage="synthetic, incomplete period",
            complete=False,
        )
        self.assertEqual(result["Personal"]["USD"]["posted_spending"], money.MISSING)
        self.assertEqual(result["Bytalos"]["USD"]["posted_spending"], Decimal("0"))
        self.assertEqual(
            money.summarize_transactions([], as_of=None, source="fixture", coverage="partial", complete=False),
            {},
        )

    def test_unmatched_transfer_is_unknown_and_skill_states_the_shared_rules(self):
        result = money.summarize_transactions(
            [row("Personal", category="own_transfer", amount=5)],
            as_of="2026-12-26",
            source="fixture",
            coverage="partial",
            complete=False,
        )
        self.assertEqual(result["Personal"]["USD"]["own_transfers"], money.MISSING)
        rules = SKILL.lower()
        for phrase in (
            "posted transactions only",
            "transfer between the owner's accounts is one transfer",
            "say `missing`",
            "as-of date",
            "personal, bytalos, tgp",
            "existing financial goal, obligation, income, milestone, and asset definitions",
        ):
            self.assertIn(phrase, rules)

    def test_missing_currency_does_not_produce_a_money_total(self):
        result = money.summarize_transactions(
            [row("Personal", amount=25, currency=None)],
            as_of="2026-12-26",
            source="fixture",
            coverage="currency omitted",
            complete=True,
        )
        self.assertEqual(result["Personal"][money.MISSING]["posted_spending"], money.MISSING)


if __name__ == "__main__":
    unittest.main()
