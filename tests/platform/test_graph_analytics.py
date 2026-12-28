"""Made-up workspace rows prove bounded, independent-source analytics."""

import unittest
from datetime import date
from functools import partial
from unittest import mock

from lifeos.platform.graph import (
    graph_analytics as ga,
    graph_index as gi,
    graph_life_key,
    graph_proactive as gp,
    graph_workspace as gw,
)


class GraphAnalyticsTests(unittest.TestCase):
    def setUp(self):
        self.nodes = []
        self.links = []

    def node(self, kind, token, source="fixture:records", **fields):
        row = {
            "kind": kind,
            "ws": "Personal",
            "key": graph_life_key.key(kind.casefold(), token),
            "source": source,
            "source_version": "fixture-v1",
        }
        if kind in gw.NAMED | gw.TITLE_KINDS:
            row["name"] = f"Sample {token}"
        row.update(fields)
        self.nodes.append(row)
        return gw.record_id(row)

    def edge(self, kind, src, dst, source, day="2026-12-01", basis="confirmed"):
        row = {
            "type": kind,
            "src": src,
            "dst": dst,
            "ws": "Personal",
            "true_from": gw.UNKNOWN,
            "true_until": gw.UNKNOWN,
            "seen_on": day,
            "source": source,
            "source_version": "fixture-v1",
            "basis": basis,
            "confidence": "high" if basis == "confirmed" else "low",
        }
        self.links.append(row)
        return row

    def analyze(self, *, enabled=True, workspace="Personal", **kwargs):
        gw.validate_all(self.nodes, self.links)
        return ga.analyze(self.nodes, self.links, [workspace], date(2026, 12, 28), enabled=enabled, **kwargs)

    def test_off_by_default_and_one_source_or_rule_links_are_not_findings(self):
        role = self.node("Role", "role")
        skill = self.node("Skill", "skill")
        work_a = self.node("Experience", "work-a")
        work_b = self.node("Experience", "work-b")
        proof_a = self.node("Evidence", "proof-a")
        proof_b = self.node("Evidence", "proof-b")
        self.edge("REQUIRES", role, skill, "fixture:one-source")
        self.edge("DEMONSTRATES", work_a, skill, "fixture:one-source")
        self.edge("SUPPORTED_BY", work_a, proof_a, "fixture:one-source")
        self.edge("DEMONSTRATES", work_b, skill, "fixture:one-source")
        self.edge("SUPPORTED_BY", work_b, proof_b, "fixture:one-source")
        self.edge("AT", role, self.node("Company", "company"), "fixture:rule-made")
        self.assertEqual(self.analyze(enabled=False), [])
        self.assertEqual(self.analyze(), [])

    def test_skill_finding_counts_independent_sources_not_duplicate_edges(self):
        role = self.node("Role", "role")
        skill = self.node("Skill", "skill")
        work_a = self.node("Experience", "work-a")
        work_b = self.node("Experience", "work-b")
        proof_a = self.node("Evidence", "proof-a")
        proof_b = self.node("Evidence", "proof-b")
        self.edge("REQUIRES", role, skill, "notion:roles")
        self.edge("DEMONSTRATES", work_a, skill, "contacts:experience")
        self.edge("SUPPORTED_BY", work_a, proof_a, "contacts:experience")
        self.edge("DEMONSTRATES", work_b, skill, "contacts:experience")
        self.edge("SUPPORTED_BY", work_b, proof_b, "contacts:experience")
        # This third link has a different date but the same source and adds no
        # independent evidence to the score.
        self.edge("SUPPORTED_BY", work_a, self.node("Evidence", "proof-extra"), "contacts:experience", "2026-12-03")
        [item] = [row for row in self.analyze() if row["finding_kind"] == "multi_job_skill_match"]
        self.assertEqual(item["count"], 2)
        self.assertEqual(item["score"], 2)
        self.assertEqual(item["sources"], ["contacts", "notion"])
        self.assertIn("Sample skill", item["sentence"])
        self.assertIn("review which example", item["sentence"])
        self.assertEqual(item["workspaces"], ["Personal"])
        self.assertTrue(item["sentence"].endswith("."))
        self.assertEqual(self.analyze(dismissed={item["key"]}), [])

    def test_repeat_contact_requires_repeated_meetings_and_target_workplace(self):
        person = self.node("Person", "person")
        company = self.node("Company", "company")
        role = self.node("Role", "role")
        meet_a = self.node("Meeting", "meeting-a")
        meet_b = self.node("Meeting", "meeting-b")
        self.edge("WORKS_AT", person, company, "contacts:linkedin-2026-09", "2026-09-01")
        self.edge("AT", role, company, "notion:target-companies", "2026-09-01")
        self.edge("ATTENDED", person, meet_a, "calendar:personal")
        self.edge("ATTENDED", person, meet_b, "calendar:work", "2026-12-02")
        [item] = [row for row in self.analyze() if row["finding_kind"] == "repeat_contact_at_target"]
        self.assertEqual(item["count"], 2)
        self.assertEqual(item["score"], 3)
        self.assertIn("Sample person", item["sentence"])
        self.assertIn("Sample company", item["sentence"])
        self.assertIn("review whether to reconnect", item["sentence"])
        self.assertIn("LinkedIn employment fact is 118 days old", item["sentence"])

    def test_industry_target_keeps_the_company_edge_proof(self):
        person = self.node("Person", "person")
        company = self.node("Company", "company")
        industry = self.node("Industry", "industry")
        role = self.node("Role", "role")
        meetings = [self.node("Meeting", f"meeting-{n}") for n in range(2)]
        self.edge("WORKS_AT", person, company, "contacts:employment")
        company_edge = self.edge("IN_INDUSTRY", company, industry, "contacts:industry")
        self.edge("IN_INDUSTRY", role, industry, "notion:target-industries")
        self.edge("ATTENDED", person, meetings[0], "calendar:personal")
        self.edge("ATTENDED", person, meetings[1], "calendar:work", "2026-12-02")
        [item] = [row for row in self.analyze() if row["finding_kind"] == "repeat_contact_at_target"]
        self.assertIn(company_edge["source"], {row["source"] for row in item["evidence"]})
        self.assertIn("Sample person", item["sentence"])
        self.assertIn("Sample company", item["sentence"])

    def test_an_employer_is_not_a_target_without_target_list_evidence(self):
        person = self.node("Person", "person")
        company = self.node("Company", "employer")
        role = self.node("Role", "past-role")
        meetings = [self.node("Meeting", f"meeting-{n}") for n in range(2)]
        self.edge("WORKS_AT", person, company, "contacts:employment")
        self.edge("AT", role, company, "notion:career-evidence")
        self.edge("ATTENDED", person, meetings[0], "calendar:personal")
        self.edge("ATTENDED", person, meetings[1], "calendar:work", "2026-12-02")
        self.assertFalse(any(row["finding_kind"] == "repeat_contact_at_target" for row in self.analyze()))

    def test_source_copies_and_calendar_accounts_do_not_count_as_separate_systems(self):
        person = self.node("Person", "person")
        company = self.node("Company", "company")
        role = self.node("Role", "role")
        meetings = [self.node("Meeting", f"meeting-{n}") for n in range(2)]
        self.edge("WORKS_AT", person, company, "contacts:employment")
        self.edge("AT", role, company, "notion:target-companies")
        self.edge("AT", self.node("Role", "other-role"), company, "drive:target-companies")
        self.edge("ATTENDED", person, meetings[0], "calendar:personal")
        self.edge("ATTENDED", person, meetings[1], "calendar:work", "2026-12-02")
        [item] = [row for row in self.analyze() if row["finding_kind"] == "repeat_contact_at_target"]
        self.assertEqual(item["sources"], ["calendar", "contacts", "target-companies"])
        self.assertEqual(item["score"], 3)

    def test_record_existence_without_a_dated_assertion_is_not_a_second_source(self):
        goal = self.node("Goal", "goal", source="notion:goals", status="In Progress")
        for number in range(3):
            meeting = self.node("Meeting", f"meeting-{number}")
            self.edge("ABOUT", meeting, goal, "calendar:personal", f"2026-12-0{number + 1}")
        self.assertFalse(any(row["finding_kind"] == "goal_activity_without_open_task" for row in self.analyze()))

    def test_adapter_call_shape_and_result_shape_match_proactive_hints(self):
        person = self.node("Person", "person")
        company = self.node("Company", "company")
        role = self.node("Role", "role")
        meetings = [self.node("Meeting", f"meeting-{n}") for n in range(2)]
        self.edge("WORKS_AT", person, company, "contacts:employment")
        self.edge("AT", role, company, "notion:target-companies")
        self.edge("ATTENDED", person, meetings[0], "calendar:personal")
        self.edge("ATTENDED", person, meetings[1], "calendar:work", "2026-12-02")
        gw.validate_all(self.nodes, self.links)
        found = gp.hints(partial(ga.analyze, enabled=True), self.nodes, self.links, ["Personal"], date(2026, 12, 28))
        self.assertTrue(found)
        self.assertTrue(
            all(row.get("kind") and row.get("score") and row.get("workspaces") and row.get("evidence") for row in found)
        )

    def test_findings_carry_every_field_the_briefing_reads_and_a_missing_one_is_dropped(self):
        person = self.node("Person", "person")
        company = self.node("Company", "company")
        role = self.node("Role", "role")
        meetings = [self.node("Meeting", f"meeting-{n}") for n in range(2)]
        self.edge("WORKS_AT", person, company, "contacts:employment")
        self.edge("AT", role, company, "notion:target-companies")
        self.edge("ATTENDED", person, meetings[0], "calendar:personal")
        self.edge("ATTENDED", person, meetings[1], "calendar:work", "2026-12-02")
        today = date(2026, 12, 28)
        found = gp.hints(partial(ga.analyze, enabled=True), self.nodes, self.links, ["Personal"], today)
        self.assertEqual(len(found), 1)
        self.assertIn("Next:", gp.text(found))  # the briefing text reads the fields without a KeyError
        raw = ga.analyze(self.nodes, self.links, ["Personal"], today, enabled=True)[0]
        for name in ("confirmed", "why_now", "effort", "next"):
            lacking = {k: v for k, v in raw.items() if k != name}
            self.assertEqual(
                gp.hints(lambda *a, row=lacking: [row], self.nodes, self.links, ["Personal"], today), [], name
            )

    def test_goal_patterns_need_cross_source_activity_and_open_task_evidence(self):
        goal_a = self.node("Goal", "goal-a", status="In Progress")
        meetings = [self.node("Meeting", f"meeting-{n}") for n in range(3)]
        for meeting, source in zip(meetings, ("calendar:one", "calendar:two", "calendar:one")):
            self.edge("ABOUT", meeting, goal_a, source)
        page = self.node("Page", "page-about-goal")
        self.edge("ABOUT", page, goal_a, "notion:goals", "2026-12-04")

        goal_b = self.node("Goal", "goal-b", status="In Progress")
        task = self.node("Task", "task-b", status="To Do")
        meeting = self.node("Meeting", "meeting-b")
        self.edge("PART_OF", task, goal_b, "jira:tasks")
        self.edge("ABOUT", meeting, goal_b, "calendar:personal", "2026-08-02")
        found = self.analyze()
        by_kind = {row["finding_kind"]: row for row in found}
        self.assertEqual(by_kind["goal_activity_without_open_task"]["count"], 4)
        self.assertEqual(by_kind["goal_task_without_activity"]["count"], 1)

        unknown_goal = self.node("Goal", "goal-unknown", status="In Progress")
        unknown_task = self.node("Task", "task-unknown", status=gw.UNKNOWN)
        for number, source in enumerate(("fixture:calendar", "fixture:granola", "fixture:calendar")):
            activity = self.node("Meeting", f"unknown-meeting-{number}")
            self.edge("ABOUT", activity, unknown_goal, source)
        self.edge("PART_OF", unknown_task, unknown_goal, "fixture:jira")
        found = self.analyze()
        self.assertFalse(any(unknown_goal in row["facts"] for row in found))

        quiet_goal = self.node("Goal", "goal-quiet", source="notion:goals", status="In Progress")
        open_task = self.node("Task", "task-quiet", source="jira:tasks", status="To Do")
        dated_activity = self.node("Page", "goal-activity")
        self.edge("PART_OF", open_task, quiet_goal, "jira:tasks", "2026-12-03")
        self.edge("ABOUT", dated_activity, quiet_goal, "notion:goals", "2026-08-04")
        [item] = [
            row
            for row in self.analyze()
            if row["finding_kind"] == "goal_task_without_activity" and quiet_goal in row["facts"]
        ]
        self.assertEqual(item["score"], 2)
        self.assertEqual(item["sources"], ["jira", "notion"])

    def test_goal_rule_stays_silent_when_an_open_ticket_is_moving(self):
        goal = self.node("Goal", "moving-goal", status="In Progress")
        task = self.node("Task", "moving-task", status="In Progress")
        meeting = self.node("Meeting", "old-meeting")
        self.edge("PART_OF", task, goal, "jira:jfm", "2026-08-01")
        self.edge("ABOUT", meeting, goal, "calendar:personal", "2026-08-02")
        self.assertFalse(any(row["finding_kind"] == "goal_task_without_activity" for row in self.analyze()))

    def test_synthetic_bridge_cluster_and_unused_experience_patterns_are_actionable(self):
        company_a = self.node("Company", "target-a")
        company_b = self.node("Company", "target-b")
        role_a = self.node("Role", "role-a")
        role_b = self.node("Role", "role-b")
        person = self.node("Person", "bridge-person")
        self.edge("AT", role_a, company_a, "notion:target-companies")
        self.edge("AT", role_b, company_b, "notion:target-companies")
        self.edge("WORKS_AT", person, company_a, "drive:people2", "2026-11-01")
        self.edge("WORKED_FOR", person, company_b, "drive:people2", "2026-10-01")

        former_a = self.node("Person", "former-a")
        former_b = self.node("Person", "former-b")
        self.edge("WORKED_FOR", former_a, company_a, "drive:people2", "2026-09-01")
        self.edge("WORKED_FOR", former_b, company_a, "drive:people2", "2026-10-01")

        skill = self.node("Skill", "sample-skill")
        unused_role = self.node("Role", "unused-role")
        unused_company = self.node("Company", "unused-target")
        experience = self.node("Experience", "sample-experience")
        outcome = self.node("Outcome", "sample-outcome")
        evidence = self.node("Evidence", "sample-evidence")
        work_evidence = self.node("Evidence", "work-evidence")
        self.edge("AT", unused_role, unused_company, "notion:target-companies")
        self.edge("REQUIRES", unused_role, skill, "notion:career-evidence")
        self.edge("DEMONSTRATES", experience, skill, "drive:people2", "2026-11-02")
        self.edge("LED_TO", experience, outcome, "drive:people2", "2026-11-03")
        self.edge("SUPPORTED_BY", outcome, evidence, "notion:career-evidence", "2026-11-04")
        self.edge("SUPPORTED_BY", experience, work_evidence, "notion:career-evidence", "2026-11-04")

        found = self.analyze()
        kinds = {row["finding_kind"] for row in found}
        self.assertTrue({"person_bridges_targets", "former_colleague_cluster", "unused_experience_fit"} <= kinds)
        for row in found:
            self.assertGreaterEqual(row["score"], 2)
            self.assertIn("dated assertions", row["sentence"])
            self.assertTrue(row["sources"] and row["dates"])

    def test_usefulness_ranking_caps_each_rule_at_six_of_twenty(self):
        rows = [
            {
                "key": f"skill-{n}",
                "finding_kind": "multi_job_skill_match",
                "priority": 40 - n,
                "score": 3,
                "count": 2,
                "dates": ["2026-12-01"],
            }
            for n in range(10)
        ]
        rows.extend(
            {
                "key": f"contact-{n}",
                "finding_kind": "repeat_contact_at_target",
                "priority": 30 - n,
                "score": 3,
                "count": 2,
                "dates": ["2026-12-01"],
            }
            for n in range(10)
        )
        rows.extend(
            {
                "key": f"goal-{n}",
                "finding_kind": "goal_task_without_activity",
                "priority": 20 - n,
                "score": 2,
                "count": 1,
                "dates": ["2026-11-01"],
            }
            for n in range(10)
        )
        rows.extend(
            {
                "key": f"company-{n}",
                "finding_kind": "company_across_sources",
                "priority": 10 - n,
                "score": 2,
                "count": 1,
                "dates": ["2026-10-01"],
            }
            for n in range(10)
        )
        with mock.patch.object(ga, "_cross_source_findings", return_value=rows):
            found = ga.analyze([], [], ["Personal"], date(2026, 12, 28), enabled=True)
        self.assertEqual(len(found), ga.MAX_FINDINGS)
        counts = {
            kind: sum(row["finding_kind"] == kind for row in found) for kind in {row["finding_kind"] for row in found}
        }
        self.assertLessEqual(max(counts.values()), ga.PER_RULE)

    def test_company_finding_needs_two_source_categories(self):
        company = self.node("Company", "company")
        role = self.node("Role", "role")
        meeting = self.node("Meeting", "meeting")
        self.edge("AT", role, company, "notion:role-source")
        self.edge("ABOUT", meeting, company, "calendar:meeting-source")
        self.assertFalse(any(row["finding_kind"] == "company_across_sources" for row in self.analyze()))

        self.links[-1]["source"] = "gmail:messages"
        self.links[-2]["source"] = "notion:career-evidence"
        [item] = [row for row in self.analyze() if row["finding_kind"] == "company_across_sources"]
        self.assertEqual(item["count"], 2)

    def test_inferred_and_name_match_edges_never_supply_evidence(self):
        company = self.node("Company", "company")
        role = self.node("Role", "role")
        meeting = self.node("Meeting", "meeting")
        self.edge("AT", role, company, "notion:targets", basis="inferred")
        self.edge("ABOUT", meeting, company, "calendar:people2-name-match")
        self.assertFalse(self.analyze())

    def test_workspace_cap_accepts_ten_thousand_real_shape_rows(self):
        self.nodes = [
            {
                "kind": "Project",
                "ws": "Personal",
                "key": f"{1:016x}",
                "source": "fixture:bounded",
                "source_version": "fixture-v1",
                "name": "Sample project",
            },
            *[
                {
                    "kind": "Task",
                    "ws": "Personal",
                    "key": f"{number:016x}",
                    "source": "fixture:bounded",
                    "source_version": "fixture-v1",
                    "name": "Sample task",
                    "status": "To Do",
                }
                for number in range(2, 10_001)
            ],
        ]
        ids = [gw.record_id(node) for node in self.nodes]
        self.links = [
            {
                "type": "PART_OF",
                "src": left,
                "dst": right,
                "ws": "Personal",
                "true_from": gw.UNKNOWN,
                "true_until": gw.UNKNOWN,
                "seen_on": "2026-12-01",
                "source": "fixture:bounded-links",
                "source_version": "fixture-v1",
                "basis": "confirmed",
                "confidence": "high",
            }
            for left in ids[1:]
            for right in ids[:1]
        ]
        gw.validate_all(self.nodes, self.links)
        self.assertEqual(self.analyze(), [])

    def test_over_cap_and_cross_workspace_rows_fail_closed(self):
        self.nodes = [
            {
                "kind": "Project",
                "ws": "Personal",
                "key": f"{n:016x}",
                "source": "fixture:cap",
                "source_version": "fixture-v1",
                "name": "Sample",
            }
            for n in range(1, ga.MAX_RECORDS + 2)
        ]
        with self.assertRaisesRegex(gi.Refused, "records"):
            ga.analyze(self.nodes, [], ["Personal"], date(2026, 12, 28), enabled=True)
        self.nodes = [
            {
                "kind": "Project",
                "ws": "Personal",
                "key": "a" * 16,
                "source": "fixture:a",
                "source_version": "fixture-v1",
                "name": "Sample",
            },
            {
                "kind": "Project",
                "ws": "Bytalos",
                "key": "b" * 16,
                "source": "fixture:b",
                "source_version": "fixture-v1",
                "name": "Sample",
            },
        ]
        with self.assertRaisesRegex(gi.Failed, "ROW_OUTSIDE_SCOPE"):
            ga.analyze(self.nodes, [], ["Personal"], date(2026, 12, 28), enabled=True)


if __name__ == "__main__":
    unittest.main()
