from tests.edge.test_agent_start import *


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
        self.assertEqual(self.out(self.run_script("start claude LIFE-1 k4 vscode")), "refused vscode_new_window")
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
        (self.home / "no-gui").write_text("")  # asuser always fails here
        done = self.run_script("start claude LIFE-1 k orca")
        self.assertEqual((done.returncode, self.out(done)), (0, "started orca-cc1 orca"))
        calls = (self.home / "orca-calls.log").read_text().splitlines()
        self.assertTrue(all(line.endswith("via_asuser=0") for line in calls), calls)
        (self.home / "no-gui").unlink()
        (self.home / "orca-needs-asuser").write_text("")
        self.end_agents()
        done = self.run_script("start claude LIFE-2 k2 orca")
        self.assertEqual((done.returncode, self.out(done)), (0, "started orca-cc1 orca"))
        self.assertTrue((self.home / "orca-calls.log").read_text().splitlines()[-1].endswith("via_asuser=1"))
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
