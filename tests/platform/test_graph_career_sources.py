"""Career Evidence in the personal graph: invented rows only, no network."""

from tests.fakes.notion import FakeNotion as SharedNotion


import json
import unittest
from datetime import datetime, timezone
from unittest import mock

from lifeos.platform import graph_career_sources as career, graph_index as gi
from lifeos.platform.graph_life_key import id_key, key, term
from lifeos.platform.graph_life_sources import GOAL
from lifeos.platform.graph_sources import SourceError

TODAY = "2026-12-09"
SECRET = (
    "Shipped the widget platform",
    "Team of 12, budget 3M",
    "https://example.invalid/proof",
    "Strong row",
    "Program X",
)


def text(value):
    return {"rich_text": [{"plain_text": value}]} if value is not None else {"rich_text": []}


def select(value):
    return {"select": {"name": value} if value else None}


def row(
    ident,
    employer="Acme Corp",
    role="Senior Program Manager, L6",
    status="Reviewed",
    resume=None,
    systems="Jira; Salesforce, jira",
    industry=None,
    start="2019-03-01",
    end="2022-06-30",
):
    return {
        "id": ident,
        "properties": {
            "Employer or client": {"title": [{"plain_text": employer}]},
            "Dates": {"date": {"start": start, "end": end}},
            "Role and level": text(role),
            "Industry": industry if isinstance(industry, dict) else text(industry or "Retail"),
            "Systems and tools": systems if isinstance(systems, dict) else text(systems),
            "Programs delivered": text(SECRET[4]),
            "Scale (team size, budget, users)": text(SECRET[1]),
            "Outcomes": text(SECRET[0]),
            "Source links": text(SECRET[2]),
            "Status": select(status),
            "On resume": select(resume),
            "Jim's review": text(SECRET[3]),
        },
    }


def ids(nodes, kind):
    return sorted(gi.node_id(n) for n in nodes if n["kind"] == kind)


class Rows(unittest.TestCase):
    def test_a_reviewed_row_is_a_company_and_a_role_tied_to_the_job_search_goal(self):
        excluded = {}
        nodes, edges = career.career_records([row("p-1")], TODAY, excluded)
        role, co, goal = (
            f"Role:{id_key('role', 'p-1')}",
            f"Company:{key('co', 'Acme Corp')}",
            f"Goal:{key('goal', GOAL)}",
        )
        pairs = {(e["type"], e["src"], e["dst"]) for e in edges}
        self.assertIn(("AT", role, co), pairs)
        self.assertIn(("SUPPORTS", role, goal), pairs)
        by_id = {gi.node_id(n): n for n in nodes}
        self.assertEqual(
            by_id[role],
            {
                "kind": "Role",
                "role": id_key("role", "p-1"),
                "name": "Senior Program Manager, L6",
                "start": "2019-03-01",
                "end": "2022-06-30",
            },
        )
        self.assertEqual(by_id[co]["name"], "Acme Corp")
        self.assertTrue(all(e["ref"] == "notion:career-evidence" and e["evidence_at"] == "2022-06-30" for e in edges))
        self.assertTrue(all(e["ws"] == "Personal" for e in edges))
        self.assertEqual((excluded["career_rows_read"], excluded["career_rows_loaded"]), (1, 1))

    def test_a_draft_row_and_a_row_not_for_the_resume_are_left_out_and_counted(self):
        excluded = {}
        rows = [
            row("p-1", status="Draft"),
            row("p-2", status=None),
            row("p-3", employer="Globex", resume="No"),
            row("p-4", employer="Initech", resume="Yes"),
            row("p-5", employer="Umbrella", resume="Maybe"),
            row("p-6", employer="Hooli", resume=None),
        ]
        nodes, _ = career.career_records(rows, TODAY, excluded)
        self.assertEqual(
            {k: excluded[k] for k in career.COUNTS},
            {
                "career_rows_read": 6,
                "career_rows_loaded": 3,
                "career_draft": 2,
                "career_not_on_resume": 1,
                "career_no_name": 0,
            },
        )
        self.assertEqual(
            ids(nodes, "Company"), sorted(f"Company:{key('co', n)}" for n in ("Initech", "Umbrella", "Hooli"))
        )
        self.assertEqual(len(ids(nodes, "Role")), 3)

    def test_systems_and_industries_are_split_normalized_and_deduped(self):
        rows = [
            row("p-1", systems="Jira; Salesforce, jira\nC++", industry=select("Retail")),
            row(
                "p-2",
                employer="Globex",
                systems={"multi_select": [{"name": "SALESFORCE"}, {"name": "C#"}, {"name": " "}]},
                industry=text("retail; Health care"),
            ),
        ]
        nodes, edges = career.career_records(rows, TODAY, {})
        skills = {n["skill"] for n in nodes if n["kind"] == "Skill"}
        self.assertEqual(skills, {key("skill", term(v)) for v in ("jira", "salesforce", "c++", "c#")})
        self.assertEqual(len(skills), 4)  # C++ and C# stay apart
        self.assertEqual(
            {n["industry"] for n in nodes if n["kind"] == "Industry"},
            {key("industry", v) for v in ("retail", "health care")},
        )
        uses = [e for e in edges if e["type"] == "USES"]
        self.assertEqual(len(uses), 5)  # p-1: jira, salesforce, c++; p-2: salesforce, c#
        self.assertEqual(sum(e["type"] == "IN_INDUSTRY" for e in edges), 3)

    def test_no_free_text_field_or_page_id_reaches_a_node_or_an_edge(self):
        nodes, edges = career.career_records([row("page-id-invented-0001")], TODAY, {})
        dump = json.dumps([nodes, edges])
        for secret in SECRET:
            self.assertNotIn(secret, dump)
        self.assertNotIn("page-id-invented-0001", dump)
        allowed = {"kind", "name", "start", "end", "co", "role", "goal", "skill", "industry", "src"}
        self.assertTrue(all(set(n) <= allowed for n in nodes))

    def test_the_evidence_day_is_the_end_day_else_the_start_else_today(self):
        _, edges = career.career_records([row("p-1", end=None)], TODAY, {})
        self.assertEqual({e["evidence_at"] for e in edges}, {"2019-03-01"})
        _, edges = career.career_records([row("p-1", start=None, end=None)], TODAY, {})
        self.assertEqual({e["evidence_at"] for e in edges}, {TODAY})

    def test_a_row_with_no_employer_is_counted_and_a_row_of_the_wrong_shape_stops_the_read(self):
        excluded = {}
        career.career_records([row("p-1", employer=" ")], TODAY, excluded)
        self.assertEqual(excluded["career_no_name"], 1)
        with self.assertRaises(SourceError):
            career.career_records([{"id": "x"}], TODAY, {})

    def test_the_records_stay_in_the_personal_graph(self):
        nodes, edges = career.career_records([row("p-1")], TODAY, {})
        kept, _ = gi.personal_records(nodes, edges)
        self.assertEqual(
            {n["kind"] for n in kept}, {"Company", "Role", "Goal", "Skill", "Industry"}
        )  # the source reference is a build kind and travels only with the live life records

    def test_the_new_kinds_take_only_a_hashed_key_and_the_new_edges_need_their_evidence(self):
        for kind, field in (("Skill", "skill"), ("Industry", "industry")):
            with self.assertRaises(gi.Refused):
                gi.validate_all([{"kind": kind, field: "salesforce"}], [])
        nodes, edges = career.career_records([row("p-1")], TODAY, {})
        for etype in ("SUPPORTS", "IN_INDUSTRY", "USES"):
            bare = next(e for e in edges if e["type"] == etype)
            with self.assertRaisesRegex(gi.Refused, "EDGE_PROVENANCE_REQUIRED"):
                gi.validate_all(nodes, [{k: v for k, v in bare.items() if k not in gi.PROVENANCE}])
        with self.assertRaises(gi.Refused):
            gi.validate_all([{"kind": "Role", "role": "0" * 16, "start": "March 2019"}], [])

    def test_a_skill_or_industry_is_asked_for_by_name_through_graph_related(self):
        from lifeos.platform import graph_tools as gt

        self.assertEqual(gt._start("graph_related", {"entity": "Skill:C++"}), f"Skill:{key('skill', term('c++'))}")
        self.assertNotEqual(
            gt._start("graph_related", {"entity": "Skill:C#"}), gt._start("graph_related", {"entity": "Skill:C++"})
        )
        self.assertEqual(
            gt._start("graph_related", {"entity": "Industry:Retail"}), f"Industry:{key('industry', 'retail')}"
        )


class Live(unittest.TestCase):
    def test_an_unset_source_is_left_out_and_counted_and_nothing_is_read(self):
        excluded = {}
        query = mock.Mock()
        self.assertEqual(career.live_career_records(query, "", TODAY, excluded), ([], []))
        query.assert_not_called()
        self.assertEqual((excluded["life_career_configured"], excluded["career_rows_read"]), (0, 0))

    def test_a_set_source_is_paged_through(self):
        pages = {
            None: {"results": [row("p-1")], "has_more": True, "next_cursor": "c2"},
            "c2": {"results": [row("p-2", employer="Globex")], "has_more": False},
        }
        excluded = {}
        nodes, _ = career.live_career_records(lambda _s, body: pages[body.get("start_cursor")], "src", TODAY, excluded)
        self.assertEqual((excluded["life_career_configured"], excluded["career_rows_loaded"]), (1, 2))
        self.assertEqual(len(ids(nodes, "Company")), 2)

    def test_the_sync_reads_the_source_from_its_own_variable_beside_the_other_life_sources(self):
        from tests.platform.test_graph_real import sync

        seen = []

        def make_notion(*_a, **_k):
            fake = SharedNotion()

            def query_data_source(self, source, body):
                seen.append(source)
                return {"results": [row("p-1")], "has_more": False}

            fake.handle('query_data_source', query_data_source)
            self = fake
            pass
            return fake

        now = datetime(2026, 12, 9, 18, 0, tzinfo=timezone.utc)
        with (
            mock.patch.object(sync, "load_secrets", return_value={"notion_token": "t"}),
            mock.patch.object(sync, "Notion", make_notion),
        ):
            excluded = {}
            nodes, edges = sync.life_records_live({}, excluded, now)
            self.assertEqual((seen, excluded["life_career_configured"]), ([], 0))
            excluded = {}
            nodes, edges = sync.life_records_live({"LIFEOS_NOTION_CAREER_EVIDENCE_SOURCE": "career-src"}, excluded, now)
        self.assertEqual(seen, ["career-src"])
        self.assertEqual(excluded["career_rows_loaded"], 1)
        self.assertEqual(len(ids(nodes, "Goal")), 1)  # the job-search goal both sources hold is one node
        gi.validate_all(nodes, edges)


if __name__ == "__main__":
    unittest.main()
