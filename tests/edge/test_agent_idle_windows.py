"""(synthetic): a window name never starts a new window, an idle or finished window takes a task for another ticket, a program reuses such a
window before opening a tab, and the tab of an agent that ended is closed while a live one never is (Jim, Dec 2 2026). Same fake Orca, Claude
and desktop session as test_agent_start, kept in its own module so the test shards stay balanced."""

import json
import os
import time
import unittest

from tests.edge.test_agent_start import Base


class IdleWindows(Base):
    def test_a_named_window_working_on_another_ticket_is_refused_and_a_same_ticket_one_still_takes_it(self):
        self.assertEqual(self.run_script("start claude LIFE-999 uat-1 orca").returncode, 0)
        done = self.run_script("start orca-cc1 LIFE-1150 build-1 orca", "a different ticket")
        self.assertEqual(done.returncode, 17)
        self.assertEqual(self.out(done).splitlines()[0], "refused window_busy")
        self.assertEqual(len(self.terminals()), 1)
        self.assertFalse((self.home / "send.log").exists())  # nothing was typed into the busy window
        same = self.run_script("start orca-cc1 LIFE-999 uat-2 orca", "a follow-up")
        self.assertEqual(self.out(same).split()[0:3], ["delivered", "orca-cc1", "orca"])
        self.assertEqual(len(self.terminals()), 1)

    def test_a_finished_window_takes_another_ticket_by_name_and_a_program_reuses_it_before_opening_a_tab(self):
        self.assertEqual(self.run_script("start claude LIFE-999 uat-1 orca").returncode, 0)
        (self.home / "screen-finished").write_text("")
        done = self.run_script("start orca-cc1 LIFE-1150 build-1 orca", "the next ticket")
        self.assertEqual((done.returncode, self.out(done).split()[0:3]), (0, ["delivered", "orca-cc1", "orca"]))
        self.assertIn("the next ticket", (self.home / "sent-text").read_text())
        again = self.run_script("start claude LIFE-1151 build-2 orca", "one more")
        self.assertEqual(self.out(again).split()[0:3], ["delivered", "orca-cc1", "orca"])
        self.assertEqual(len(self.terminals()), 1)
        self.assertIn("reusing finished window orca-cc1", (self.state / "start.log").read_text())

    def test_start_new_opens_a_second_tab_beside_a_finished_window_and_leaves_that_window_alone(self):
        self.assertEqual(self.run_script("start claude LIFE-999 uat-1 orca").returncode, 0)
        (self.home / "screen-finished").write_text("")
        self.extra_env = {"LIFEOS_START_NEW": "1"}  # set at the Mac by a person; the forced command never carries it
        fresh = self.run_script("start claude LIFE-1150 build-new orca", "a fresh window")
        self.assertEqual(fresh.returncode, 0, self.out(fresh))
        self.assertEqual(len(self.terminals()), 2)  # a new tab; the finished window was not handed the task
        self.assertNotIn(
            "a fresh window", (self.home / "sent-text").read_text() if (self.home / "sent-text").exists() else ""
        )
        self.assertNotIn("reusing finished window", (self.state / "start.log").read_text())


class OrcaTabs(Base):
    def test_the_tab_of_an_ended_agent_closes_once_settled_and_a_live_one_stays(self):
        self.assertEqual(self.run_script("start claude LIFE-1 k1 orca").returncode, 0)
        self.assertEqual(self.run_script("start claude LIFE-2 k2 orca").returncode, 0)
        os.kill(self.terminals()[0]["pid"], 9)  # orca-cc1 ran its end_session
        time.sleep(0.3)
        self.run_script("list")
        self.assertEqual(
            len(self.terminals()), 2
        )  # its prompt file is minutes old at most: it may be starting, never closed
        for name in ("orca-cc1-LIFE-1.txt", "orca-cc2-LIFE-2.txt"):
            os.utime(self.state / "prompts" / name, (1, 1))  # long before any start that could still be settling
        listed = self.out(self.run_script("list"))
        self.assertIn("orca_tab closed term_1 orca-cc1 LIFE-1", listed)
        self.assertEqual([t["handle"] for t in self.terminals()], ["term_2"])
        self.assertIn("orca-cc2 LIFE-2 orca k2", listed)
        self.assertNotIn("orca_tab", self.out(self.run_script("list")))  # closed once, nothing left to report

    def test_a_tab_nobody_knows_is_reported_never_closed(self):
        (self.home / "orca-terminals.json").write_text(json.dumps([{"handle": "term_77", "title": "zsh"}]))
        listed = self.out(self.run_script("list"))
        self.assertIn("orca_tab unknown term_77 - zsh", listed)
        self.assertEqual(len(self.terminals()), 1)


if __name__ == "__main__":
    unittest.main()
