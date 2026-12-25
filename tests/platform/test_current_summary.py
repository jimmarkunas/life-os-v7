"""A current summary of one person, company or project: true now, changed lately, unknown, each with source and day."""

import unittest
from datetime import datetime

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
        ]
        out = self.ask("What should I know before talking to Pat Sample?", honcho=lambda _q: {"items": notes})
        said = out["summary"]
        self.assertEqual((out["status"], said["unknown"]), ("OK", ["relationship"]))
        self.assertEqual(
            [(r["fact"], r["source"], r["date"]) for r in said["now"]],
            [
                ("noted m1: Pat Sample prefers short notes.", "honcho: memory m1", "2026-12-24"),
                ("works at: Beta Works", "graph: repo:docs/x.md", "2026-12-20"),
            ],
        )
        self.assertIn("no longer current: works at: Acme Labs", [r["fact"] for r in said["changed"]])
        self.assertNotRegex(str(out), "therapy|250,000")

    def test_a_company_does_not_list_someone_who_moved_as_working_there(self):
        said = self.ask("Current understanding of Acme Labs")["summary"]
        self.assertEqual([r["fact"] for r in said["now"]], ["works here: Lee Sample"])
        self.assertEqual([r["fact"] for r in said["changed"]], ["no longer here: Pat Sample: now at Beta Works"])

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
        self.assertEqual((denied["status"], denied["summary"]["now"]), ("denied", []))


if __name__ == "__main__":
    unittest.main()
