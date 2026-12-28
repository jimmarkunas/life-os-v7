"""The personal graph learns the verified recruiters of the machine-owned opportunity pages: explicit job key and the page's own verified table only, fabricated pages
and rows, no network. Ambiguous or missing identity joins, placeholders, protected notes and other pages are left out and counted."""

from tests.fakes.notion import FakeNotion as SharedNotion


import json
from types import SimpleNamespace
import unittest
from unittest import mock

from lifeos.platform.graph import graph_index as gi
from lifeos.platform.graph import graph_life_live as live
from lifeos.sources.pipeline import graph_notes as pages
from lifeos.platform.graph.graph_life_sources import NOTES_REF, key, life_records
from lifeos.platform.graph.graph_sources import SourceError
from lifeos.platform.notion.notion_adapter import NotionError
from tests.platform.test_graph_life_sources import TODAY, ledger, outreach

ROOT = "rootpage"
MARKER = "v7-interview:1;owner=machine;kind=opportunity"


def rt(text):
    return [{"type": "text", "plain_text": text, "text": {"content": text}}]


def block(ident, kind, text="", children=False, **extra):
    return {"id": ident, "type": kind, kind: {"rich_text": rt(text), **extra}, "has_children": children}


def make_notion():
    fake = SharedNotion()

    def call(self, method, path, body=None):
        self.calls += 1
        if self.fail and self.fail in path:
            raise NotionError("BOOM")
        base = path.split("?")[0]
        if base.startswith("/pages/"):
            return {"parent": {"page_id": ROOT}}
        ident = base.split("/")[2]
        return {"results": self.tree.get(ident, []), "has_more": False}

    fake.handle('call', call)

    def opportunity(self, ident, title, job, people, section="act", machine=True, protected_people=None):
        self.tree.setdefault(section, []).append(
            {"id": ident, "type": "child_page", "child_page": {"title": title}, "has_children": True}
        )
        fold = block(ident + "-fold", "toggle", "⚙️ LIFE OS", children=True)
        self.tree[ident + "-fold"] = [block("m", "paragraph", MARKER if machine else "mine")] + (
            [block("j", "paragraph", f"v7-render:1;job={job};source=1;page=2")] if job else []
        )
        rows = [
            {"id": f"{ident}-r{i}", "type": "table_row", "table_row": {"cells": [rt(n), rt("Recruiter"), rt("x")]}}
            for i, n in enumerate(["Person"] + people)
        ]
        table = {"id": ident + "-t", "type": "table", "has_children": True, "table": {}}
        self.tree[ident + "-t"] = rows
        callout = block(ident + "-c", "callout", "", children=True)
        self.tree[ident + "-c"] = [block(ident + "-h", "heading_3", pages.HEADING), table]
        top = [fold, block(ident + "-cols", "column_list", children=True)]
        self.tree[ident + "-cols"] = [block(ident + "-col", "column", children=True)]
        self.tree[ident + "-col"] = [callout]
        notes = block(ident + "-n", "heading_2", "Jim’s Notes")
        sneaky = block(ident + "-sc", "callout", "", children=True)
        self.tree[ident + "-sc"] = [block(ident + "-sh", "heading_3", pages.HEADING)] + (
            [{"id": ident + "-st", "type": "table", "has_children": True, "table": {}}] if protected_people else []
        )
        self.tree[ident + "-st"] = [
            {"id": "x" + str(i), "type": "table_row", "table_row": {"cells": [rt(n)]}}
            for i, n in enumerate(["Person"] + (protected_people or []))
        ]
        self.tree[ident] = top + [notes, sneaky]
        return self

    fake.handle('opportunity', opportunity)

    def root(self):
        self.tree[ROOT] = [
            {"id": "act", "type": "child_page", "child_page": {"title": "Active Opportunities"}, "has_children": True},
            {"id": "ret", "type": "child_page", "child_page": {"title": "Retired Opportunities"}, "has_children": True},
        ]
        return self

    fake.handle('root', root)
    fake.tree, fake.calls, fake.fail = {}, 0, None
    return fake


def ledger_row(page_id, company, job, stable):
    row = ledger(page_id, company, job)
    row["properties"]["Stable Job Key"] = {"rich_text": [{"plain_text": stable}]}
    return row


class Reader(unittest.TestCase):
    def test_the_verified_table_names_and_the_job_key_come_out_and_nothing_else(self):
        fake = make_notion().root().opportunity("p1", "Acme — Director", "KEY1", ["Dana Recruiter", "Pat Coord"])
        self.assertEqual(
            pages.read_notes(fake, ROOT), [{"job": "KEY1", "people": ["Dana Recruiter", "Pat Coord"], "rounds": []}]
        )

    def test_notes_under_the_protected_heading_a_page_not_machine_owned_and_a_page_without_a_job_key_are_never_read(
        self,
    ):
        fake = (
            make_notion()
            .root()
            .opportunity("p1", "A — B", "KEY1", ["Dana Recruiter"], protected_people=["Hidden Person"])
        )
        fake.opportunity("p2", "C — D", "KEY2", ["Mine Person"], machine=False)
        fake.opportunity("p3", "E — F", None, ["No Key"])
        excluded = {}
        found = pages.read_notes(fake, ROOT, excluded)
        self.assertEqual(found, [{"job": "KEY1", "people": ["Dana Recruiter"], "rounds": []}])
        self.assertEqual(excluded["notes_pages_skipped"], 2)
        self.assertNotIn("Hidden Person", json.dumps(found))

    def test_an_unreadable_or_incomplete_scan_is_source_incomplete_never_a_partial_load(self):
        fake = make_notion().root().opportunity("p1", "A — B", "KEY1", ["Dana Recruiter"])
        fake.fail = "/blocks/p1-t"
        with self.assertRaises(SourceError) as caught:
            pages.read_notes(fake, ROOT)
        self.assertEqual(str(caught.exception), "SOURCE_INCOMPLETE")


class Rounds(unittest.TestCase):
    """Only a dated round whose Full Transcript page is accepted yields a round; the page's own structured state decides, nothing is inferred."""

    def rounds(self, scan, states):
        fake = make_notion().root().opportunity("p1", "A — B", "KEY1", ["Dana Recruiter"])
        excluded = {}
        with (
            mock.patch.object(pages.inotion, "child_scan", return_value=scan),
            mock.patch.object(pages.icreate, "transcript_state", side_effect=lambda c, rid: states[rid]),
        ):
            out = pages.read_notes(fake, ROOT, excluded)
        return out[0]["rounds"], excluded

    @staticmethod
    def child(page_id, date):
        return SimpleNamespace(page_id=page_id, interview_date=date)

    def test_an_accepted_transcript_of_a_dated_round_is_a_round_and_the_others_are_not(self):
        scan = SimpleNamespace(
            complete=True,
            items=(
                self.child("r1", "2026-10-13"),
                self.child("r2", "2026-10-14T09:00:00-05:00"),
                self.child("r3", "2026-10-15"),
                self.child("r4", None),
                self.child("r5", "2026-10-16"),
                self.child("r6", "garbage"),
            ),
        )
        states = {
            "r1": ("accepted", "t1"),
            "r2": ("accepted", "t2"),
            "r3": ("unverified", "t3"),
            "r5": ("ambiguous", None),
        }
        rounds, excluded = self.rounds(scan, states)
        self.assertEqual(rounds, [{"day": "2026-10-13", "page": "t1"}, {"day": "2026-10-14", "page": "t2"}])
        self.assertEqual(excluded["notes_rounds_ambiguous"], 1)

    def test_an_incomplete_round_scan_is_source_incomplete_never_a_partial_load(self):
        with self.assertRaises(SourceError) as caught:
            self.rounds(SimpleNamespace(complete=False, items=()), {})
        self.assertEqual(str(caught.exception), "SOURCE_INCOMPLETE")


class LedgerRounds(unittest.TestCase):
    """The rounds hang under the Job Ledger row's own page: a row with a Stable Job Key and a valid Stage is scanned, the rest are not."""

    def test_only_a_ledger_row_with_a_job_key_and_a_stage_is_scanned_and_only_accepted_transcripts_count(self):
        keyless = ledger_row("row-2", "Globex", "VP", "")
        staged = ledger_row("row-3", "Initech", "CTO", "KEY3")
        staged["properties"]["Stage"] = {"select": None}
        rows = [ledger_row("row-1", "Acme Robotics", "Director of Product", "KEY1"), keyless, staged]
        scanned = []

        def scan(client, page_id):
            scanned.append(page_id)
            return SimpleNamespace(complete=True, items=(SimpleNamespace(page_id="r1", interview_date="2026-10-13"),))

        excluded = {}
        with (
            mock.patch.object(pages.inotion, "child_scan", side_effect=scan),
            mock.patch.object(pages.icreate, "transcript_state", return_value=("accepted", "t1")),
        ):
            out = pages.ledger_rounds(object(), rows, excluded)
        self.assertEqual(scanned, ["row-1"])
        self.assertEqual(out, [{"job": "KEY1", "people": [], "rounds": [{"day": "2026-10-13", "page": "t1"}]}])

    def test_an_incomplete_scan_of_a_ledger_row_is_source_incomplete(self):
        rows = [ledger_row("row-1", "Acme Robotics", "Director of Product", "KEY1")]
        with mock.patch.object(pages.inotion, "child_scan", return_value=SimpleNamespace(complete=False, items=())):
            with self.assertRaises(SourceError):
                pages.ledger_rounds(object(), rows)


class Graph(unittest.TestCase):
    LEDGER = [
        ledger_row("row-1", "Acme Robotics", "Director of Product", "KEY1"),
        ledger_row("row-2", "Globex", "VP", "KEY2"),
    ]

    def build(self, notes, outreach_rows=()):
        excluded = {}
        nodes, edges = life_records(self.LEDGER, list(outreach_rows), [], TODAY, excluded, notes)
        return nodes, edges, excluded

    def contacts(self, edges):
        return {(e["src"], e["dst"], e["ref"], e["basis"]) for e in edges if e["type"] == "CONTACT_FOR"}

    def test_a_verified_recruiter_is_tied_to_the_exact_role_and_company_by_the_job_key(self):
        nodes, edges, excluded = self.build([{"job": "KEY1", "people": ["Dana Recruiter"], "rounds": []}])
        person = "Person:" + key("person", "Dana Recruiter")
        company, role = "Company:" + key("co", "Acme Robotics"), next(n for n in nodes if n["kind"] == "Role")
        got = self.contacts(edges)
        self.assertIn((person, company, NOTES_REF, "confirmed"), got)
        self.assertEqual(sum(1 for c in got if c[1].startswith("Role:") and c[2] == NOTES_REF), 1)
        self.assertEqual(excluded["notes_no_ledger_row"], 0)

    def test_a_contact_from_a_page_carries_the_pages_own_day_not_the_load_day(self):
        """Dec 28: a company's contact line said the day the graph was loaded, while its page was last edited weeks before."""
        fake = make_notion().root().opportunity("p1", "Acme — Director", "KEY1", ["Dana Recruiter"])
        next(b for b in fake.tree["act"] if b["id"] == "p1")["last_edited_time"] = "2026-12-09T15:00:00.000Z"
        notes = pages.read_notes(fake, ROOT)
        self.assertEqual(notes[0]["edited"], "2026-12-09")
        _, edges, _ = self.build(notes)
        self.assertEqual({e["evidence_at"] for e in edges if e["ref"] == NOTES_REF}, {"2026-12-09"})
        _, edges, _ = self.build([{"job": "KEY1", "people": ["Dana Recruiter"], "rounds": []}])  # no day given
        self.assertEqual({e["evidence_at"] for e in edges if e["ref"] == NOTES_REF}, {TODAY})

    def test_the_same_person_from_outreach_and_the_page_is_one_node_and_the_outreach_evidence_is_kept(self):
        nodes, edges, excluded = self.build(
            [{"job": "KEY1", "people": ["Dana Recruiter"], "rounds": []}], [outreach("Dana Recruiter", "Acme Robotics")]
        )
        persons = [n for n in nodes if n["kind"] == "Person"]
        self.assertEqual(len(persons), 1)
        company_edge = [e for e in edges if e["type"] == "CONTACT_FOR" and e["dst"].startswith("Company:")]
        self.assertEqual([e["ref"] for e in company_edge], ["notion:recruiter-outreach"])
        self.assertEqual(excluded["notes_duplicate"], 1)

    def test_a_missing_or_ambiguous_job_key_a_placeholder_and_a_short_name_are_left_out_and_counted(self):
        ambiguous = [*self.LEDGER, ledger_row("row-3", "Initech", "CTO", "KEY1")]
        excluded = {}
        nodes, edges = life_records(
            ambiguous,
            [],
            [],
            TODAY,
            excluded,
            [{"job": "NOPE", "people": ["Ghost Person"]}, {"job": "KEY1", "people": ["Dana Recruiter"]}],
        )
        self.assertEqual((excluded["notes_no_ledger_row"], excluded["notes_ambiguous_job"]), (1, 1))
        self.assertFalse([n for n in nodes if n["kind"] == "Person"])
        _, _, excluded = self.build(
            [{"job": "KEY2", "people": ["No verified recruiters or coordinators", "Al", "Not verified"]}]
        )
        self.assertEqual(excluded["notes_no_person"], 3)

    def test_the_load_is_stable_when_replayed_and_validates_under_the_graphs_own_rules(self):
        notes = [{"job": "KEY1", "people": ["Dana Recruiter"]}, {"job": "KEY2", "people": ["Sam Search"]}]
        first, second = self.build(notes)[:2], self.build(list(reversed(notes)))[:2]
        self.assertEqual(first, second)
        gi.validate_all(*first)

    def test_a_malformed_note_stops_the_read(self):
        with self.assertRaises(SourceError):
            self.build([{"job": 5, "people": []}])

    def test_no_name_title_or_page_text_is_in_the_output_only_hashed_keys_and_refs(self):
        nodes, edges, _ = self.build([{"job": "KEY1", "people": ["Dana Recruiter"], "rounds": []}])
        blob = json.dumps(
            [[{k: v for k, v in n.items() if k != "name"} for n in nodes], edges]
        )  # names live only in `name`
        for private in ("Dana", "Recruiter", "Acme", "Director"):
            self.assertNotIn(private, blob)
        self.assertIn("Dana Recruiter", {n.get("name") for n in nodes})


class Live(unittest.TestCase):
    def test_the_notes_source_is_optional_and_counted(self):
        excluded = {}
        rows = lambda *_: {"results": [], "has_more": False}  # noqa: E731
        live.live_life_records(rows, "l", "o", None, TODAY, None, excluded)
        self.assertEqual(excluded["life_notes_configured"], 0)
        live.live_life_records(rows, "l", "o", None, TODAY, None, excluded, lambda: [])
        self.assertEqual(excluded["life_notes_configured"], 1)


if __name__ == "__main__":
    unittest.main()
