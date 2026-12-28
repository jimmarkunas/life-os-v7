"""Made-up workspace rows prove bounded, independent-source analytics."""

import unittest
from datetime import date
from functools import partial

from lifeos.platform.graph import (
    graph_analytics as ga,
    graph_index as gi,
    graph_life_key,
    graph_proactive as gp,
    graph_workspace as gw,
    graph_workspace_sources as gws,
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
        self.assertGreaterEqual(item["score"], 3)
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
        [item] = [row for row in self.analyze() if row["finding_kind"] == "person_at_target"]
        self.assertEqual(item["count"], 2)
        self.assertGreaterEqual(item["score"], 5)
        self.assertIn("Sample person", item["sentence"])
        self.assertIn("Sample company", item["sentence"])
        self.assertIn("review whether to reconnect", item["sentence"])
        self.assertIn("LinkedIn employment fact is 118 days old", item["sentence"])

    def test_target_company_source_wins_in_both_orders_and_keeps_linkedin_evidence(self):
        person = self.node("Person", "target-contact", source="contacts:linkedin-2026-09")
        company = self.node("Company", "target-company", source="contacts:linkedin-2026-09")
        linkedin_company = self.nodes[-1]
        target_company = {**linkedin_company, "source": "notion:target-companies", "source_version": "2026-12-20"}
        self.edge("WORKS_AT", person, company, "contacts:linkedin-2026-09", "2026-12-22")
        person_row = self.nodes[-2]
        link_rows = list(self.links)

        for batches in (
            [([target_company], [], []), ([person_row, linkedin_company], link_rows, [])],
            [([person_row, linkedin_company], link_rows, []), ([target_company], [], [])],
        ):
            records, links, rejected, _ = gws.combine(batches)
            self.assertEqual(rejected, [])
            [merged_company] = [row for row in records if row["kind"] == "Company"]
            self.assertEqual(merged_company["source"], "notion:target-companies")
            self.assertEqual(merged_company["source_version"], "2026-12-20")
            findings = ga.analyze(records, links, ["Personal"], date(2026, 12, 28), enabled=True)
            [finding] = [row for row in findings if row["finding_kind"] == "person_at_target"]
            self.assertEqual(finding["sources"], ["contacts", "target-companies"])
            self.assertIn(
                {
                    "source": "contacts:linkedin-2026-09",
                    "source_version": "fixture-v1",
                    "date": "2026-12-22",
                    "seen": "2026-12-22",
                },
                finding["evidence"],
            )

        ordinary_person = {**person_row, "key": graph_life_key.key("person", "ordinary-contact")}
        ordinary_company = {**linkedin_company, "key": graph_life_key.key("company", "ordinary-company")}
        ordinary_link = {
            **link_rows[0],
            "src": gw.record_id(ordinary_person),
            "dst": gw.record_id(ordinary_company),
        }
        records, links, rejected, _ = gws.combine([([ordinary_person, ordinary_company], [ordinary_link], [])])
        self.assertEqual(rejected, [])
        self.assertFalse(
            any(
                row["finding_kind"] == "person_at_target"
                for row in ga.analyze(records, links, ["Personal"], date(2026, 12, 28), enabled=True)
            )
        )

    def test_career_employer_link_does_not_make_a_company_a_target(self):
        person = self.node("Person", "ordinary-person")
        company = self.node("Company", "ordinary-employer")
        role = self.node("Role", "past-role")
        person_id = person
        self.edge("WORKS_AT", person, company, "contacts:people2")
        self.edge("AT", role, company, "notion:career-evidence")
        self.assertFalse(any(person_id in row["facts"] for row in self.analyze()))

    def test_industry_target_keeps_the_company_edge_proof(self):
        person = self.node("Person", "person")
        company = self.node("Company", "company")
        industry = self.node("Industry", "industry")
        role = self.node("Role", "role")
        meetings = [self.node("Meeting", f"meeting-{n}") for n in range(2)]
        self.edge("WORKS_AT", person, company, "contacts:employment")
        company_edge = self.edge("IN_INDUSTRY", company, industry, "contacts:industry")
        self.edge("IN_INDUSTRY", role, industry, "notion:target-companies")
        self.edge("ATTENDED", person, meetings[0], "calendar:personal")
        self.edge("ATTENDED", person, meetings[1], "calendar:work", "2026-12-02")
        [item] = [row for row in self.analyze() if row["finding_kind"] == "person_at_target"]
        self.assertIn(company_edge["source"], {row["source"] for row in item["evidence"]})
        self.assertIn("Sample person", item["sentence"])
        self.assertIn("Sample company", item["sentence"])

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
        [item] = [row for row in self.analyze() if row["finding_kind"] == "person_at_target"]
        self.assertEqual(item["sources"], ["calendar", "contacts", "target-companies"])
        self.assertGreaterEqual(item["score"], 5)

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
        self.edge("ABOUT", meeting, goal_b, "calendar:personal", "2026-12-02")
        found = self.analyze()
        by_kind = {row["finding_kind"]: row for row in found}
        self.assertEqual(by_kind["goal_activity_without_open_task"]["count"], 4)
        self.assertFalse(any(row["finding_kind"] == "goal_task_without_activity" for row in found))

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
        self.edge("ABOUT", dated_activity, quiet_goal, "notion:goals", "2026-12-04")
        self.assertFalse(
            any(
                row["finding_kind"] == "goal_no_open_task_no_recent_activity" and quiet_goal in row["facts"]
                for row in self.analyze()
            )
        )  # a recent dated activity and any open task keep the inactivity rule quiet

    def test_a_goal_with_no_open_task_and_only_old_dated_activity_is_actionable(self):
        goal = self.node("Goal", "stale-goal", status="In Progress")
        page = self.node("Page", "old-review")
        done = self.node("Task", "done-task", status="Done")
        self.edge("ABOUT", page, goal, "notion:goals", "2026-10-01")
        self.edge("PART_OF", done, goal, "jira:jfm", "2026-10-02")
        [item] = [row for row in self.analyze() if row["finding_kind"] == "goal_no_open_task_no_recent_activity"]
        self.assertIn("no open task", item["sentence"])
        self.assertIn("2026-10-02", item["sentence"])

    def test_project_derived_goal_finding_keeps_the_dated_supports_link(self):
        goal = self.node("Goal", "project-goal", status="In Progress")
        project = self.node("Project", "project")
        support = self.edge("SUPPORTS", project, goal, "jira:jfm", "2026-10-01")
        for number, source in enumerate(("calendar:meetings", "notion:projects", "calendar:meetings")):
            meeting = self.node("Meeting", f"project-meeting-{number}")
            self.edge("ABOUT", meeting, project, source, f"2026-10-0{number + 1}")
        [finding] = [
            row
            for row in self.analyze()
            if row["finding_kind"] == "goal_activity_without_open_task" and goal in row["facts"]
        ]
        self.assertIn(
            {
                "source": support["source"],
                "source_version": support["source_version"],
                "date": support["seen_on"],
                "seen": support["seen_on"],
            },
            finding["evidence"],
        )

    def test_target_person_goal_employer_and_unused_experience_findings_use_only_explicit_links(self):
        person = self.node("Person", "contact", source="contacts:people2", name="Ada Sample")
        target_a = self.node("Company", "target-a", source="notion:target-companies", name="Northstar Sample")
        target_b = self.node("Company", "target-b", source="notion:target-companies", name="Southridge Sample")
        role_a = self.node("Role", "target-role-a", source="notion:target-companies", name="Sample role one")
        role_b = self.node("Role", "target-role-b", source="notion:target-companies", name="Sample role two")
        goal = self.node("Goal", "career-goal", source="jira:jfm", name="Sample growth goal", status="In Progress")
        self.edge("WORKS_AT", person, target_a, "contacts:people2", "2026-12-10")
        self.edge("WORKS_AT", person, target_b, "contacts:people2", "2026-12-11")
        self.edge("AT", role_a, target_a, "notion:target-companies")
        self.edge("AT", role_b, target_b, "notion:target-companies")
        self.edge("SUPPORTS", role_a, goal, "jira:jfm")

        industry = self.node("Industry", "target-industry", source="notion:career-evidence", name="Sample industry")
        past_company = self.node("Company", "past-company", source="contacts:people2", name="Prior Sample Co")
        past_person_a = self.node("Person", "prior-a", source="contacts:people2", name="Bea Sample")
        past_person_b = self.node("Person", "prior-b", source="contacts:people2", name="Cal Sample")
        target_role_industry = self.node(
            "Role", "industry-role", source="notion:target-companies", name="Sample industry role"
        )
        self.edge("WORKED_FOR", past_person_a, past_company, "contacts:people2", "2026-08-01")
        self.links[-1]["true_until"] = "2026-08-01"
        self.edge("WORKED_FOR", past_person_b, past_company, "contacts:people2", "2026-08-02")
        self.links[-1]["true_until"] = "2026-08-02"
        self.edge("IN_INDUSTRY", past_company, industry, "notion:career-evidence")
        self.edge("IN_INDUSTRY", target_role_industry, industry, "notion:target-companies")

        skill = self.node("Skill", "sample-skill", source="notion:career-evidence", name="Sample skill")
        experience = self.node(
            "Experience", "sample-experience", source="notion:career-evidence", name="Sample experience"
        )
        evidence = self.node("Evidence", "sample-evidence", source="notion:career-evidence", name="Sample evidence")
        unused_goal = self.node("Goal", "skill-goal", source="jira:jfm", name="Sample skill goal", status="In Progress")
        self.edge("DEMONSTRATES", experience, skill, "notion:career-evidence")
        self.edge("SUPPORTED_BY", experience, evidence, "notion:career-evidence")
        self.edge("REQUIRES", unused_goal, skill, "jira:jfm")
        # An unrelated experience with a similar title is not a match.
        self.node("Experience", "name-only", source="notion:career-evidence", name="Sample skill goal work")

        found = self.analyze()
        by_rule = {
            rule: [row for row in found if row["finding_kind"] == rule]
            for rule in {row["finding_kind"] for row in found}
        }
        self.assertTrue(
            any(
                "Ada Sample" in row["sentence"] and "WORKS_AT" in row["sentence"] for row in by_rule["person_at_target"]
            )
        )
        self.assertTrue(
            any(
                "Northstar Sample" in row["sentence"] and "Southridge Sample" in row["sentence"]
                for row in by_rule["person_links_target_companies"]
            )
        )
        self.assertTrue(any("Sample growth goal" in row["sentence"] for row in by_rule["person_links_company_goal"]))
        self.assertTrue(
            any(
                "2 past-employer" in row["sentence"] and "Sample industry" in row["sentence"]
                for row in by_rule["industry_employer_cluster"]
            )
        )
        self.assertTrue(
            any(
                "Sample experience" in row["sentence"] and "Sample skill goal" in row["sentence"]
                for row in by_rule["unused_experience_fit"]
            )
        )
        self.assertFalse(any("name-only" in " ".join(row["facts"]) for row in found))

    def test_twenty_findings_and_no_kind_gives_more_than_six_while_others_fill_the_places(self):
        for number in range(6):
            person = self.node("Person", f"person-{number}", source="contacts:people2", name=f"Person Sample {number}")
            company = self.node(
                "Company", f"company-{number}", source="notion:target-companies", name=f"Target Sample {number}"
            )
            role = self.node("Role", f"role-{number}", source="notion:target-companies", name=f"Role Sample {number}")
            goal = self.node(
                "Goal", f"goal-{number}", source="jira:jfm", name=f"Goal Sample {number}", status="In Progress"
            )
            self.edge("WORKS_AT", person, company, "contacts:people2", "2026-12-20")
            self.edge("AT", role, company, "notion:target-companies")
            self.edge("SUPPORTS", role, goal, "jira:jfm")

            skill = self.node(
                "Skill", f"skill-{number}", source="notion:career-evidence", name=f"Skill Sample {number}"
            )
            experience = self.node(
                "Experience",
                f"experience-{number}",
                source="notion:career-evidence",
                name=f"Experience Sample {number}",
            )
            evidence = self.node(
                "Evidence", f"evidence-{number}", source="notion:career-evidence", name=f"Evidence Sample {number}"
            )
            need = self.node(
                "Goal", f"need-{number}", source="jira:jfm", name=f"Need Sample {number}", status="In Progress"
            )
            self.edge("DEMONSTRATES", experience, skill, "notion:career-evidence", "2026-12-20")
            self.edge("SUPPORTED_BY", experience, evidence, "notion:career-evidence", "2026-12-20")
            self.edge("REQUIRES", need, skill, "jira:jfm", "2026-12-21")

        for number in range(2):
            industry = self.node(
                "Industry", f"industry-{number}", source="notion:career-evidence", name=f"Industry Sample {number}"
            )
            company = self.node(
                "Company", f"past-company-{number}", source="contacts:people2", name=f"Prior Sample {number}"
            )
            role = self.node(
                "Role", f"industry-role-{number}", source="notion:target-companies", name=f"Industry Role {number}"
            )
            self.edge("IN_INDUSTRY", company, industry, "notion:career-evidence", "2026-12-20")
            self.edge("IN_INDUSTRY", role, industry, "notion:target-companies", "2026-12-21")
            for person_number in range(2):
                person = self.node(
                    "Person",
                    f"past-person-{number}-{person_number}",
                    source="contacts:people2",
                    name=f"Past Person {number}-{person_number}",
                )
                self.edge("WORKED_FOR", person, company, "contacts:people2", "2026-10-01")
                self.links[-1]["true_until"] = "2026-10-01"

        found = self.analyze()
        self.assertEqual(len(found), 20)
        counts = {}
        for row in found:
            counts[row["finding_kind"]] = counts.get(row["finding_kind"], 0) + 1
        self.assertTrue(all(count <= 6 for count in counts.values()), counts)
        self.assertEqual(counts["person_at_target"], 6)
        self.assertEqual(counts["person_links_company_goal"], 6)
        self.assertEqual(counts["unused_experience_fit"], 6)
        self.assertEqual(counts["industry_employer_cluster"], 2)

    def test_places_left_after_each_kind_had_its_share_go_to_the_next_best_of_any_kind(self):
        for number in range(24):
            person = self.node("Person", f"person-{number}", source="contacts:people2", name=f"Person Sample {number}")
            company = self.node(
                "Company", f"company-{number}", source="notion:target-companies", name=f"Target Sample {number}"
            )
            role = self.node("Role", f"role-{number}", source="notion:target-companies", name=f"Role Sample {number}")
            self.edge("WORKS_AT", person, company, "contacts:people2", "2026-12-20")
            self.edge("AT", role, company, "notion:target-companies")
        alone = self.analyze()
        self.assertEqual([row["finding_kind"] for row in alone], ["person_at_target"] * 20)
        self.assertEqual(len({row["key"] for row in alone}), 20)
        skill = self.node("Skill", "skill", source="notion:career-evidence", name="Skill Sample")
        experience = self.node("Experience", "exp", source="notion:career-evidence", name="Experience Sample")
        evidence = self.node("Evidence", "evidence", source="notion:career-evidence", name="Evidence Sample")
        need = self.node("Goal", "need", source="jira:jfm", name="Need Sample", status="In Progress")
        self.edge("DEMONSTRATES", experience, skill, "notion:career-evidence", "2026-12-20")
        self.edge("SUPPORTED_BY", experience, evidence, "notion:career-evidence", "2026-12-20")
        self.edge("REQUIRES", need, skill, "jira:jfm", "2026-12-21")
        both = [row["finding_kind"] for row in self.analyze()]
        self.assertEqual((len(both), both[:7].count("person_at_target"), both[7:]), (20, 6, ["person_at_target"] * 13))
        self.assertIn("unused_experience_fit", both[:7])  # the other kind has its place before any is filled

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
        self.edge("ABOUT", meeting, company, "calendar:people2-name-match", basis="inferred")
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
