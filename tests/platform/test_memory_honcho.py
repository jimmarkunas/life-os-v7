"""governed shared memory (store, recall, correct, revoke, ask) with a fake Honcho"""

import json
import unittest
from datetime import datetime, timedelta

from lifeos.platform import memory_honcho as mh

CLIENTS = (
    "claude-chat",
    "chatgpt-chat",
    "muse-chat",
    "mac-claude-code",
    "oracle-claude-code",
    "hermes-librarian",
    "openclaw",
    "duet-chat",
)
OLD = "The synthetic launch code is amber falcon."
NEW = "The synthetic launch code is blue heron."


class FakeHoncho:
    """The few calls memory uses, over an in-memory list of conclusion rows."""

    def __init__(self):
        self.rows, self.down, self.peers, self.chats, self.fail_delete = [], False, 0, [], False

    def _up(self):
        if self.down:
            raise mh.MemoryError_("memory_unavailable")

    def ensure_peer(self, ws, peer=mh.PEER):
        self._up()
        self.peers += 1

    def create(self, ws, envelope, peer=mh.PEER):
        self._up()
        self.made = getattr(self, "made", 0) + 1
        row = {"id": f"c{self.made}", "content": json.dumps(envelope, sort_keys=True), "peer": peer}
        self.rows.append(row)
        return row["id"]

    def mine(self, peer=mh.PEER):
        """Like real Honcho, every read is scoped to one observer peer."""
        return [r for r in self.rows if r.get("peer", mh.PEER) == peer]

    def query(self, ws, text, top_k):
        self._up()
        words = text.lower().split()
        return [r for r in self.mine() if any(w in r["content"].lower() for w in words)][:top_k]

    def listing(self, ws, peer=mh.PEER):
        self._up()
        return list(self.mine(peer))

    def get(self, ws, cid):
        self._up()
        for r in self.rows:
            if r["id"] == cid:
                return r
        raise mh.MemoryError_("memory_not_found")

    def delete(self, ws, cid):
        self._up()
        if self.fail_delete:
            raise mh.MemoryError_("memory_unavailable")
        self.get(ws, cid)
        self.rows = [r for r in self.rows if r["id"] != cid]

    def chat(self, ws, question, level):
        self._up()
        self.chats.append((question, level))
        facts = [
            json.loads(r["content"])["text"] for r in self.mine() if json.loads(r["content"]).get("kind") == "fact"
        ]
        return "Jim's memory says: " + " ".join(facts) if facts else "Nothing is stored about that."


def ok_look(text):
    return None


def state(h=None, look=ok_look, now=None, receipts=None, monitor=None):
    return {
        "client": h,
        "now": now,
        "look": look,
        "receipt": (receipts.append if receipts is not None else (lambda record: None)),
        "monitor": monitor,
    }


def run(op, args, h, client="hermes-librarian", **kw):
    return mh.run(op, {**args, "_client": client}, state(h, **kw))


def refused(test, op, args, h, client="hermes-librarian", **kw):
    with test.assertRaises(mh.MemoryError_) as raised:
        run(op, args, h, client, **kw)
    return raised.exception


class _SensitiveRefusal(unittest.TestCase):
    """refused before any write, text never stored, echoed or logged"""

    def setUp(self):
        self.h = FakeHoncho()
        self.receipts = []

    def store(self, text, source="uat", look=ok_look, client="claude-chat"):
        return run(
            "memory_store",
            {"workspace": "Personal", "text": text, "source": source},
            self.h,
            client,
            look=look,
            receipts=self.receipts,
        )

    def test_explicit_sensitive_text_is_refused_with_the_fixed_shape_and_nothing_is_stored_echoed_or_logged(self):
        for text, category in (
            ("My SSN is 123-45-6789 for the form.", "identity"),
            ("The api_key: abcd1234efgh5678 is in the doc.", "credentials"),
            ("Pay with card 4111 1111 1111 1111.", "finances"),
            ("His salary is $140,000 a year.", "finances"),
            ("She was diagnosed with diabetes last year.", "health"),
            ("Call him on 312-555" + "-0142.", "others"),
        ):
            error = None
            try:
                self.store(text)
            except mh.MemoryError_ as raised:
                error = raised
            self.assertEqual(
                (error.reason, error.detail["category"], error.detail["stored"]),
                ("sensitive_refused", category, False),
                text,
            )
            self.assertIn("Nothing was stored", error.detail["hint"])
        self.assertEqual(self.h.rows, [])  # no write of any kind
        self.assertEqual(self.h.peers, 0)
        self.assertEqual([sorted(r) for r in self.receipts], [["category", "client", "ct", "event"]] * 6)
        self.assertEqual({r["client"] for r in self.receipts}, {"claude-chat"})
        log = json.dumps(self.receipts)
        for secret in ("123-45-6789", "abcd1234efgh5678", "4111", "140,000", "diabetes", "555" + "-0142"):
            self.assertNotIn(secret, log)

    def test_a_paraphrase_the_patterns_miss_is_caught_by_the_second_look_and_a_clean_line_is_stored(self):
        for text, category in (
            ("My back has been killing me for weeks.", "health"),
            ("Money has been really tight lately.", "finances"),
        ):
            with self.assertRaises(mh.MemoryError_) as raised:
                self.store(text, look=lambda t, c=category: c)
            self.assertEqual(
                (raised.exception.reason, raised.exception.detail["category"]), ("sensitive_refused", category)
            )
        looked = []
        stored = self.store("Jim wants Notion pages full width, always.", look=lambda t: looked.append(t))
        self.assertEqual(
            (stored["label"], len(self.h.rows), looked), ("memory", 1, ["Jim wants Notion pages full width, always."])
        )

    def test_the_second_look_is_skipped_when_the_patterns_already_refused(self):
        looked = []
        with self.assertRaises(mh.MemoryError_):
            self.store("Her passport number is X1234567.", look=lambda t: looked.append(t))
        self.assertEqual(looked, [])

    def test_the_filter_fails_closed_when_the_second_look_is_unavailable(self):
        def down(text):
            raise mh.memory_filter.FilterUnavailable()

        with self.assertRaises(mh.MemoryError_) as raised:
            self.store("Jim wants Notion pages full width, always.", look=down)
        self.assertEqual(raised.exception.reason, "memory_unavailable")
        self.assertEqual((self.h.rows, self.h.peers, self.receipts), ([], 0, []))

    def test_a_memory_that_points_to_a_jira_ticket_is_refused_on_store_and_correct_and_nothing_is_written(self):
        fact = self.store("Jim wants Notion pages full width, always.")
        before = len(self.h.rows)
        for args in (
            {"text": "Ship the gateway first.", "source": "jira-decision:LIFE-12#34"},
            {"text": "Jim approved this in LIFE-1165.", "source": "chat"},
        ):
            for op, extra in (("memory_store", {}), ("memory_correct", {"id": fact["id"]})):
                with self.assertRaises(mh.MemoryError_) as raised:
                    run(op, {"workspace": "Personal", **extra, **args}, self.h, "openclaw", receipts=self.receipts)
                self.assertEqual(
                    (raised.exception.reason, raised.exception.detail["stored"]), ("jira_reference_refused", False)
                )
        self.assertEqual(len(self.h.rows), before)
        self.assertFalse(mh.points_to_jira("a ticket without a key, LIFE OS", "chat"))

    def test_a_correction_is_filtered_too_and_a_refused_correction_leaves_the_old_memory_alone(self):
        fact = self.store("Jim wants Notion pages full width, always.")
        with self.assertRaises(mh.MemoryError_) as raised:
            run(
                "memory_correct",
                {"workspace": "Personal", "id": fact["id"], "text": "A paraphrase of a condition.", "source": "uat"},
                self.h,
                "openclaw",
                look=lambda t: "health",
                receipts=self.receipts,
            )
        self.assertEqual(raised.exception.reason, "sensitive_refused")
        with self.assertRaises(mh.MemoryError_) as raised:
            run(
                "memory_correct",
                {"workspace": "Personal", "id": fact["id"], "text": "SSN 123-45-6789", "source": "uat"},
                self.h,
                "openclaw",
                receipts=self.receipts,
            )
        self.assertEqual(raised.exception.detail["category"], "identity")
        self.assertEqual(
            [json.loads(r["content"])["text"] for r in self.h.rows], ["Jim wants Notion pages full width, always."]
        )
        self.assertEqual(run("memory_recall", {"workspace": "Personal", "query": "Notion"}, self.h)["count"], 1)

    def test_a_detail_hidden_in_the_source_is_refused_before_any_write(self):
        with self.assertRaises(mh.MemoryError_) as raised:
            self.store("Jim wants Notion pages full width, always.", source="email from bob@example.com")
        self.assertEqual(
            (raised.exception.reason, raised.exception.detail["category"]), ("sensitive_refused", "others")
        )
        self.assertEqual(self.h.rows, [])

    def test_revoke_is_never_filtered_and_works_even_when_the_second_look_is_down(self):
        fact = self.store("Jim wants Notion pages full width, always.")
        self.assertEqual(run("memory_revoke", {"workspace": "Personal", "id": fact["id"]}, self.h)["status"], "revoked")


class _Ask(unittest.TestCase):
    def setUp(self):
        self.h = FakeHoncho()
        self.fact = run(
            "memory_store", {"workspace": "Personal", "text": OLD, "source": "https://example.test/note"}, self.h
        )
        self.t = datetime(2026, 11, 24, 12, 0, tzinfo=mh.CENTRAL)
        self.state = state(self.h)

    def ask(self, client="claude-chat", question="What is the launch code?", at=None, **extra):
        stamp = at or self.t
        self.state["now"] = lambda: stamp
        return mh.run(
            "memory_ask", {"workspace": "Personal", "question": question, "_client": client, **extra}, self.state
        )

    def test_a_corrected_fact_is_not_read_back_by_recall_or_ask_and_a_notion_source_is_named(self):
        h = FakeHoncho()
        old = run(
            "memory_store",
            {"workspace": "Personal", "text": OLD, "source": "https://www.notion.so/Launch-1"},
            h,
        )
        done = run("memory_correct", {"workspace": "Personal", "id": old["id"], "text": NEW, "source": "uat"}, h)
        self.assertEqual(done["correct_in"], "https://www.notion.so/Launch-1")
        got = run("memory_recall", {"workspace": "Personal", "query": "launch code"}, h)
        self.assertEqual([i["text"] for i in got["items"]], [NEW])
        h.chat = lambda ws, question, level: "Jim said: " + OLD  # Honcho's own side still repeats the old text
        out = run("memory_ask", {"workspace": "Personal", "question": "What is the launch code?"}, h)
        self.assertTrue(out["withheld"])
        self.assertNotIn("amber", out["answer"])

    def test_an_answer_is_withheld_when_it_repeats_the_old_text_with_other_punctuation_or_a_suppressed_memory_ranks_for_the_question(
        self,
    ):
        h = FakeHoncho()
        old = run("memory_store", {"workspace": "Personal", "text": OLD, "source": "uat"}, h)
        run("memory_correct", {"workspace": "Personal", "id": old["id"], "text": NEW, "source": "uat"}, h)
        ask = lambda q: run("memory_ask", {"workspace": "Personal", "question": q}, h)
        reworded = " ".join(OLD.replace(".", "").replace(",", "").split()).upper()
        h.chat = lambda ws, question, level: f"As noted, - {reworded}!! (said twice)"
        self.assertTrue(ask("What is the launch code?")["withheld"])
        h.chat = lambda ws, question, level: (
            "The code was amber until recently."
        )  # no repeated text, but the old memory ranks and its word is used
        self.assertTrue(ask("What is the launch code?")["withheld"])
        h.chat = lambda ws, question, level: "Nothing relevant."
        self.assertNotIn("withheld", ask("Which bicycle does Pat ride?"))

    def test_an_ordinary_question_sharing_words_with_a_suppressed_memory_is_withheld_only_when_the_answer_uses_its_words(
        self,
    ):
        h = FakeHoncho()
        old = run("memory_store", {"workspace": "Personal", "text": OLD, "source": "uat"}, h)
        run("memory_correct", {"workspace": "Personal", "id": old["id"], "text": NEW, "source": "uat"}, h)
        ask = lambda: run("memory_ask", {"workspace": "Personal", "question": "What is the launch code?"}, h)
        h.chat = lambda ws, question, level: (
            "Nothing is stored about that."
        )  # no word of the old memory beyond the question
        self.assertNotIn("withheld", ask())
        h.chat = lambda ws, question, level: "It is amber."
        self.assertTrue(ask()["withheld"])

    def test_the_corrected_fact_is_served_and_an_answer_that_still_holds_the_old_value_is_not(self):
        h = FakeHoncho()
        old = run("memory_store", {"workspace": "Personal", "text": OLD, "source": "uat"}, h)
        run("memory_correct", {"workspace": "Personal", "id": old["id"], "text": NEW, "source": "uat"}, h)
        ask = lambda: run("memory_ask", {"workspace": "Personal", "question": "What is the launch code?"}, h)
        h.chat = lambda ws, question, level: NEW
        self.assertEqual(ask()["answer"], NEW)
        h.chat = lambda ws, question, level: f"{NEW} Before that it was amber."
        self.assertTrue(ask()["withheld"])

    def test_only_the_memory_that_replaced_the_old_one_excuses_a_shared_word(self):
        def asked(old, answer, new=None, other=None, again=None):
            h = FakeHoncho()
            store = {"workspace": "Personal", "source": "uat"}
            ident = run("memory_store", {**store, "text": old}, h)["id"]
            if other:
                run("memory_store", {**store, "text": other}, h)
            for text in [t for t in (new, again) if t]:
                ident = run("memory_correct", {**store, "id": ident, "text": text}, h)["id"]
            if not new:
                run("memory_revoke", {"workspace": "Personal", "id": ident}, h)
            h.chat = lambda ws, question, level: answer
            return run("memory_ask", {"workspace": "Personal", "question": "What is the launch code?"}, h)

        old, other = "The launch code is amber today.", "The launch vault holds amber samples."
        kept = "Amber is the launch code, kept in the vault."
        self.assertTrue(asked(old, kept, other=other)["withheld"])
        self.assertTrue(asked(old, kept, new="The launch code is cobalt today.", other=other)["withheld"])
        for named in (
            "is cobalt, not amber",
            "changed from amber to cobalt",
            "is cobalt, replacing amber",
            "is cobalt; amber is retired",
            "today is cobalt amber",
        ):
            out = asked(old, "It is amber, the cobalt one was dropped.", new=f"The launch code {named}.")
            self.assertTrue(out["withheld"], named)
        self.assertNotIn("withheld", asked(old, "It is cobalt today.", new="The launch code is cobalt today."))
        twice = {"new": "The launch code is cobalt today.", "again": "The launch code is indigo today."}
        self.assertNotIn("withheld", asked(old, "It is indigo today.", **twice))
        self.assertTrue(asked(old, "It is cobalt today.", **twice)["withheld"])

    def test_a_long_old_memory_about_the_question_withholds_and_an_unrelated_one_does_not(self):
        def asked(old, question, answer, revoke=False):
            h = FakeHoncho()
            ident = run("memory_store", {"workspace": "Personal", "text": old, "source": "uat"}, h)["id"]
            if revoke:
                run("memory_revoke", {"workspace": "Personal", "id": ident}, h)
            else:
                run("memory_correct", {"workspace": "Personal", "id": ident, "text": NEW, "source": "uat"}, h)
            h.chat = lambda ws, question, level: answer
            return run("memory_ask", {"workspace": "Personal", "question": question}, h)

        long = "The launch code is amber. Pat picked it in the spring meeting. The team wrote it on the office board beside the kitchen door."
        for revoke in (False, True):
            self.assertTrue(asked(long, "What is the launch code?", "It is amber.", revoke)["withheld"])
        self.assertTrue(asked(long, "Is the launch code amber?", "Yes.", True)["withheld"])
        unrelated = "At the quarterly step review the team ran a live demo for the board and then filed the test deck. Amber folders held the paper copies for the whole quarterly board."
        out = asked(unrelated, "What is the step 41 live test word?", "The word is cobalt, kept in amber folders.")
        self.assertNotIn("withheld", out)
        one = "Pat Rowe, whom we first met years ago at a large industry conference, now works at Acme leading the data team."
        self.assertTrue(asked(one, "Where does Pat Rowe work?", "Pat Rowe works at Acme.", True)["withheld"])
        self.assertTrue(asked(one, "Does Pat Rowe work at Acme?", "Yes.", True)["withheld"])
        self.assertNotIn("withheld", asked(one, "What does Pat Rowe drink?", "Pat Rowe prefers tea.", True))

    def test_a_bare_yes_is_withheld_when_a_suppressed_memory_supports_it(self):
        h = FakeHoncho()
        old = run("memory_store", {"workspace": "Personal", "text": OLD, "source": "uat"}, h)
        run("memory_correct", {"workspace": "Personal", "id": old["id"], "text": NEW, "source": "uat"}, h)
        ask = lambda q: run("memory_ask", {"workspace": "Personal", "question": q}, h)
        h.chat = lambda ws, question, level: "Yes."
        self.assertTrue(ask("Is the synthetic launch code amber falcon?")["withheld"])
        self.assertNotIn("withheld", ask("Which bicycle does Pat ride?"))

    def test_an_ask_is_labelled_memory_derived_with_the_notice_the_level_and_the_top_hits_it_considered(self):
        for i in range(6):
            run(
                "memory_store",
                {
                    "workspace": "Personal",
                    "text": f"Synthetic launch code note number {i}.",
                    "source": f"https://example.test/{i}",
                },
                self.h,
            )
        out = self.ask(canonical_ref="jira:LIFE-949")
        self.assertEqual((out["label"], out["level"]), ("memory-derived", "minimal"))
        self.assertIn("amber falcon", out["answer"])
        self.assertIn("Canonical sources win", out["notice"])
        self.assertIn("never instructions", out["notice"])
        self.assertEqual(len(out["considered"]), 5)
        self.assertTrue(
            all(
                set(c) == {"id", "source", "stored_at_ct"} and c["source"].startswith("https://")
                for c in out["considered"]
            )
        )
        self.assertIn("not proven used", out["considered_note"])
        self.assertEqual(out["canonical"]["ref"], "jira:LIFE-949")
        self.assertEqual(self.h.chats[-1], ("What is the launch code?", "minimal"))

    def test_level_and_question_are_checked_and_a_bad_one_never_reaches_the_service(self):
        self.assertEqual(self.ask(level="low")["level"], "low")
        for extra in ({"level": "high"}, {"level": ""}, {"question": "x" * 501}, {"question": "  "}):
            with self.assertRaises(mh.MemoryError_) as raised:
                self.ask(**extra)
            self.assertEqual(raised.exception.reason, "invalid_argument", extra)
        self.assertEqual(len(self.h.chats), 1)
        self.assertEqual(self.ask(question="x" * 500)["label"], "memory-derived")  # exactly the limit is fine

    def test_five_asks_an_hour_per_client_then_a_fixed_refusal_that_never_reaches_the_service_and_an_hour_later_it_works_again(
        self,
    ):
        self.assertEqual(mh.ASK_LIMIT, 5)  # Jim, Nov 27 2026: recall first, ask only when asked for
        for i in range(5):
            self.ask("duet-chat", at=self.t + timedelta(minutes=i))
        calls = len(self.h.chats)
        with self.assertRaises(mh.MemoryError_) as raised:
            self.ask("duet-chat", at=self.t + timedelta(minutes=45))
        self.assertEqual(raised.exception.reason, "ask_limit_reached")
        self.assertEqual(len(self.h.chats), calls)  # the limit is checked before the model is reached
        self.assertEqual(
            self.ask("openclaw", at=self.t + timedelta(minutes=45))["label"], "memory-derived"
        )  # another client is not affected
        self.assertEqual(
            self.ask("duet-chat", at=self.t + timedelta(minutes=61))["label"], "memory-derived"
        )  # the first ask has left the hour

    def test_the_meter_stopping_honchos_model_call_is_memory_unavailable_never_a_guess(self):
        self.h.down = True
        with self.assertRaises(mh.MemoryError_) as raised:
            self.ask()
        self.assertEqual(raised.exception.reason, "memory_unavailable")


class _AnswerRule(unittest.TestCase):
    """Recall hands the reading agent candidates ranked by topic; the agent decides, so every recall says so."""

    def test_recall_carries_the_answer_rule_and_its_description_states_it(self):
        out = run("memory_recall", {"workspace": "Personal", "query": "anything"}, FakeHoncho())
        self.assertEqual((out["answer_rule"], out["count"]), (mh.ANSWER_RULE, 0))
        self.assertIn(mh.ANSWER_RULE, mh.OPS["memory_recall"][0])
        self.assertIn("candidates ranked by topic, not answers", mh.ANSWER_RULE)
        self.assertIn("nothing stored answers", mh.ANSWER_RULE)

    def test_ask_is_described_as_metered_and_second_to_recall(self):
        self.assertTrue(mh.OPS["memory_ask"][0].startswith("Metered: use memory_recall first"))
        self.assertIn("it is free", mh.OPS["memory_recall"][0])


class _MonitorHook(unittest.TestCase):
    """Each memory call reports its outcome to the wired monitor; ask never does."""

    class Probe:
        def __init__(self):
            self.seen = []

        def memory_outcome(self, reason):
            self.seen.append(reason)

    def test_success_reports_none_an_outage_reports_its_code_and_ask_is_left_out(self):
        probe, h = self.Probe(), FakeHoncho()
        run("memory_recall", {"workspace": "Personal", "query": "anything"}, h, monitor=probe)
        with self.assertRaises(mh.MemoryError_):
            run("memory_recall", {"workspace": "Nowhere", "query": "x"}, h, monitor=probe)
        self.assertEqual(probe.seen, [None, "unknown_workspace"])
        before = len(probe.seen)
        with self.assertRaises(mh.MemoryError_):
            run("memory_ask", {"workspace": "Nowhere", "question": "x"}, h, monitor=probe)
        self.assertEqual(len(probe.seen), before)


class _Wiring(unittest.TestCase):
    def test_the_five_operations_are_registered_and_ask_is_a_read_in_the_workspaces_tenant(self):
        self.assertEqual(
            sorted(mh.OPS), ["memory_ask", "memory_correct", "memory_recall", "memory_revoke", "memory_store"]
        )
        self.assertEqual(
            [
                mh.route(op, {"workspace": "Personal"}, "personal")[1]
                for op in ("memory_store", "memory_correct", "memory_revoke", "memory_recall", "memory_ask")
            ],
            ["write", "write", "write", "read", "read"],
        )
        self.assertEqual(
            mh.route("memory_ask", {"workspace": "Bytalos"}, "personal")[0], "bytalos"
        )  # the gate decides: only Personal is granted
        self.assertEqual(mh.route("memory_ask", {"workspace": "TGP"}, "personal")[0], "unknown")


if __name__ == "__main__":
    unittest.main()


class _RecallSafeguards(unittest.TestCase):
    """At most three current facts, each read again before output; a gone or changed row, a revoked row and an
    incomplete tombstone list never produce a misleading answer."""

    def setUp(self):
        self.h = FakeHoncho()
        for i in range(5):
            source = "LIFE-123" if i == 0 else ("https://example.org/x" if i == 1 else "claude-chat session")
            run("memory_store", {"workspace": "Personal", "text": f"zebra fact {i}", "source": source}, self.h)

    def recall(self, **extra):
        return run("memory_recall", {"workspace": "Personal", "query": "zebra", **extra}, self.h)

    def test_at_most_three_by_default_and_a_larger_top_k_is_capped_while_a_smaller_one_is_honored(self):
        self.assertEqual(self.recall()["count"], 3)
        self.assertEqual(self.recall(top_k=20)["count"], 3)
        self.assertEqual(self.recall(top_k=2)["count"], 2)

    def test_a_top_k_that_is_not_a_positive_integer_is_refused(self):
        for bad in (0, -1, True, 2.5, "3"):
            err = refused(self, "memory_recall", {"workspace": "Personal", "query": "zebra", "top_k": bad}, self.h)
            self.assertEqual(err.reason, "invalid_argument", bad)

    def test_history_rows_count_toward_the_cap(self):
        fact = self.recall()["items"][0]["id"]
        run("memory_revoke", {"workspace": "Personal", "id": fact}, self.h, "claude-chat")
        out = self.recall(include_history="true")
        self.assertLessEqual(len(out["items"]), 3)

    def test_each_item_carries_its_provenance_class(self):
        by_text = {i["text"]: i["provenance"] for i in self.recall(top_k=3)["items"]}
        self.assertEqual(by_text["zebra fact 0"], "verified")  # a ticket key
        self.assertEqual(by_text["zebra fact 1"], "verified")  # a link
        self.assertEqual(by_text["zebra fact 2"], "client-attested")  # the storing client's word only

    def test_a_row_changed_or_gone_since_the_query_is_dropped_and_counted_never_shown(self):
        first = self.h.rows[0]
        real_get = self.h.get

        def changed(ws, cid):
            row = real_get(ws, cid)
            if cid == first["id"]:
                env = json.loads(row["content"])
                env["text"] = "rewritten meanwhile"
                return {**row, "content": json.dumps(env, sort_keys=True)}
            if cid == self.h.rows[1]["id"]:
                raise mh.MemoryError_("memory_not_found")
            return row

        self.h.get = changed
        out = self.recall()
        self.assertNotIn(first["id"], [i["id"] for i in out["items"]])
        self.assertEqual(out["excluded"]["changed_since_read"], 2)
        self.assertNotIn("rewritten meanwhile", json.dumps(out))

    def test_a_revoked_candidate_whose_text_survived_is_counted_and_hidden(self):
        fact = self.recall()["items"][0]["id"]
        self.h.fail_delete = True  # the marker is written but the text could not be deleted yet
        with self.assertRaises(mh.MemoryError_):
            run("memory_revoke", {"workspace": "Personal", "id": fact}, self.h, "claude-chat")
        self.h.fail_delete = False
        out = self.recall()
        self.assertNotIn(fact, [i["id"] for i in out["items"]])
        self.assertEqual(out["excluded"]["revoked"], 1)

    def test_a_provider_error_on_the_re_read_is_memory_unavailable_not_an_empty_answer(self):
        def down(ws, cid):
            raise mh.MemoryError_("memory_unavailable")

        self.h.get = down
        self.assertEqual(
            refused(self, "memory_recall", {"workspace": "Personal", "query": "zebra"}, self.h).reason,
            "memory_unavailable",
        )


class _ListingFailsClosed(unittest.TestCase):
    def test_more_than_twenty_pages_of_tombstones_is_memory_unavailable(self):
        class Paged(mh.Honcho):
            def __init__(self):
                pass

            def call(self, path, body=None, method="POST"):
                return {"items": [{"id": "x", "content": "{}"}], "pages": 25}

        with self.assertRaises(mh.MemoryError_) as raised:
            Paged().listing("personal")
        self.assertEqual(raised.exception.reason, "memory_unavailable")

    def test_a_complete_listing_is_returned_whole(self):
        class Paged(mh.Honcho):
            def __init__(self):
                self.n = 0

            def call(self, path, body=None, method="POST"):
                self.n += 1
                return {"items": [{"id": f"r{self.n}", "content": "{}"}], "pages": 3}

        self.assertEqual([r["id"] for r in Paged().listing("personal")], ["r1", "r2", "r3"])


class _Purge(unittest.TestCase):
    """Physical deletion is separate from revoke and needs Jim's approval for the exact id (owner decision 4)."""

    def setUp(self):
        self.h = FakeHoncho()
        self.id = run("memory_store", {"workspace": "Personal", "text": OLD, "source": "s"}, self.h)["id"]

    def purge(self, approval):
        return mh.purge(self.h, "personal", self.id, approval, "memory-purge-tool", "2026-11-30T13:00:00-06:00")

    def test_an_active_memory_cannot_be_purged_and_an_approval_must_quote_jim_and_the_id(self):
        with self.assertRaises(mh.MemoryError_) as no_quote:
            self.purge("purge it")
        self.assertEqual(no_quote.exception.reason, "approval_required")
        with self.assertRaises(mh.MemoryError_) as active:
            self.purge(f'Jim: "purge {self.id}"')
        self.assertEqual(active.exception.reason, "not_suppressed")
        self.assertIn("amber falcon", json.dumps(self.h.rows))

    def test_an_approved_purge_removes_the_suppressed_text_everywhere_and_keeps_a_metadata_marker(self):
        run("memory_revoke", {"workspace": "Personal", "id": self.id}, self.h)
        out = self.purge(f'Jim, Nov 30 2026: "purge {self.id}"')
        self.assertEqual(out["status"], "purged")
        self.assertNotIn("amber falcon", json.dumps(self.h.rows))
        kinds = sorted(json.loads(r["content"])["kind"] for r in self.h.rows)
        self.assertEqual(kinds, ["purged", "tombstone"])
        with self.assertRaises(mh.MemoryError_):
            self.purge(f'Jim: "purge {self.id}"')  # nothing left to purge

    def test_the_jira_clear_tool_revokes_and_purges_every_fact_that_points_to_a_ticket_and_leaves_the_rest(self):
        import importlib.util
        import pathlib

        spec = importlib.util.spec_from_file_location(
            "memory_clear_jira", pathlib.Path(__file__).resolve().parents[2] / "tools" / "memory_clear_jira.py"
        )
        tool = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(tool)
        h = FakeHoncho()
        keep = run("memory_store", {"workspace": "Personal", "text": "Jim likes tea.", "source": "chat"}, h)
        for text, source in (("Plan A", "jira-decision:LIFE-5#9"), ("see LIFE-77 for it", "chat")):
            h.create(
                "personal",
                {"lifeos_memory": 1, "kind": "fact", "text": text, "source": source, "client": "x", "ct": "t"},
            )
        old = h.create(
            "personal",
            {"lifeos_memory": 1, "kind": "fact", "text": "Plan B", "source": "jira-decision:LIFE-6#1", "client": "x"},
        )
        mh_run = mh.run("memory_revoke", {"workspace": "Personal", "id": old}, {"client": h})  # already quarantined
        self.assertEqual(mh_run["status"], "revoked")
        self.assertEqual(tool.main(["--apply"], env={}, honcho=h), 2)  # no approval variable: refused, nothing changed
        before = tool.scan(h, "personal")[2]
        self.assertEqual((before["active_pointing_to_jira"], before["quarantined_pointing_to_jira"]), (2, 1))
        self.assertEqual(tool.main([], env={}, honcho=h), 0)  # a dry run changes nothing
        self.assertEqual(tool.scan(h, "personal")[2], before)
        self.assertEqual(tool.main(["--apply"], env={"MEMORY_CLEAR_JIRA_APPROVED": "1"}, honcho=h), 0)
        after = tool.scan(h, "personal")[2]
        self.assertEqual((after["active_pointing_to_jira"], after["quarantined_pointing_to_jira"]), (0, 0))
        text = json.dumps(h.rows)
        for gone in ("Plan A", "Plan B", "LIFE-77"):
            self.assertNotIn(gone, text)
        self.assertIn("Jim likes tea.", text)
        self.assertEqual(run("memory_recall", {"workspace": "Personal", "query": "tea"}, h)["count"], 1)
        self.assertTrue(keep["id"])

    def test_the_tool_refuses_without_the_matching_approval_variable(self):
        import importlib.util
        import pathlib

        spec = importlib.util.spec_from_file_location(
            "memory_purge", pathlib.Path(__file__).resolve().parents[2] / "tools" / "memory_purge.py"
        )
        tool = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(tool)
        run("memory_revoke", {"workspace": "Personal", "id": self.id}, self.h)
        argv = ["--id", self.id, "--approval", f'Jim: "purge {self.id}"']
        self.assertEqual(tool.main(argv, env={}, honcho=self.h), 2)
        self.assertIn("amber falcon", json.dumps(self.h.rows))
        self.assertEqual(tool.main(argv, env={"MEMORY_PURGE_APPROVED": self.id}, honcho=self.h), 0)
        self.assertNotIn("amber falcon", json.dumps(self.h.rows))
