"""Made-up workspace rows prove bounded, independent-source analytics."""

import unittest

from lifeos.platform.graph import graph_analytics as ga, graph_index as gi, graph_life_key, graph_workspace as gw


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
        return ga.analyze(self.nodes, self.links, workspace=workspace, enabled=enabled, **kwargs)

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
        self.edge("REQUIRES", role, skill, "fixture:targets")
        self.edge("DEMONSTRATES", work_a, skill, "fixture:career")
        self.edge("SUPPORTED_BY", work_a, proof_a, "fixture:career")
        self.edge("DEMONSTRATES", work_b, skill, "fixture:career")
        self.edge("SUPPORTED_BY", work_b, proof_b, "fixture:career")
        # This third link has a different date but the same source and adds no
        # independent evidence to the score.
        self.edge("SUPPORTED_BY", work_a, self.node("Evidence", "proof-extra"), "fixture:career", "2026-12-03")
        [item] = [row for row in self.analyze() if row["kind"] == "multi_job_skill_match"]
        self.assertEqual(item["count"], 2)
        self.assertEqual(item["score"], 2)
        self.assertEqual(item["sources"], ["fixture:career", "fixture:targets"])
        self.assertIn("2026-12-01", item["sentence"])
        self.assertIn("fixture:career", item["sentence"])
        self.assertTrue(item["sentence"].endswith("."))
        self.assertNotIn("Sample", item["sentence"])
        self.assertEqual(self.analyze(dismissed={item["key"]}), [])

    def test_repeat_contact_requires_repeated_meetings_and_target_workplace(self):
        person = self.node("Person", "person")
        company = self.node("Company", "company")
        role = self.node("Role", "role")
        meet_a = self.node("Meeting", "meeting-a")
        meet_b = self.node("Meeting", "meeting-b")
        self.edge("WORKS_AT", person, company, "fixture:career")
        self.edge("AT", role, company, "fixture:targets")
        self.edge("ATTENDED", person, meet_a, "fixture:calendar")
        self.edge("ATTENDED", person, meet_b, "fixture:calendar", "2026-12-02")
        [item] = [row for row in self.analyze() if row["kind"] == "repeat_contact_at_target"]
        self.assertEqual(item["count"], 2)
        self.assertEqual(item["score"], 3)

    def test_goal_patterns_need_cross_source_activity_and_open_task_evidence(self):
        goal_a = self.node("Goal", "goal-a", status="In Progress")
        meetings = [self.node("Meeting", f"meeting-{n}") for n in range(3)]
        for meeting, source in zip(meetings, ("fixture:calendar", "fixture:granola", "fixture:calendar"), strict=True):
            self.edge("ABOUT", meeting, goal_a, source)

        goal_b = self.node("Goal", "goal-b", status="In Progress")
        task = self.node("Task", "task-b", status="To Do")
        meeting = self.node("Meeting", "meeting-b")
        self.edge("PART_OF", task, goal_b, "fixture:jira")
        self.edge("ABOUT", meeting, goal_b, "fixture:calendar", "2026-12-02")
        found = self.analyze()
        by_kind = {row["kind"]: row for row in found}
        self.assertEqual(by_kind["goal_activity_without_open_task"]["count"], 3)
        self.assertEqual(by_kind["goal_task_without_activity"]["count"], 1)

        unknown_goal = self.node("Goal", "goal-unknown", status="In Progress")
        unknown_task = self.node("Task", "task-unknown", status=gw.UNKNOWN)
        for number, source in enumerate(("fixture:calendar", "fixture:granola", "fixture:calendar")):
            activity = self.node("Meeting", f"unknown-meeting-{number}")
            self.edge("ABOUT", activity, unknown_goal, source)
        self.edge("PART_OF", unknown_task, unknown_goal, "fixture:jira")
        found = self.analyze()
        self.assertFalse(any(unknown_goal in row["facts"] for row in found))

        quiet_goal = self.node("Goal", "goal-quiet", source="fixture:notion-goals", status="In Progress")
        open_task = self.node("Task", "task-quiet", source="fixture:jira", status="To Do")
        self.edge("PART_OF", open_task, quiet_goal, "fixture:jira", "2026-12-03")
        [item] = [
            row for row in self.analyze() if row["kind"] == "goal_task_without_activity" and quiet_goal in row["facts"]
        ]
        self.assertEqual(item["score"], 2)
        self.assertEqual(item["sources"], ["fixture:jira", "fixture:notion-goals"])

    def test_company_finding_needs_two_source_categories(self):
        company = self.node("Company", "company")
        role = self.node("Role", "role")
        meeting = self.node("Meeting", "meeting")
        self.edge("AT", role, company, "fixture:role-source")
        self.edge("ABOUT", meeting, company, "fixture:meeting-source")
        self.assertFalse(any(row["kind"] == "company_across_sources" for row in self.analyze()))

        self.links[-1]["source"] = "calendar:meetings"
        self.links[-2]["source"] = "notion:career-evidence"
        [item] = [row for row in self.analyze() if row["kind"] == "company_across_sources"]
        self.assertEqual(item["count"], 2)

    def test_inferred_and_name_match_edges_never_supply_evidence(self):
        company = self.node("Company", "company")
        role = self.node("Role", "role")
        meeting = self.node("Meeting", "meeting")
        self.edge("AT", role, company, "fixture:targets", basis="inferred")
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
            ga.analyze(self.nodes, [], workspace="Personal", enabled=True)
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
            ga.analyze(self.nodes, [], workspace="Personal", enabled=True)


if __name__ == "__main__":
    unittest.main()
