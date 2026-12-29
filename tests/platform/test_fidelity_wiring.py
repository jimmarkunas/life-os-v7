"""Gate 47G wiring on made-up data only: the sign-in step and the gateway tool. No network, no real account, no secret."""

import json
import os
import tempfile
import unittest

from lifeos.buzz import gateway_ops
from lifeos.platform import fidelity_link as L, fidelity_read as F, fidelity_tool as T
from tests.platform.test_fidelity_read import A, B, NOW, SECRETS, Fake

TOKEN = "made-up-access-token"


class Sink:
    def __init__(self, has=False, fail=False):
        self.stored, self._has, self._fail = {}, has, fail

    def has(self, name):
        return self._has

    def put(self, name, value):
        if self._fail:
            raise RuntimeError(value)  # a sink error may carry the value: it must never come out
        self.stored[name] = value


class Plaid:
    """A made-up Plaid for the sign-in step."""

    def __init__(self, institution="ins_12", items=1, finished=True):
        self.calls, self.institution, self.items, self.finished = [], institution, items, finished

    def __call__(self, path, body):
        self.calls.append(path)
        if path == "/link/token/create":
            return {"hosted_link_url": "https://secure.example.com/hl/made-up", "link_token": "link-made-up"}
        if path == "/link/token/get":
            rows = [
                {"public_token": "public-made-up", "institution": {"institution_id": self.institution}}
            ] * self.items
            return {"link_sessions": [{"results": {"item_add_results": rows if self.finished else []}}]}
        if path == "/item/public_token/exchange":
            return {"access_token": TOKEN, "item_id": "item-made-up"}
        return {}


class SignIn(unittest.TestCase):
    def test_no_sink_means_no_plaid_call_at_all(self):
        plaid = Plaid()
        self.assertEqual(L.run(plaid, SECRETS.get, None, "jim", lambda url: None), {"status": "no_secret_store"})
        self.assertEqual(plaid.calls, [])

    def test_the_token_goes_only_to_the_sink_and_every_answer_is_a_word(self):
        plaid, sink, seen = Plaid(), Sink(), []
        session, word = L.start(plaid, SECRETS.get, sink, "jim")
        self.assertIsNone(word)
        self.assertNotIn("link-made-up", repr(session))
        out = L.finish(plaid, SECRETS.get, sink, session)
        self.assertEqual(out, {"status": "linked"})
        self.assertEqual(sink.stored, {L.TOKEN: TOKEN})
        self.assertNotIn(TOKEN, json.dumps(out))
        self.assertEqual(
            L.run(Plaid(), SECRETS.get, Sink(), "jim", seen.append, sleep=lambda s: None)["status"], "linked"
        )
        self.assertEqual(seen, ["https://secure.example.com/hl/made-up"])

    def test_waits_until_jim_has_finished_and_gives_up_after_the_link_expires(self):
        clock = iter(range(0, 10000, 700))
        out = L.run(
            Plaid(finished=False),
            SECRETS.get,
            Sink(),
            "j",
            lambda url: None,
            sleep=lambda s: None,
            clock=lambda: next(clock),
        )
        self.assertEqual(out, {"status": "timed_out"})

    def test_a_link_nobody_has_opened_yet_is_waiting_not_an_error(self):
        class Unopened(Plaid):
            polls = 0

            def __call__(self, path, body):
                if path == "/link/token/get":
                    self.polls += 1
                    if self.polls < 3:  # no list at all, then an empty one, before the session shows up
                        self.calls.append(path)
                        return {} if self.polls == 1 else {"link_sessions": []}
                return super().__call__(path, body)

        out = L.run(Unopened(), SECRETS.get, Sink(), "j", lambda url: None, sleep=lambda s: None)
        self.assertEqual(out, {"status": "linked"})
        session, _ = L.start(Plaid(), SECRETS.get, Sink(), "j")
        self.assertEqual(
            L.finish(lambda path, body: {"link_sessions": "?"}, SECRETS.get, Sink(), session),
            {"status": "response_invalid"},
        )

    def test_a_failed_status_check_is_asked_again_and_a_failed_exchange_is_not(self):
        class Blips(Plaid):
            def __init__(self, fail):
                super().__init__()
                self.fail = list(fail)

            def __call__(self, path, body):
                if self.fail and path == self.fail[0][0]:
                    self.calls.append(path)
                    return self.fail.pop(0)[1]
                return super().__call__(path, body)

        def run(plaid):
            return L.run(plaid, SECRETS.get, Sink(), "j", lambda url: None, sleep=lambda s: None)

        get, swap = "/link/token/get", "/item/public_token/exchange"
        self.assertEqual(run(Blips([(get, "provider_unreachable"), (get, "provider_refused")])), {"status": "linked"})
        plaid = Blips([(swap, "provider_unreachable")])
        self.assertEqual(run(plaid), {"status": "provider_unreachable"})
        self.assertEqual(plaid.calls.count(swap), 1)
        clock = iter(range(0, 10000, 700))
        always = Blips([(get, "provider_refused")] * 9)
        out = L.run(always, SECRETS.get, Sink(), "j", lambda url: None, sleep=lambda s: None, clock=lambda: next(clock))
        self.assertEqual(out, {"status": "provider_refused"})

    def test_another_bank_or_a_second_item_is_never_exchanged(self):
        for plaid, word in ((Plaid(institution="ins_other"), "not_fidelity"), (Plaid(items=2), "one_item_only")):
            session, _ = L.start(plaid, SECRETS.get, Sink(), "jim")
            self.assertEqual(L.finish(plaid, SECRETS.get, Sink(), session), {"status": word})
            self.assertNotIn("/item/public_token/exchange", plaid.calls)

    def test_an_existing_token_or_a_failing_sink_leaves_nothing_behind(self):
        self.assertEqual(L.start(Plaid(), SECRETS.get, Sink(has=True), "j"), (None, "already_linked"))
        plaid = Plaid()
        session, _ = L.start(plaid, SECRETS.get, Sink(fail=True), "j")
        out = L.finish(plaid, SECRETS.get, Sink(fail=True), session)
        self.assertEqual(out, {"status": "store_failed"})
        self.assertEqual(plaid.calls[-1], "/item/remove")
        self.assertNotIn(TOKEN, json.dumps(out))

    def test_an_old_session_cannot_make_a_second_connection_once_a_token_is_kept(self):
        plaid, sink = Plaid(), Sink()
        session, _ = L.start(plaid, SECRETS.get, sink, "jim")
        sink._has = True  # a connection was made meanwhile (another session, or this one finished twice)
        self.assertEqual(L.finish(plaid, SECRETS.get, sink, session), {"status": "already_linked"})
        self.assertNotIn("/item/public_token/exchange", plaid.calls)
        self.assertEqual(sink.stored, {})
        self.assertNotIn("made-up", repr(session))  # neither the link nor its token shows in a repr

    def test_only_the_approved_names_are_ever_asked_for(self):
        self.assertEqual(
            F.APPROVED_REFERENCES,
            frozenset(("PLAID_CLIENT_ID", "PLAID_PRODUCTION_SECRET", "PLAID_FIDELITY_ACCESS_TOKEN")),
        )
        asked = []
        L.start(Plaid(), lambda n: asked.append(n) or "x", Sink(), "j")
        self.assertEqual(sorted(asked), ["PLAID_CLIENT_ID", "PLAID_PRODUCTION_SECRET"])


class Done:
    def __init__(self, code=0, out=b""):
        self.returncode, self.stdout = code, out


class StoreSink(unittest.TestCase):
    def sink(self, code=0, out=b"plaid_fidelity_access_token 0000 ok\n", listing="'lifeos/edge/PLAID_CLIENT_ID'\n"):
        self.calls = []

        def run(argv, **kw):
            self.calls.append((argv, kw))
            return Done(code, listing if "--list-names" in argv else out)

        return L.StoreCredentialSink(run=run, store="/s/store-credential", place="/s/place-credentials")

    def test_the_token_travels_on_standard_input_only(self):
        sink = self.sink()
        sink.put(L.TOKEN, TOKEN)
        argv, kw = self.calls[0]
        self.assertEqual(argv, ["/s/store-credential", "import", "plaid_fidelity_access_token"])
        self.assertEqual(kw["input"], TOKEN.encode())
        self.assertNotIn(
            TOKEN, repr((argv, {k: v for k, v in kw.items() if k != "input"}))
        )  # not an argument, not an environment
        self.assertNotIn("env", kw)

    def test_storing_that_fails_or_says_exists_raises_a_fixed_word_and_the_item_is_removed_again(self):
        for out in (b"plaid_fidelity_access_token exists\n", b"plaid_fidelity_access_token failed\n", b""):
            plaid, session = Plaid(), L.Session("https://x", "link-made-up")
            out_ = L.finish(plaid, SECRETS.get, self.sink(out=out), session)
            self.assertEqual(out_, {"status": "store_failed"})
            self.assertEqual(plaid.calls[-1], "/item/remove")
        with self.assertRaises(RuntimeError) as caught:
            self.sink(code=1).put(L.TOKEN, TOKEN)
        self.assertEqual(str(caught.exception), "store_failed")  # no value in the error text
        stuck = Plaid()
        failing = L.StoreCredentialSink(
            run=lambda argv, **kw: Done(0, "" if "--list-names" in argv else b""), store="/s/s", place="/s/p"
        )
        left = L.finish(
            lambda path, body: "provider_unreachable" if path == "/item/remove" else stuck(path, body),
            SECRETS.get,
            failing,
            L.Session("u", "l"),
        )
        self.assertEqual(left, {"status": "store_failed_item_left"})

    def test_has_reads_names_only_and_the_vault_listing_keeps_only_the_two_keys(self):
        self.assertFalse(self.sink().has(L.TOKEN))
        self.assertTrue(self.sink(listing="'lifeos/edge/PLAID_FIDELITY_ACCESS_TOKEN'\n").has(L.TOKEN))
        rows = [
            {"key": f"lifeos/edge/{n}", "value": f"v-{n}"}
            for n in ("PLAID_CLIENT_ID", "PLAID_PRODUCTION_SECRET", "OTHER")
        ]
        got = L.vault_values(lambda argv, **kw: Done(0, json.dumps(rows).encode()))
        self.assertEqual(
            got, {"PLAID_CLIENT_ID": "v-PLAID_CLIENT_ID", "PLAID_PRODUCTION_SECRET": "v-PLAID_PRODUCTION_SECRET"}
        )
        self.assertEqual(L.vault_values(lambda argv, **kw: Done(1, b"")), {})

    def test_the_command_prints_the_link_and_one_fixed_word_and_nothing_else(self):
        import io

        def runner(argv, **kw):
            if argv[0] == "sudo":
                rows = [
                    {"key": f"lifeos/edge/{n}", "value": "v"} for n in ("PLAID_CLIENT_ID", "PLAID_PRODUCTION_SECRET")
                ]
                return Done(0, json.dumps(rows).encode())
            return Done(0, "" if "--list-names" in argv else b"plaid_fidelity_access_token 1 ok")

        out = io.StringIO()
        self.assertEqual(L.main(runner, Plaid(), out, sleep=lambda s: None), 0)
        self.assertEqual(out.getvalue().split("\n")[1:], ["fidelity-link: linked", ""])
        self.assertNotIn(TOKEN, out.getvalue())


class Tool(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.path = os.path.join(self.dir.name, "fidelity.json")

    def state(self, fake, on=True):
        state = {}
        T.wire({"FIDELITY_READ": "on" if on else "", "FIDELITY_STATE": self.path, **SECRETS}, state)
        state["transport"], state["now"] = fake, lambda: __import__("datetime").datetime.fromisoformat(NOW)
        return state

    def test_off_by_default_touches_nothing(self):
        fake = Fake()
        for action in ("read", "sync", "accounts", "remove"):
            out = T.run("fidelity_read", {"action": action, "account": "account_1"}, self.state(fake, on=False))
            self.assertEqual(out, {"status": "unavailable", "reason": "disabled"})
        self.assertEqual(fake.calls, [])
        self.assertFalse(os.path.exists(self.path))

    def test_the_list_is_kept_and_a_removal_reaches_the_reader_at_once(self):
        fake, state = Fake(accounts=(A, B)), None
        state = self.state(fake)
        shown = T.run("fidelity_read", {"action": "sync"}, state)
        self.assertEqual([a["account"] for a in shown["accounts"]], ["account_1", "account_2"])
        self.assertNotIn(A, json.dumps(shown))  # a provider id is never shown
        out = T.run("fidelity_read", {}, state)
        self.assertEqual((out["status"], out["accounts"]), ("ok", 2))
        self.assertEqual(sorted({b["account"] for b in out["balances"]}), ["account_1", "account_2"])
        T.run("fidelity_read", {"action": "remove", "account": "account_2"}, state)
        self.assertEqual(
            sorted(state["reader"].held([F.AccountConsent(A, True)])), ["account_1"]
        )  # B's data is gone now
        fake.calls.clear()
        again = self.state(fake)  # a restart: the list comes back from the file, and the removal with it
        out = T.run("fidelity_read", {}, again)
        self.assertEqual([b["account"] for b in out["balances"]], ["account_1"])
        self.assertTrue(all(body["options"]["account_ids"] == [A] for _, body in fake.calls))
        self.assertEqual(oct(os.stat(self.path).st_mode)[-3:], "600")
        with open(self.path) as f:
            self.assertEqual(set(json.load(f)[0]), {"id", "alias", "granted", "revoked"})  # no amount is kept

    def test_a_removal_does_not_wait_for_a_read_in_flight_and_that_read_returns_nothing_of_the_account(self):
        import threading

        started, release = threading.Event(), threading.Event()

        class Slow(Fake):
            slow = False

            def __call__(self, path, body):
                if self.slow:
                    started.set()
                    release.wait(10)
                return super().__call__(path, body)

        fake = Slow(accounts=(A, B))
        state = self.state(fake)
        T.run("fidelity_read", {"action": "sync"}, state)
        fake.slow = True
        answers = []
        reading = threading.Thread(target=lambda: answers.append(T.run("fidelity_read", {}, state)))
        reading.start()
        self.assertTrue(started.wait(10))
        removing = threading.Thread(
            target=lambda: T.run("fidelity_read", {"action": "remove", "account": "account_2"}, state)
        )
        removing.start()
        removing.join(3)
        self.assertFalse(removing.is_alive())  # the removal finished while the read was still waiting on the provider
        release.set()
        reading.join(10)
        self.assertEqual(
            answers[0], {"status": "unavailable", "reason": "consent_changed"}
        )  # nothing of the read is used
        self.assertEqual(sorted(state["reader"].held([F.AccountConsent(A, True)])), [])

    def test_a_failed_write_is_an_error_but_the_account_stays_removed_in_memory(self):
        state = self.state(Fake(accounts=(A, B)))
        T.run("fidelity_read", {"action": "sync"}, state)
        T.run("fidelity_read", {}, state)
        os.chmod(self.dir.name, 0o500)
        self.addCleanup(os.chmod, self.dir.name, 0o700)
        if os.access(self.dir.name, os.W_OK):
            self.skipTest("this account can write anywhere")
        with self.assertRaises(T.FidelityToolError):
            T.run("fidelity_read", {"action": "remove", "account": "account_2"}, state)
        self.assertEqual(
            list(state["reader"].held([F.AccountConsent(A, True), F.AccountConsent(B, True)])), ["account_1"]
        )

    def test_a_removed_account_is_not_brought_back_by_a_later_sync(self):
        state = self.state(Fake(accounts=(A, B)))
        T.run("fidelity_read", {"action": "sync"}, state)
        T.run("fidelity_read", {"action": "remove", "account": "account_1"}, state)
        shown = T.run("fidelity_read", {"action": "sync"}, state)
        self.assertEqual([a["state"] for a in shown["accounts"]], ["removed", "agreed"])

    def test_a_list_older_than_the_one_applied_is_reloaded_and_never_withdraws_an_account(self):
        fake = Fake(accounts=(A, B))
        state = self.state(fake)
        T.run("fidelity_read", {"action": "sync"}, state)
        reader, real, raced = T._reader(state), T._reader(state).read, []

        def racing(consents, **kw):
            if not raced:  # a sync and a second read land between this read's load and its apply
                raced.append(1)
                state["list_version"] = kw["version"] + 1
                real(consents, now=NOW, version=state["list_version"])
            return real(consents, **kw)

        reader.read = racing
        out = T.run("fidelity_read", {}, state)
        self.assertEqual((out["status"], out["accounts"]), ("ok", 2))
        with self.assertRaises(F.StaleList):
            real([F.AccountConsent(A, True)], now=NOW, version=0)
        self.assertEqual(
            sorted(reader.held([F.AccountConsent(A, True), F.AccountConsent(B, True)])), ["account_1", "account_2"]
        )

    def test_the_alias_map_is_a_copy_taken_under_the_readers_lock(self):
        import threading

        state = self.state(Fake(accounts=(A, B)))
        T.run("fidelity_read", {"action": "sync"}, state)
        T.run("fidelity_read", {}, state)
        reader = state["reader"]
        got = reader.aliases()
        got.clear()
        self.assertEqual(len(reader.aliases()), 2)  # the copy is not the live dict
        done = []
        with reader._state:
            worker = threading.Thread(target=lambda: done.append(reader.aliases()))
            worker.start()
            worker.join(0.2)
            self.assertEqual(done, [])  # it waits for the lock
        worker.join(2)
        self.assertEqual(len(done[0]), 2)

    def test_a_read_answer_can_be_sent_and_keeps_amounts_exact(self):
        state = self.state(Fake())
        T.run("fidelity_read", {"action": "sync"}, state)
        out = json.loads(json.dumps(T.run("fidelity_read", {}, state)))  # the gateway sends it as JSON
        self.assertEqual(out["status"], "ok")
        self.assertEqual(out["balances"][0]["current"], "100")
        self.assertTrue(all(isinstance(t["amount"], str) for t in out["transactions"]))

    def test_money_in_an_investment_account_with_no_holdings_is_partial_not_ok(self):
        class NoHoldings(Fake):
            def __call__(self, path, body):
                answer = super().__call__(path, body)
                if path == "/investments/holdings/get":
                    answer.body["holdings"], answer.body["securities"] = [], []
                return answer

        state = self.state(NoHoldings())
        T.run("fidelity_read", {"action": "sync"}, state)
        out = T.run("fidelity_read", {}, state)
        self.assertEqual((out["status"], out["partial"], out["holdings"]), ("partial", ["holdings_empty"], []))

    def test_another_bank_or_a_bad_request_is_refused_in_fixed_words(self):
        with self.assertRaises(T.FidelityToolError) as caught:
            T.run("fidelity_read", {"action": "sync"}, self.state(Fake(institution="ins_other")))
        self.assertEqual(caught.exception.reason, "not_fidelity")
        for args in ({"action": "move_money"}, {"extra": 1}, {"action": "remove", "account": "account_9"}):
            with self.assertRaises(T.FidelityToolError):
                T.run("fidelity_read", args, self.state(Fake()))

    def test_only_the_two_chats_hold_the_grant_and_both_get_the_same_answer(self):
        grants = [g for g in gateway_ops.load()["grants"] if g["tool"] == "fidelity_read"]
        self.assertEqual(sorted(g["principal"] for g in grants), ["chatgpt-chat", "claude-chat"])
        self.assertTrue(all(g["actions"] == ["read"] and g["tenant"] == "personal" for g in grants))
        state = self.state(Fake())
        T.run("fidelity_read", {"action": "sync"}, state)
        first = T.run("fidelity_read", {"_client": "claude-chat"}, state)
        second = T.run("fidelity_read", {"_client": "chatgpt-chat"}, state)
        for part in (first, second):
            part.pop("transaction_counts")  # what is new differs between two reads of one reader; the answer does not
        self.assertEqual(first, second)


if __name__ == "__main__":
    unittest.main()
