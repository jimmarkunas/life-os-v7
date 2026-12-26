import json
import unittest
from decimal import Decimal

from lifeos.platform.plaid_read import (
    ALLOWED_READS,
    AccountGrant,
    CapturedResponse,
    PlaidReadAdapter,
    allowed_operation,
)

ACCOUNT_ID = "synthetic-account-id-0001"
NOW = "2026-12-26T12:00:00+00:00"
FRESH = "2026-12-26T11:59:00+00:00"


def payload(operation):
    if operation == "/accounts/get":
        return {
            "accounts": [
                {
                    "account_id": ACCOUNT_ID,
                    "type": "depository",
                    "subtype": "checking",
                    "balances": {"iso_currency_code": "USD"},
                    "mask": "9999",
                }
            ]
        }
    if operation == "/accounts/balance/get":
        return {
            "accounts": [
                {"account_id": ACCOUNT_ID, "balances": {"current": 25.5, "available": None, "iso_currency_code": "USD"}}
            ]
        }
    if operation == "/transactions/get":
        return {
            "total_transactions": 2,
            "transactions": [
                {
                    "account_id": ACCOUNT_ID,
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
                    "account_id": ACCOUNT_ID,
                    "amount": 40,
                    "date": "2026-12-25",
                    "pending": False,
                    "iso_currency_code": "USD",
                    "personal_finance_category": {
                        "primary": "TRANSFER_OUT",
                        "detailed": "TRANSFER_OUT_ACCOUNT_TRANSFER",
                    },
                },
            ],
        }
    if operation == "/liabilities/get":
        return {
            "accounts": [{"account_id": ACCOUNT_ID}],
            "liabilities": {
                "credit": [
                    {"account_id": ACCOUNT_ID, "account_number": "never-return-this", "last_statement_balance": 6}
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
                "account_id": ACCOUNT_ID,
                "stream_id": "secret-stream-id",
                "description": "private label",
                "frequency": "MONTHLY",
                "average_amount": {"amount": 9, "iso_currency_code": "USD"},
                "is_active": True,
            }
        ],
    }


class Reader:
    def __init__(self, *, stale=False, partial=False, revoke=None, fail=False):
        self.calls = []
        self.stale = stale
        self.partial = partial
        self.revoke = revoke
        self.fail = fail

    def __call__(self, operation, account_id):
        self.calls.append((operation, account_id))
        if self.revoke:
            self.revoke.active = False
        if self.fail:
            raise RuntimeError("token account_number private-fixture")
        return CapturedResponse(
            payload(operation),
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
        self.assertEqual(result["transactions"][1]["category"], "own_transfer")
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
        grant = self.grant()
        reader = Reader(revoke=grant)
        result = self.adapter(reader).snapshot([grant], now=NOW)
        self.assertEqual(result["reason"], "grant_withdrawn")
        self.assertEqual(len(reader.calls), 1)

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
