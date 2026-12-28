"""(synthetic) Step 43: a finished ticket or task ends its Followup row; engineering rows close; made-up rows only."""

from contextlib import contextmanager
from datetime import timedelta
import json
import unittest
from unittest import mock

from lifeos.inbox import followup, followup_stage as S
from lifeos.inbox.ledger import digest
from lifeos.platform import followup_fetchers as F, followup_threads
from tests.inbox.test_followup_stage import ACCOUNT, BASE, T0, Rig
from tests.platform.test_followup_fetchers import FakeTodoist, N, env, fake_jira, run

OUTCOME = "Dana Lee: the signed lease"
JFM = f"{BASE}/browse/JFM-1"
JFM2, LIFE, MEETING = f"{BASE}/browse/JFM-2", f"{BASE}/browse/LIFE-5", "https://notes.example.test/d/meeting-1"


def seed(rig, link=JFM, outcome=OUTCOME, source="jira", links=None):
    row = {
        "identity_key": outcome,
        "outcome": outcome,
        "klass": "waiting",
        "owner": "external",
        "state": "waiting",
        "checkpoint_at": "",
        "checkpoint_basis": "",
        "confidence": "medium",
        "source_refs": links or [link],
        "evidence_fp": digest(json.dumps(links or [link])),
    }
    rig.store.accept("personal", ACCOUNT, source, [row], "", T0 - timedelta(days=1), complete=False)


def ticket(key="JFM-1", updated="2026-11-16T19:00:00+00:00", status=None, summary=f"Waiting on {OUTCOME}"):
    fields = {"summary": summary, "updated": updated}
    return {"key": key, "fields": {**fields, **({"ended": True} if status == "ended" else {})}}


def rig(status=None, rows=None, sources=("gmail", "jira")):
    made = Rig(sources_=sources, rows=rows or {"gmail": [], "jira": [], "todoist": []}, classify=followup.classify)
    made.wiring = S.Wiring(**{**made.wiring.__dict__, "status": status or {}})
    return made


def resolutions(made):
    return [t["resolution"] for t in made.store.threads("personal", ACCOUNT)]


class Finished(unittest.TestCase):
    def test_a_the_jira_read_asks_for_status_and_a_done_or_cancelled_ticket_ends_its_outcome(self):
        issue = {
            "key": "JFM-1",
            "fields": {"summary": "x", "updated": "2026-11-16T19:00:00+00:00", "status": {"name": "Cancelled"}},
        }
        client = fake_jira([{"issues": [issue], "isLast": True}])
        (got,) = run("jira", client)
        self.assertIn("status,resolution", client.calls[0][1][1]["fields"])
        self.assertTrue(got["fields"]["ended"])
        self.assertTrue(F.jira_ended({"status": {"name": "In Review", "statusCategory": {"key": "done"}}}))
        self.assertFalse(F.jira_ended({"status": {"name": "In Progress", "statusCategory": {"key": "indeterminate"}}}))
        made = rig()
        seed(made)
        made.rows["jira"] = [ticket(status="ended")]
        counts = made.run()
        self.assertEqual((counts["closed"], resolutions(made)), (1, ["closed"]))

    def test_b_one_status_call_closes_a_finished_ticket_and_an_unreadable_one_stays_open_and_is_counted(self):
        asked = []

        def status(answer):
            def check(credential_ref, keys):
                asked.append(list(keys))
                if isinstance(answer, Exception):
                    raise answer
                return answer

            return {"jira": check}

        for answer, closed, unread, left in (
            ({"JFM-1": "done"}, 1, 0, "closed"),
            ({"JFM-1": "open"}, 0, 0, "open"),
            ({}, 0, 1, "open"),
            (OSError("down"), 0, 1, "open"),
        ):
            made = rig(status(answer))
            seed(made)
            counts = made.run()
            self.assertEqual(
                (counts["closed_status"], counts["not_readable"], resolutions(made)), (closed, unread, [left])
            )
        self.assertEqual(asked[0], ["JFM-1"])  # one call, for the open rows' tickets
        client = fake_jira([{"issues": [{"key": "JFM-1", "fields": {"status": {"name": "Done"}}}]}])
        checks = F.build_status(env(), factories={"jira": lambda *a: client})
        self.assertEqual(checks["jira"](N("jira"), ["JFM-1", "JFM-2", "LIFE-9"]), {"JFM-1": "done"})
        self.assertEqual(len(client.calls), 1)
        self.assertIn("key in (JFM-1, JFM-2, LIFE-9)", client.calls[0][1][1]["jql"])

    def test_c_a_stored_engineering_row_is_closed_and_never_read(self):
        made = rig()
        seed(made, link=f"{BASE}/browse/LIFE-5", outcome="the LIFE OS release notes")
        counts = made.run()
        self.assertEqual((counts["closed_engineering"], resolutions(made)), (1, ["closed"]))
        for link in (f"{BASE}/browse/LIFE-5", f"{BASE}/browse/JFM-2", "https://example.test/mail/1"):
            self.assertEqual(followup_threads.link_ok(link), followup.link_ok(link), link)
        payload = {
            "workspace": "personal",
            "account": "acct",
            "generated_at": "2026-12-28T15:00:00+00:00",
            "state": "PASS",
        }
        rows = [
            ("acct", "a" * 64, "waiting", "external", "waiting", "open", json.dumps([JFM]), "", None),
            ("acct", "b" * 64, "owed", "jim", "needs_action", "open", json.dumps([f"{BASE}/browse/LIFE-5"]), "", None),
            ("acct", "c" * 64, "owed", "jim", "needs_action", "open", json.dumps([LIFE, MEETING]), "", None),
        ]
        answers = iter(([("personal|acct", json.dumps(payload), payload["generated_at"], "PASS")], rows))

        class Cursor:
            def execute(self, *a):
                pass

            def fetchall(self):
                return next(answers)

        @contextmanager
        def connect(_settings):
            yield mock.Mock(cursor=Cursor)

        with mock.patch.object(followup_threads.db, "connect", connect):
            _, grouped = followup_threads._read_personal()
        self.assertEqual([t["thread_id"] for t in grouped["acct"]], ["a" * 64, "c" * 64])  # a meeting link keeps it

    def test_d_a_task_gone_from_the_complete_open_list_ends_its_row(self):
        checks = F.build_status(env(), factories={"todoist": lambda *a: FakeTodoist([{"id": "11"}])})
        self.assertEqual(checks["todoist"](N("todoist"), ["11", "12"]), {"11": "open", "12": "done"})
        full = F.build_status(
            env(), factories={"todoist": lambda *a: FakeTodoist([{"id": str(n)} for n in range(501)])}
        )
        with self.assertRaises(F.FetchError):
            full["todoist"](N("todoist"), ["12"])  # a list that may be cut proves nothing
        made = rig({"todoist": lambda ref, keys: {k: "done" for k in keys}}, sources=("gmail", "todoist"))
        seed(made, link="https://app.todoist.com/app/task/12", outcome="the deck to Robin Hale", source="todoist")
        counts = made.run()
        self.assertEqual((counts["closed_status"], resolutions(made)), (1, ["closed"]))

    def twice(self, made):
        """Two runs in a row on the same store, the second with nothing new to read -> the counts of both."""
        first = made.run()
        made.rows["jira"] = []
        made.wiring = S.Wiring(**{**made.wiring.__dict__, "captures": lambda w, a: []})
        return first, made.run(at=T0 + timedelta(hours=1))

    def links(self, made):
        return [t["source_refs"] for t in made.store.threads("personal", ACCOUNT)]

    def test_f_a_row_stays_open_and_keeps_its_links_until_every_link_is_done(self):
        many = [f"{BASE}/browse/JFM-{n}" for n in range(1, 6)]
        for links, answer, left, unread in (
            ([JFM, JFM2], {"JFM-1": "done", "JFM-2": "open"}, "open", 0),
            ([JFM, JFM2], {"JFM-1": "done"}, "open", 1),  # JFM-2 cannot be read: counted, the row stays
            ([JFM, MEETING], {"JFM-1": "done"}, "open", 0),  # the meeting is not read again: its link still counts
            ([JFM, JFM2], {"JFM-1": "done", "JFM-2": "done"}, "closed", 0),
            (many, dict.fromkeys(("JFM-1", "JFM-2", "JFM-3", "JFM-4", "JFM-5"), "done"), "closed", 0),
        ):
            made = rig({"jira": lambda ref, keys, answer=answer: answer})
            seed(made, links=links)
            first, second = self.twice(made)
            self.assertEqual((resolutions(made), first["not_readable"]), ([left], unread), links)
            self.assertEqual((first["closed_status"], second["closed"]), (int(left == "closed"), 0), links)
            self.assertEqual(self.links(made), [sorted(links)])

    def test_g_new_evidence_with_the_same_words_keeps_the_outcome_open(self):
        meeting = {
            **followup.classify({"source": "jira", "title": f"Waiting on {OUTCOME}", "link": JFM, "observed_at": ""}),
            "workspace": "personal",
            "link": MEETING,
            "observed_at": "2026-11-16T18:00:00+00:00",
        }
        ended, new = ticket(status="ended"), ticket("JFM-2")
        for stored, tickets, steps, left in (
            ([JFM], [new], [], "open"),  # the stored ticket is done, a new one is open
            ([JFM], [], [meeting], "open"),
            ([JFM], [ended], [meeting], "open"),
            ([MEETING], [ended], [], "open"),
            (None, [ended, new], [], "open"),  # nothing stored: the open ticket is saved
            ([JFM], [ended], [], "closed"),
        ):
            made = rig({"jira": lambda ref, keys: {k: "done" if k == "JFM-1" else "open" for k in keys}})
            made.wiring = S.Wiring(**{**made.wiring.__dict__, "captures": lambda w, a, steps=steps: steps})
            if stored:
                seed(made, links=stored)
            made.rows["jira"] = tickets
            self.twice(made)
            self.assertEqual(resolutions(made), [left], (stored, tickets, steps))

    def test_h_only_a_row_whose_every_link_is_an_engineering_ticket_closes(self):
        for links, closed, left in (([LIFE, MEETING], 0, "open"), ([LIFE, f"{BASE}/browse/LIFE-6"], 1, "closed")):
            made = rig()
            seed(made, links=links, outcome="the release notes")
            first, second = self.twice(made)
            self.assertEqual((first["closed_engineering"], second["closed"], resolutions(made)), (closed, 0, [left]))

    def test_j_of_six_links_the_open_one_is_kept(self):
        for last in (f"{BASE}/browse/JFM-6", f"{BASE}/mail/z"):
            made = rig({"jira": lambda ref, keys: {k: "open" if k == "JFM-6" else "done" for k in keys}})
            seed(made, links=[f"{BASE}/browse/JFM-{n}" for n in range(1, 6)])
            step = {"kind": "waiting_on", "outcome_key": OUTCOME, "owner": "external", "workspace": "personal"}
            step |= {"title": OUTCOME, "link": last, "observed_at": "2026-11-16T18:00:00+00:00"}
            made.wiring = S.Wiring(**{**made.wiring.__dict__, "captures": lambda w, a, step=step: [step]})
            self.twice(made)
            self.assertEqual(resolutions(made), ["open"])
            self.assertIn(last, self.links(made)[0])

    def test_i_the_person_is_read_after_a_person_verb_then_before_a_colon_then_at_the_end(self):
        self.assertEqual(
            [
                followup_threads.person_in(w)
                for w in (
                    "Send Resume to Pat",
                    "Share Budget with Dana Lee",
                    "Pay Rent",
                    "Update Notes",
                    "Email Pat Sample: plan",
                    "Pat Sample: send the notes to Lee Example",
                    "Call Dana about the lease",
                )
            ],
            ["Pat", "Dana Lee", None, None, "Pat Sample", "Pat Sample", "Dana"],
        )

    def test_e_a_reopened_ticket_comes_back_as_open(self):
        made = rig({"jira": lambda ref, keys: {"JFM-1": "done"}})
        seed(made)
        made.run()
        self.assertEqual(resolutions(made), ["closed"])
        made.wiring = S.Wiring(**{**made.wiring.__dict__, "status": {"jira": lambda ref, keys: {"JFM-1": "open"}}})
        made.rows["jira"] = [ticket(updated="2026-11-17T19:00:00+00:00")]  # reopened: changed, not finished
        for hours in (25, 26):
            made.run(at=T0 + timedelta(hours=hours))
            self.assertEqual(resolutions(made), ["open"])


if __name__ == "__main__":
    unittest.main()
