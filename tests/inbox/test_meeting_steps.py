"""Meeting next steps become Followup evidence; a dated ticket of Jim's own is read when commitments are asked. Made-up data only."""

import json
import unittest
from datetime import date, datetime, timezone
from unittest import mock

from lifeos.inbox import followup, meeting_steps as ms
from lifeos.platform import followup_threads, granola_read, jim_context, socket_exchange
from lifeos.platform.graph import graph_tools as gt
from lifeos.platform.jira import jira_ticket

DAY = date(2026, 12, 14)  # a Monday
NOTES = """## Summary
- Pat Sample said the plan is fine.

## Next steps
- Jim: send the sample deck to Pat by 2026-12-18
- **Pat Sample** to review the draft by Friday
- Lee Example will book the room on Dec 20
- Somebody should tidy the notes
- send the invoice

## Decisions
- Alex Example: ignore this line, it is under another heading
"""


class Parse(unittest.TestCase):
    def test_owner_decides_direction_and_the_date_is_read_only_when_stated(self):
        got = {s["outcome"]: s for s in ms.steps(NOTES, DAY)}
        self.assertEqual(
            got["Send the sample deck to Pat"],
            {"owner": "jim", "who": "Jim", "outcome": "Send the sample deck to Pat", "due": "2026-12-18"},
        )
        pat, lee = got["Pat Sample: review the draft"], got["Lee Example: book the room"]
        self.assertEqual((pat["owner"], pat["due"]), ("external", "2026-12-18"))
        self.assertEqual((lee["who"], lee["due"]), ("Lee Example", "2026-12-20"))

    def test_the_reader_names_who_owes_jim_not_who_else_the_step_names(self):
        (step,) = ms.steps("## Next steps\n- Pat Sample: send the notes to Lee Example", DAY)
        self.assertEqual(followup_threads.person_in(step["outcome"]), "Pat Sample")

    def test_no_named_owner_and_other_headings_are_skipped(self):
        outcomes = {s["outcome"] for s in ms.steps(NOTES, DAY)}
        self.assertEqual(len(outcomes), 3)
        self.assertFalse(any("tidy" in o or "invoice" in o or "ignore" in o for o in outcomes))

    def test_a_step_without_a_date_has_none(self):
        (step,) = ms.steps("### Action items\n- Jim: call the plumber", DAY)
        self.assertIsNone(step["due"])

    def test_a_person_who_only_shares_the_first_name_is_not_jim(self):
        (step,) = ms.steps("## Next steps\n- Jim Sample: send the form", DAY)
        self.assertEqual((step["owner"], step["outcome"]), ("external", "Jim Sample: send the form"))
        (step,) = ms.steps("## Next steps\n- Sam Example to send the form", DAY, owner_names=("sam", "samexample"))
        self.assertEqual((step["owner"], step["outcome"]), ("jim", "Send the form"))

    def test_owner_names_come_from_the_setting(self):
        (step,) = ms.steps("## Next steps\n- Sam: file the form", DAY, owner_names=("sam",))
        self.assertEqual(step["owner"], "jim")

    def test_the_owner_in_brackets_at_the_end_is_read_as_granola_writes_it(self):
        got = ms.steps(GRANOLA, DAY)
        self.assertEqual(
            [(s["owner"], s["who"], s["outcome"], s["due"]) for s in got],
            [
                ("jim", "Jim", "Send the sample report to Pat", "2026-12-18"),  # the date only in the indented detail
                ("external", "Alex", "Alex: Build the example sheet", "2026-12-18"),
                ("jim", "Jim and Alex", "Draft the kite plan together", None),
                ("jim", "Jim and Alex", "Pick a venue", None),
                ("external", "Pat Sample", "Pat Sample: Share the minutes", None),
            ],
        )

    def test_a_bracket_or_a_label_that_is_no_person_names_no_owner(self):
        self.assertEqual(ms.steps(NO_OWNER, DAY), [])


GRANOLA = """### Next Steps

- **Send the sample report to Pat** (Jim)

  Pat asked for the numbers on Dec 18, before the review

- **Build the example sheet by Friday** (Alex)
- **Draft the kite plan together** (Jim, Alex)
- Pick a venue (Jim and Alex)
- **Share the minutes** (Pat Sample)
- **Next call: Wednesday 23rd December**
"""

NO_OWNER = """### Next Steps

- **Next call: Wednesday 23rd December**

  Bring the sample deck on Monday 4th

- **Fix the sample form** (ABC-150)
- Read the kite notes (optional)
- **Plan the sample budget** (Q1)
- **Book the sample room** (TBD)
- Feedback turnaround: 1 to 2 weeks
- Feedback: 1 to 2 weeks
"""


def meeting(ident="abcdef123456", title="Weekly sync", attendees=("Pat Sample", "Lee Sample")):
    out = {"id": ident, "start": "2026-12-14T15:00:00+00:00", "title": title}
    return out if attendees is None else {**out, "attendees": list(attendees)}


class Evidence(unittest.TestCase):
    def test_rows_have_the_intake_shape_and_directions(self):
        rows = ms.evidence(meeting(), NOTES)
        by = {r["outcome_key"]: r for r in rows}
        mine, theirs = by["Send the sample deck to Pat"], by["Pat Sample: review the draft"]
        self.assertEqual(
            (mine["kind"], mine["owner"], mine["checkpoint"], mine["checkpoint_source"]),
            ("promise", "jim", "2026-12-18", "source"),
        )
        self.assertEqual((theirs["kind"], theirs["owner"]), ("waiting_on", "external"))
        self.assertTrue(all(r["workspace"] == "personal" and r["link"].startswith("https://") for r in rows))

    def test_client_matter_and_the_other_workspace_are_left_out(self):
        self.assertEqual(ms.evidence(meeting(title="TGP weekly"), NOTES), [])
        self.assertEqual(ms.evidence(meeting(title="Bytalos sync"), NOTES), [])
        self.assertEqual(ms.evidence(meeting(), "## Next steps\n- Jim: send the TGP report"), [])

    def test_the_same_promise_from_two_sources_is_one_commitment(self):
        steps = ms.evidence(meeting(), "## Next steps\n- Jim: send the sample deck to Pat by 2026-12-18")
        other = dict(steps[0], link="https://example.com/task/1", checkpoint=None, checkpoint_source="suggested")
        projection = followup.project(steps + [other], datetime(2026, 12, 15, tzinfo=timezone.utc))
        self.assertEqual(len(projection.native), 1)
        self.assertIn("evidence 2", projection.native[0]["notes"])
        owed = ms.evidence(meeting(), "## Next steps\n- Pat Sample to review the draft by 2026-12-18")
        task = {
            "source": "todoist",
            "title": "Waiting on: Pat Sample: review the draft",
            "link": "https://example.com/2",
        }
        same = {**followup.classify({**task, "observed_at": owed[0]["observed_at"]}), "workspace": "personal"}
        self.assertEqual(len(followup.project(owed + [same], datetime(2026, 12, 15, tzinfo=timezone.utc)).native), 1)


class Reader(unittest.TestCase):
    def setUp(self):
        self.listed = {"meetings": [meeting()]}
        self.now = lambda: datetime(2026, 12, 15, 12, tzinfo=timezone.utc)

    def run_reader(self, workspace="personal", path="/x", fail=False):
        self.read = []

        def call(state, op, **_kw):
            if fail:
                raise granola_read.GranolaError("source_unavailable")
            return self.listed

        def read(args, state):
            self.read.append(args["id"])
            return {"text": NOTES}

        with (
            mock.patch.object(granola_read, "wire", lambda env, state: state.update(path=path)),
            mock.patch.object(granola_read, "call", call),
            mock.patch.object(granola_read, "read", read),
        ):
            return ms.reader({}, self.now)(workspace, "acct")

    def test_reads_the_helpers_meetings_for_personal_only(self):
        self.assertEqual(len(self.run_reader()), 3)
        self.assertEqual(self.run_reader(workspace="bytalos"), [])

    def test_a_client_or_work_side_meeting_is_left_out_before_its_notes_are_read(self):
        self.listed = {
            "meetings": [
                meeting("plain0000001"),
                meeting("byattendee01", attendees=("Pat Sample", "Kim Kite (Bytalos)")),
                meeting("clientfirm01", attendees=("Lee Sample", "Ann Field, TPG")),
                meeting("bytitle00001", title="T.G.P. kite review"),
                meeting("noattendees1", attendees=None),
                meeting("oldmeeting01", attendees=("Pat Sample",)) | {"start": "2026-11-01T15:00:00+00:00"},
            ]
        }
        self.assertEqual(len(self.run_reader()), 3)
        self.assertEqual(self.read, ["plain0000001"])

        with mock.patch("builtins.print") as said:
            self.run_reader()
        said.assert_called_once_with("followup: meeting steps listed 5, left out 4, read 1, empty summaries 0, steps 3")
        for case, reason in (({"path": None}, "not_configured"), ({"fail": True}, "source_unavailable")):
            with mock.patch("builtins.print") as said:
                self.assertEqual(self.run_reader(**case), [])
            said.assert_called_once_with(f"followup: meeting steps not read ({reason})")

    def test_a_runner_reads_the_helper_at_its_private_address(self):
        asked = []

        def send(host, data, *_, **__):
            body = json.loads(data.partition(b"\n")[2])
            asked.append((host, body["op"]))
            reply = {"ok": True, "nonce": body["nonce"], "summary": NOTES, **self.listed}
            out = json.dumps(reply).encode()
            return b"gran1 %d\n" % len(out) + out

        env = {"LIFEOS_GRAN_SOCKET": "/nonexistent/gateway.sock", "ORACLE_EDGE_HOST": "oracle.example"}
        with mock.patch.object(socket_exchange, "exchange", send):
            self.assertEqual(len(ms.reader(env, self.now)("personal", "acct")), 3)
        self.assertEqual(asked, [("oracle.example", "list"), ("oracle.example", "show")])
        asked.clear()  # the stage reads the address the Granola job holds, under that one name; no address, no read
        env = {"LIFEOS_GRAN_SOCKET": "/nonexistent/gateway.sock"}
        with mock.patch.object(socket_exchange, "exchange", send):
            self.assertEqual(ms.reader(env, self.now)("personal", "acct"), [])
        self.assertEqual(asked, [])


class JiraOwed(unittest.TestCase):
    ROWS = [
        {"key": "LIFE-1", "summary": "Renew the sample permit", "due": "2026-12-30"},
        {"key": "LIFE-2", "summary": "No date here", "due": None},
        {"key": "LIFE-3", "summary": "TGP filing", "due": "2026-12-31"},
        {"key": "LIFE-4", "summary": "Bytalos sample report", "due": "2026-12-31"},
        {"key": "MEJ-5", "summary": "Sample of another project", "due": "2026-12-31"},
    ]

    def test_dated_own_tickets_are_read_now_and_client_matter_is_left_out(self):
        got = jim_context._jira_owed({"jira_owed": lambda n: self.ROWS}, datetime(2026, 12, 15, tzinfo=timezone.utc))
        self.assertEqual(
            got["owed_by_jim"]["items"], [{"key": "LIFE-1", "text": "Renew the sample permit", "due": "2026-12-30"}]
        )
        self.assertEqual(
            (got["left_out"], got["truncated"]), (2, False)
        )  # a count, and only of what the rules hold back
        tasks = [{"id": r["key"], "content": r["summary"], "labels": ["owed-to-jim"]} for r in self.ROWS[1:4]]
        got = jim_context._todoist(
            {"todoist": lambda: {"tasks": [*tasks, {"content": "TGP, no label"}]}},
            datetime(2026, 12, 15, tzinfo=timezone.utc),
        )
        self.assertEqual(([i["text"] for i in got["owed_to_jim"]["items"]], got["left_out"]), (["No date here"], 2))

    def test_a_ticket_nobody_holds_is_his_in_jfm_only_and_no_other_project_is_asked_for(self):
        self.assertIn("(project = LIFE AND assignee = currentUser()) OR (project = JFM AND (", jira_ticket.OWED_JQL)
        self.assertEqual((jira_ticket.OWED_JQL.count("project"), jira_ticket.OWED_JQL.count("is EMPTY")), (2, 1))

    def test_fifteen_are_shown_most_overdue_first_and_a_longer_list_says_so(self):
        now = datetime(2026, 12, 15, tzinfo=timezone.utc)
        days = [f"2026-12-{n:02}" for n in range(1, 17)]
        for count, cut in ((15, False), (16, True)):
            due = days[:count]
            jira = [{"key": f"JFM-{d[-2:]}", "summary": "Sample", "due": d} for d in reversed(due)]
            tasks = [
                {"id": d, "content": "Sample", "labels": ["owed-by-jim"], "due": {"date": d}} for d in reversed(due)
            ]
            tasks.insert(0, {"id": "x", "content": "Sample", "labels": ["owed-to-jim"], "due": None})
            got = jim_context._todoist({"todoist": lambda rows=tasks: {"tasks": rows}}, now)
            self.assertEqual([i["due"] for i in got["owed_by_jim"]["items"]], days[:15])
            self.assertEqual((got["owed_by_jim"]["count"], got["truncated"]), (count, cut))

    def test_thirty_dated_tickets_are_shown_and_a_longer_list_says_how_many_were_cut(self):
        now = datetime(2026, 12, 15, tzinfo=timezone.utc)
        for count in (30, 33):
            due = [f"2027-{1 + n // 28:02}-{1 + n % 28:02}" for n in range(count)]
            jira = [{"key": f"JFM-{n}", "summary": "Sample", "due": d} for n, d in reversed(list(enumerate(due)))]
            got = jim_context._jira_owed({"jira_owed": lambda n, rows=jira: rows}, now)
            self.assertEqual([i["due"] for i in got["owed_by_jim"]["items"]], due[:30])
            self.assertEqual((got["owed_by_jim"]["count"], got["truncated"]), (count, count > 30))
            self.assertEqual(got["left_out"], count - 30 if count > 30 else 0)  # the real number, not 0

    def test_the_section_is_there_only_while_the_switch_is_on(self):
        asked = []
        for environ, there in (({}, False), ({"COMMITMENTS": "off"}, False), ({"COMMITMENTS": "on"}, True)):
            state = {"people_table": lambda since: []}
            jim_context.wire(environ, state, {"jira_owed": lambda n: asked.append(n) or self.ROWS})
            got = jim_context.run("jim_context", {}, state)["commitments"]
            self.assertEqual(("jira" in got, len(asked)), (there, int(there)))

    def test_no_reader_or_a_failing_one_says_unknown(self):
        now = datetime(2026, 12, 15, tzinfo=timezone.utc)
        self.assertEqual(jim_context._jira_owed({}, now)["status"], "unknown")
        self.assertEqual(jim_context._jira_owed({"jira_owed": lambda n: 1 / 0}, now)["status"], "unknown")

    def test_the_commitments_question_lists_them_as_owed_by_jim(self):
        pack = {
            "commitments": {
                "jira": {
                    "status": "ok",
                    "source": "Jira: Jim's dated tickets",
                    "owed_by_jim": {
                        "items": [{"key": "LIFE-1", "text": "Renew the sample permit", "due": "2026-12-30"}]
                    },
                }
            },
            "generated_ct": "now",
        }
        with mock.patch.object(gt, "_canonical_allowed", lambda *a: True):
            facts = gt._owner_facts("What does Jim owe this week?", {}, {"jim_context": lambda: pack})
        (fact,) = facts
        self.assertEqual(fact["subject"], "owed by Jim")
        self.assertIn("LIFE-1 Renew the sample permit (due 2026-12-30)", fact["value"])
        self.assertIn("Jira", fact["cite"]["source"])


if __name__ == "__main__":
    unittest.main()
