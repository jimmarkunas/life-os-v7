"""The Fidelity reader's promises on made-up data only, with a fake transport: no network, no real account, no secret.

LOS8-31 asks for this synthetic proof (denial, redaction, duplicates, freshness); nothing here is live (canon gate 47G)."""

import io
import json
import threading
import time
import unittest
import urllib.error

from lifeos.platform import fidelity_read as F

NOW = "2027-01-04T12:00:00+00:00"
SECRETS = {
    "PLAID_CLIENT_ID": "made-up-client",
    "PLAID_PRODUCTION_SECRET": "made-up-secret-value",
    "PLAID_FIDELITY_ACCESS_TOKEN": "made-up-token-value",
}
A, B, C = "acct-made-up-a", "acct-made-up-b", "acct-made-up-c"


def txn(ident, account=A, amount="10.00", day="2027-01-02"):
    return {
        "investment_transaction_id": ident,
        "account_id": account,
        "date": day,
        "type": "buy",
        "subtype": "buy",
        "amount": amount,
        "quantity": "1",
        "iso_currency_code": "USD",
    }


class Fake:
    """A made-up Plaid: answers by path; `pages` is a list of investment-transaction pages, `total` their declared total."""

    def __init__(self, accounts=(A, B), pages=None, total=None, item="item-made-up-1", institution="ins_12", at=NOW):
        self.accounts, self.item, self.institution, self.at = list(accounts), item, institution, at
        self.pages = pages if pages is not None else [[txn("t1"), txn("t2", B)]]
        self.total = total if total is not None else sum(len(p) for p in self.pages)
        self.calls, self.times, self.price_as_of, self.updated = [], {}, "2027-01-04", None

    def __call__(self, path, body):
        self.calls.append((path, body))
        head = {"item": {"item_id": self.item, "institution_id": self.institution}}
        if path == "/accounts/balance/get":
            rows = [
                {
                    "account_id": a,
                    "type": "investment",
                    "balances": {
                        "current": 100,
                        "available": None,
                        "iso_currency_code": "USD",
                        "last_updated_datetime": self.updated,
                    },
                }
                for a in self.accounts
            ]
            return F.Answer({**head, "accounts": rows}, self.times.get(path, self.at))
        if path == "/investments/holdings/get":
            return F.Answer(
                {
                    **head,
                    "accounts": [{"account_id": a} for a in self.accounts],
                    "holdings": [
                        {
                            "account_id": a,
                            "security_id": "s1",
                            "quantity": 2,
                            "institution_value": 50,
                            "cost_basis": 40,
                            "iso_currency_code": "USD",
                            "institution_price_as_of": self.price_as_of,
                        }
                        for a in self.accounts
                    ],
                    "securities": [{"security_id": "s1", "ticker_symbol": "MADE"}],
                },
                self.times.get(path, self.at),
            )
        page = body["options"]["offset"] // F.PAGE if F.PAGE else 0
        rows = self.pages[page] if page < len(self.pages) else []
        return F.Answer(
            {**head, "investment_transactions": rows, "total_investment_transactions": self.total},
            self.times.get(path, self.at),
        )


def consent(*granted, revoked=()):
    return [F.AccountConsent(a, True) for a in granted] + [F.AccountConsent(a, True, revoked=True) for a in revoked]


def reader(fake, **more):
    return F.FidelityReader(fake, SECRETS.get, enabled=True, approved=F.REFERENCES, **more)


class Denial(unittest.TestCase):
    def test_off_by_default_and_no_approved_reference_means_no_call(self):
        fake = Fake()
        self.assertEqual(
            F.FidelityReader(fake, SECRETS.get).read(consent(A), now=NOW),
            {"status": "unavailable", "reason": "disabled"},
        )
        self.assertEqual(F.APPROVED_REFERENCES, frozenset(F.REFERENCES))
        out = F.FidelityReader(fake, SECRETS.get, enabled=True, approved=frozenset()).read(consent(A), now=NOW)
        self.assertEqual(out, {"status": "unavailable", "reason": "reference_missing:PLAID_CLIENT_ID"})
        self.assertEqual(fake.calls, [])

    def test_only_consented_accounts_are_asked_for_and_returned(self):
        fake = Fake(accounts=(A, B, C), pages=[[txn("t1"), txn("t3", C)]])
        out = reader(fake).read(consent(A, revoked=(B,)), now=NOW)
        self.assertTrue(all(body["options"]["account_ids"] == [A] for _, body in fake.calls))
        self.assertEqual([b["account"] for b in out["balances"]], ["account_1"])
        self.assertEqual(len(out["transactions"]), 1)
        self.assertEqual(reader(fake).read(consent(revoked=(A,)), now=NOW)["reason"], "no_consented_account")

    def test_a_revocation_drops_the_data_already_held_at_once(self):
        r = reader(Fake())
        r.read(consent(A, B), now=NOW)
        self.assertEqual(sorted(r.held(consent(A, B))), ["account_1", "account_2"])
        self.assertEqual(list(r.held(consent(A, revoked=(B,)))), ["account_1"])
        self.assertEqual(list(r.held(consent(A))), ["account_1"])
        self.assertEqual(r.held([]), {})

    def test_only_fidelity_only_one_item_and_only_the_read_paths(self):
        self.assertEqual(reader(Fake(institution="ins_999")).read(consent(A), now=NOW)["reason"], "not_fidelity")
        fake = Fake(accounts=(A,), pages=[[txn("t1")]])
        r = reader(fake)
        self.assertEqual(r.read(consent(A), now=NOW)["status"], "ok")
        fake.item = "item-made-up-2"
        self.assertEqual(r.read(consent(A), now=NOW)["reason"], "second_item_refused")
        self.assertEqual({path for path, _ in fake.calls} <= set(F.READS), True)
        with self.assertRaises(F.ReadFailed) as refused:
            F.https_transport("/transfer/create", {}, opener=lambda *a, **k: self.fail("no call"))
        self.assertEqual(str(refused.exception), "operation_not_allowed")

    def test_a_consent_withdrawn_during_the_read_uses_nothing(self):
        grants = consent(A)

        class Withdraw(Fake):
            current_reader = None

            def __call__(self, path, body):
                if path == "/investments/transactions/get":
                    self.current_reader.forget([])
                return super().__call__(path, body)

        fake = Withdraw(accounts=(A,), pages=[[txn("t1")]])
        r = reader(fake)
        fake.current_reader = r
        self.assertEqual(r.read(grants, now=NOW), {"status": "unavailable", "reason": "consent_changed"})
        self.assertEqual(r.held(grants), {})


class Redaction(unittest.TestCase):
    def test_no_secret_or_provider_id_ever_leaves(self):
        def broken(path, body):
            raise RuntimeError(f"bad token {body['access_token']} for {body['options']['account_ids'][0]}")

        out = reader(broken).read(consent(A), now=NOW)
        self.assertEqual(out, {"status": "unavailable", "reason": "provider_unreachable"})
        good = json.dumps(reader(Fake()).read(consent(A, B), now=NOW), default=str)
        for leaked in (*SECRETS.values(), A, B, "item-made-up-1", "t1", "s1"):
            self.assertNotIn(leaked, good)

        def boom(name):
            raise RuntimeError(SECRETS["PLAID_PRODUCTION_SECRET"])

        out = F.FidelityReader(Fake(), boom, enabled=True, approved=F.REFERENCES).read(consent(A), now=NOW)
        self.assertEqual(out["reason"], "reference_missing:PLAID_CLIENT_ID")

    def test_the_https_transport_answers_fixed_words(self):
        def refuse(request, timeout):
            raise urllib.error.HTTPError(
                request.full_url, 400, "made-up-token-value", {}, io.BytesIO(b'{"error":"made-up-token-value"}')
            )

        with self.assertRaises(F.ReadFailed) as failed:
            F.https_transport("/accounts/balance/get", {}, opener=refuse)
        self.assertEqual(str(failed.exception), "provider_refused")
        self.assertEqual(
            reader(lambda p, b: F.Answer({"error_code": "made-up-token-value"}, NOW)).read(consent(A), now=NOW)[
                "reason"
            ],
            "provider_refused",
        )


class Duplicates(unittest.TestCase):
    def test_paged_and_repeated_rows_count_once(self):
        first = [txn("t1"), txn("t1"), txn("t2")] + [txn(f"p{n}") for n in range(F.PAGE - 3)]
        second = [txn("t2"), txn("t9"), txn("t10")]  # the offset shifted: t2 comes again on the next page
        fake = Fake(accounts=(A,), pages=[first, second], total=F.PAGE + 1)  # 501 distinct rows in all
        out = reader(fake).read(consent(A), now=NOW)
        self.assertEqual(out["transaction_counts"]["read"], F.PAGE + 1)
        self.assertEqual(len(out["transactions"]), F.PAGE + 1)
        self.assertEqual(out["status"], "ok")

    def test_a_corrected_row_replaces_the_old_one_and_a_removed_one_goes(self):
        fake = Fake(accounts=(A,), pages=[[txn("t1"), txn("t2")]])
        r = reader(fake)
        r.read(consent(A), now=NOW)
        fake.pages, fake.total = [[txn("t1", amount="12.00")]], 1
        out = r.read(consent(A), now=NOW)
        self.assertEqual(
            {k: out["transaction_counts"][k] for k in ("new", "corrected", "removed")},
            {"new": 0, "corrected": 1, "removed": 1},
        )
        self.assertEqual([str(t["amount"]) for t in out["transactions"]], ["12.00"])
        out = r.read(consent(A), now=NOW)
        self.assertEqual(out["transaction_counts"]["corrected"], 0)  # the same copy again changes nothing


class Freshness(unittest.TestCase):
    def test_stale_late_and_partial_are_said(self):
        self.assertEqual(
            reader(Fake(at="2027-01-04T11:00:00+00:00")).read(consent(A), now=NOW, started="2027-01-04T10:59:59+00:00")[
                "reason"
            ],
            "stale",
        )
        self.assertEqual(
            reader(Fake(at="2027-01-04T11:58:00+00:00")).read(consent(A), now=NOW, started="2027-01-04T11:56:00+00:00")[
                "reason"
            ],
            "late",
        )
        self.assertEqual(
            reader(Fake(at="2027-01-04T11:58:00+00:00")).read(consent(A), now=NOW)["reason"], "late"
        )  # before the read began
        short = reader(Fake(accounts=(A,), pages=[[txn("t1")]], total=2))  # the provider says two, gave one
        r = short
        out = r.read(consent(A), now=NOW)
        self.assertEqual((out["status"], out["partial"]), ("partial", ["transactions"]))
        missing = reader(Fake(accounts=(A,), pages=[[txn("t1", B)]], total=0)).read(consent(A, B), now=NOW)
        self.assertEqual(missing["status"], "partial")
        self.assertIn("balances", missing["partial"])

    def test_a_partial_read_never_removes_held_rows(self):
        fake = Fake(accounts=(A,), pages=[[txn("t1"), txn("t2")]])
        r = reader(fake)
        r.read(consent(A), now=NOW)
        fake.pages, fake.total = [[txn("t1")]], 2
        out = r.read(consent(A), now=NOW)
        self.assertEqual(
            (out["status"], out["transaction_counts"]["removed"], len(out["transactions"])), ("partial", 0, 2)
        )


class ReviewFixes(unittest.TestCase):
    """VSC-CX1's review of 44714c1d (LOS8-31 comment 19691): one test per blocking point."""

    def test_a_consent_withdrawn_mid_read_stops_the_next_call_and_clears_what_was_held(self):
        grants = consent(A)
        fake = Fake(accounts=(A,), pages=[[txn("t1")]])
        r = reader(fake)
        r.read(grants, now=NOW)
        self.assertEqual(list(r.held(grants)), ["account_1"])

        class Withdraw(Fake):
            current_reader = None

            def __call__(self, path, body):
                if path == "/accounts/balance/get":
                    self.current_reader.forget(consent(revoked=(A,)))
                return super().__call__(path, body)

        r._transport = withdraw = Withdraw(accounts=(A,), pages=[[txn("t1")]])
        withdraw.current_reader = r
        self.assertEqual(r.read(grants, now=NOW), {"status": "unavailable", "reason": "consent_changed"})
        self.assertEqual(
            [path for path, _ in withdraw.calls], ["/accounts/balance/get"]
        )  # holdings and transactions never asked
        self.assertEqual(r._held, {})

    def test_no_private_value_in_a_repr_or_an_error(self):
        self.assertNotIn(A, repr(F.AccountConsent(A, True)))
        self.assertNotIn(
            "item-made-up-1", repr(F.Answer({"item": {"item_id": "item-made-up-1"}, "amount": 123.45}, NOW))
        )
        self.assertNotIn("123.45", repr(F.Answer({"amount": 123.45}, NOW)))

        def smuggle(path, body):
            raise F.ReadFailed(body["secret"])

        out = reader(smuggle).read(consent(A), now=NOW)
        self.assertEqual(out, {"status": "unavailable", "reason": "provider_unreachable"})
        self.assertEqual(str(F.ReadFailed("made-up-secret-value")), "provider_unreachable")
        self.assertEqual(str(F.ReadFailed("reference_missing:made-up-secret-value")), "provider_unreachable")
        self.assertEqual(str(F.ReadFailed("reference_missing:PLAID_CLIENT_ID")), "reference_missing:PLAID_CLIENT_ID")

    def test_stale_source_dates_and_mixed_answer_times_are_never_a_good_picture(self):
        fake = Fake(accounts=(A,), pages=[[txn("t1")]])
        fake.price_as_of, fake.updated = "2026-12-20", "2027-01-03T12:00:00+00:00"
        out = reader(fake).read(consent(A), now=NOW)
        self.assertEqual((out["status"], out["partial"]), ("partial", ["balances_stale", "holdings_stale"]))
        self.assertEqual((out["holdings"][0]["stale"], out["balances"][0]["stale"]), (True, True))
        fake = Fake(accounts=(A,), pages=[[txn("t1")]])
        fake.price_as_of = "2027-01-04"
        self.assertEqual(reader(fake).read(consent(A), now=NOW)["status"], "ok")
        fake.times = {"/accounts/balance/get": "2027-01-04T11:59:00+00:00"}  # a minute before the others
        out = reader(fake).read(consent(A), now=NOW, started="2027-01-04T11:59:00+00:00")
        self.assertEqual((out["status"], out["partial"]), ("partial", ["mixed_times"]))
        self.assertEqual(out["retrieved_at"], "2027-01-04T11:59:00+00:00")
        self.assertEqual(out["received"]["holdings"], NOW)


class SecondRound(unittest.TestCase):
    """APP-CC1, LOS8-31 comment 19694: two reads on one reader, an invalid list, and an undated price."""

    def test_newer_consent_list_withdraws_account_from_waiting_read(self):
        fake = Fake()
        r = reader(fake)
        r.read(consent(A, B), now=NOW)
        fake.calls.clear()
        r._read_lock.acquire()
        applied = threading.Event()
        original_apply = r._apply

        def observe_apply(consents):
            result = original_apply(consents)
            if threading.current_thread().name == "stale-read":
                applied.set()
            return result

        r._apply = observe_apply
        result = {}
        thread = threading.Thread(target=lambda: result.update(read=r.read(consent(A), now=NOW)), name="stale-read")
        thread.start()
        self.assertTrue(applied.wait(5))
        r.forget(consent(B))  # the newer list omits A while the stale A read waits on the lock
        r._read_lock.release()
        thread.join(5)
        self.assertFalse(thread.is_alive())
        self.assertEqual(result["read"], {"status": "unavailable", "reason": "consent_changed"})
        self.assertEqual(fake.calls, [])

    def test_withdrawal_after_final_check_cannot_escape_in_result(self):
        r = reader(Fake())
        result_built, checked, release = threading.Event(), threading.Event(), threading.Event()
        original_read, original_still_granted = r._read, r._still_granted

        def mark_result(*args):
            result = original_read(*args)
            result_built.set()
            return result

        def pause_after_check():
            original_still_granted()
            if result_built.is_set() and not checked.is_set():
                checked.set()
                release.wait(5)

        r._read = mark_result
        r._still_granted = pause_after_check
        result = {}
        thread = threading.Thread(target=lambda: result.update(read=r.read(consent(A), now=NOW)))
        thread.start()
        self.assertTrue(checked.wait(5))
        r.forget([])
        release.set()
        thread.join(5)
        self.assertFalse(thread.is_alive())
        self.assertEqual(result["read"], {"status": "unavailable", "reason": "consent_changed"})
        self.assertEqual(r.held([]), {})

    def test_an_unlisted_account_is_withdrawn_during_a_read(self):
        entered, release = threading.Event(), threading.Event()

        class Blocking(Fake):
            def __call__(self, path, body):
                if path == "/accounts/balance/get":
                    entered.set()
                    release.wait(5)
                return super().__call__(path, body)

        grants = consent(A)
        r = reader(Fake(accounts=(A,), pages=[[txn("t1")]]))
        r.read(grants, now=NOW)
        self.assertEqual(list(r.held(grants)), ["account_1"])
        fake = Blocking(accounts=(A,), pages=[[txn("t1")]])
        r._transport = fake
        result = {}
        thread = threading.Thread(target=lambda: result.update(read=r.read(grants, now=NOW)))
        thread.start()
        self.assertTrue(entered.wait(5))
        self.assertEqual(r.forget([]), 1)
        release.set()
        thread.join(5)
        self.assertFalse(thread.is_alive())
        self.assertEqual(result["read"], {"status": "unavailable", "reason": "consent_changed"})
        self.assertEqual([path for path, _ in fake.calls], ["/accounts/balance/get"])
        self.assertEqual(r._held, {})

    def test_two_reads_at_once_with_a_revocation_in_the_middle(self):
        entered, release = threading.Event(), threading.Event()

        class Blocking(Fake):
            first = True

            def __call__(self, path, body):
                if path == "/accounts/balance/get" and Blocking.first:
                    Blocking.first = False
                    entered.set()
                    release.wait(5)  # read 1 is inside a provider call when read 2 revokes A
                answer = super().__call__(path, body)
                if path == "/investments/transactions/get":  # like Plaid, count only the accounts asked for
                    rows = [
                        t
                        for t in answer.body["investment_transactions"]
                        if t["account_id"] in body["options"]["account_ids"]
                    ]
                    answer.body.update(investment_transactions=rows, total_investment_transactions=len(rows))
                return answer

        r = reader(Fake())
        r.read(consent(A, B), now=NOW)
        r._transport = Blocking()
        outs = {}
        one = threading.Thread(target=lambda: outs.update(one=r.read(consent(A, B), now=NOW)))
        two = threading.Thread(target=lambda: outs.update(two=r.read(consent(B, revoked=(A,)), now=NOW)))
        one.start()
        self.assertTrue(entered.wait(5))
        two.start()
        for _ in range(500):  # read 2 takes its list in before it waits for the read lock
            if A in r._revoked:
                break
            time.sleep(0.01)
        self.assertEqual(list(r.held(consent(B))), ["account_2"])  # A's held rows are gone before read 1 even returns
        self.assertTrue(one.is_alive())
        release.set()
        one.join(5)
        two.join(5)
        self.assertEqual(outs["one"], {"status": "unavailable", "reason": "consent_changed"})
        self.assertEqual((outs["two"]["status"], outs["two"]["accounts"]), ("ok", 1))
        self.assertEqual([b["account"] for b in outs["two"]["balances"]], ["account_2"])
        self.assertEqual(list(r.held(consent(A, B))), ["account_2"])
        self.assertEqual(
            r.read(consent(A), now=NOW)["reason"], "no_consented_account"
        )  # a stale grant does not undo it

        entered, release = threading.Event(), threading.Event()

        class AddWhileReading(Fake):
            first = True

            def __call__(self, path, body):
                if path == "/accounts/balance/get" and AddWhileReading.first:
                    AddWhileReading.first = False
                    entered.set()
                    release.wait(5)
                return super().__call__(path, body)

        added_reader = reader(Fake(accounts=(A, B, C), pages=[[txn("t1"), txn("t2", B), txn("t3", C)]]))
        added_reader.read(consent(A), now=NOW)
        added_fake = AddWhileReading(accounts=(A, B, C), pages=[[txn("t1"), txn("t2", B), txn("t3", C)]])
        added_reader._transport = added_fake
        additions = {}
        reading = threading.Thread(target=lambda: additions.update(first=added_reader.read(consent(A), now=NOW)))
        waiting = threading.Thread(target=lambda: additions.update(second=added_reader.read(consent(A, B, C), now=NOW)))
        reading.start()
        self.assertTrue(entered.wait(5))
        waiting.start()
        for _ in range(500):
            if {A, B, C} <= added_reader._consented:
                break
            time.sleep(0.01)
        self.assertTrue({A, B, C} <= added_reader._consented)
        release.set()
        reading.join(5)
        waiting.join(5)
        self.assertFalse(reading.is_alive())
        self.assertFalse(waiting.is_alive())
        self.assertEqual((additions["first"]["accounts"], additions["second"]["accounts"]), (1, 3))
        self.assertEqual(additions["second"]["status"], "ok")

    def test_each_bad_list_counts_as_revoked_and_drops_what_is_held(self):
        bad = {
            "none": (None, set()),
            "not_a_list": ("acct-made-up-a", set()),
            "not_a_consent": ([object()], set()),
            "empty_id": ([F.AccountConsent("", True)], set()),
            "doubled": ([F.AccountConsent(A, True), F.AccountConsent(A, True), F.AccountConsent(B, True)], {A, B}),
            "contradictory": ([F.AccountConsent(A, True), F.AccountConsent(A, True, revoked=True)], {A}),
            "not_a_bool": ([F.AccountConsent(A, 1)], {A}),
        }
        for name, (consents, named) in bad.items():
            with self.subTest(name):
                fake = Fake()
                r = reader(fake)
                r.read(consent(A, B), now=NOW)
                calls = len(fake.calls)
                self.assertEqual(r.read(consents, now=NOW), {"status": "unavailable", "reason": "consent_invalid"})
                self.assertEqual(len(fake.calls), calls)  # no provider call
                self.assertEqual(r.held(consent()), {})  # everything held is dropped at once
                self.assertEqual(r._revoked, named | {A, B})  # omitted accounts stay withdrawn too
                after = r.read(consent(A, B), now=NOW)
                self.assertEqual(after["reason"], "no_consented_account")
        r = reader(Fake())
        r.read(consent(A, B), now=NOW)
        self.assertEqual(r.forget([F.AccountConsent(A, True), F.AccountConsent(A, True)]), 2)

    def test_a_missing_unreadable_or_future_price_date_is_never_ok(self):
        for priced in (None, "", "not-a-date", "2027-13-01", "20270104", "2027-01-04T00:00:00", 20270104, "2027-01-09"):
            with self.subTest(priced=priced):
                fake = Fake(accounts=(A,), pages=[[txn("t1")]])
                fake.price_as_of = priced
                out = reader(fake).read(consent(A), now=NOW)
                self.assertEqual((out["status"], out["partial"]), ("partial", ["holdings_undated"]))
                self.assertEqual(out["holdings"][0]["price_as_of"], F.MISSING)
        for updated in ("garbage", 12, "2027-01-05T12:00:00+00:00"):
            with self.subTest(updated=updated):
                fake = Fake(accounts=(A,), pages=[[txn("t1")]])
                fake.updated = updated
                out = reader(fake).read(consent(A), now=NOW)
                self.assertEqual((out["status"], out["partial"]), ("partial", ["balances_undated"]))

    def test_a_row_that_is_not_an_object_is_an_invalid_answer(self):
        class Broken(Fake):
            def __call__(self, path, body):
                answer = super().__call__(path, body)
                if path == "/investments/holdings/get":
                    answer.body["holdings"].append("made-up-row")
                return answer

        self.assertEqual(reader(Broken()).read(consent(A), now=NOW)["reason"], "response_invalid")


if __name__ == "__main__":
    unittest.main()


class EmptyHoldings(unittest.TestCase):
    """An account with no positions is partial unless it is a depository account or a known zero (made-up numbers)."""

    def read(self, kind, current, available, listed=True, positions=False):
        fake = Fake(accounts=(A,), pages=[[txn("t1")]])

        def transport(path, body):
            answer = fake(path, body)
            if path == "/accounts/balance/get":
                row = answer.body["accounts"][0]
                row["type"] = kind
                row["balances"].update(current=current, available=available)
            if path == "/investments/holdings/get":
                if not positions:
                    answer.body["holdings"] = []
                if not listed:
                    answer.body["accounts"] = []
            return answer

        return reader(transport).read(consent(A), now=NOW)

    def test_each_row_of_the_table(self):
        rows = (  # kind, current, available, listed, positions -> partial word or None
            ("investment", 100, None, True, False, "holdings_empty"),  # money, nothing in it
            ("investment", None, None, True, False, "holdings_empty"),  # current unknown
            ("investment", 0, 50, True, False, "holdings_empty"),  # zero current with available money
            ("investment", 0, None, True, False, None),  # a known zero: nothing to hold
            ("investment", 0, 0, True, False, None),
            ("other", 100, None, True, False, "holdings_empty"),  # not investment, not depository
            ("other", None, None, True, False, "holdings_empty"),
            ("credit", 100, None, True, False, "holdings_empty"),  # a type this reader does not name
            ("depository", 100, 100, True, False, None),  # a cash account has no positions by nature
            ("investment", 100, None, False, False, "holdings"),  # absent from the list: the old word
            ("investment", 0, None, False, False, "holdings"),
            ("investment", 100, None, True, True, None),  # positions held
        )
        for kind, current, available, listed, positions, word in rows:
            out = self.read(kind, current, available, listed, positions)
            if word is None:
                self.assertEqual(out["status"], "ok", (kind, current, available, listed))
            else:
                self.assertEqual(
                    (out["status"], out["partial"]), ("partial", [word]), (kind, current, available, listed)
                )

    def test_product_not_ready_comes_only_from_that_code_on_a_400(self):
        def refuse(status, text):
            def opener(request, timeout):
                raise urllib.error.HTTPError(request.full_url, status, "made-up-text", {}, io.BytesIO(text))

            return opener

        for status, text, word in (
            (400, b'{"error_code":"PRODUCT_NOT_READY","error_message":"made-up-text"}', "product_not_ready"),
            (400, b'{"error_code":"ITEM_LOGIN_REQUIRED"}', "provider_refused"),
            (500, b'{"error_code":"PRODUCT_NOT_READY"}', "provider_refused"),
            (400, b"not json made-up-text", "provider_refused"),
        ):
            with self.assertRaises(F.ReadFailed) as failed:
                F.https_transport("/investments/holdings/get", {}, opener=refuse(status, text))
            self.assertEqual(str(failed.exception), word)
            self.assertNotIn("made-up-text", repr(failed.exception))
        self.assertEqual(
            reader(lambda p, b: (_ for _ in ()).throw(F.ReadFailed("product_not_ready"))).read(consent(A), now=NOW),
            {"status": "unavailable", "reason": "product_not_ready"},
        )
