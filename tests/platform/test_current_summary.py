"""A current summary of one person, company or project: true now, changed lately, unknown, each with source and day."""

import datetime as dt
import unittest
from datetime import datetime

from lifeos.platform import synthesis
from lifeos.platform.gate import mcp_access
from lifeos.platform.graph import graph_index as gi
from lifeos.platform.graph import graph_life_key
from lifeos.platform.graph import graph_tools as gt
from tests.platform.test_graph_tools import Counting, state

NOW = datetime(2026, 12, 25, 12, 0)


class CurrentSummary(unittest.TestCase):
    def setUp(self):
        self.pat, lee = (graph_life_key.key("person", n) for n in ("Pat Sample", "Lee Sample"))
        nodes = [
            {"kind": "Person", "person": self.pat, "name": "Pat Sample"},
            {"kind": "Person", "person": lee, "name": "Lee Sample"},
        ]
        edges = []
        nodes += [
            {"kind": "Company", "co": graph_life_key.key("co", n), "name": n} for n in ("Acme Labs", "Beta Works")
        ]
        for person, company, day in (
            (self.pat, "Acme Labs", "2024-05-01"),
            (self.pat, "Beta Works", "2026-12-20"),
            (lee, "Acme Labs", "2026-03-01"),
        ):
            edges.append(
                {
                    "type": "WORKS_AT",
                    "src": f"Person:{person}",
                    "dst": f"Company:{graph_life_key.key('co', company)}",
                    "ws": "Personal",
                    "evidence_at": day,
                    "basis": "confirmed",
                    "ref": "repo:docs/x.md",
                }
            )
        self.client, self.store = Counting(), gi.MemoryStore()
        gi.apply(self.client, self.store, gt.NS, nodes, edges, NOW)

    def ask(self, question, client="mac-claude-code", **over):
        have = {
            **state(self.client, self.store, NOW),
            "access": mcp_access.load(),
            "honcho": lambda _q: {"items": []},
            "drive_search": lambda *_a: {"results": []},
            "drive_read": lambda *_a: None,
            **over,
        }
        return gt.run("ask_sources", {"question": question, "_client": client}, have)

    def test_a_replaced_employer_is_not_current_and_health_and_money_stay_out(self):
        notes = [
            {"id": "m1", "text": "Pat Sample prefers short notes.", "stored_at_ct": "Dec 24 2026, 9:00 AM CT"},
            {"id": "m2", "text": "Pat Sample is in therapy.", "stored_at_ct": "Dec 24 2026, 9:00 AM CT"},
            {"id": "m3", "text": "Pat Sample asked for $250,000.", "stored_at_ct": "Dec 24 2026, 9:00 AM CT"},
            {"id": "m4", "text": "Pat Sample is in the hospital.", "stored_at_ct": "Dec 24 2026, 9:00 AM CT"},
            {"id": "m5", "text": "Pat Sample earns 250,000 a year.", "stored_at_ct": "Dec 24 2026, 9:00 AM CT"},
            {"id": "m6", "text": "Lee Sample is leaving for Gamma.", "stored_at_ct": "Dec 24 2026, 9:00 AM CT"},
            {"id": "m7", "text": "Pat Sample works at Acme Labs.", "stored_at_ct": "May 1 2024, 9:00 AM CT"},
        ]
        out = self.ask("What should I know before talking to Pat Sample?", honcho=lambda _q: {"items": notes})
        said = out["summary"]
        self.assertEqual((out["status"], said["unknown"]), ("OK", ["relationship"]))
        self.assertEqual(
            [(r["fact"], r["source"], r["date"]) for r in said["now"]],
            [("works at: Beta Works", "graph: repo:docs/x.md", "2026-12-20")],
        )
        self.assertEqual(
            [(r["source"], r["date"]) for r in said["notes"]],
            [("honcho: memory m1", "2026-12-24"), ("honcho: memory m7", "2024-05-01")],
        )
        self.assertIn("no longer current: works at: Acme Labs", [r["fact"] for r in said["changed"]])
        self.assertNotRegex(str(out), "therapy|250,000|hospital|Gamma")

    def test_a_company_does_not_list_someone_who_moved_as_working_there(self):
        said = self.ask("Current understanding of Acme Labs")["summary"]
        self.assertEqual([r["fact"] for r in said["now"]], ["works here: Lee Sample"])
        self.assertEqual([r["fact"] for r in said["changed"]], ["no longer here: Pat Sample: now at Beta Works"])

    def test_leaving_a_company_ends_the_job_there(self):
        nodes = {
            "Person:p": {"kind": "Person", "name": "Pat Sample"},
            "Company:c": {"kind": "Company", "name": "City Clinic"},
        }
        works, left = ("WORKS_AT", "Person:p", "Company:c"), ("WORKED_FOR", "Person:p", "Company:c")
        edges = {works: {"evidence_at": "2026-01-01"}, left: {"evidence_at": "2026-06-01"}}
        said = lambda start: [f["subject"] for f in synthesis.graph_facts(start, nodes, edges)]
        self.assertEqual(said("Person:p"), ["formerly worked for City Clinic"])
        self.assertEqual(said("Company:c"), ["Pat Sample worked for City Clinic"])
        edges[works]["evidence_at"] = "2026-09-01"  # hired again; a company's own name is never taken for a health fact
        now = synthesis.summary(synthesis.graph_facts("Person:p", nodes, edges), "Person", "2026-12-25")["now"]
        self.assertIn("works at: City Clinic", [r["fact"] for r in now])

    def test_a_summary_asks_drive_once_and_never_reads_the_file(self):
        hit = {
            "name": "Pat Sample notes",
            "modified": "2026-12-20T10:00:00Z",
            "web_view_link": "https://drive.example/f",
        }

        def no_read(*_a):
            raise AssertionError("the summary read a file")

        out = self.ask(
            "What should I know before talking to Pat Sample?",
            drive_search=lambda *_a: {"results": [hit]},
            drive_read=no_read,
        )
        self.assertIn("Drive file Pat Sample notes", [r["fact"] for r in out["summary"]["now"]])

    def test_the_last_meeting_shows_its_title_and_day_and_never_the_internal_key(self):
        nodes = {"Person:p": {"kind": "Person", "name": "Pat Sample"}, "Meeting:0123456789abcdef": {}}
        edges = {("ATTENDED", "Person:p", "Meeting:0123456789abcdef"): {"evidence_at": "2026-12-10"}}
        facts = lambda: synthesis.graph_facts("Person:p", nodes, edges)
        self.assertEqual(facts(), [])  # no title in the graph: the line is left out
        nodes["Meeting:0123456789abcdef"] = {"name": "Weekly sync"}
        now = synthesis.summary(facts(), "Person", "2026-12-25")["now"]
        self.assertEqual([(r["fact"], r["date"]) for r in now], [("last meeting: Weekly sync", "2026-12-10")])
        nodes["Meeting:fedcba9876543210"] = {}  # an untitled one the same day, and a titled one still to come
        nodes["Meeting:aaaaaaaaaaaaaaaa"] = {"name": "Next week"}
        edges[("ATTENDED", "Person:p", "Meeting:fedcba9876543210")] = {"evidence_at": "2026-12-10"}
        edges[("ATTENDED", "Person:p", "Meeting:aaaaaaaaaaaaaaaa")] = {"evidence_at": "2026-12-30"}
        said = synthesis.graph_facts("Person:p", nodes, edges, "2026-12-25")
        self.assertEqual([f["value"] for f in said if f["subject"] == "last meeting"], ["Weekly sync"])
        nodes["Meeting:bbbbbbbbbbbbbbbb"] = {"name": "Later today"}  # on the calendar for later today: only its day
        edges[("ATTENDED", "Person:p", "Meeting:bbbbbbbbbbbbbbbb")] = {"evidence_at": "2026-12-25"}
        at_two = dt.datetime(2026, 12, 25, 20, 0, tzinfo=dt.timezone.utc)  # 2:00 PM in Chicago
        said = synthesis.graph_facts("Person:p", nodes, edges, at_two)
        self.assertEqual([f["value"] for f in said if f["subject"] == "last meeting"], ["Weekly sync"])
        edges[("ATTENDED", "Person:p", "Meeting:bbbbbbbbbbbbbbbb")] = {"evidence_at": "2026-12-25T15:00:00Z"}  # 9 AM
        said = synthesis.graph_facts("Person:p", nodes, edges, at_two)
        self.assertEqual([f["value"] for f in said if f["subject"] == "last meeting"], ["Later today"])

    def test_words_about_hospital_stays_pay_and_losing_a_job_leave_a_note_out_in_every_form(self):
        said = lambda text: synthesis.summary(
            [{"subject": "noted m1", "value": text, "ref": "memory m1", "revised": "2026-12-01", "note": True}],
            "Person",
            "2026-12-25",
        )["notes"]
        for text in (
            "Taken to the emergency room.",
            "He was admitted on Friday.",
            "A bonus of a few thousand.",
            "Got severance.",
            "She was laid off in May.",
            "Laid-off again.",
            "Another layoff round.",
            "A lay-off notice.",
            "admission to the ward",
        ):
            self.assertEqual(said(text), [], text)
        self.assertEqual(len(said("Likes long walks.")), 1)

    def test_a_project_answers_from_the_active_projects_and_needs_their_grant(self):
        pack = {
            "projects": {
                "status": "ok",
                "fetched_ct": "Dec 25 2026, 12:00 PM CT",
                "projects": [
                    {
                        "key": "JFM-9",
                        "summary": "Second brain (Wave 2)",
                        "status": "In Progress",
                        "updated": "2026-12-24",
                    }
                ],
            }
        }
        question = "What changed on the second brain?"
        out = self.ask(question, jim_context=lambda: pack)
        self.assertEqual(
            out["summary"]["changed"], [{"fact": "status: In Progress", "source": "jira: JFM-9", "date": "2026-12-24"}]
        )
        self.assertNotIn("summary", self.ask(question, client="nobody", jim_context=lambda: pack))
        denied = self.ask("Summarize Pat Sample", client="nobody")
        self.assertNotIn("summary", denied)  # a caller without the people right sees nothing of the person
        self.assertNotIn("Acme Labs", repr(denied))


if __name__ == "__main__":
    unittest.main()
