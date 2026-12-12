"""Synthetic people rows only: no real name, email or company."""

import json
import tempfile
import unittest

from lifeos.platform.graph import graph_index as gi, graph_people_sources as P
from lifeos.platform.graph.graph_life_key import id_key, key
from lifeos.platform.graph.graph_sources import SourceError

DAY = "2026-12-12"


def row(s, name, company="", email="", day=DAY, mid="", mtitle=""):
    return {"s": s, "name": name, "company": company, "email": email, "day": day, "mid": mid, "mtitle": mtitle}


class People(unittest.TestCase):
    def build(self, rows):
        excluded = {}
        nodes, edges, people = P.people_records(rows, DAY, excluded)
        gi.validate_all(nodes, edges)  # the graph's own rules accept every record
        return nodes, edges, people, excluded

    def test_the_same_email_or_the_same_name_and_company_is_one_person_and_a_name_alone_is_not(self):
        rows = [
            row("contacts", "Alex Example", "Acme Inc", "alex@example.com"),
            row("gmail", "A. Example", "", "ALEX@example.com", "2026-11-30"),
            row("linkedin", "Alex Example", "Acme", ""),
            row("calendar", "Sam Sample", "", "", "2026-10-01", "ev1", "Sync"),
            row("granola", "Sam Sample", "", "", "2026-10-01", "g1", "Sync"),
        ]
        nodes, edges, people, ex = self.build(rows)
        self.assertEqual((ex["people_rows"], ex["people_clusters"], ex["people_merged"]), (5, 3, 2))
        self.assertEqual(len(people), 3)  # the two Sam rows share no email or company: two people
        self.assertEqual(ex["people_name_shared"], 2)
        self.assertEqual(ex["people_from_contacts"], 1)
        self.assertEqual(ex["people_from_gmail"], 1)

    def test_a_unique_name_is_keyed_by_the_name_alone_so_it_resolves_and_a_shared_name_does_not(self):
        _, _, people, _ = self.build([row("contacts", "Alex Example"), row("gmail", "Sam Sample", "", "s@example.com")])
        self.assertIn("Person:" + key("person", "Alex Example"), people)
        _, _, people, _ = self.build([row("contacts", "Alex Example", "A Co"), row("gmail", "Alex Example", "B Co")])
        self.assertNotIn("Person:" + key("person", "Alex Example"), people)
        self.assertEqual(len(people), 2)

    def test_company_attendance_evidence_and_last_contact_day_are_the_only_links(self):
        rows = [
            row("contacts", "Alex Example", "Acme"),
            row("gmail", "Alex Example", "Acme", "a@example.com", "2026-11-01"),
            row("gmail", "Alex Example", "Acme", "a@example.com", "2026-11-20"),
            row("calendar", "Alex Example", "Acme", "a@example.com", "2026-10-05", "ev9", "Review"),
        ]
        nodes, edges, people, _ = self.build(rows)
        types = sorted({e["type"] for e in edges})
        self.assertEqual(types, ["ATTENDED", "CONTACT_FOR", "DOCUMENTED_IN"])
        gmail = [e for e in edges if e["type"] == "DOCUMENTED_IN" and e["ref"].startswith("gmail:")]
        self.assertEqual([e["evidence_at"] for e in gmail], ["2026-11-20"])
        self.assertIn("Meeting:" + id_key("meet", "ev9"), {gi.node_id(n) for n in nodes})
        self.assertFalse([n for n in nodes if n["kind"] == "Person" and set(n) - {"kind", "person", "name"}])

    def test_a_person_has_no_goal_unless_a_meeting_they_attended_is_about_one(self):
        nodes, edges, people, _ = self.build(
            [row("contacts", "Alex Example"), row("calendar", "Sam Sample", "", "", DAY, "ev1", "Review")]
        )
        self.assertEqual(P.goal_links(people, edges), ({}, 2))
        goal = "Goal:" + key("goal", "job-search")
        meeting = "Meeting:" + id_key("meet", "ev1")
        about = {"type": "ABOUT", "src": meeting, "dst": goal}
        by_goal, untraced = P.goal_links(people, [*edges, about])
        self.assertEqual((list(by_goal.values()), untraced), ([1], 1))

    def test_short_names_are_counted_and_a_row_of_the_wrong_shape_stops_the_load(self):
        _, _, people, ex = self.build([row("contacts", "Al"), row("contacts", "Alex Example")])
        self.assertEqual((len(people), ex["people_rows_no_name"]), (1, 1))
        for bad in ({"s": "outlook", "name": "Alex Example"}, {"s": "contacts", "name": 5}, "x"):
            with self.assertRaises(SourceError):
                P.people_records([bad], DAY)

    def test_the_private_file_is_json_lines_and_a_bad_line_stops_the_load(self):
        with tempfile.NamedTemporaryFile("w", suffix=".jsonl") as f:
            f.write(json.dumps(row("contacts", "Alex Example")) + "\n\n")
            f.flush()
            self.assertEqual(len(P.load_rows(f.name)), 1)
            f.write("{nope\n")
            f.flush()
            with self.assertRaises(SourceError):
                P.load_rows(f.name)


if __name__ == "__main__":
    unittest.main()
