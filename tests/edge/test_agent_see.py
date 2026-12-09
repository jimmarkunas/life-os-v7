"""(synthetic): attended surfaces and the see / status / cancel verbs of the Mac start-agent, against the same fake Orca, fake Claude session list and fake
process table as test_agent_start (split so each module stays fast)."""

import json
import unittest
import urllib.parse

from tests.edge.test_agent_start import Base


class Attended(Base):
    def test_vscode_opens_the_claude_code_link_with_the_prompt_and_stops_at_waiting_for_jim(self):
        done = self.run_script("start claude LIFE-9 key-9 vscode", "task body")
        self.assertEqual(done.returncode, 0)
        self.assertEqual(
            self.out(done),
            "waiting_for_jim vsc-cc1 vscode VS Code: press Enter in the Claude Code tab to send the prompt",
        )
        url = (self.home / "opened.log").read_text().strip()
        self.assertTrue(url.startswith("vscode://anthropic.claude-code/open?prompt="))
        prompt = urllib.parse.unquote(url.split("prompt=", 1)[1])
        self.assertIn("lifeos-agent=vsc-cc1:LIFE-9:key-9 lifeos-surface=vscode", prompt)
        self.assertIn("task body", prompt)
        self.assertIn("(running sh tools/agent_name.sh prints it too)", prompt)  # no command substitution ate the text
        self.assertEqual(self.terminals(), [])

    def test_the_claude_app_gets_the_folder_and_the_prompt_and_the_default_surface_is_orca_for_every_program(self):
        done = self.run_script("start claude LIFE-9 key-9 claude-app", "task body")
        self.assertEqual(
            self.out(done), "waiting_for_jim app-cc1 claude-app Claude app: confirm the folder dialog, then press Enter"
        )
        url = (self.home / "opened.log").read_text().strip()
        self.assertTrue(url.startswith("claude://code/new?prompt="))
        self.assertIn("&folder=" + urllib.parse.quote(str(self.home / "repo"), safe=""), url)
        self.end_agents()
        home = self.state / "codex-home"
        home.mkdir()
        (home / "config.toml").write_text("")
        (home / "auth.json").write_text("{}")
        for program, name in (
            ("claude", "orca-cc1"),
            ("codex", "orca-cx1"),
        ):  # no surface named: Orca, hands-free, for each
            self.assertEqual(self.out(self.run_script(f"start {program} LIFE-9 key-9")), f"started {name} orca")
            self.end_agents()
        self.assertEqual(len((self.home / "opened.log").read_text().splitlines()), 1)  # nothing else opened an app link

    def test_an_app_that_is_not_running_or_no_desktop_session_opens_nothing(self):
        (self.home / "app-off").write_text("")
        done = self.run_script("start claude LIFE-1 k vscode")
        self.assertEqual((done.returncode, self.out(done)), (7, "refused app_not_running"))
        (self.home / "app-off").unlink()
        (self.home / "open-fails").write_text("")
        done = self.run_script("start claude LIFE-1 k vscode")
        self.assertEqual((done.returncode, self.out(done)), (7, "refused no_gui_session"))
        self.assertFalse((self.home / "opened.log").exists())

    def test_an_attended_link_opens_directly_without_asuser(self):
        (self.home / "no-gui").write_text("")  # asuser always fails here
        done = self.run_script("start claude LIFE-1 k claude-app")
        self.assertEqual(done.returncode, 0)
        self.assertEqual(len((self.home / "opened.log").read_text().splitlines()), 1)  # opened once, not retried

    def test_an_attended_text_is_cut_short_so_the_link_stays_small(self):
        self.run_script("start claude LIFE-9 k vscode", "x" * 4000)
        url = (self.home / "opened.log").read_text().strip()
        self.assertLess(urllib.parse.unquote(url).count("x"), 1600)


class SeeAndCancel(Base):
    def test_list_status_and_cancel_ask_the_real_system_for_an_orca_agent(self):
        self.run_script("start claude LIFE-9 key-1 orca")
        pid = self.terminals()[0]["pid"]
        listed = self.out(self.run_script("list"))
        self.assertRegex(
            listed, rf"^orca-cc1 LIFE-9 orca key-1 {pid} [A-Z][a-z]{{2}} \d\d, \d\d:\d\d [AP]M CT state=unknown$"
        )
        status = self.out(self.run_script("status orca-cc1")).splitlines()
        self.assertEqual(status[1:], ["first line", "second line"])
        self.assertEqual(self.out(self.run_script("cancel orca-cc1")), f"cancelled orca-cc1 orca {pid} gone")
        self.assertEqual(self.terminals(), [])
        self.assertEqual(self.out(self.run_script("list")), "none_live")
        # a tab this program closes names itself in start.log (when, why, window, handle, who ran it)
        closed = [x for x in (self.state / "start.log").read_text().splitlines() if " tab_close " in x]
        self.assertEqual(len(closed), 1)
        self.assertRegex(
            closed[0],
            r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d [AP]M C[SD]T tab_close cancel orca-cc1 term_\S+ pid \d+ parent \d+ ",
        )
        self.assertEqual(self.out(self.run_script("cancel orca-cc1")), "none_live orca-cc1")

    def test_an_agent_is_still_found_when_orca_stops_reporting_the_tab_title_and_it_is_ended_by_its_process(self):
        # Orca 1.4.282 reports no pane title and Claude renames its own tab: the tab no longer carries the marker (the proof for a named window)
        (self.home / "orca-title-lost").write_text("")
        done = self.run_script("start claude LIFE-1127 key-1 orca")
        self.assertEqual((done.returncode, self.out(done)), (0, "started orca-cc1 orca"))
        pid = self.terminals()[0]["pid"]
        # start-agent kept the tab's handle, so the tab is still found and read although its title lost the marker (Codex renames its tab the same way)
        self.assertRegex(
            self.out(self.run_script("list")), rf"^orca-cc1 LIFE-1127 orca key-1 {pid} .* CT state=unknown$"
        )
        status = self.out(self.run_script("status orca-cc1")).splitlines()
        self.assertEqual(status[1:], ["first line", "second line"])
        said = self.out(self.run_script("start orca-cc1 LIFE-1127 k2 orca")).splitlines()[0]
        self.assertEqual(
            said, f"delivered orca-cc1 orca {pid} orca confirmed"
        )  # typed into the tab found by its handle, and seen there
        for handle in (
            self.state / "handles"
        ).iterdir():  # a window started before handles were kept: found by its process, its tab cannot be read
            handle.unlink()
        self.assertRegex(self.out(self.run_script("list")), rf"^orca-cc1 LIFE-1127 orca k2 {pid} - state=unreadable$")
        status = self.out(self.run_script("status orca-cc1")).splitlines()
        self.assertEqual(
            status[1], f"transcript_not_found {pid}"
        )  # no tab and no transcript: said so, never an empty answer
        self.assertEqual(
            self.out(self.run_script("start orca-cc1 LIFE-1127 k2 orca")).splitlines()[0],
            "refused window_not_promptable",
        )  # same ticket, so the task goes to this session, but its tab cannot be found to type into: refused, nothing starts beside it
        self.assertEqual(self.out(self.run_script("cancel orca-cc1")), f"cancelled orca-cc1 orca {pid} gone")
        listed = self.out(self.run_script("list")).splitlines()
        # its tab could not be found to close (no marker, no handle): it is left for Jim and reported, never closed blind
        self.assertEqual(listed[0], "none_live")
        self.assertRegex(listed[1], r"^orca_tab unknown term_1 \S+ ORCA-CC1$")

    def test_an_app_session_is_found_by_its_marker_listed_and_cancelled_by_its_own_process(self):
        proc = self.claude_session("app-cc1", "LIFE-9", "k1", "claude-app")
        self.claude_session("vsc-cc1", "LIFE-8", "k2", "vscode", session="bbbbbbbb-2222")
        listed = self.out(self.run_script("list")).splitlines()
        self.assertEqual(len(listed), 2)
        self.assertIn(f"app-cc1 LIFE-9 claude-app k1 {proc.pid} ", listed[0] + " ")
        status = self.out(self.run_script("status app-cc1")).splitlines()
        self.assertIn("reading the ticket", status)
        answer = self.out(self.run_script("cancel app-cc1"))
        self.assertEqual(answer, f"cancelled app-cc1 claude-app {proc.pid} gone")
        proc.wait(timeout=5)
        self.assertIsNotNone(proc.poll())
        self.assertEqual(
            len(self.out(self.run_script("list")).splitlines()), 1
        )  # the other agent's session is untouched

    def test_a_session_without_the_marker_or_an_orca_session_in_the_claude_list_is_never_listed_twice(self):
        orca = self.claude_session(
            "orca-cc1", "LIFE-9", "k1", "orca"
        )  # an Orca session with no marker on its command line (moved to chat, Nov 30 2026) is listed once, from its transcript
        self.assertEqual(
            self.out(self.run_script("list")).splitlines(), [self.out(self.run_script("list")).splitlines()[0]]
        )
        self.assertIn(f"orca-cc1 LIFE-9 orca k1 {orca.pid}", self.out(self.run_script("list")))
        orca.kill()
        orca.wait()
        proc = self.sleeper()
        (self.home / "claude-agents.json").write_text(
            json.dumps([{"pid": proc.pid, "kind": "interactive", "sessionId": "cccccccc-3333", "startedAt": 1}])
        )
        self.assertEqual(
            self.out(self.run_script("list")), "none_live"
        )  # Jim's own sessions are never listed, so never cancelled

    def test_an_agent_that_will_not_stop_is_cancel_failed_never_gone(self):
        # a process we may not signal (pid 1) stands for one that survives: the answer must say so
        fake_ps = self.home / "ps"
        fake_ps.write_text(
            '#!/bin/sh\necho "1 /bin/sh /x/claude lifeos-agent=orca-cc1:LIFE-9:key-1 lifeos-surface=orca"\n'
        )
        fake_ps.chmod(0o755)
        self.extra_env = {"LIFEOS_AGENT_START_PS": str(fake_ps)}
        done = self.run_script("cancel orca-cc1")
        self.assertEqual((done.returncode, self.out(done)), (9, "cancel_failed orca-cc1 orca 1 still_alive"))

    def test_no_pidfile_or_other_record_of_liveness_is_kept(self):
        self.run_script("start claude LIFE-9 key-1 orca")
        self.assertEqual(list(self.state.glob("*.pid")), [])


if __name__ == "__main__":
    unittest.main()
