import json
import unittest
from decimal import Decimal

from lifeos.platform import money_summary
from lifeos.platform.money_summary import MISSING
from lifeos.platform.plaid_read import (
    ALLOWED_READS,
    AccountGrant,
    CapturedResponse,
    PlaidReadAdapter,
    allowed_operation,
)

ACCOUNT_ID = "synthetic-account-id-0001"
CARD_ID = "synthetic-card-id-0002"
NOW = "2026-12-26T12:00:00+00:00"
FRESH = "2026-12-26T11:59:00+00:00"


def payload(
    operation,
    account_id=ACCOUNT_ID,
    *,
    account_types=None,
    transactions=None,
    liability_groups=None,
    null_balance=False,
):
    account_types = account_types or {ACCOUNT_ID: "depository", CARD_ID: "credit"}
    if operation == "/accounts/get":
        return {
            "accounts": [
                {
                    "account_id": account_id,
                    "type": account_types[account_id],
                    "subtype": "checking" if account_types[account_id] == "depository" else "credit card",
                    "balances": None if null_balance else {"iso_currency_code": "USD"},
                    "mask": "9999",
                }
            ]
        }
    if operation == "/accounts/balance/get":
        return {
            "accounts": [
                {
                    "account_id": account_id,
                    "balances": None
                    if null_balance
                    else {"current": 25.5, "available": None, "iso_currency_code": "USD"},
                }
            ]
        }
    if operation == "/transactions/get":
        rows = (
            transactions.get(account_id, [])
            if transactions is not None
            else [
                {
                    "account_id": account_id,
                    "amount": 12,
                    "date": "2026-12-25",
                    "pending": False,
                    "iso_currency_code": "USD",
                    "personal_finance_category": {
                        "primary": "FOOD_AND_DRINK",
                        "detailed": "FOOD_AND_DRINK_RESTAURANTS",
                    },
                },
                {
                    "account_id": account_id,
                    "amount": 40,
                    "date": "2026-12-25",
                    "pending": False,
                    "iso_currency_code": "USD",
                    "personal_finance_category": {
                        "primary": "TRANSFER_OUT",
                        "detailed": "TRANSFER_OUT_ACCOUNT_TRANSFER",
                    },
                },
            ]
        )
        return {
            "total_transactions": len(rows),
            "transactions": rows,
        }
    if operation == "/liabilities/get":
        return {
            "accounts": [{"account_id": account_id}],
            "liabilities": liability_groups
            if liability_groups is not None
            else {
                "credit": [
                    {"account_id": account_id, "account_number": "never-return-this", "last_statement_balance": 6}
                ],
                "mortgage": [],
                "student": [],
                "loan": [],
                "line_of_credit": [],
            },
        }
    return {
        "inflow_streams": [],
        "outflow_streams": [
            {
                "account_id": account_id,
                "stream_id": "secret-stream-id",
                "description": "private label",
                "frequency": "MONTHLY",
                "average_amount": {"amount": 9, "iso_currency_code": "USD"},
                "is_active": True,
            }
        ],
    }


class Reader:
    def __init__(
        self,
        *,
        stale=False,
        partial=False,
        revoke=None,
        fail=False,
        account_types=None,
        transactions=None,
        liability_groups=None,
        null_balance_operation=None,
    ):
        self.calls = []
        self.stale = stale
        self.partial = partial
        self.revoke = revoke
        self.fail = fail
        self.account_types = account_types or {ACCOUNT_ID: "depository", CARD_ID: "credit"}
        self.transactions = transactions
        self.liability_groups = liability_groups
        self.null_balance_operation = null_balance_operation

    def __call__(self, operation, account_id):
        self.calls.append((operation, account_id))
        if self.revoke:
            setattr(self.revoke[0], self.revoke[1], False)
        if self.fail:
            raise RuntimeError("token account_number private-fixture")
        return CapturedResponse(
            payload(
                operation,
                account_id,
                account_types=self.account_types,
                transactions=self.transactions,
                liability_groups=self.liability_groups,
                null_balance=operation == self.null_balance_operation,
            ),
            "2026-12-20T00:00:00+00:00" if self.stale else FRESH,
            not self.partial,
            not self.stale,
            "2026-12-26T00:00:00+00:00",
        )


class PlaidReadTests(unittest.TestCase):
    def grant(self, **overrides):
        values = {"account_id": ACCOUNT_ID, "workspace": "Personal", "granted": True, "active": True}
        values.update(overrides)
        return AccountGrant(**values)

    def adapter(self, reader, **kwargs):
        return PlaidReadAdapter(reader, enabled=True, max_age_seconds=3600, **kwargs)

    def test_fixed_read_allowlist_excludes_every_write_family(self):
        self.assertEqual(len(ALLOWED_READS), 5)
        for operation in ALLOWED_READS:
            self.assertTrue(allowed_operation(operation))
        for operation in ("/transfer/create", "/payment/initiate", "/accounts/update", "transfer", "payment"):
            self.assertFalse(allowed_operation(operation))

    def test_normalizes_documented_shapes_without_identifiers_or_sensitive_fields(self):
        reader = Reader()
        result = self.adapter(reader).snapshot([self.grant()], now=NOW)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["as_of"], "2026-12-26")
        self.assertEqual(result["balances"][0]["current"], Decimal("25.5"))
        self.assertEqual(result["balances"][0]["available"], "missing")
        self.assertEqual(result["transactions"][0]["category"], "expense")
        self.assertEqual(result["transactions"][1]["category"], "unknown")
        self.assertEqual(result["transactions"][1]["assessment"], "unclear")
        self.assertEqual(result["liabilities"][0]["amount"], Decimal("6"))
        self.assertEqual(result["recurring"][0]["amount"], Decimal("9"))
        rendered = json.dumps(result, default=str)
        for hidden in (ACCOUNT_ID, "never-return-this", "secret-stream-id", "private label"):
            self.assertNotIn(hidden, rendered)
        self.assertFalse(hasattr(self.adapter(reader), "_captured"))

    def test_disabled_default_and_ungranted_account_make_no_calls(self):
        reader = Reader()
        adapter = PlaidReadAdapter(reader, max_age_seconds=3600)
        self.assertEqual(adapter.snapshot([self.grant()], now=NOW)["status"], "unavailable")
        self.assertEqual(reader.calls, [])
        denied = self.adapter(reader).snapshot([self.grant(granted=False)], now=NOW)
        self.assertEqual(denied["reason"], "account_not_granted")
        self.assertEqual(reader.calls, [])

    def test_withdrawal_stops_at_first_provider_boundary(self):
        for field in ("active", "granted"):
            grant = self.grant()
            reader = Reader(revoke=(grant, field))
            result = self.adapter(reader).snapshot([grant], now=NOW)
            self.assertEqual((result["reason"], len(reader.calls)), ("grant_withdrawn", 1))

    def test_own_card_payment_is_one_transfer_but_external_transfer_stays_spending(self):
        rows = {
            ACCOUNT_ID: [
                {
                    "account_id": ACCOUNT_ID,
                    "amount": 40,
                    "date": "2026-12-25",
                    "pending": False,
                    "transaction_code": "payment",
                    "iso_currency_code": "USD",
                    "personal_finance_category": {
                        "primary": "LOAN_PAYMENTS",
                        "detailed": "LOAN_PAYMENTS_CREDIT_CARD_PAYMENT",
                    },
                },
                {
                    "account_id": ACCOUNT_ID,
                    "amount": 30,
                    "date": "2026-12-25",
                    "pending": False,
                    "counterparties": [{"type": "person"}],
                    "iso_currency_code": "USD",
                    "personal_finance_category": {"primary": "TRANSFER_OUT", "detailed": "TRANSFER_OUT_OTHER"},
                },
            ],
            CARD_ID: [
                {
                    "account_id": CARD_ID,
                    "amount": 40,
                    "date": "2026-12-25",
                    "pending": False,
                    "iso_currency_code": "USD",
                    "personal_finance_category": {
                        "primary": "FOOD_AND_DRINK",
                        "detailed": "FOOD_AND_DRINK_RESTAURANTS",
                    },
                },
                {
                    "account_id": CARD_ID,
                    "amount": -40,
                    "date": "2026-12-25",
                    "pending": False,
                    "iso_currency_code": "USD",
                    "personal_finance_category": {"primary": "TRANSFER_IN", "detailed": "TRANSFER_IN_ACCOUNT_TRANSFER"},
                },
            ],
        }
        reader = Reader(transactions=rows)
        grants = [self.grant(), self.grant(account_id=CARD_ID)]
        snapshot = self.adapter(reader).snapshot(grants, now=NOW)
        summary = money_summary.summarize_transactions(
            snapshot["transactions"],
            as_of=snapshot["as_of"],
            source=snapshot["source"],
            coverage="complete",
            complete=True,
        )
        answer = summary["Personal"]["USD"]
        self.assertEqual((answer["posted_spending"], answer["own_transfers"]), (Decimal("70"), Decimal("40")))
        self.assertEqual(
            [row["assessment"] for row in snapshot["transactions"] if row["category"] == "own_transfer"],
            ["known", "known"],
        )

    def test_unpaired_card_or_loan_payments_are_unclear_not_spending(self):
        def payment_row(account_id, amount, date, primary, detailed, *, pending=False, counterparties=None):
            row = {
                "account_id": account_id,
                "amount": amount,
                "date": date,
                "pending": pending,
                "iso_currency_code": "USD",
                "personal_finance_category": {"primary": primary, "detailed": detailed},
            }
            if counterparties is not None:
                row["counterparties"] = counterparties
            return row

        cases = (
            (
                "card account not granted",
                {
                    ACCOUNT_ID: [
                        payment_row(ACCOUNT_ID, 40, "2026-12-25", "LOAN_PAYMENTS", "LOAN_PAYMENTS_CREDIT_CARD_PAYMENT")
                    ]
                },
                [self.grant()],
            ),
            (
                "one day apart",
                {
                    ACCOUNT_ID: [
                        payment_row(ACCOUNT_ID, 40, "2026-12-25", "LOAN_PAYMENTS", "LOAN_PAYMENTS_CREDIT_CARD_PAYMENT")
                    ],
                    CARD_ID: [payment_row(CARD_ID, -40, "2026-12-26", "TRANSFER_IN", "TRANSFER_IN_ACCOUNT_TRANSFER")],
                },
                [self.grant(), self.grant(account_id=CARD_ID)],
            ),
            (
                "other side pending",
                {
                    ACCOUNT_ID: [
                        payment_row(ACCOUNT_ID, 40, "2026-12-25", "LOAN_PAYMENTS", "LOAN_PAYMENTS_CREDIT_CARD_PAYMENT")
                    ],
                    CARD_ID: [
                        payment_row(
                            CARD_ID, -40, "2026-12-25", "TRANSFER_IN", "TRANSFER_IN_ACCOUNT_TRANSFER", pending=True
                        )
                    ],
                },
                [self.grant(), self.grant(account_id=CARD_ID)],
            ),
            (
                "merchant counterparty",
                {
                    ACCOUNT_ID: [
                        payment_row(
                            ACCOUNT_ID,
                            40,
                            "2026-12-25",
                            "TRANSFER_OUT",
                            "TRANSFER_OUT_ACCOUNT_TRANSFER",
                            counterparties=[{"type": "merchant", "name": "Synthetic Card Issuer"}],
                        )
                    ],
                    CARD_ID: [payment_row(CARD_ID, -40, "2026-12-25", "TRANSFER_IN", "TRANSFER_IN_ACCOUNT_TRANSFER")],
                },
                [self.grant(), self.grant(account_id=CARD_ID)],
            ),
        )
        for label, rows, grants in cases:
            with self.subTest(label=label):
                result = self.adapter(Reader(transactions=rows)).snapshot(grants, now=NOW)
                payment = result["transactions"][0]
                self.assertEqual((payment["category"], payment["assessment"]), ("unknown", "unclear"))
                summary = money_summary.summarize_transactions(
                    result["transactions"],
                    as_of=result["as_of"],
                    source=result["source"],
                    coverage="synthetic",
                    complete=True,
                )
                self.assertEqual(summary["Personal"]["USD"]["posted_spending"], MISSING)

    def test_unknown_amount_and_pending_flag_make_total_missing(self):
        rows = {
            ACCOUNT_ID: [
                {
                    "account_id": ACCOUNT_ID,
                    "amount": None,
                    "date": "2026-12-25",
                    "iso_currency_code": "USD",
                    "personal_finance_category": {
                        "primary": "FOOD_AND_DRINK",
                        "detailed": "FOOD_AND_DRINK_RESTAURANTS",
                    },
                }
            ]
        }
        result = self.adapter(Reader(transactions=rows)).snapshot([self.grant()], now=NOW)
        self.assertEqual(
            (result["transactions"][0]["category"], result["transactions"][0]["status"]), ("unknown", "unknown")
        )
        summary = money_summary.summarize_transactions(
            result["transactions"], as_of=result["as_of"], source=result["source"], coverage="synthetic", complete=True
        )
        self.assertEqual(summary["Personal"]["USD"]["posted_spending"], MISSING)

    def test_plaid_refund_code_lowers_spending_with_positive_or_negative_amount(self):
        for refund_amount in (20, -20):
            rows = {
                ACCOUNT_ID: [
                    {
                        "account_id": ACCOUNT_ID,
                        "amount": 50,
                        "date": "2026-12-25",
                        "pending": False,
                        "iso_currency_code": "USD",
                        "personal_finance_category": {
                            "primary": "GENERAL_MERCHANDISE",
                            "detailed": "GENERAL_MERCHANDISE_SUPERSTORES",
                        },
                    },
                    {
                        "account_id": ACCOUNT_ID,
                        "amount": refund_amount,
                        "date": "2026-12-25",
                        "pending": False,
                        "transaction_code": "refund",
                        "iso_currency_code": "USD",
                        "personal_finance_category": {
                            "primary": "GENERAL_MERCHANDISE",
                            "detailed": "GENERAL_MERCHANDISE_SUPERSTORES",
                        },
                    },
                ]
            }
            result = self.adapter(Reader(transactions=rows)).snapshot([self.grant()], now=NOW)
            summary = money_summary.summarize_transactions(
                result["transactions"],
                as_of=result["as_of"],
                source=result["source"],
                coverage="complete",
                complete=True,
            )
            self.assertEqual(summary["Personal"]["USD"]["posted_spending"], Decimal("30"))

    def test_uncoded_shop_refund_reduces_spending_but_income_stays_income(self):
        rows = {
            ACCOUNT_ID: [
                {
                    "account_id": ACCOUNT_ID,
                    "amount": 50,
                    "date": "2026-12-25",
                    "pending": False,
                    "merchant_name": "Synthetic Shop",
                    "iso_currency_code": "USD",
                    "personal_finance_category": {
                        "primary": "GENERAL_MERCHANDISE",
                        "detailed": "GENERAL_MERCHANDISE_SUPERSTORES",
                    },
                },
                {
                    "account_id": ACCOUNT_ID,
                    "amount": -20,
                    "date": "2026-12-26",
                    "pending": False,
                    "merchant_name": "Synthetic Shop",
                    "iso_currency_code": "USD",
                    "personal_finance_category": {
                        "primary": "GENERAL_MERCHANDISE",
                        "detailed": "GENERAL_MERCHANDISE_SUPERSTORES",
                    },
                },
                {
                    "account_id": ACCOUNT_ID,
                    "amount": -100,
                    "date": "2026-12-26",
                    "pending": False,
                    "iso_currency_code": "USD",
                    "personal_finance_category": {"primary": "INCOME", "detailed": "INCOME_WAGES"},
                },
                {
                    "account_id": ACCOUNT_ID,
                    "amount": -5,
                    "date": "2026-12-26",
                    "pending": False,
                    "iso_currency_code": "USD",
                    "personal_finance_category": {"primary": "INCOME", "detailed": "INCOME_INTEREST_EARNED"},
                },
                {
                    "account_id": ACCOUNT_ID,
                    "amount": -30,
                    "date": "2026-12-26",
                    "pending": False,
                    "iso_currency_code": "USD",
                    "personal_finance_category": {"primary": "TRANSFER_IN", "detailed": "TRANSFER_IN_ACCOUNT_TRANSFER"},
                },
            ]
        }
        result = self.adapter(Reader(transactions=rows)).snapshot([self.grant()], now=NOW)
        categories = [row["category"] for row in result["transactions"]]
        self.assertEqual(categories, ["expense", "refund", "income", "income", "income"])
        summary = money_summary.summarize_transactions(
            result["transactions"],
            as_of=result["as_of"],
            source=result["source"],
            coverage="synthetic complete period",
            complete=True,
        )
        self.assertEqual(summary["Personal"]["USD"]["posted_spending"], Decimal("30"))

    def test_adapter_missing_currency_and_transfer_amount_are_safe_in_summary(self):
        rows = {
            ACCOUNT_ID: [
                {
                    "account_id": ACCOUNT_ID,
                    "amount": None,
                    "date": "2026-12-25",
                    "pending": False,
                    "personal_finance_category": {
                        "primary": "TRANSFER_OUT",
                        "detailed": "TRANSFER_OUT_ACCOUNT_TRANSFER",
                    },
                }
            ]
        }
        result = self.adapter(Reader(transactions=rows)).snapshot([self.grant()], now=NOW)
        self.assertEqual(result["transactions"][0]["currency"], MISSING)
        result["transactions"][0]["currency"] = MISSING
        result["transactions"][0]["category"] = "own_transfer"
        result["transactions"][0]["transfer_id"] = "synthetic-transfer"
        summary = money_summary.summarize_transactions(
            result["transactions"], as_of=result["as_of"], source=result["source"], coverage="complete", complete=True
        )
        self.assertEqual(summary["Personal"][MISSING]["own_transfers"], MISSING)

    def test_null_balance_blocks_are_unavailable(self):
        for operation in ("/accounts/get", "/accounts/balance/get"):
            with self.subTest(operation=operation):
                result = self.adapter(Reader(null_balance_operation=operation)).snapshot([self.grant()], now=NOW)
                self.assertEqual(result["status"], "unavailable")

    def test_omitted_documented_liability_group_is_not_covered_not_a_failed_read(self):
        result = self.adapter(Reader(liability_groups={"credit": []})).snapshot([self.grant()], now=NOW)
        coverage = result["liabilities_coverage"]["account_1"]
        self.assertEqual(
            (result["status"], coverage["credit"], coverage["loan"], coverage["line_of_credit"]),
            ("ok", "covered", "not_covered", "not_covered"),
        )

    def test_partial_stale_and_failed_reads_are_unavailable_not_empty_or_zero(self):
        for reader in (Reader(partial=True), Reader(stale=True), Reader(fail=True)):
            with self.subTest(reader=reader):
                result = self.adapter(reader).snapshot([self.grant()], now=NOW)
                self.assertEqual(result, {"status": "unavailable", "reason": "source_unavailable"})

    def test_transaction_truncation_is_unavailable(self):
        reader = Reader()
        original = reader.__call__

        def truncated(operation, account_id):
            response = original(operation, account_id)
            if operation == "/transactions/get":
                response.payload["total_transactions"] = 3
            return response

        result = self.adapter(truncated).snapshot([self.grant()], now=NOW)
        self.assertEqual(result["status"], "unavailable")


if __name__ == "__main__":
    unittest.main()
