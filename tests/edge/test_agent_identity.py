"""(synthetic): a session knows its exact name (a start's marker or its own registration beats the app guess), a window Jim started himself is listed by
its real name but never stopped from here, and a start is refused while a registered window holds the name. Same fakes as test_agent_start."""

import os
import pathlib
import subprocess
import sys
import time
import unittest
import urllib.parse

from tests.edge.test_agent_start import MAC, Base

HELPER = MAC / "agent_sessions.py"
NAME_SH = pathlib.Path(__file__).resolve().parents[2] / "tools" / "agent_name.sh"


class Identity(Base):
    def test_a_started_session_is_named_by_its_marker_and_a_stranger_is_not(self):
        self.run_script("start claude LIFE-9 key-1 orca")
        pid = str(self.terminals()[0]["pid"])
        self.assertEqual(self.helper("whoami", f"1,{pid}").stdout.decode().strip(), "orca-cc1")
        self.assertEqual(self.helper("whoami", "1").stdout.decode().strip(), "")

    def test_a_window_registers_and_is_listed_by_its_real_name_but_never_cancelled(self):
        proc = self.window()
        done = self.helper("register", "app", "cc", "claude-app", f"1,{proc.pid}")
        self.assertEqual((done.returncode, done.stdout.decode().strip()), (0, f"registered app-cc1 {proc.pid}"))
        self.assertEqual(self.helper("whoami", str(proc.pid)).stdout.decode().strip(), "app-cc1")
        self.assertEqual(
            self.out(self.run_script("list")), f"app-cc1 - claude-app registered {proc.pid} - state=unreadable"
        )
        self.assertIn("started himself", self.out(self.run_script("status app-cc1")))
        done = self.run_script("cancel app-cc1")
        self.assertEqual(
            (done.returncode, self.out(done)), (8, f"refused registered_window app-cc1 claude-app {proc.pid}")
        )
        self.assertIsNone(proc.poll())  # the window is still there

    def test_a_register_takes_the_lowest_free_name_at_its_place_and_program(self):
        first, second, third = self.window(), self.window(), self.window()
        names = []
        for proc, args in ((first, ("app", "cc")), (second, ("app", "cc")), (third, ("vsc", "cx"))):
            done = self.helper("register", *args, "other", str(proc.pid))
            names.append(done.stdout.decode().split()[1])
        self.assertEqual(names, ["app-cc1", "app-cc2", "vsc-cx1"])
        first.kill()
        first.wait()
        fourth = self.window()
        done = self.helper("register", "app", "cc", "claude-app", str(fourth.pid))
        self.assertEqual(done.stdout.decode().split()[1], "app-cc1")  # the freed number is taken again

    def test_next_prints_the_lowest_free_name_and_counts_every_live_window(self):
        self.assertEqual(self.helper("next", "orca", "cc").stdout.decode().strip(), "orca-cc1")
        self.assertEqual(self.helper("next", "vsc", "cx").stdout.decode().strip(), "vsc-cx1")
        self.run_script("start claude LIFE-9 key-1 orca")
        self.run_script("start claude LIFE-9 key-2 orca")
        argv = ("--orca", str(self.home / "orca"))
        self.assertEqual(self.helper(*argv, "next", "orca", "cc").stdout.decode().strip(), "orca-cc3")
        self.assertEqual(self.helper(*argv, "next", "orca", "cx").stdout.decode().strip(), "orca-cx1")
        os.kill(self.terminals()[0]["pid"], 9)
        time.sleep(0.3)
        self.assertEqual(self.helper(*argv, "next", "orca", "cc").stdout.decode().strip(), "orca-cc1")
        for bad in (("next", "root", "cc"), ("next", "orca", "oc"), ("next", "orca"), ("next", "orca", "cc", "x")):
            self.assertEqual(self.helper(*bad).returncode, 2, bad)

    def test_a_named_task_for_a_registered_window_that_cannot_take_it_is_refused_and_says_where(self):
        proc = self.window()
        self.helper("register", "app", "cc", "claude-app", str(proc.pid))
        done = self.run_script("start app-cc1 LIFE-1 k orca")
        self.assertEqual(done.returncode, 3)
        self.assertEqual(self.out(done).splitlines()[0], "refused session_live")
        self.assertIn(f"where: app-cc1 - claude-app registered {proc.pid}", self.out(done))
        self.assertEqual(self.terminals(), [])

    def test_a_registered_window_holds_its_name_so_a_program_start_there_takes_the_next_number(self):
        proc = self.window()
        self.helper("register", "app", "cc", "claude-app", str(proc.pid))
        done = self.run_script("start claude LIFE-1 k claude-app")
        self.assertEqual(self.out(done).split()[0:3], ["waiting_for_jim", "app-cc2", "claude-app"])
        self.assertIn("lifeos-agent=app-cc2:LIFE-1:k", urllib.parse.unquote((self.home / "opened.log").read_text()))

    def test_a_window_started_from_here_that_asks_for_a_name_keeps_the_one_its_marker_gave_it_and_stays_stoppable(self):
        proc = self.claude_session("app-cc1", "LIFE-1127", "k1", "claude-app", proc=self.window())
        done = self.helper("--claude", str(self.home / "claude"), "register", "app", "cc", "claude-app", str(proc.pid))
        self.assertEqual(done.stdout.decode().strip(), f"registered app-cc1 {proc.pid}")
        listed = self.out(self.run_script("list")).split()
        self.assertEqual(
            (listed[0], listed[3]), ("app-cc1", "k1")
        )  # still listed by its marker, not as a registered window
        self.assertEqual(list((self.state / "registered").glob("*")), [])
        self.assertEqual(self.run_script("cancel app-cc1").returncode, 0)
        proc.wait(timeout=5)

    def test_a_registration_is_forgotten_when_its_process_ends(self):
        proc = self.window()
        self.helper("register", "app", "cc", "claude-app", str(proc.pid))
        proc.kill()
        proc.wait()
        self.assertEqual(self.out(self.run_script("list")), "none_live")
        self.assertEqual(list((self.state / "registered").glob("*")), [])

    def test_only_a_claude_process_can_be_registered_and_only_known_places_programs_and_surfaces(self):
        done = self.helper("register", "app", "cc", "claude-app", "1")
        self.assertEqual((done.returncode, done.stdout.decode().strip()), (2, "refused no_claude_process"))
        proc = self.window()
        for argv in (
            ("register", "root", "cc", "claude-app", str(proc.pid)),
            ("register", "app", "oc", "claude-app", str(proc.pid)),
            ("register", "app", "cc", "terminal", str(proc.pid)),
            ("register", "app", "cc", "claude-app", "x;y"),
            ("register", "mc02", "claude-app", str(proc.pid)),  # the old form, a name and no program
            ("register", "app-cc1", "cc", "claude-app", str(proc.pid)),  # a name is never picked by hand
        ):
            self.assertEqual(self.helper(*argv).returncode, 2, argv)
        self.assertEqual(list((self.state / "registered").glob("*")), [])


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

    def test_an_exported_name_comes_first_and_the_app_never_guesses_one(self):
        self.assertEqual(self.name(LIFEOS_AGENT="ORCA-CC1", TERM_PROGRAM="vscode"), "ORCA-CC1")
        self.assertEqual(self.name(LIFEOS_AGENT="app-cc12"), "APP-CC12")  # case does not matter
        self.assertEqual(self.name(LIFEOS_AGENT="vsc-cx3"), "VSC-CX3")
        self.assertEqual(self.name(TERM_PROGRAM="vscode"), "UNKNOWN")
        self.assertEqual(self.name(__CFBundleIdentifier="com.anthropic.claudefordesktop"), "UNKNOWN")
        self.assertEqual(self.name(), "UNKNOWN")
        for bad in ("root", "OC", "MC01", "MC02", "CODEX", "ORCA-CC0", "ORCA-CC100", "ORCA-CC01", "ORCA-XX1"):
            self.assertEqual(self.name(LIFEOS_AGENT=bad, TERM_PROGRAM="vscode"), "UNKNOWN", bad)

    def test_registering_where_the_window_cannot_be_told_is_refused(self):
        bad = subprocess.run(
            ["/bin/sh", str(NAME_SH), "--register"],
            capture_output=True,
            check=False,
            env={"PATH": "/usr/bin:/bin"},
        )
        self.assertEqual(bad.returncode, 2)

    def test_registering_from_a_claude_process_takes_the_lowest_free_name_at_its_place_and_program(self):
        fake = self.home / "agent-bin2"
        fake.mkdir()
        wrapper = fake / "claude"
        wrapper.write_text(f'#!/bin/sh\n/bin/sh "{NAME_SH}" --register\n')
        wrapper.chmod(0o755)
        base = {
            "PATH": "/usr/bin:/bin",
            "HOME": str(self.home),
            "LIFEOS_AGENT_PYTHON": sys.executable,
            "LIFEOS_AGENT_HELPER": str(MAC / "agent_sessions.py"),
            "TERM_PROGRAM": "vscode",
        }
        done = subprocess.run([str(wrapper)], env=base, capture_output=True, timeout=30, check=False)
        self.assertRegex(done.stdout.decode().strip(), r"^registered vsc-cc1 [0-9]+$")
        done = subprocess.run(
            [str(wrapper)], env={**base, "LIFEOS_PROGRAM": "cx"}, capture_output=True, timeout=30, check=False
        )
        self.assertRegex(done.stdout.decode().strip(), r"^registered vsc-cx1 [0-9]+$")


if __name__ == "__main__":
    unittest.main()
