"""Made-up Career Evidence and Jira Epic rows for the workspace graph."""

import unittest

from lifeos.platform.graph import graph_workspace as gw, graph_workspace_exclude as exclude
from lifeos.platform.graph.graph_life_key import id_key
from lifeos.platform.graph.graph_sources import SourceError
from lifeos.sources.pipeline import graph_workspace_career as career
from lifeos.sources.pipeline import graph_workspace_jira as projects

TODAY = "2026-12-27"


def rich(value):
    return {"rich_text": [{"plain_text": value}]} if value else {"rich_text": []}


def career_row(ident="made-up-row", **changes):
    props = {
        "Employer or client": {"title": [{"plain_text": "Made-up employer"}]},
        "Role and level": rich("Made-up role"),
        "Industry": rich("Made-up industry"),
        "Programs delivered": rich("Made-up experience"),
        "Outcomes": rich("Made-up outcome"),
        "Source links": rich("Made-up evidence"),
        "Systems and tools": rich("Made-up skill"),
        "Status": {"select": {"name": "Reviewed"}},
        "On resume": {"select": {"name": "Yes"}},
        "Dates (start and end)": {"rich_text": []},
        "Scale (team size, budget, users)": rich(""),
        "Jim's review": rich(""),
    }
    props.update(changes)
    return {"id": ident, "last_edited_time": "2026-12-26T12:00:00Z", "properties": props}


def epic(key, summary, category="new", status="To Do", due=None, links=()):
    return {
        "key": key,
        "fields": {
            "summary": summary,
            "status": {"name": status, "statusCategory": {"key": category}},
            "duedate": due,
            "labels": [],
            "issuelinks": list(links),
        },
    }


def task(key, parent, summary="Made-up task", due="2027-01-10"):
    return {
        "key": key,
        "fields": {
            "summary": summary,
            "status": {"name": "To Do", "statusCategory": {"key": "new"}},
            "duedate": due,
            "parent": {"key": parent},
        },
    }


class Jira:
    def __init__(self, epics, tasks, subtasks=()):
        self.epics, self.tasks, self.subtasks = epics, tasks, list(subtasks)
        self.fields = []
        self.queries = []

    def get(self, _path, params):
        self.fields.append(params["fields"])
        jql = params["jql"]
        self.queries.append(jql)
        if "issuetype = Epic" in jql:
            rows = self.epics
        elif any(row["key"] in jql for row in self.epics):
            rows = self.tasks
        else:
            rows = self.subtasks
        return {"issues": rows, "isLast": True}


class CareerReader(unittest.TestCase):
    def test_row_columns_make_stable_experience_evidence_and_outcome_links(self):
        made, links, rejected = career.records([career_row()], TODAY)
        self.assertEqual(rejected, [])
        self.assertEqual(
            {row["kind"] for row in made},
            {"Goal", "Company", "Role", "Industry", "Skill", "Experience", "Evidence", "Outcome"},
        )
        by_kind = {kind: next(row for row in made if row["kind"] == kind) for kind in {r["kind"] for r in made}}
        self.assertEqual(by_kind["Experience"]["name"], "Made-up experience")
        self.assertEqual(by_kind["Evidence"]["name"], "Made-up employer")
        self.assertEqual(by_kind["Outcome"]["name"], "Made-up outcome")
        pairs = {(edge["type"], gw.kind_of(edge["src"]), gw.kind_of(edge["dst"])) for edge in links}
        self.assertTrue(
            {
                ("AT", "Experience", "Company"),
                ("USES", "Role", "Skill"),
                ("DEMONSTRATES", "Experience", "Skill"),
                ("SUPPORTED_BY", "Experience", "Evidence"),
                ("SUPPORTED_BY", "Outcome", "Evidence"),
                ("LED_TO", "Experience", "Outcome"),
            }.issubset(pairs)
        )
        supports = next(edge for edge in links if edge["type"] == "SUPPORTS")
        self.assertEqual((supports["basis"], supports["confidence"]), ("inferred", "medium"))
        gw.validate_all(made, links)
        again, again_links, again_rejected = career.records([career_row()], TODAY)
        self.assertEqual(
            ([gw.record_id(r) for r in made], links, rejected),
            ([gw.record_id(r) for r in again], again_links, again_rejected),
        )

    def test_a_company_is_tied_to_its_industry_as_a_guess(self):
        rows, links = career.records([career_row()], TODAY)[:2]
        by_kind = {(e["type"], e["basis"]) for e in links if e["type"] == "IN_INDUSTRY"}
        self.assertEqual(by_kind, {("IN_INDUSTRY", "confirmed"), ("IN_INDUSTRY", "inferred")})
        inferred = next(e for e in links if e["type"] == "IN_INDUSTRY" and e["basis"] == "inferred")
        self.assertTrue(inferred["src"].split("/", 1)[1].startswith("Company:"))
        gw.validate_all(rows, links)

    def test_existing_review_filter_remains_in_force(self):
        draft = career_row(**{"Status": {"select": {"name": "Draft"}}})
        no_resume = career_row(**{"On resume": {"select": {"name": "No"}}})
        made, links, rejected = career.records([draft, no_resume], TODAY)
        self.assertEqual((made, links, rejected), ([], [], []))

    def test_own_words_about_the_work_stay_in(self):
        both = (
            "Built a proprietary orchard planner",
            "The lantern demo is confidential by design",
            "the sample job asks id-token: read",
            "re:Madeup training",
            "re:MADEUP training",
        )
        for value in both + ("A lesson on good passwords", "The lantern demo holds no secret"):
            with self.subTest(value=value):
                if value in both:
                    _, _, rejected = career.records([career_row(**{"Outcomes": rich(value)})], TODAY)
                    self.assertEqual(rejected, [])
                row = task("JFM-201", "JFM-101")
                row["fields"]["description"] = value
                rows, _, rejected = projects.records(Jira([epic("JFM-101", "Made-up epic")], [row]), TODAY)
                self.assertEqual(rejected, [])
                self.assertTrue(any(r["kind"] == "Task" for r in rows))

    def test_own_rows_still_leave_out_mail_secrets_and_client_records(self):
        out = (
            ("TGP made-up hub", "TGP_LEFT_OUT"),
            ("Re: made-up offer", "EMAIL_TEXT_LEFT_OUT"),
            ("re: Madeup offer", "EMAIL_TEXT_LEFT_OUT"),
            ("re:Re: made-up offer", "EMAIL_TEXT_LEFT_OUT"),
            ("re:Fwd: made-up offer", "EMAIL_TEXT_LEFT_OUT"),
            ("re:Antw: made-up offer", "EMAIL_TEXT_LEFT_OUT"),
            ("The password is made-up1", "SECRET_LEFT_OUT"),
            ("token: made-up1", "SECRET_LEFT_OUT"),
            ("Signed under NDA", "CLIENT_RECORD_LEFT_OUT"),
            ("Made-up work (confidential)", "CLIENT_RECORD_LEFT_OUT"),
            ("Confidential: made-up engagement", "CLIENT_RECORD_LEFT_OUT"),
        )
        for value, code in out:
            with self.subTest(value=value):
                _, _, rejected = career.records([career_row(**{"Outcomes": rich(value)})], TODAY)
                self.assertEqual([r["reason"] for r in rejected], [code])

    def test_a_secret_split_from_its_label_is_not_stored(self):
        cases = (
            {"Systems and tools": rich("Password, x1made")},
            {"Industry": rich("API key; x1made")},
            {"Systems and tools": rich("Password\nx1made")},
            {"Scale (team size, budget, users)": rich("password"), "Systems and tools": rich("x1made")},
            {"Outcomes": rich("x1made " + "orchard " * 40 + "password")},
        )
        for changes in cases:
            with self.subTest(changes=list(changes)):
                made, _, rejected = career.records([career_row(**changes)], TODAY)
                self.assertEqual((made, [r["reason"] for r in rejected]), ([], ["SECRET_LEFT_OUT"]))
        long_title = "x1made " + "orchard " * 40 + "password"
        row = task("JFM-201", "JFM-101", long_title)
        rows, _, rejected = projects.records(Jira([epic("JFM-101", "Made-up epic")], [row]), TODAY)
        self.assertEqual([r["reason"] for r in rejected], ["SECRET_LEFT_OUT"])
        self.assertFalse(any(r["kind"] == "Task" for r in rows))

    def test_other_sources_keep_the_old_rules(self):
        self.assertEqual(exclude.left_out({"name": "re:Madeup training"}), "EMAIL_TEXT_LEFT_OUT")
        self.assertEqual(exclude.left_out({"name": "id-token: read"}), "SECRET_LEFT_OUT")
        self.assertIsNone(exclude.record_left_out({"source": career.SOURCE, "name": "re:MADEUP training"}))
        self.assertEqual(
            exclude.record_left_out({"source": "made-up", "name": "re:MADEUP training"}), "EMAIL_TEXT_LEFT_OUT"
        )

    def test_a_reviewed_row_with_no_job_title_keeps_its_job_and_skill(self):
        made, links, _ = career.records([career_row(**{"Role and level": rich("")})], TODAY)
        role = next(r for r in made if r["kind"] == "Role")
        self.assertNotIn("name", role)
        self.assertEqual(
            {e["type"] for e in links if e["src"] == gw.record_id(role)}, {"AT", "SUPPORTS", "IN_INDUSTRY", "USES"}
        )
        gw.validate_node(role)

    def test_raw_exclusions_run_before_any_career_title_is_kept(self):
        cases = (
            ("TGP raw text", "TGP_LEFT_OUT"),
            ("TPG raw text", "TGP_LEFT_OUT"),
            ("Subject: made-up mail", "EMAIL_TEXT_LEFT_OUT"),
            ("Secret: made-up value", "SECRET_LEFT_OUT"),
            ("Account number 123456789", "SECRET_LEFT_OUT"),
            ("Confidential client record", "CLIENT_RECORD_LEFT_OUT"),
            ("Bytalos row", "WORKSPACE_UNCLEAR"),
        )
        for value, code in cases:
            with self.subTest(code=code):
                made, links, rejected = career.records([career_row(**{"Outcomes": rich(value)})], TODAY)
                self.assertEqual((made, links), ([], []))
                self.assertEqual([row["reason"] for row in rejected], [code])

    def test_notion_addresses_do_not_turn_an_ordinary_source_link_into_a_secret(self):
        notion_address = "https://www.notion.so/Made-up-evidence-title-1234567890abcdef1234567890abcdef"
        row = career_row(**{"Source links": {"rich_text": [{"plain_text": notion_address, "href": notion_address}]}})
        row["url"] = notion_address
        made, _, rejected = career.records([row], TODAY)
        self.assertEqual(rejected, [])
        evidence = next(record for record in made if record["kind"] == "Evidence")
        self.assertEqual(evidence["name"], "Made-up employer")

    def test_company_keys_join_legal_suffix_punctuation_and_spacing_but_keep_different_firms(self):
        first = career_row(
            "made-up-company-1", **{"Employer or client": {"title": [{"plain_text": "Made-up Harbor LLC"}]}}
        )
        same = career_row(
            "made-up-company-2", **{"Employer or client": {"title": [{"plain_text": "Made Up Harbor, L.L.C."}]}}
        )
        distinct = career_row(
            "made-up-company-3", **{"Employer or client": {"title": [{"plain_text": "Made Up Harbor Group, L.L.C."}]}}
        )
        made, _, rejected = career.records([first, same, distinct], TODAY)
        companies = [record for record in made if record["kind"] == "Company"]
        self.assertEqual(rejected, [])
        self.assertEqual(len(companies), 2)
        self.assertEqual(len({record["key"] for record in companies}), 2)

    def test_notion_line_breaks_fold_and_rich_text_parts_join_without_added_space(self):
        row = career_row(
            **{
                "Employer or client": {"title": [{"plain_text": "North"}, {"plain_text": "star"}]},
                "Programs delivered": rich("Made-up\nexperience\twith lines"),
                "Systems and tools": {"rich_text": [{"plain_text": "Type"}, {"plain_text": "Script; -"}]},
            }
        )
        made, _, rejected = career.records([row], TODAY)
        self.assertEqual(rejected, [])
        self.assertEqual({r["name"] for r in made if r["kind"] == "Company"}, {"Northstar"})
        self.assertEqual({r["name"] for r in made if r["kind"] == "Experience"}, {"Made-up experience with lines"})
        self.assertEqual({r["name"] for r in made if r["kind"] == "Skill"}, {"TypeScript"})

    def test_newline_lists_split_before_folding_and_dash_only_parts_are_skipped(self):
        row = career_row(
            **{
                "Industry": rich("Alpha\nBeta\n—"),
                "Systems and tools": rich("Gamma\nDelta\n-"),
            }
        )
        made, _, rejected = career.records([row], TODAY)
        self.assertEqual(rejected, [])
        self.assertEqual({r["name"] for r in made if r["kind"] == "Industry"}, {"Alpha", "Beta"})
        self.assertEqual({r["name"] for r in made if r["kind"] == "Skill"}, {"Gamma", "Delta"})

    def test_incomplete_notion_row_stops_the_career_source(self):
        row = career_row()
        del row["properties"]["Systems and tools"]
        with self.assertRaises(SourceError):
            career.records([row], TODAY)

    def test_long_titles_are_bounded_before_workspace_validation(self):
        made, _, _ = career.records([career_row(**{"Programs delivered": rich("x" * 250)})], TODAY)
        experience = next(row for row in made if row["kind"] == "Experience")
        self.assertEqual(len(experience["name"]), 200)


class ProjectReader(unittest.TestCase):
    def test_open_and_finished_epics_make_projects_and_child_tasks_link_to_them(self):
        epics = [
            epic("JFM-101", "Made-up open epic"),
            epic("JFM-102", "Made-up finished epic", "done", "Done", "2027-01-12"),
        ]
        rows, links, rejected = projects.records(Jira(epics, [task("JFM-201", "JFM-101")]), TODAY)
        self.assertEqual(rejected, [])
        made = [r for r in rows if r["kind"] == "Project"]
        self.assertEqual(len(made), 2)
        by_name = {r["name"]: r for r in made}
        self.assertEqual(
            (by_name["Made-up open epic"]["status"], by_name["Made-up open epic"].get("due")), ("To Do", None)
        )
        self.assertEqual(
            (by_name["Made-up finished epic"]["status"], by_name["Made-up finished epic"]["due"]),
            ("Done", "2027-01-12"),
        )
        project_id = gw.record_id(by_name["Made-up open epic"])
        task_id = gw.record_id(next(r for r in rows if r["kind"] == "Task"))
        self.assertIn(("PART_OF", task_id, project_id), {(e["type"], e["src"], e["dst"]) for e in links})
        gw.validate_all(rows, links)

    def test_subtasks_are_tasks_linked_to_their_task_and_keep_the_same_project(self):
        epic_row = epic("JFM-101", "Made-up project")
        parent = task("JFM-201", "JFM-101", "Made-up parent task")
        child = task("JFM-202", "JFM-201", "Made-up subtask")
        rejected_child = task("JFM-203", "JFM-201", "Made-up excluded subtask")
        rejected_child["fields"]["description"] = "TGP excluded text"
        jira = Jira([epic_row], [parent], [child, rejected_child])
        rows, links, rejected = projects.records(jira, TODAY)
        project_id = gw.record_id(next(row for row in rows if row["kind"] == "Project"))
        parent_id = gw.record_id(next(row for row in rows if row.get("key") == id_key("task", "JFM-201")))
        child_id = gw.record_id(next(row for row in rows if row.get("key") == id_key("task", "JFM-202")))
        relations = {(edge["type"], edge["src"], edge["dst"]) for edge in links}
        self.assertIn(("PART_OF", parent_id, project_id), relations)
        self.assertIn(("PART_OF", child_id, parent_id), relations)
        self.assertEqual([item["reason"] for item in rejected], ["TGP_LEFT_OUT"])
        self.assertTrue(any("parent in (JFM-201)" in query for query in jira.queries))
        self.assertFalse(any(row.get("key") == id_key("task", "JFM-203") for row in rows))
        gw.validate_all(rows, links)

    def test_dated_subtasks_of_one_ticket_are_chained_by_due_date(self):
        parent = task("JFM-201", "JFM-101", "Made-up parent task")
        late = task("JFM-203", "JFM-201", "Made-up late", "2027-03-01")
        early = task("JFM-202", "JFM-201", "Made-up early", "2027-02-01")
        same = task("JFM-204", "JFM-201", "Made-up same day", "2027-03-01")
        undated = task("JFM-205", "JFM-201", "Made-up undated", None)
        rows, links, _ = projects.records(
            Jira([epic("JFM-101", "Made-up project")], [parent], [late, early, same, undated]), TODAY
        )
        ident = {r["name"]: gw.record_id(r) for r in rows if r["kind"] == "Task"}
        order = {(e["src"], e["dst"]) for e in links if e["type"] == "DUE_BEFORE"}
        self.assertEqual(
            order,
            {
                (ident["Made-up early"], ident["Made-up late"]),
                (ident["Made-up early"], ident["Made-up same day"]),
            },
        )
        gw.validate_all(rows, links)

    def test_only_explicit_jira_epic_links_make_project_to_goal_links(self):
        explicit = {
            "type": {"name": "Relates", "outward": "relates to", "inward": "relates to"},
            "outwardIssue": {"key": "JFM-102"},
        }
        rows, links, _ = projects.records(
            Jira([epic("JFM-101", "Made-up project", links=[explicit]), epic("JFM-102", "Made-up goal")], []), TODAY
        )
        project = next(r for r in rows if r["kind"] == "Project" and r["name"] == "Made-up project")
        goal = next(r for r in rows if r["kind"] == "Goal" and r["name"] == "Made-up goal")
        self.assertIn(
            ("MAY_RELATE_TO", gw.record_id(project), gw.record_id(goal)),
            {(e["type"], e["src"], e["dst"]) for e in links},
        )
        alone, alone_links, _ = projects.records(Jira([epic("JFM-103", "Made-up alone")], []), TODAY)
        alone_project = next(r for r in alone if r["kind"] == "Project")
        self.assertFalse(
            any(
                e["type"] in ("SUPPORTS", "MAY_RELATE_TO") and e["src"] == gw.record_id(alone_project)
                for e in alone_links
            )
        )

    def test_raw_exclusion_scan_requests_labels_for_epics_and_tasks(self):
        jira = Jira([epic("JFM-101", "Made-up epic")], [task("JFM-201", "JFM-101")])
        projects.records(jira, TODAY)
        self.assertEqual(len(jira.fields), 3)
        self.assertTrue(all("labels" in fields.split(",") for fields in jira.fields))

    def test_raw_epic_exclusions_precede_project_creation(self):
        rows, links, rejected = projects.records(
            Jira([epic("JFM-101", "TGP made-up epic")], [task("JFM-201", "JFM-101")]), TODAY
        )
        self.assertEqual((rows, links), ([], []))
        self.assertEqual([row["reason"] for row in rejected], ["TGP_LEFT_OUT"])

    def test_jira_self_and_icon_addresses_are_skipped_but_issue_text_is_kept(self):
        notion_address = "https://www.notion.so/Made-up-linked-issue-1234567890abcdef1234567890abcdef"
        relation = {
            "type": {"name": "Relates", "outward": "relates to", "inward": "relates to"},
            "outwardIssue": {
                "key": "JFM-102",
                "self": "https://jira.example/rest/api/3/issue/" + "c" * 48,
                "fields": {"summary": "Made-up linked issue"},
            },
        }
        parent_task = task("JFM-201", "JFM-101")
        parent_task["fields"]["parent"]["self"] = "https://jira.example/rest/api/3/issue/" + "d" * 48
        jira = Jira([epic("JFM-101", "Made-up epic", links=[relation])], [parent_task])
        epic_row = jira.epics[0]
        epic_row["fields"]["description"] = "See " + notion_address
        parent_task["fields"]["description"] = (
            "Drive source: https://drive.google.com/file/d/1234567890abcdef1234567890abcdef/view"
        )
        epic_row["self"] = "https://jira.example/rest/api/3/issue/" + "e" * 48
        epic_row["fields"]["issuetype"] = {"iconUrl": "https://jira.example/images/" + "f" * 48}
        rows, _, rejected = projects.records(jira, TODAY)
        self.assertEqual(rejected, [])
        self.assertTrue(any(r["kind"] == "Project" for r in rows))
        self.assertTrue(any(r["kind"] == "Task" for r in rows))

    def test_both_link_kinds_in_jira_descriptions_keep_other_issue_text(self):
        notion_address = "https://www.notion.so/Made-up-epic-1234567890abcdef1234567890abcdef"
        rows, _, rejected = projects.records(Jira([epic("JFM-301", "Made-up title")], []), TODAY)
        self.assertEqual(rejected, [])
        self.assertTrue(any(r["kind"] == "Project" for r in rows))
        # Search results use the Jira API issue shape: links are part of fields.description.
        row = epic("JFM-302", "Another made-up title")
        row["fields"]["description"] = (
            "Notion " + notion_address + " and Drive "
            "https://drive.google.com/file/d/1234567890abcdef1234567890abcdef/view"
        )
        rows, _, rejected = projects.records(Jira([row], []), TODAY)
        self.assertEqual(rejected, [])
        self.assertTrue(any(r["kind"] == "Project" for r in rows))

    def test_epic_without_readable_status_stops_the_jira_source(self):
        no_status = epic("JFM-101", "Made-up epic")
        no_status["fields"]["status"] = None
        with self.assertRaises(SourceError):
            projects.records(Jira([no_status], []), TODAY)


if __name__ == "__main__":
    unittest.main()
