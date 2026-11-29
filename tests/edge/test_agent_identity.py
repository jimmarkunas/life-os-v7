"""(synthetic): a session knows its exact name (a start's marker or its own registration beats the app guess), a window Jim started himself is listed by
its real name but never stopped from here, and a start is refused while a registered window holds the name. Same fakes as test_agent_start."""

import os
import pathlib
import subprocess
import sys
import threading
import unittest

from tests.edge.test_agent_start import MAC, Base

HELPER = MAC / "agent_sessions.py"
NAME_SH = pathlib.Path(__file__).resolve().parents[2] / "tools" / "agent_name.sh"


class Identity(Base):
    def helper(self, *argv):
        return subprocess.run(
            [sys.executable, "-I", str(HELPER), "--home", str(self.home), "--ps", str(self.home / "ps"), *argv],
            capture_output=True,
            timeout=30,
            check=False,
        )

    def window(self):
        """A window Jim started himself: a process named claude, with no marker."""
        proc = subprocess.Popen(
            [str(self.home / "agent-bin" / "claude")], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL
        )
        self.spawned.append(proc)
        threading.Thread(target=proc.wait, daemon=True).start()
        return proc

    def test_a_started_session_is_named_by_its_marker_and_a_stranger_is_not(self):
        self.run_script("start mc01 LIFE-9 key-1 orca")
        pid = str(self.terminals()[0]["pid"])
        self.assertEqual(self.helper("whoami", f"1,{pid}").stdout.decode().strip(), "mc01")
        self.assertEqual(self.helper("whoami", "1").stdout.decode().strip(), "")

    def test_a_window_registers_and_is_listed_by_its_real_name_but_never_cancelled(self):
        proc = self.window()
        done = self.helper("register", "mc02", "claude-app", f"1,{proc.pid}")
        self.assertEqual((done.returncode, done.stdout.decode().strip()), (0, f"registered mc02 {proc.pid}"))
        self.assertEqual(self.helper("whoami", str(proc.pid)).stdout.decode().strip(), "mc02")
        self.assertEqual(self.out(self.run_script("list")), f"mc02 - claude-app registered {proc.pid} -")
        self.assertIn("started himself", self.out(self.run_script("status mc02")))
        done = self.run_script("cancel mc02")
        self.assertEqual(
            (done.returncode, self.out(done)), (8, f"refused registered_window mc02 claude-app {proc.pid}")
        )
        self.assertIsNone(proc.poll())  # the window is still there

    def test_a_start_is_refused_while_a_registered_window_holds_the_name_and_says_where(self):
        proc = self.window()
        self.helper("register", "mc01", "claude-app", str(proc.pid))
        done = self.run_script("start mc01 LIFE-1 k orca")
        self.assertEqual(done.returncode, 3)
        self.assertEqual(self.out(done).splitlines()[0], "refused session_live")
        self.assertIn(f"where: mc01 - claude-app registered {proc.pid}", self.out(done))
        self.assertEqual(self.terminals(), [])

    def test_a_window_that_registers_under_another_name_than_its_marker_is_not_stopped_as_the_marker_name(self):
        proc = self.claude_session(
            "mc02", "LIFE-1127", "k1", "claude-app", proc=self.window()
        )  # started as mc02 but it works as MC01
        self.assertEqual(self.out(self.run_script("list")).split()[0], "mc02")
        self.helper("register", "mc01", "claude-app", str(proc.pid))
        self.assertEqual(
            self.out(self.run_script("list")),
            f"mc01 LIFE-1127 claude-app registered {proc.pid} " + self.out(self.run_script("list")).split(" ", 5)[5],
        )
        self.assertEqual(self.run_script("cancel mc02").returncode, 0)  # nothing is live as mc02 now
        self.assertIsNone(proc.poll())

    def test_a_registration_that_names_the_marker_agent_changes_nothing(self):
        proc = self.claude_session("oc", "LIFE-9", "k1", "vscode")
        self.helper("register", "oc", "vscode", str(proc.pid))
        self.assertIn("oc LIFE-9 vscode k1", self.out(self.run_script("list")))
        self.assertEqual(self.out(self.run_script("cancel oc")), f"cancelled oc vscode {proc.pid} gone")

    def test_a_registration_is_forgotten_when_its_process_ends(self):
        proc = self.window()
        self.helper("register", "mc02", "claude-app", str(proc.pid))
        proc.kill()
        proc.wait()
        self.assertEqual(self.out(self.run_script("list")), "none_live")
        self.assertEqual(list((self.state / "registered").glob("*")), [])

    def test_only_a_claude_process_can_be_registered_and_only_known_names_and_surfaces(self):
        done = self.helper("register", "mc02", "claude-app", "1")
        self.assertEqual((done.returncode, done.stdout.decode().strip()), (2, "refused no_claude_process"))
        proc = self.window()
        for argv in (
            ("register", "root", "claude-app", str(proc.pid)),
            ("register", "mc02", "terminal", str(proc.pid)),
            ("register", "mc02", "claude-app", "x;y"),
        ):
            self.assertEqual(self.helper(*argv).returncode, 2, argv)


class NameScript(Base):
    def name(self, **env):
        base = {
            "PATH": "/usr/bin:/bin",
            "HOME": str(self.home),
            "LIFEOS_AGENT_PYTHON": sys.executable,
            "LIFEOS_AGENT_HELPER": str(MAC / "agent_sessions.py"),
        }
        done = subprocess.run(
            ["/bin/sh", str(NAME_SH)], env={**base, **env}, capture_output=True, timeout=30, check=False
        )
        return done.stdout.decode().strip()

    def test_an_exported_name_comes_first_then_the_app_guess(self):
        self.assertEqual(self.name(LIFEOS_AGENT="MC01", TERM_PROGRAM="vscode"), "MC01")
        self.assertEqual(self.name(TERM_PROGRAM="vscode"), "OC")
        self.assertEqual(self.name(__CFBundleIdentifier="com.anthropic.claudefordesktop"), "MC")
        self.assertEqual(self.name(), "UNKNOWN")
        self.assertEqual(
            self.name(LIFEOS_AGENT="root", TERM_PROGRAM="vscode"), "OC"
        )  # an unknown exported name is ignored

    def test_registering_an_unknown_name_is_refused(self):
        bad = subprocess.run(
            ["/bin/sh", str(NAME_SH), "--register", "root"],
            capture_output=True,
            check=False,
            env={"PATH": "/usr/bin:/bin"},
        )
        self.assertEqual(bad.returncode, 2)


if __name__ == "__main__":
    unittest.main()
