from tests.jira.test_wiring import *


class Writers(unittest.TestCase):
    """The contract check is GET only"""

    class Client:
        def __init__(self, fail_at=None):
            self.calls, self.fail_at, self.clone, self.sprint_id, self.sprint, self.links = (
                [],
                fail_at,
                None,
                None,
                None,
                [],
            )
            self.deleted = []

        def board(self, board_id):
            return {"type": "scrum"}

        def sprints(self, board_id, state):
            self.calls.append(("GET", "sprints"))
            return [self.sprint] if (self.sprint and state == "future") else []

        def backlog_issues(self, board_id, jql, fields):
            return [{"key": self.clone}] if getattr(self, "in_backlog", False) else []

        def my_permissions(self, project, names):
            return {n: {"havePermission": n not in getattr(self, "missing", ())} for n in names}

        def link_types(self):
            return [{"name": "Cloners", "outward": "clones", "inward": "is cloned by"}]

        def field_list(self):
            return [{"name": n} for n in ("Sprint", "Labels", "Linked Issues", "Due date")]

        def create_sprint(self, board_id, name, start, end):
            self.calls.append(("POST", "sprint", name))
            self.sprint_id, self.sprint = 777, {"id": 777, "name": name}
            return {"id": 777}

        def rename_sprint(self, sprint_id, name):
            self.sprint["name"] = name

        def issue(self, key, fields):
            if key == self.clone:
                return {
                    "key": key,
                    "fields": {
                        "summary": self.summary,
                        "labels": self.labels,
                        "status": {"statusCategory": {"key": self.category}},
                        "issuelinks": [{"type": {"name": "Cloners"}, "outwardIssue": {"key": "JFM-1"}}],
                    },
                }
            return {
                "key": key,
                "fields": {
                    "summary": "s",
                    "description": None,
                    "assignee": None,
                    "priority": {"name": "Medium"},
                    "labels": ["recurring"],
                    "parent": None,
                    "duedate": None,
                    "issuetype": {"name": "Task"},
                    "project": {"key": "JFM"},
                    "issuelinks": [],
                    "subtasks": [],
                },
            }

        def create_issue(self, fields):
            self.clone, self.summary, self.labels, self.category = "JFM-900", fields["summary"], ["recurring"], "new"
            return {"key": "JFM-900"}

        def link_issues(self, kind, inward, outward):
            self.calls.append(("POST", "link", kind, inward, outward))

        def move_issues(self, sprint_id, keys):
            self.in_backlog, self.held = False, set(keys)

        def move_to_backlog(self, keys):
            self.in_backlog, self.held = True, set()

        def sprint_issues(self, sprint_id, jql, fields):
            return [{"key": k} for k in getattr(self, "held", ())]

        def edit_issue(self, key, fields=None, update=None):
            if fields and "summary" in fields:
                self.summary = fields["summary"]
            if update:
                self.labels = self.labels + ["auto-closed"]

        def add_comment(self, key, text):
            self.calls.append(("POST", "comment", text))

        def transitions(self, key):
            return [{"id": "31", "to": {"statusCategory": {"key": "done"}}}]

        def transition(self, key, transition_id):
            self.category = "done"

        def delete_issue(self, key):
            self.deleted.append(("issue", key))

        def delete_sprint(self, sprint_id):
            self.deleted.append(("sprint", sprint_id))

    BOARDS = (("JFM", 5, False, False),)

    def test_the_contract_check_reads_only(self):
        client = self.Client()
        out = jw.contract_check(client, self.BOARDS)
        self.assertTrue(out["ok"])
        self.assertTrue(all(call[0] == "GET" for call in client.calls))

    class ListClient:
        """Sprint 11 (active) and 12 (future): the Agile list and the JQL search can be made to disagree."""

        def __init__(self, listed, searched):
            self.listed, self.searched, self.calls = listed, searched, []

        def sprints(self, board_id, state):
            self.calls.append(("GET", "sprints", state))
            return {"active": [{"id": 11}], "future": [{"id": 12}]}[state]

        def sprint_issues(self, sprint_id, jql, fields):
            self.calls.append(("GET", "sprint_issues", sprint_id, jql))
            return [
                {"key": f"JFM-{n}"} for n in range(self.listed[sprint_id] if not jql else self.listed[sprint_id] - 1)
            ]

        def get(self, path, params):
            self.calls.append(("GET", path, params["jql"]))
            sprint_id = int(params["jql"].split("sprint = ")[1].split()[0])
            total = self.searched[sprint_id]
            return {
                "issues": [{"key": f"JFM-{n}"} for n in range(total if "Done" not in params["jql"] else total - 1)],
                "isLast": True,
            }

    def test_the_sprint_list_cross_check_reports_equal_counts_and_reads_only(self):
        client = self.ListClient({11: 4, 12: 2}, {11: 4, 12: 2})
        rows = jw.sprint_list_check(client, self.BOARDS)
        self.assertEqual(
            [
                (r["sprint"], r["state"], r["list_open"], r["list_all"], r["jql_open"], r["jql_all"], r["equal"])
                for r in rows
            ],
            [(11, "active", 3, 4, 3, 4, True), (12, "future", 1, 2, 1, 2, True)],
        )
        self.assertTrue(all(call[0] == "GET" for call in client.calls))

    def test_a_list_that_disagrees_with_the_search_is_reported_not_fatal(self):
        client = self.ListClient({11: 4, 12: 0}, {11: 4, 12: 2})
        rows = jw.sprint_list_check(client, self.BOARDS)
        self.assertEqual([r["equal"] for r in rows], [True, False])

    def test_the_contract_check_carries_the_cross_check_without_changing_ok(self):
        class Both(Writers.Client, Writers.ListClient):
            def __init__(self):
                Writers.Client.__init__(self)
                self.listed, self.searched = {11: 4, 12: 0}, {11: 4, 12: 2}

            def sprints(self, board_id, state):
                return Writers.ListClient.sprints(self, board_id, state)

            def sprint_issues(self, sprint_id, jql, fields):
                return Writers.ListClient.sprint_issues(self, sprint_id, jql, fields)

        out = jw.contract_check(Both(), self.BOARDS)
        self.assertTrue(out["ok"])
        self.assertFalse(out["sprint_list_ok"])
        self.assertEqual(len(out["sprint_list"]), 2)

    def test_a_failing_sprint_read_is_a_failed_row_never_an_exception(self):
        class Broken(Writers.ListClient):
            def sprint_issues(self, sprint_id, jql, fields):
                raise JiraError("JIRA_HTTP_500")

        rows = jw.sprint_list_check(Broken({11: 1, 12: 1}, {11: 1, 12: 1}), self.BOARDS)
        self.assertEqual([(r["list_open"], r["equal"]) for r in rows], [(None, False), (None, False)])

    def test_a_dry_run_verification_writes_nothing(self):
        client = self.Client()
        out = jw.verify(client, self.BOARDS, "JFM", "JFM-1", False)
        self.assertEqual((out["mode"], out["ok"]), ("dry_run", True))
        self.assertEqual([c for c in client.calls if c[0] == "POST"], [])

    def test_bad_arguments_are_refused_before_anything_runs(self):
        for board, key in (("MEJ", "JFM-1"), ("JFM", "jfm-1"), ("JFM", "JFM-1; DROP"), ("JFM", "")):
            with self.assertRaises(JiraError) as error:
                jw.verify(self.Client(), self.BOARDS, board, key, True)
            self.assertEqual(str(error.exception), "JIRA_VERIFY_ARGUMENTS_INVALID")

    def test_the_live_verification_passes_every_step_and_removes_only_what_it_made(self):
        client = self.Client()
        out = jw.verify(client, self.BOARDS, "JFM", "JFM-1", True, now=at(2026, 11, 25, 9))
        self.assertTrue(out["ok"], out)
        self.assertEqual(len(out["steps"]), 8)
        self.assertTrue(client.sprint["name"].startswith(jw.TEST_PREFIX))
        self.assertEqual(client.deleted, [("issue", "JFM-900"), ("sprint", 777)])
        self.assertIn(("POST", "link", "Cloners", "JFM-900", "JFM-1"), client.calls)
        self.assertEqual(out["why"], {})
        self.assertEqual(out["cleaned_parts"], {"clone": True, "sprint": True})

    def test_a_failing_step_still_cleans_up(self):
        client = self.Client()
        client.transitions = lambda key: []
        out = jw.verify(client, self.BOARDS, "JFM", "JFM-1", True, now=at(2026, 11, 25, 9), sleep=lambda s: None)
        self.assertFalse(out["ok"])
        self.assertEqual(out["why"]["run"], "JIRA_RECONCILE_TRANSITION_AMBIGUOUS")
        self.assertEqual(client.deleted, [("issue", "JFM-900"), ("sprint", 777)])

    def test_no_delete_permission_stops_before_any_write(self):
        client = self.Client()
        client.missing = ("DELETE_ISSUES",)
        with self.assertRaises(JiraError) as error:
            jw.verify(client, self.BOARDS, "JFM", "JFM-1", True, now=at(2026, 11, 25, 9))
        self.assertEqual(str(error.exception), "JIRA_VERIFY_NO_DELETE_PERMISSION")
        self.assertEqual([c for c in client.calls if c[0] == "POST"], [])
        self.assertEqual(client.deleted, [])

    def test_the_contract_check_reports_the_permission_booleans(self):
        out = jw.contract_check(self.Client(), self.BOARDS)
        self.assertEqual(set(out["permissions"]["JFM"]), set(jw.PERMISSIONS))
        self.assertTrue(all(out["permissions"]["JFM"].values()))

    def test_a_read_that_lags_is_retried_and_a_wrong_one_gets_a_fixed_code(self):
        client = self.Client()
        real, seen = client.sprint_issues, {"n": 0}

        def lagging(sprint_id, jql, fields):
            seen["n"] += 1
            return [] if seen["n"] < 3 else real(sprint_id, jql, fields)

        client.sprint_issues = lagging
        naps = []
        out = jw.verify(client, self.BOARDS, "JFM", "JFM-1", True, now=at(2026, 11, 25, 9), sleep=naps.append)
        self.assertTrue(out["ok"], out)
        self.assertEqual(naps[:2], [10, 10])
        client = self.Client()
        client.issue_orig = client.issue
        client.issue = lambda key, fields: (
            {**client.issue_orig(key, fields), "fields": {**client.issue_orig(key, fields)["fields"], "issuelinks": []}}
            if key == client.clone
            else client.issue_orig(key, fields)
        )
        out = jw.verify(client, self.BOARDS, "JFM", "JFM-1", True, now=at(2026, 11, 25, 9), sleep=lambda s: None)
        self.assertFalse(out["ok"])
        self.assertEqual(out["why"]["clone_link_identity"], "READ_MISMATCH")
        self.assertEqual(client.deleted, [("issue", "JFM-900"), ("sprint", 777)])

    def test_a_failed_delete_is_reported_by_part_with_a_fixed_code(self):
        client = self.Client()

        def refuse(key):
            raise JiraError("JIRA_HTTP_403")

        client.delete_issue = refuse
        out = jw.verify(client, self.BOARDS, "JFM", "JFM-1", True, now=at(2026, 11, 25, 9), sleep=lambda s: None)
        self.assertFalse(out["ok"])
        self.assertEqual(out["cleaned_parts"], {"clone": False, "sprint": True})
        self.assertEqual(out["why"]["cleanup_clone"], "JIRA_HTTP_403")
        self.assertEqual(client.deleted, [("sprint", 777)])

    def test_keep_mode_keeps_the_clone_deletes_the_sprint_and_needs_no_delete_permission(self):
        client = self.Client()
        client.missing = ("DELETE_ISSUES",)
        out = jw.verify(
            client, self.BOARDS, "JFM", "JFM-1", True, now=at(2026, 11, 25, 9), sleep=lambda s: None, keep=True
        )
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["kept"], ["JFM-900"])
        self.assertEqual(client.deleted, [("sprint", 777)])
        self.assertEqual(out["cleaned_parts"], {"clone": True, "sprint": True})
        self.assertIn(("POST", "link", "Cloners", "JFM-900", "JFM-1"), client.calls)

    def test_keep_mode_is_refused_without_live_and_default_mode_still_needs_delete(self):
        with self.assertRaises(JiraError) as error:
            jw.verify(self.Client(), self.BOARDS, "JFM", "JFM-1", False, keep=True)
        self.assertEqual(str(error.exception), "JIRA_VERIFY_ARGUMENTS_INVALID")
        client = self.Client()
        client.missing = ("DELETE_ISSUES",)
        with self.assertRaises(JiraError) as error:
            jw.verify(client, self.BOARDS, "JFM", "JFM-1", True, now=at(2026, 11, 25, 9))
        self.assertEqual(str(error.exception), "JIRA_VERIFY_NO_DELETE_PERMISSION")

    def test_keep_mode_reports_a_failed_sprint_delete_and_still_names_the_kept_clone(self):
        client = self.Client()

        def refuse(sprint_id):
            raise JiraError("JIRA_HTTP_403")

        client.delete_sprint = refuse
        out = jw.verify(
            client, self.BOARDS, "JFM", "JFM-1", True, now=at(2026, 11, 25, 9), sleep=lambda s: None, keep=True
        )
        self.assertFalse(out["ok"])
        self.assertEqual(out["kept"], ["JFM-900"])
        self.assertEqual(out["why"]["cleanup_sprint"], "JIRA_HTTP_403")

    def test_every_membership_step_reports_diagnostics_with_counts_and_booleans_only(self):
        client = self.Client()
        out = jw.verify(
            client, self.BOARDS, "JFM", "JFM-1", True, now=at(2026, 11, 25, 9), sleep=lambda s: None, keep=True
        )
        self.assertTrue(out["ok"], out)
        self.assertEqual(sorted(out["diag"]), ["back_into_sprint", "clone_into_sprint", "move_to_backlog"])
        first = out["diag"]["clone_into_sprint"]
        self.assertEqual((first["reads"], first["in_list"], first["passed_by"]), (1, True, "list"))
        self.assertEqual(first["page_cap"], 2000)
        for entry_ in out["diag"].values():
            for value in entry_.values():
                self.assertIn(type(value), (int, bool, str, type(None)))

    def test_the_clones_own_sprint_field_passes_a_read_back_the_list_misses(self):
        client = self.Client()
        client.field_list = lambda: [
            {"name": n, "id": "customfield_10020" if n == "Sprint" else "f" + n}
            for n in ("Sprint", "Labels", "Linked Issues", "Due date")
        ]
        real = client.issue

        def with_sprint(key, fields):
            got = real(key, fields)
            if fields == "customfield_10020":
                got = {**got, "fields": {"customfield_10020": [{"id": 777}] if getattr(client, "held", None) else []}}
            return got

        client.issue = with_sprint
        client.sprint_issues = lambda sprint_id, jql, fields: []
        client.backlog_issues = lambda board_id, jql, fields: []
        out = jw.verify(
            client, self.BOARDS, "JFM", "JFM-1", True, now=at(2026, 11, 25, 9), sleep=lambda s: None, keep=True
        )
        self.assertTrue(out["ok"], out)
        self.assertEqual(
            [out["diag"][k]["passed_by"] for k in ("clone_into_sprint", "move_to_backlog", "back_into_sprint")],
            ["field", "field", "field"],
        )

    def test_the_membership_read_backs_are_bounded_and_say_so_when_they_fail(self):
        client = self.Client()
        client.sprint_issues = lambda sprint_id, jql, fields: []
        naps = []
        out = jw.verify(
            client, self.BOARDS, "JFM", "JFM-1", True, now=at(2026, 11, 25, 9), sleep=naps.append, keep=True
        )
        self.assertFalse(out["ok"])
        self.assertEqual(out["why"]["clone_into_sprint"], "READ_MISMATCH")
        self.assertEqual(out["diag"]["clone_into_sprint"]["reads"], 6)
        self.assertEqual(out["diag"]["clone_into_sprint"]["passed_by"], "none")
        self.assertTrue(all(n == 10 for n in naps if n))
