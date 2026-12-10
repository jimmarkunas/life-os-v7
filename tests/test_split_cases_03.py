from tests.jira.test_wiring import *  # noqa: F403,F405
from tests.edge.test_agent_start import *  # noqa: F403,F405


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


class Orca(Base):
    def test_cleanup_ends_a_fake_agent_whose_tab_the_test_wiped_so_none_outlives_the_test(self):
        self.run_script("start claude LIFE-9 key-1 orca")
        (self.home / "orca-terminals.json").write_text("[]")  # the pid is no longer in the tab list
        self.assertEqual(len(self.stubs()), 1)
        self.kill_everything()
        time.sleep(0.3)
        self.assertEqual(self.stubs(), [])  # a leaked stub would sit in Jim's live list as orca-cc1 for days

    def test_an_orca_start_opens_one_visible_tab_with_the_marker_and_never_headless(self):
        done = self.run_script("start claude LIFE-9 key-1 orca", "the task text")
        self.assertEqual((done.returncode, self.out(done)), (0, "started orca-cc1 orca"))
        tab = self.terminals()[0]
        self.assertEqual(tab["title"], "lifeos-agent=orca-cc1:LIFE-9:key-1 lifeos-surface=orca")
        self.assertIn("--focus", tab["args"])  # revealed, so Jim sees it
        command = tab["command"]
        for needed in (
            "--permission-mode dontAsk",
            "--allowedTools",
            "mcp__atlassian__*",
            "--disallowedTools",
            "Bash(sudo:*)",
            "exec",
            "--name 'ORCA-CC1 lifeos-agent=orca-cc1:LIFE-9:key-1'",
        ):
            self.assertIn(needed, command)
        for forbidden in (" -p ", "--max-turns", "nohup", "sk-ant-oat-test-token-value"):
            self.assertNotIn(forbidden, command)
        self.assertNotIn("--dangerously-skip-permissions", command)
        self.assertIn("$(cat '" + str(self.secret / "oauth-token") + "')", command)
        prompt = (self.state / "prompts" / "orca-cc1-LIFE-9.txt").read_text()
        self.assertIn("lifeos-agent=orca-cc1:LIFE-9:key-1", prompt)
        self.assertIn("as agent ORCA-CC1", prompt)  # the signature name is the uppercase window name
        self.assertIn("the task text", prompt)
        self.assertNotIn("sk-ant-oat-test-token-value", prompt)
        self.assertIn("started orca-cc1 LIFE-9 key key-1 surface orca", (self.state / "start.log").read_text())

    def test_a_program_start_always_opens_a_new_window_named_with_the_lowest_free_number(self):
        self.assertEqual(self.out(self.run_script("start claude LIFE-1 k1 orca")), "started orca-cc1 orca")
        self.assertEqual(self.out(self.run_script("start claude LIFE-1 k2 orca")), "started orca-cc2 orca")
        self.assertEqual(len(self.terminals()), 2)  # same ticket, same program: still a second window
        self.assertEqual(self.out(self.run_script("start claude LIFE-3 k3 orca")), "started orca-cc3 orca")
        os.kill(self.terminals()[0]["pid"], 9)  # orca-cc1 ends: its number is the lowest free again
        time.sleep(0.3)
        self.assertEqual(self.out(self.run_script("start claude LIFE-4 k4 orca")), "started orca-cc1 orca")
        titles = sorted(t["title"] for t in self.terminals() if t.get("pid"))
        self.assertIn("lifeos-agent=orca-cc1:LIFE-4:k4 lifeos-surface=orca", titles)

    def test_each_place_and_program_counts_its_own_numbers(self):
        home = self.state / "codex-home"
        home.mkdir()
        (home / "config.toml").write_text("")
        (home / "auth.json").write_text("{}")
        self.assertEqual(self.out(self.run_script("start claude LIFE-1 k1 orca")), "started orca-cc1 orca")
        self.assertEqual(self.out(self.run_script("start codex LIFE-1 k2 orca")), "started orca-cx1 orca")
        self.assertEqual(self.out(self.run_script("start codex LIFE-1 k3 orca")), "started orca-cx2 orca")
        self.assertEqual(self.out(self.run_script("start claude LIFE-1 k4 vscode")).split()[1], "vsc-cc1")
        self.assertEqual(self.out(self.run_script("start claude LIFE-1 k5 claude-app")).split()[1], "app-cc1")

    def test_a_name_gives_the_task_to_that_window_only_and_never_starts_one(self):
        self.assertEqual(self.run_script("start claude LIFE-1 k1 orca").returncode, 0)
        self.assertEqual(self.run_script("start claude LIFE-1 k2 orca").returncode, 0)
        done = self.run_script("start orca-cc2 LIFE-1 k3 orca", "for the second window")
        self.assertEqual((done.returncode, self.out(done).split()[0:3]), (0, ["delivered", "orca-cc2", "orca"]))
        self.assertEqual(len(self.terminals()), 2)
        sends = [json.loads(x) for x in (self.home / "send.log").read_text().splitlines()]
        self.assertEqual(len(sends), 1)
        self.assertEqual(sends[0][sends[0].index("--terminal") + 1], "term_2")
        self.assertIn("for the second window", sends[0][sends[0].index("--text") + 1])

    def test_a_name_that_is_not_live_is_refused_and_nothing_starts(self):
        for command in ("start orca-cc1 LIFE-1 k orca", "start orca-cx3 LIFE-1 k", "start vsc-cc1 LIFE-1 k vscode"):
            done = self.run_script(command)
            self.assertEqual((done.returncode, self.out(done)), (3, "refused none_live_window"), command)
        self.assertEqual(self.run_script("start claude LIFE-1 k1 orca").returncode, 0)
        done = self.run_script("start orca-cc2 LIFE-1 k2 orca")  # orca-cc1 is live, orca-cc2 is not
        self.assertEqual((done.returncode, self.out(done)), (3, "refused none_live_window"))
        self.assertEqual(len(self.terminals()), 1)
        self.assertFalse((self.home / "opened.log").exists())

    def test_a_window_on_another_ticket_stays_alone_for_a_program_start_and_takes_a_named_task(self):
        """A read-only window started for one ticket must not swallow a new program start; a name still reaches it on purpose."""
        self.assertEqual(self.run_script("start claude LIFE-999 uat-1 orca").returncode, 0)
        other = self.run_script("start claude LIFE-1150 build-1 orca", "the build task")
        self.assertEqual((other.returncode, self.out(other)), (0, "started orca-cc2 orca"))
        self.assertEqual(len(self.terminals()), 2)  # the old window is left alone, nothing was typed into it
        self.assertFalse((self.home / "send.log").exists())
        titles = sorted(t["title"] for t in self.terminals())
        self.assertEqual(
            titles,
            [
                "lifeos-agent=orca-cc1:LIFE-999:uat-1 lifeos-surface=orca",
                "lifeos-agent=orca-cc2:LIFE-1150:build-1 lifeos-surface=orca",
            ],
        )
        again = self.run_script("start orca-cc2 LIFE-1150 build-2 orca", "more for the same window")
        self.assertEqual(self.out(again).split()[0:3], ["delivered", "orca-cc2", "orca"])
        self.assertEqual(len(self.terminals()), 2)

    def test_a_quit_orca_is_opened_and_waited_for_then_the_agent_starts(self):
        (self.home / "orca-off").write_text("")
        done = self.run_script("start claude LIFE-1 k orca")
        self.assertEqual((done.returncode, self.out(done)), (0, "started orca-cc1 orca"))
        self.assertEqual((self.home / "launched.log").read_text().split(), ["Orca"])
        self.assertIn("orca not running: opening it", (self.state / "start.log").read_text())

    def test_orca_that_will_not_open_and_no_desktop_session_are_refused_and_start_nothing(self):
        (self.home / "orca-off").write_text("")
        (self.home / "orca-wont-launch").write_text("")
        done = self.run_script("start claude LIFE-1 k orca")
        self.assertEqual((done.returncode, self.out(done)), (7, "refused orca_not_running"))
        (self.home / "orca-off").unlink()
        (self.home / "orca-wont-launch").unlink()
        (self.home / "orca-create-fails").write_text("")
        done = self.run_script("start claude LIFE-1 k orca")
        self.assertEqual((done.returncode, self.out(done)), (7, "refused no_gui_session"))
        self.assertEqual(self.terminals(), [])

    def test_the_forced_ssh_session_reaches_orca_directly_and_asuser_is_only_the_fallback(self):
        # from the forced ssh command `launchctl asuser` is not permitted (two no_gui_session refusals with Jim logged in): it must not be needed
        (self.home / "no-gui").write_text("")  # asuser always fails here
        done = self.run_script("start claude LIFE-1 k orca")
        self.assertEqual((done.returncode, self.out(done)), (0, "started orca-cc1 orca"))
        calls = (self.home / "orca-calls.log").read_text().splitlines()
        self.assertTrue(all(line.endswith("via_asuser=0") for line in calls), calls)
        # and where Orca can only be reached through the desktop session, the fallback does it
        (self.home / "no-gui").unlink()
        (self.home / "orca-needs-asuser").write_text("")
        self.end_agents()
        done = self.run_script("start claude LIFE-2 k2 orca")
        self.assertEqual((done.returncode, self.out(done)), (0, "started orca-cc1 orca"))
        self.assertTrue((self.home / "orca-calls.log").read_text().splitlines()[-1].endswith("via_asuser=1"))
        # both routes failing says so, with the real error in the log
        (self.home / "no-gui").write_text("")
        self.end_agents()
        done = self.run_script("start claude LIFE-3 k3 orca")
        self.assertEqual((done.returncode, self.out(done)), (7, "refused orca_not_running"))
        self.assertIn("Operation not permitted", (self.state / "start.log").read_text())

    def test_a_tab_whose_agent_dies_at_once_is_session_exited_not_started(self):
        (self.home / "orca-dies").write_text("")
        done = self.run_script("start claude LIFE-1 k orca")
        self.assertEqual((done.returncode, self.out(done)), (6, "refused session_exited"))

    def test_a_window_that_shows_up_late_is_started_not_session_exited(self):
        (self.home / "orca-late").write_text("")
        self.extra_env = {"LIFEOS_AGENT_START_WAIT": "8"}
        done = self.run_script("start claude LIFE-1 k orca")
        self.assertEqual((done.returncode, self.out(done).splitlines()[0]), (0, "started orca-cc1 orca"))

    def test_the_sign_in_files_and_the_codex_home_are_checked_before_any_tab_opens(self):
        (self.secret / "oauth-token").chmod(0o644)
        self.assertEqual(self.out(self.run_script("start claude LIFE-1 k orca")), "refused token_permissions")
        (self.secret / "oauth-token").chmod(0o600)
        (self.secret / "atlassian-mcp.json").unlink()
        self.assertEqual(self.out(self.run_script("start claude LIFE-1 k orca")), "refused no_jira")
        (self.secret / "oauth-token").unlink()
        self.assertEqual(self.out(self.run_script("start claude LIFE-1 k orca")), "refused no_token")
        self.assertEqual(self.out(self.run_script("start codex LIFE-1 k orca")), "refused no_codex_home")
        self.assertEqual(self.terminals(), [])

    def test_codex_runs_in_orca_with_its_own_minimal_home(self):
        home = self.state / "codex-home"
        home.mkdir()
        (home / "config.toml").write_text("")
        (home / "auth.json").write_text("{}")
        done = self.run_script("start codex LIFE-5 k5 orca")
        self.assertEqual((done.returncode, self.out(done)), (0, "started orca-cx1 orca"))
        command = self.terminals()[0]["command"]
        self.assertIn("CODEX_HOME='" + str(home) + "'", command)
        self.assertIn("--sandbox workspace-write", command)
        self.assertNotIn("CLAUDE_CODE_OAUTH_TOKEN", command)


class CodexWorktree(Base):
    """the host makes the window's worktree and installs the hooks before the sandboxed window starts."""

    def setUp(self):
        super().setUp()
        self.codex_home = self.state / "codex-home"
        self.codex_home.mkdir()
        (self.codex_home / "config.toml").write_text("")
        (self.codex_home / "auth.json").write_text("{}")

    def start(self, ticket="LIFE-5", key="k5"):
        return self.run_script(f"start codex {ticket} {key} orca")

    def wt(self, name="orca-cx1", ticket="LIFE-5"):
        return (self.home / "repo").resolve() / ".claude/worktrees" / f"{name}-{ticket.lower()}"

    def lifeos_git_env(self, worktree, fake_git=None, **extra):
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env.update(
            HOME=str(self.home), LIFEOS_AGENT_START_STATE=str(self.state), LIFEOS_WORKTREE=str(worktree), **extra
        )
        if fake_git:
            env["LIFEOS_GIT_REAL"] = str(fake_git)
        return env

    def run_lifeos_git(self, *args, cwd=None, env=None):
        return subprocess.run(
            ["/bin/sh", str(MAC / "lifeos-git"), *args],
            cwd=cwd or self.wt(),
            capture_output=True,
            text=True,
            env=env or self.lifeos_git_env(self.wt()),
            timeout=30,
            check=False,
        )

    def fake_git(self):
        fake = self.home / "git-real"
        fake.write_text('#!/bin/sh\nprintf "%s\\n" "$*" >> "$FAKE_GIT_LOG"\nexec /usr/bin/git "$@"\n')
        fake.chmod(0o755)
        return fake

    def assert_push_refused(self, done, reason, log=None):
        self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
        self.assertEqual(len(done.stderr.splitlines()), 1, done.stderr)
        self.assertIn(f"lifeos-git: refused {reason}", done.stderr)
        if log:
            commands = log.read_text().splitlines() if log.exists() else []
            self.assertFalse(any(command == "push" or command.startswith("push ") for command in commands), commands)

    def test_a_codex_start_gets_its_own_worktree_branch_hooks_and_registry_entry_before_the_window_opens(self):
        done = self.start()
        self.assertEqual((done.returncode, self.out(done)), (0, "started orca-cx1 orca"))
        wt = self.wt()
        self.assertEqual(self.git("branch", "--show-current", cwd=wt), "life/LIFE-5/orca-cx1")
        self.assertEqual(self.git("rev-parse", "HEAD", cwd=wt), self.git("rev-parse", "origin/main"))
        hooks = pathlib.Path(self.git("rev-parse", "--path-format=absolute", "--git-path", "hooks", cwd=wt))
        self.assertIn("public-repo-guard", (hooks / "pre-commit").read_text())
        self.assertIn("public-repo-guard", (hooks / "commit-msg").read_text())
        entry = (self.state / "worktrees" / wt.name).read_text()
        self.assertEqual(entry, f"path={wt}\nbranch=life/LIFE-5/orca-cx1\nagent=orca-cx1\nticket=LIFE-5\nkey=k5\n")
        command = self.terminals()[0]["command"]
        self.assertIn(f"cd '{wt}' && LIFEOS_WORKTREE='{wt}' CODEX_HOME=", command)
        self.assertIn("--sandbox workspace-write", command)  # the sandbox is exactly what it was
        self.assertIn("LIFEOS_AGENT='ORCA-CX1' ", command)
        prompt = (self.state / "prompts" / "orca-cx1-LIFE-5.txt").read_text()
        self.assertIn("task id LIFE-5/ORCA-CX1", prompt)
        self.assertIn(f"{wt} on branch life/LIFE-5/orca-cx1", prompt)
        self.assertIn(f"{MAC}/lifeos-git add", prompt)
        self.assertEqual(self.git("status", "--porcelain"), "")

    def test_lifeos_git_push_refuses_refspecs_remotes_and_options_before_a_push_can_run(self):
        self.assertEqual(self.start().returncode, 0)
        fake = self.fake_git()
        log = self.home / "git.log"
        env = self.lifeos_git_env(self.wt(), fake, FAKE_GIT_LOG=str(log))
        cases = (
            ("branch refspec", ("life/LIFE-5/other",)),
            ("main refspec", ("main",)),
            ("master refspec", ("master",)),
            ("arbitrary refspec", ("HEAD:main",)),
            ("other remote", ("upstream", "life/LIFE-5/orca-cx1")),
            ("--force", ("--force",)),
            ("-f", ("-f",)),
            ("--force-with-lease", ("--force-with-lease",)),
            ("--delete", ("--delete", "life/LIFE-5/orca-cx1")),
            ("--mirror", ("--mirror",)),
            ("--all", ("--all",)),
            ("--tags", ("--tags",)),
            ("--no-verify", ("--no-verify",)),
            ("-n", ("-n",)),
            ("-C", ("-C", "/tmp")),
            ("-c", ("-c", "core.hooksPath=/tmp")),
            ("--git-dir", ("--git-dir=/tmp/repo.git",)),
            ("--work-tree", ("--work-tree=/tmp",)),
        )
        for label, args in cases:
            with self.subTest(label=label):
                log.unlink(missing_ok=True)
                done = self.run_lifeos_git("push", *args, env=env)
                self.assert_push_refused(done, "push_arguments_not_allowed", log)
                self.assertFalse(log.exists(), f"git ran for rejected arguments: {label}")

    def test_lifeos_git_push_refuses_every_git_environment_variable_before_git_runs(self):
        self.assertEqual(self.start().returncode, 0)
        fake = self.fake_git()
        log = self.home / "git.log"
        base = self.lifeos_git_env(self.wt(), fake, FAKE_GIT_LOG=str(log))
        for variable in (
            "GIT_DIR",
            "GIT_WORK_TREE",
            "GIT_INDEX_FILE",
            "GIT_CONFIG_COUNT",
            "GIT_EXEC_PATH",
            "GIT_EDITOR",
            "GIT_TRACE2",
            "GIT_CONFIG_KEY_0",
        ):
            with self.subTest(variable=variable):
                log.unlink(missing_ok=True)
                done = self.run_lifeos_git("push", env={**base, variable: "/tmp/redirect"})
                self.assert_push_refused(done, "git_environment_not_allowed", log)
                self.assertFalse(log.exists(), f"git ran with {variable}")
        done = self.run_lifeos_git("push", env={**base, "GIT_PAGER": "less", "GIT_DIR": "/tmp/redirect"})
        self.assert_push_refused(done, "git_environment_not_allowed", log)
        self.assertFalse(log.exists(), "GIT_PAGER must not carry another variable through")

    def test_lifeos_git_push_refuses_a_replaced_git_executable_before_running_it(self):
        self.assertEqual(self.start().returncode, 0)
        fake = self.fake_git()
        log = self.home / "git.log"
        env = self.lifeos_git_env(self.wt(), fake, FAKE_GIT_LOG=str(log))
        done = self.run_lifeos_git("push", env=env)
        self.assert_push_refused(done, "git_executable_override_not_allowed", log)
        self.assertFalse(log.exists())

    def test_lifeos_git_push_refuses_unregistered_branches_main_primary_and_other_worktrees(self):
        self.assertEqual(self.start().returncode, 0)
        env = self.lifeos_git_env(self.wt())
        entry = self.state / "worktrees" / self.wt().name
        original = entry.read_text()
        entry.write_text(original.replace("branch=life/LIFE-5/orca-cx1", "branch=life/LIFE-5/other"))
        self.assert_push_refused(self.run_lifeos_git("push", env=env), "branch_is_not_the_registered_one")
        for branch in ("main", "master"):
            entry.write_text(original.replace("branch=life/LIFE-5/orca-cx1", f"branch={branch}"))
            self.assert_push_refused(self.run_lifeos_git("push", env=env), "protected_branch")
        entry.write_text(original)
        repo = (self.home / "repo").resolve()
        self.git("checkout", "-q", "-b", "life/LIFE-5/primary")
        primary_entry = self.state / "worktrees" / repo.name
        primary_entry.write_text(f"path={repo}\nbranch=life/LIFE-5/primary\n")
        primary_env = self.lifeos_git_env(repo)
        self.assert_push_refused(
            self.run_lifeos_git("push", cwd=repo, env=primary_env), "primary_checkout_is_not_a_window_worktree"
        )
        other = repo / ".claude/worktrees/orca-cx2-life-6"
        self.git("worktree", "add", "-q", "-b", "life/LIFE-6/orca-cx2", str(other), "origin/main")
        (self.state / "worktrees" / other.name).write_text(f"path={other}\nbranch=life/LIFE-6/orca-cx2\n")
        self.assert_push_refused(self.run_lifeos_git("push", cwd=other, env=env), "not_this_windows_worktree")

    def test_lifeos_git_push_refuses_a_changed_public_guard_or_install_hooks(self):
        self.assertEqual(self.start().returncode, 0)
        env = self.lifeos_git_env(self.wt())
        for path in ("lifeos/platform/public_repo_guard.py", "tools/install_hooks.sh"):
            with self.subTest(path=path):
                target = self.wt() / path
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text("changed\n")
                done = self.run_lifeos_git("push", env=env)
                self.assert_push_refused(done, "guard_changed")
                if path.endswith("install_hooks.sh"):
                    self.git("checkout", "--", "tools/install_hooks.sh", cwd=self.wt())

    def test_lifeos_git_push_sends_only_its_registered_branch_and_runs_pre_push(self):
        self.assertEqual(self.start().returncode, 0)
        log = self.home / "pre-push.log"
        hooks = pathlib.Path(self.git("rev-parse", "--path-format=absolute", "--git-path", "hooks", cwd=self.wt()))
        hook = hooks / "pre-push"
        hook.write_text('#!/bin/sh\necho "$1" > "$PUSH_HOOK_LOG"\n')
        hook.chmod(0o755)
        done = self.run_lifeos_git("push", env=self.lifeos_git_env(self.wt(), PUSH_HOOK_LOG=str(log), GIT_PAGER="less"))
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(log.read_text().strip(), "origin")
        branch = "life/LIFE-5/orca-cx1"
        remote = self.home / "origin.git"
        pushed = subprocess.run(
            ["git", "--git-dir", str(remote), "show-ref", "--verify", f"refs/heads/{branch}"], capture_output=True
        )
        self.assertEqual(pushed.returncode, 0, pushed.stderr)
        self.assertEqual(self.git("config", "--get", f"branch.{branch}.remote", cwd=self.wt()), "origin")
        self.assertEqual(self.git("config", "--get", f"branch.{branch}.merge", cwd=self.wt()), f"refs/heads/{branch}")

    @unittest.skipUnless(os.path.exists(CODEX_CLI), "codex CLI not installed here")
    def test_exec_policy_allows_only_lifeos_git_push_not_raw_git_or_other_verbs(self):
        rules = self.home / "lifeos-git.rules"
        rules.write_text((MAC / "lifeos-git.rules.tmpl").read_text().replace("__HOME__", str(self.home)))
        binary = f"{self.home}/.lifeos/bin/lifeos-git"

        def allowed(*command):
            done = subprocess.run(
                [CODEX_CLI, "execpolicy", "check", "--rules", str(rules), "--", *command],
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(done.returncode, 0, done.stderr)
            return json.loads(done.stdout).get("decision") == "allow"

        self.assertTrue(allowed(binary, "push"))
        for command in (("git", "push"), (binary, "merge"), (binary, "pull"), (binary, "reset", "--hard")):
            self.assertFalse(allowed(*command), command)

    def test_two_windows_get_two_worktrees_and_a_restart_reuses_its_own_and_deletes_nothing(self):
        self.assertEqual(self.start("LIFE-5", "k5").returncode, 0)
        self.assertEqual(self.start("LIFE-6", "k6").returncode, 0)
        first, second = self.wt("orca-cx1", "LIFE-5"), self.wt("orca-cx2", "LIFE-6")
        self.assertTrue(first.is_dir() and second.is_dir() and first != second)
        (first / "work.txt").write_text("unfinished\n")
        self.end_agents()
        done = self.start("LIFE-5", "k5b")
        self.assertEqual((done.returncode, self.out(done)), (0, "started orca-cx1 orca"))
        self.assertEqual((first / "work.txt").read_text(), "unfinished\n")
        self.assertIn("key=k5b", (self.state / "worktrees" / first.name).read_text())

    def test_a_path_that_is_not_its_worktree_or_is_on_another_branch_is_refused_and_no_tab_opens(self):
        self.ensure_repo()
        wt = self.wt()
        wt.mkdir(parents=True)
        done = self.start()
        self.assertEqual((done.returncode, self.out(done)), (2, "refused worktree_path_is_not_a_worktree"))
        wt.rmdir()
        self.git("worktree", "add", "-q", "-b", "life/LIFE-5/other", str(wt), "origin/main")
        done = self.start()
        self.assertEqual((done.returncode, self.out(done)), (2, "refused worktree_on_another_branch"))
        self.assertEqual(self.terminals(), [])
        self.assertTrue(wt.is_dir())

    def test_a_hook_that_is_not_ours_is_refused_not_overwritten(self):
        self.ensure_repo()
        hooks = pathlib.Path(self.git("rev-parse", "--path-format=absolute", "--git-path", "hooks"))
        (hooks / "pre-commit").write_text("#!/bin/sh\n# somebody else's\n")
        done = self.start()
        self.assertEqual((done.returncode, self.out(done)), (2, "refused hooks_not_installed"))
        self.assertEqual(self.terminals(), [])
        self.assertIn("somebody else's", (hooks / "pre-commit").read_text())

    def test_a_claude_start_makes_no_worktree_and_starts_where_it_always_did(self):
        done = self.run_script("start claude LIFE-5 k5 orca")
        self.assertEqual(done.returncode, 0)
        self.assertFalse((self.home / "repo/.claude").exists())
        self.assertIn(f"cd '{self.home}/repo' &&", self.terminals()[0]["command"])
        self.assertFalse((self.state / "worktrees").exists())

    @unittest.skipUnless(os.path.exists(CODEX_CLI), "codex CLI not installed here")
    def test_in_the_real_sandbox_the_window_edits_its_worktree_and_nothing_else_and_cannot_write_git(self):
        self.assertEqual(self.start().returncode, 0)
        wt, repo = self.wt(), (self.home / "repo").resolve()

        def sandboxed(*command):
            return subprocess.run(
                [
                    CODEX_CLI,
                    "sandbox",
                    "-c",
                    'sandbox_mode="workspace-write"',
                    "-c",
                    "sandbox_workspace_write.exclude_tmpdir_env_var=true",
                    "-c",
                    "sandbox_workspace_write.exclude_slash_tmp=true",
                    "--",
                    *command,
                ],
                cwd=wt,
                capture_output=True,
                text=True,
                timeout=60,
            )

        self.assertEqual(
            sandboxed("sh", "-c", "echo ok > edited.txt").returncode, 0
        )  # an ordinary edit in the worktree works
        self.assertEqual((wt / "edited.txt").read_text(), "ok\n")
        for denied in (
            f"echo x > '{repo}/outside.txt'",
            f"echo x > '{self.home}/elsewhere.txt'",
            f"echo x > '{self.wt('orca-cx9', 'LIFE-9')}.txt'",  # a sibling worktree path
        ):
            self.assertNotEqual(sandboxed("sh", "-c", denied).returncode, 0, denied)
        gitdir = pathlib.Path(self.git("rev-parse", "--path-format=absolute", "--git-dir", cwd=wt))
        direct = sandboxed("sh", "-c", "git add edited.txt && git commit -qm x")
        self.assertNotEqual(
            direct.returncode, 0
        )  # a bare git write still fails in the sandbox: lifeos-git is the only way
        self.assertIn("Operation not permitted", direct.stderr)
        self.assertNotEqual(sandboxed("sh", "-c", f"echo x > '{gitdir}/probe'").returncode, 0)
        self.assertFalse((repo / "outside.txt").exists())
