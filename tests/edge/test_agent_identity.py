"""(synthetic): a session knows its exact name (a start's marker or its own registration beats the app guess), a window Jim started himself is listed by
its real name but never stopped from here, and a start is refused while a registered window holds the name. Same fakes as test_agent_start."""

import hashlib
import json
import os
import pathlib
import shutil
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
        self.assertEqual(
            self.out(self.run_script("status app-cc1")).splitlines()[1], f"transcript_not_found {proc.pid}"
        )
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

    def test_the_fixed_slots_run_out_and_a_new_window_is_refused_not_given_a_higher_number(self):
        a, b, c, d = self.window(), self.window(), self.window(), self.window()
        said = [self.helper("register", "app", "cc", "claude-app", str(p.pid)) for p in (a, b, c)]
        self.assertEqual(
            [x.stdout.decode().split()[1] if x.returncode == 0 else "refused" for x in said],
            ["app-cc1", "app-cc2", "refused"],
        )
        self.assertEqual(said[2].stdout.decode().strip(), "refused no_free_name")
        self.assertEqual(
            self.helper("register", "vsc", "cc", "vscode", str(d.pid)).stdout.decode().split()[1], "vsc-cc1"
        )
        self.assertEqual(self.helper("next", "vsc", "cc").stdout.decode().strip(), "vsc-cc2")  # two slots per surface
        self.assertEqual(
            self.helper("next", "app", "cx").stdout.decode().strip(), "refused no_free_name"
        )  # no Codex slot in the Claude app
        self.assertEqual(self.helper("next", "orca", "cc").stdout.decode().strip(), "orca-cc1")  # Orca stays dynamic

    def test_a_replacement_chat_takes_the_slot_its_dead_predecessor_held_and_the_predecessor_is_gone_from_every_reader(
        self,
    ):
        old = self.window()
        self.helper("register", "app", "cc", "claude-app", str(old.pid))
        keep = self.window()
        self.helper("register", "app", "cc", "claude-app", str(keep.pid))  # app-cc2 stays untouched
        old.kill()
        old.wait()
        time.sleep(0.3)
        new = self.window()
        self.assertEqual(
            self.helper("register", "app", "cc", "claude-app", str(new.pid)).stdout.decode().split()[1], "app-cc1"
        )
        self.assertEqual(
            self.helper("whoami", str(old.pid)).stdout.decode().strip(), ""
        )  # the prior session names nothing
        listed = self.out(self.run_script("list")).splitlines()
        self.assertEqual(sorted(l.split()[0] for l in listed), ["app-cc1", "app-cc2"])
        self.assertEqual(
            self.helper("whoami", str(keep.pid)).stdout.decode().strip(), "app-cc2"
        )  # the live claim is preserved
        self.assertEqual(len(list((self.state / "registered").glob("*"))), 2)

    def test_a_registry_entry_for_a_slot_outside_the_fixed_ones_is_never_listed_and_cannot_take_work(self):
        proc = self.window()
        began = self.out(subprocess.run(["/bin/ps", "-o", "lstart=", "-p", str(proc.pid)], capture_output=True))
        began = " ".join(began.split())
        (self.state / "registered").mkdir(parents=True, exist_ok=True)
        (self.state / "registered" / str(proc.pid)).write_text(f"app-cc3\n{began}\nclaude-app\n")
        self.assertEqual(self.out(self.run_script("list")), "none_live")
        self.assertEqual(self.helper("whoami", str(proc.pid)).stdout.decode().strip(), "")
        task = self.home / "task.txt"
        task.write_text("do it")
        self.assertEqual(self.helper("deliver", "app-cc3", str(task)).returncode, 2)  # refused, never typed into

    def test_two_windows_asking_for_the_last_slot_at_the_same_time_get_it_once(self):
        first, second = self.window(), self.window()
        keep = self.window()
        self.helper("register", "app", "cc", "claude-app", str(keep.pid))  # app-cc1 taken; app-cc2 is the last
        asks = [
            subprocess.Popen(
                [
                    sys.executable,
                    "-I",
                    str(MAC / "agent_sessions.py"),
                    "--home",
                    str(self.home),
                    "--ps",
                    str(self.home / "ps"),
                    "register",
                    "app",
                    "cc",
                    "claude-app",
                    str(p.pid),
                ],
                stdout=subprocess.PIPE,
                env={**os.environ, "FAKE_HOME": str(self.home)},
            )
            for p in (first, second)
        ]
        said = sorted(a.communicate(timeout=30)[0].decode().strip().split()[0] for a in asks)
        self.assertEqual(said, ["refused", "registered"])
        self.assertEqual(len(list((self.state / "registered").glob("*"))), 2)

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
        self.assertEqual(done.returncode, 16)
        self.assertEqual(self.out(done).splitlines()[0], "refused window_not_promptable")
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

    def test_a_codex_window_registers_and_a_refusal_names_the_process_it_looked_for(self):
        done = self.helper("register", "orca", "cx", "orca", "1")
        self.assertEqual((done.returncode, done.stdout.decode().strip()), (2, "refused no_codex_process"))
        shutil.copy(self.home / "agent-bin" / "claude", self.home / "agent-bin" / "codex")
        proc = subprocess.Popen(
            [str(self.home / "agent-bin" / "codex")], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL
        )
        self.spawned.append(proc)
        self.assertEqual(
            self.helper("register", "orca", "cx", "orca", str(proc.pid)).stdout.decode().strip(),
            f"registered orca-cx1 {proc.pid}",
        )
        claude_only = self.helper("register", "orca", "cc", "orca", str(proc.pid))
        self.assertEqual(
            claude_only.stdout.decode().strip(), "refused no_claude_process"
        )  # a Codex process is never taken for a Claude window


class Rename(Base):
    """The registry entry is the one place a window's name lives, so a rename shows in list, status and tools/agent_name.sh at once."""

    def rename(self, *argv):
        done = self.helper("--claude", str(self.home / "claude"), "rename", *argv)
        return done.returncode, done.stdout.decode().strip()

    def registered_window(self):
        proc = self.window()
        self.helper("register", "app", "cc", "claude-app", str(proc.pid))
        return proc

    def test_a_rename_changes_the_one_entry_every_reader_shows_and_tells_the_window(self):
        proc = self.registered_window()
        code, said = self.rename("app-cc1", "app-cc2")
        self.assertEqual((code, said), (0, f"renamed app-cc1 app-cc2 claude-app {proc.pid} not_delivered"))
        self.assertEqual(self.helper("whoami", str(proc.pid)).stdout.decode().strip(), "app-cc2")  # tools/agent_name.sh
        self.assertEqual(
            self.out(self.run_script("list")), f"app-cc2 - claude-app registered {proc.pid} - state=unreadable"
        )
        self.assertEqual(
            self.out(self.run_script("status app-cc2")).splitlines()[1], f"transcript_not_found {proc.pid}"
        )
        self.assertEqual(self.out(self.run_script("status app-cc1")), "none_live app-cc1")
        self.assertEqual(len(list((self.state / "registered").glob("*"))), 1)  # one entry, no second copy
        self.assertEqual(self.helper("next", "app", "cc").stdout.decode().strip(), "app-cc1")  # the old name is free

    def test_a_rename_by_the_script_works_with_a_window_id_and_is_logged(self):
        proc = self.registered_window()
        done = self.run_script(f"rename app-cc1 app-cc2 {proc.pid}")
        self.assertEqual(
            (done.returncode, self.out(done)), (0, f"renamed app-cc1 app-cc2 claude-app {proc.pid} not_delivered")
        )
        self.assertIn("rename app-cc1 -> app-cc2", (self.state / "start.log").read_text())

    def test_a_name_held_by_a_live_window_is_refused_and_names_the_holder_and_a_closed_windows_name_is_free(self):
        first, second = self.registered_window(), self.registered_window()
        code, said = self.rename("app-cc2", "app-cc1")
        self.assertEqual((code, said), (13, f"refused name_taken app-cc1 claude-app {first.pid}"))
        first.kill()
        first.wait()
        time.sleep(0.2)
        self.assertEqual(self.rename("app-cc2", "app-cc1")[0], 0)  # its window closed: the name is free
        self.assertEqual(self.helper("whoami", str(second.pid)).stdout.decode().strip(), "app-cc1")

    def test_a_bad_name_an_unknown_agent_and_a_wrong_place_or_program_are_refused_and_change_nothing(self):
        proc = self.registered_window()
        for new in (
            "app-cc0",
            "app-cc100",
            "app-cc01",
            "root",
            "APP-CC2",
            "orca-cc2",
            "vsc-cc2",
            "app-cx2",
            "app-cc3",
            "app-cx1",
            "vsc-cx2",
            "",
        ):
            self.assertEqual(self.rename("app-cc1", new), (2, "refused bad_pattern"), new)
        self.assertEqual(self.rename("app-cc7", "app-cc2"), (11, "refused unknown_agent"))
        self.assertEqual(self.rename("root", "app-cc2"), (11, "refused unknown_agent"))
        self.assertEqual(self.helper("whoami", str(proc.pid)).stdout.decode().strip(), "app-cc1")

    def test_renaming_to_the_same_name_changes_nothing(self):
        proc = self.registered_window()
        self.assertEqual(
            self.rename("app-cc1", "app-cc1"), (0, f"renamed app-cc1 app-cc1 claude-app {proc.pid} unchanged")
        )

    def test_two_windows_of_one_name_need_the_id_and_the_id_decides(self):
        self.run_script("start claude LIFE-9 key-1 orca")
        self.run_script("start claude LIFE-9 key-2 orca")
        names = [r.split()[0] for r in self.out(self.run_script("list")).splitlines()]
        self.assertEqual(names, ["orca-cc1", "orca-cc2"])
        pid = self.out(self.run_script("list")).splitlines()[1].split()[4]
        self.assertEqual(self.rename("orca-cc2", "orca-cc5", pid)[0], 0)
        self.assertEqual(self.rename("orca-cc2", "orca-cc6", "1")[1], "refused unknown_agent orca-cc2")

    def test_a_window_started_from_here_keeps_its_ticket_and_stays_stoppable_and_readable_after_a_rename(self):
        self.run_script("start claude LIFE-9 key-1 orca")
        pid = self.out(self.run_script("list")).split()[4]
        code, said = self.rename("orca-cc1", "orca-cc4")
        self.assertEqual((code, said.split()[:5]), (0, ["renamed", "orca-cc1", "orca-cc4", "orca", pid]))
        listed = self.out(self.run_script("list")).split()
        self.assertEqual((listed[0], listed[1], listed[3], listed[4]), ("orca-cc4", "LIFE-9", "key-1", pid))
        self.assertNotIn("state=unreadable", listed[-1])  # the screen is still read: only the name changed
        self.assertEqual(self.helper("whoami", pid).stdout.decode().strip(), "orca-cc4")
        done = self.run_script(f"cancel orca-cc4 {pid}")
        self.assertEqual(done.returncode, 0)

    def test_a_window_whose_screen_cannot_be_read_is_renamed_just_the_same(self):
        self.run_script("start claude LIFE-9 key-1 orca")
        (self.home / "orca-terminals.json").write_text("[]")  # the tab is gone: the process still lives
        listed = self.out(self.run_script("list"))
        self.assertIn("state=unreadable", listed)
        self.assertEqual(self.rename("orca-cc1", "orca-cc3")[0], 0)
        self.assertIn("orca-cc3", self.out(self.run_script("list")))

    def test_the_script_refuses_a_bad_request_before_the_helper_runs(self):
        self.registered_window()
        for command in ("rename", "rename app-cc1", "rename app-cc1 app-cc2 x", "rename app-cc1 app-cc2 1 2"):
            self.assertEqual(self.run_script(command).returncode, 2, command)
        self.assertEqual((self.run_script("rename root app-cc2").returncode), 11)
        done = self.run_script("rename app-cc1 root")
        self.assertEqual((done.returncode, self.out(done)), (2, "refused bad_pattern"))
        self.assertEqual(self.run_script("rename app-cc1 app-cc2; id").returncode, 2)

    def test_a_rename_still_works_when_starts_are_switched_off(self):
        self.registered_window()
        (self.state / "DISABLED").write_text("")
        self.assertEqual(self.rename("app-cc1", "app-cc2")[0], 0)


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
        self.assertEqual(self.name(LIFEOS_AGENT="app-cc2"), "APP-CC2")  # case does not matter
        self.assertEqual(self.name(LIFEOS_AGENT="vsc-cx1"), "VSC-CX1")
        self.assertEqual(self.name(LIFEOS_AGENT="orca-cx12"), "ORCA-CX12")  # Orca numbering is dynamic
        for wrong in (
            "vsc-cx3",
            "vsc-cc2",
            "app-cc3",
            "app-cx1",
        ):  # a slot outside the four fixed ones is never a live name
            self.assertEqual(self.name(LIFEOS_AGENT=wrong), "UNKNOWN", wrong)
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

    def test_a_codex_window_is_told_by_its_thread_id_without_life_os_program_and_an_explicit_program_wins(self):
        fake = self.home / "agent-bin3"
        fake.mkdir()
        wrapper = fake / "claude"
        wrapper.write_text(f'#!/bin/sh\n/bin/sh "{NAME_SH}" --register\n')
        wrapper.chmod(0o755)
        base = {
            "PATH": "/usr/bin:/bin",
            "HOME": str(self.home),
            "LIFEOS_AGENT_PYTHON": sys.executable,
            "LIFEOS_AGENT_HELPER": str(MAC / "agent_sessions.py"),
            "ORCA_AGENT_SESSION_ID": "chat-1",
            "CODEX_THREAD_ID": "thread-1",
        }
        done = subprocess.run([str(wrapper)], env=base, capture_output=True, timeout=30, check=False)
        self.assertRegex(done.stdout.decode().strip(), r"^registered orca-cx[0-9]+ [0-9]+$")
        done = subprocess.run(
            [str(wrapper)], env={**base, "LIFEOS_PROGRAM": "cc"}, capture_output=True, timeout=30, check=False
        )
        self.assertRegex(done.stdout.decode().strip(), r"^registered orca-cc[0-9]+ [0-9]+$")


if __name__ == "__main__":
    unittest.main()


class SelfStartedTranscript(Base):
    """a window Jim started himself, or an Orca tab he moved to the chat view, is read from its own transcript, read-only: the last 20 lines and
    the time of the last one; a transcript that is not there is said so with the window id; a window that exited is gone."""

    SID = "feedface0badc0de"

    def vsc_window(self, entries=None, raw=None):
        proc = self.window()
        self.helper("register", "vsc", "cc", "vscode", str(proc.pid))
        sessions = self.home / ".claude" / "sessions"
        sessions.mkdir(parents=True, exist_ok=True)
        (sessions / f"{proc.pid}.json").write_text(
            json.dumps({"pid": proc.pid, "sessionId": self.SID, "kind": "interactive"})
        )
        (sessions / f"{proc.pid}.deadbeef.key").write_text("not-a-real-key-and-never-read")
        if entries is not None or raw is not None:
            folder = self.home / ".claude" / "projects" / "-some-project"
            folder.mkdir(parents=True, exist_ok=True)
            (folder / f"{self.SID}.jsonl").write_text(
                raw if raw is not None else "\n".join(json.dumps(e) for e in entries)
            )
        return proc

    @staticmethod
    def said(text, at, role="assistant", **extra):
        return {
            "type": role,
            "timestamp": at,
            "message": {"role": role, "content": [{"type": "text", "text": text}], **extra},
        }

    def test_a_found_transcript_gives_its_last_20_lines_and_the_time_of_the_last_one_in_central(self):
        entries = [
            self.said(f"line {n}", f"2026-12-01T21:{n:02d}:00.000Z", "assistant" if n % 2 else "user")
            for n in range(30)
        ]
        entries.append(
            {
                "type": "assistant",
                "timestamp": "2026-12-01T21:28:28.800Z",
                "message": {
                    "role": "assistant",
                    "stop_reason": "end_turn",
                    "content": [{"type": "text", "text": "all done"}],
                },
            }
        )
        entries.insert(
            5,
            {
                "type": "api-request-blob",
                "message": {"role": "system", "content": [{"type": "text", "text": "WHOLE PROMPT"}]},
            },
        )
        proc = self.vsc_window(entries)
        got = self.out(self.run_script("status vsc-cc1")).splitlines()
        self.assertEqual(got[0], f"vsc-cc1 - vscode registered {proc.pid} - state=idle last=Dec 01, 03:28 PM CT")
        self.assertEqual(got[1], "last_line_at=Dec 01, 03:28 PM CT")
        self.assertEqual((len(got) - 2, got[-1], got[2]), (20, "all done", "line 11"))
        self.assertNotIn("WHOLE PROMPT", "\n".join(got))
        self.assertIn("state=idle last=Dec 01, 03:28 PM CT", self.out(self.run_script("list")))

    def test_a_tool_call_is_one_line_and_a_tool_result_shows_nothing(self):
        entries = [
            {
                "type": "assistant",
                "timestamp": "2026-12-01T21:00:00.000Z",
                "message": {
                    "role": "assistant",
                    "content": [{"type": "tool_use", "name": "Bash", "input": {"command": "cat secret"}}],
                },
            },
            {
                "type": "user",
                "timestamp": "2026-12-01T21:00:01.000Z",
                "message": {"role": "user", "content": [{"type": "tool_result", "content": "OUTPUT OF THE TOOL"}]},
            },
        ]
        self.vsc_window(entries)
        got = self.out(self.run_script("status vsc-cc1")).splitlines()
        self.assertEqual(got[1:], ["last_line_at=Dec 01, 03:00 PM CT", "tool: Bash"])

    def test_a_transcript_that_is_not_there_is_transcript_not_found_with_the_window_id_never_an_empty_answer(self):
        proc = self.vsc_window()  # the session file exists, the transcript does not
        got = self.out(self.run_script("status vsc-cc1")).splitlines()
        self.assertEqual((got[0].endswith("state=unreadable"), got[1:]), (True, [f"transcript_not_found {proc.pid}"]))
        (self.home / ".claude" / "sessions" / f"{proc.pid}.json").unlink()  # no session file either
        self.assertEqual(
            self.out(self.run_script("status vsc-cc1")).splitlines()[1:], [f"transcript_not_found {proc.pid}"]
        )

    def test_an_empty_transcript_says_so_by_a_dash_time_and_no_lines(self):
        self.vsc_window(raw="")
        got = self.out(self.run_script("status vsc-cc1")).splitlines()
        self.assertEqual(got[1:], ["last_line_at=-"])

    def test_a_session_file_for_another_process_is_not_trusted_and_a_bad_session_id_finds_nothing(self):
        proc = self.vsc_window([self.said("hello", "2026-12-01T21:00:00.000Z")])
        (self.home / ".claude" / "sessions" / f"{proc.pid}.json").write_text(
            json.dumps({"pid": 1, "sessionId": self.SID})
        )
        self.assertEqual(
            self.out(self.run_script("status vsc-cc1")).splitlines()[1:], [f"transcript_not_found {proc.pid}"]
        )
        (self.home / ".claude" / "sessions" / f"{proc.pid}.json").write_text(
            json.dumps({"pid": proc.pid, "sessionId": "../../etc/passwd"})
        )
        self.assertEqual(
            self.out(self.run_script("status vsc-cc1")).splitlines()[1:], [f"transcript_not_found {proc.pid}"]
        )

    def test_a_window_that_exited_is_gone_and_chat_still_cannot_stop_a_live_one(self):
        proc = self.vsc_window([self.said("hello", "2026-12-01T21:00:00.000Z")])
        done = self.run_script("cancel vsc-cc1")
        self.assertEqual((done.returncode, self.out(done)), (8, f"refused registered_window vsc-cc1 vscode {proc.pid}"))
        self.assertIsNone(proc.poll())
        proc.kill()
        proc.wait()
        self.assertEqual(self.out(self.run_script("status vsc-cc1")), "none_live vsc-cc1")

    def test_a_window_that_lives_in_an_orca_profile_is_found_and_read_by_a_caller_without_its_config_dir(self):
        """Orca runs its windows with the profile's home as CLAUDE_CONFIG_DIR, so Claude's own list and session registry for them are there; the Mac
        script is called without that variable and must still list and read them."""
        profile = self.home / "Library" / "Application Support" / "orca" / "claude-profiles" / "p1" / "home"
        (profile / "sessions").mkdir(parents=True)
        (self.home / "claude").write_text(
            "#!/bin/sh\n"
            f'[ "$CLAUDE_CONFIG_DIR" = "{profile}" ] && exec /usr/bin/python3 - <<\'PY\'\n'
            "import json, os\n"
            "print(json.dumps([{'pid': int(os.environ['FAKE_PID']), 'kind': 'interactive', 'sessionId': 'cafe0001', 'startedAt': 1795949550230}]))\n"
            "PY\n"
            "echo '[]'\n"
        )
        proc = self.window()
        marker = "lifeos-agent=orca-cc7:LIFE-9:k1 lifeos-surface=orca"
        folder = self.home / ".claude" / "projects" / "p"
        folder.mkdir(parents=True)
        (folder / "cafe0001.jsonl").write_text(
            json.dumps(
                {
                    "type": "user",
                    "timestamp": "2026-12-01T21:00:00.000Z",
                    "message": {"role": "user", "content": f"({marker})"},
                }
            )
            + "\n"
            + json.dumps(self.said("working on it", "2026-12-01T21:01:00.000Z"))
            + "\n"
        )
        env = {**os.environ, "FAKE_PID": str(proc.pid)}
        done = subprocess.run(
            [
                sys.executable,
                "-I",
                str(HELPER),
                "--home",
                str(self.home),
                "--claude",
                str(self.home / "claude"),
                "status",
                "orca-cc7",
            ],
            capture_output=True,
            env={k: v for k, v in env.items() if k in ("FAKE_PID", "PATH", "HOME")},
        )
        lines = done.stdout.decode().strip().splitlines()
        self.assertEqual(
            lines[0], f"orca-cc7 LIFE-9 orca k1 {proc.pid} Nov 29, 04:52 AM CT state=working last=Dec 01, 03:01 PM CT"
        )
        self.assertEqual(lines[1:], ["last_line_at=Dec 01, 03:01 PM CT", "(" + marker + ")", "working on it"])

    def test_a_registered_window_whose_session_file_is_in_an_orca_profile_is_read_too(self):
        proc = self.window()
        self.helper("register", "vsc", "cc", "vscode", str(proc.pid))
        profile = (
            self.home / "Library" / "Application Support" / "orca" / "claude-profiles" / "p1" / "home" / "sessions"
        )
        profile.mkdir(parents=True)
        (profile / f"{proc.pid}.json").write_text(json.dumps({"pid": proc.pid, "sessionId": self.SID}))
        folder = self.home / ".claude" / "projects" / "-p"
        folder.mkdir(parents=True)
        (folder / f"{self.SID}.jsonl").write_text(
            json.dumps(self.said("from the profile", "2026-12-01T21:00:00.000Z")) + "\n"
        )
        got = self.out(self.run_script("status vsc-cc1")).splitlines()
        self.assertEqual(got[1:], ["last_line_at=Dec 01, 03:00 PM CT", "from the profile"])

    def test_the_last_20_lines_are_found_even_when_large_records_follow_them(self):
        entries = [self.said(f"line {n}", f"2026-12-01T21:{n:02d}:00.000Z") for n in range(25)]
        big = {
            "type": "user",
            "timestamp": "2026-12-01T22:00:00.000Z",
            "message": {"role": "user", "content": [{"type": "tool_result", "content": "x" * 200000}]},
        }
        self.vsc_window(entries + [big, big, big])
        got = self.out(self.run_script("status vsc-cc1")).splitlines()
        self.assertEqual((len(got) - 2, got[2], got[-1]), (20, "line 5", "line 24"))
        self.assertEqual(got[1], "last_line_at=Dec 01, 03:24 PM CT")


class Proc:
    """a process we did not start with Popen (a window's own child), killed at the end if it is still there"""

    def __init__(self, pid):
        self.pid = pid

    def kill(self):
        try:
            os.kill(self.pid, 9)
        except OSError:
            pass


class Attest(Base):
    """The Mac decides which window a stdio client belongs to from its own process table: the client must still be the same process, its command line must name
    the credential, and the window is the closest registered ancestor found by real parents (never a list the caller supplies)."""

    def setUp(self):
        super().setUp()
        (self.home / "win").mkdir()
        self.make(
            "win/proxy", f"#!{sys.executable}\nimport time\ntime.sleep(3600)\n"
        )  # not /bin/sh: macOS hides the environment of its own binaries
        self.make(
            "win/claude",
            '#!/bin/sh\n"$FAKE_HOME/win/proxy" --credential "$CRED" &\necho $! > "$FAKE_HOME/proxy.pid"\ni=0; while [ $i -lt 900 ]; do sleep 1; i=$((i+1)); done\n',
        )

    def stdio_window(self, cred="mac-claude-code", register=True):
        env = {
            **{k: v for k, v in os.environ.items() if k != "CLAUDE_CODE_SESSION_ID"},
            "FAKE_HOME": str(self.home),
            "CRED": cred,
        }
        window = subprocess.Popen(
            [str(self.home / "win" / "claude")], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, env=env
        )
        self.spawned.append(window)
        for _ in range(100):
            if (self.home / "proxy.pid").exists() and (self.home / "proxy.pid").read_text().strip():
                break
            time.sleep(0.05)
        proxy = int((self.home / "proxy.pid").read_text())
        (self.home / "proxy.pid").unlink()
        self.spawned.append(Proc(proxy))
        if register:
            self.assertEqual(self.helper("register", "app", "cc", "claude-app", str(window.pid)).returncode, 0)
        return window, proxy

    def start_of(self, pid):
        out = subprocess.run(["/bin/ps", "-o", "lstart=", "-p", str(pid)], capture_output=True, text=True).stdout
        return "_".join(out.split())

    def attest(self, cred, pid, start):
        done = self.helper("attest", cred, str(pid), start)
        return done.returncode, done.stdout.decode().strip()

    def test_a_client_under_a_registered_window_is_attested_to_exactly_that_window(self):
        window, proxy = self.stdio_window()
        code, line = self.attest("mac-claude-code", proxy, self.start_of(proxy))
        self.assertEqual(code, 0, line)
        self.assertEqual(
            line, f"attested app-cc1 {window.pid} claude-app {self.start_of(window.pid)} -"
        )  # no Concord id recorded

    def claude_record(self, window_pid, session="55555555-5555-5555-5555-555555555555", **over):
        """Claude Code's own record of a window process, as `~/.claude/sessions/<pid>.json`"""
        import datetime

        began = subprocess.run(
            ["/bin/ps", "-o", "lstart=", "-p", str(window_pid)], capture_output=True, text=True
        ).stdout.split()
        stamp = datetime.datetime.strptime(" ".join(began), "%a %b %d %H:%M:%S %Y").timestamp()
        record = {
            "pid": window_pid,
            "sessionId": session,
            "kind": "interactive",
            "startedAt": int(stamp * 1000),
            **over,
        }
        folder = self.home / ".claude" / "sessions"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{window_pid}.json").write_text(json.dumps(record))
        return "claude-code:" + hashlib.sha256(session.encode()).hexdigest()[:8]

    def concord_of(self, proxy):
        return self.attest("mac-claude-code", proxy, self.start_of(proxy))[1].split()[-1]

    def spawn_window(self, **env_over):
        env = {
            **{k: v for k, v in os.environ.items() if k != "CLAUDE_CODE_SESSION_ID"},
            "FAKE_HOME": str(self.home),
            "CRED": "mac-claude-code",
            **env_over,
        }
        window = subprocess.Popen(
            [str(self.home / "win" / "claude")],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env=env,
        )
        self.spawned.append(window)
        for _ in range(100):
            if (self.home / "proxy.pid").exists() and (self.home / "proxy.pid").read_text().strip():
                break
            time.sleep(0.05)
        proxy = int((self.home / "proxy.pid").read_text())
        (self.home / "proxy.pid").unlink()
        self.spawned.append(Proc(proxy))
        self.assertEqual(self.helper("register", "app", "cc", "claude-app", str(window.pid)).returncode, 0)
        return window, proxy

    def test_the_concord_id_is_derived_from_claude_codes_own_session_record_never_recorded_by_the_window(self):
        window, proxy = self.stdio_window()
        self.assertEqual(self.concord_of(proxy), "-")  # no record of that process: nothing is derived
        want = self.claude_record(window.pid)
        self.assertRegex(want, r"^claude-code:[0-9a-f]{8}$")
        self.assertEqual(self.concord_of(proxy), want)
        self.assertNotEqual(
            self.helper("concord", str(window.pid), want).returncode, 0
        )  # the old self-recording verb is gone
        self.assertEqual(self.helper("whoami", str(window.pid)).stdout.decode().strip(), "app-cc1")

    def test_the_holder_verb_proves_one_live_windows_concord_id_from_the_macs_own_records_and_guesses_nothing(self):
        window, _proxy = self.stdio_window()
        flag = (
            self.home / ".lifeos" / "agent-start" / "CLAIMS_ON"
        )  # the holder proof is a claims feature: the switch is on
        flag.parent.mkdir(parents=True, exist_ok=True)
        flag.write_text("")
        self.assertEqual(
            self.helper("holder", "app-cc1").stdout.decode().strip(), "refused no_identity app-cc1"
        )  # no session record yet
        want = self.claude_record(window.pid)
        done = self.helper("holder", "app-cc1")
        self.assertEqual((done.returncode, done.stdout.decode().strip()), (0, want))
        self.assertEqual(self.helper("holder", "app-cc1", str(window.pid)).stdout.decode().strip(), want)
        self.assertEqual(
            self.helper("holder", "app-cc1", str(window.pid + 1)).stdout.decode().strip(), "refused none_live app-cc1"
        )
        self.assertEqual(self.helper("holder", "app-cc2").stdout.decode().strip(), "refused none_live app-cc2")
        for bad in ("app-cc3", "web-cc1x", "claude", "orca-cc0"):
            self.assertNotEqual(self.helper("holder", bad).returncode, 0, bad)

    def test_an_orca_window_keeps_its_session_record_under_its_profile_and_still_derives_its_id(self):
        window, proxy = self.stdio_window()
        want = self.claude_record(window.pid)
        record = self.home / ".claude" / "sessions" / f"{window.pid}.json"
        profile = (
            self.home / "Library" / "Application Support" / "orca" / "claude-profiles" / "p1" / "home" / "sessions"
        )
        profile.mkdir(parents=True)
        record.rename(profile / record.name)
        self.assertEqual(self.concord_of(proxy), want)

    def test_a_stale_wrong_pid_or_odd_session_record_derives_nothing(self):
        window, proxy = self.stdio_window()
        for label, over in (
            ("another pid", {"pid": window.pid + 1}),
            ("started long ago", {"startedAt": 1_000_000_000_000}),
            ("not a session id", {"sessionId": "x" * 36}),
            ("no start time", {"startedAt": "now"}),
        ):
            self.claude_record(window.pid, **over)
            self.assertEqual(self.concord_of(proxy), "-", label)
        (self.home / ".claude" / "sessions" / f"{window.pid}.json").write_text("{not json")
        self.assertEqual(self.concord_of(proxy), "-")

    def test_two_windows_get_two_different_ids(self):
        first, proxy_one = self.stdio_window()
        second, proxy_two = self.stdio_window()
        one = self.claude_record(first.pid, session="11111111-1111-1111-1111-111111111111")
        two = self.claude_record(second.pid, session="22222222-2222-2222-2222-222222222222")
        self.assertEqual((self.concord_of(proxy_one), self.concord_of(proxy_two)), (one, two))
        self.assertNotEqual(one, two)

    @unittest.skipUnless(sys.platform == "darwin", "the Mac helper reads a process environment with macOS ps -E")
    def test_a_clients_environment_that_names_another_session_is_trusted_for_neither(self):
        liar, proxy = self.spawn_window(CLAUDE_CODE_SESSION_ID="99999999-9999-9999-9999-999999999999")
        self.claude_record(liar.pid, session="33333333-3333-3333-3333-333333333333")
        self.assertEqual(self.concord_of(proxy), "-")
        honest, proxy = self.spawn_window(CLAUDE_CODE_SESSION_ID="44444444-4444-4444-4444-444444444444")
        self.assertEqual(
            self.claude_record(honest.pid, session="44444444-4444-4444-4444-444444444444"), self.concord_of(proxy)
        )

    # --- a Codex window started in Orca: its identity is the one thread its own process holds a writer lock for ---

    THREAD = "aaaaaaaa-0000-4000-8000-000000000001"

    def codex_attest(self, proxy, locks):
        """attest with a fake lsof that reports these writer locks as held by the window process"""
        body = "#!/bin/sh\necho p1\n" + "".join(
            f'echo "n{self.home}/.codex/thread-writer-locks/{t}.lock"\n' for t in locks
        )
        self.make("lsof", body)
        done = subprocess.run(
            [
                sys.executable,
                "-I",
                str(MAC / "agent_sessions.py"),
                "--home",
                str(self.home),
                "--ps",
                str(self.home / "ps"),
                "--lsof",
                str(self.home / "lsof"),
                "attest",
                "codex",
                str(proxy),
                self.start_of(proxy),
            ],
            capture_output=True,
            timeout=30,
            check=False,
            env={**os.environ, "FAKE_HOME": str(self.home)},
        )
        return done.returncode, done.stdout.decode().strip()

    def codex_window(self):
        env = {
            **{k: v for k, v in os.environ.items() if k != "CLAUDE_CODE_SESSION_ID"},
            "FAKE_HOME": str(self.home),
            "CRED": "codex",
        }
        window = subprocess.Popen(
            [str(self.home / "win" / "claude")],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env=env,
        )
        self.spawned.append(window)
        for _ in range(100):
            if (self.home / "proxy.pid").exists() and (self.home / "proxy.pid").read_text().strip():
                break
            time.sleep(0.05)
        proxy = int((self.home / "proxy.pid").read_text())
        (self.home / "proxy.pid").unlink()
        self.spawned.append(Proc(proxy))
        self.assertEqual(self.helper("register", "vsc", "cx", "vscode", str(window.pid)).returncode, 0)
        return window, proxy

    def test_a_codex_window_holding_exactly_one_thread_lock_derives_that_threads_concord_id(self):
        window, proxy = self.codex_window()
        want = "codex:" + hashlib.sha256(self.THREAD.encode()).hexdigest()[:8]
        code, line = self.codex_attest(proxy, [self.THREAD])
        self.assertEqual((code, line.split()[0], line.split()[1], line.split()[-1]), (0, "attested", "vsc-cx1", want))
        # the id the window is told to claim with (agent_name.sh) is the same rule on the same thread id
        name_sh = pathlib.Path(__file__).resolve().parents[2] / "tools" / "agent_name.sh"
        said = subprocess.run(
            ["sh", str(name_sh), "--concord-id"],
            capture_output=True,
            text=True,
            env={"PATH": os.environ["PATH"], "CODEX_THREAD_ID": self.THREAD},
        )
        self.assertEqual(said.stdout.strip(), want)

    def test_a_codex_process_with_no_lock_or_with_several_threads_derives_nothing_and_never_names_one_of_them(self):
        window, proxy = self.codex_window()
        code, line = self.codex_attest(proxy, [])
        self.assertEqual((code, line.split()[-1]), (0, "-"))  # attested, but no identity to derive
        other = "aaaaaaaa-0000-4000-8000-000000000002"
        code, line = self.codex_attest(proxy, [self.THREAD, other])
        self.assertEqual(
            (code, line), (15, "refused ambiguous_window")
        )  # a shared host (the VS Code app-server) is never one thread's client

    # --- one VS Code Codex process hosts several threads; its registered name is no thread's name ---

    THREAD3 = "aaaaaaaa-0000-4000-8000-000000000003"
    THREAD4 = "aaaaaaaa-0000-4000-8000-000000000004"

    def shared_host(self, locks):
        """A registered Codex process (the VS Code app-server) holding these thread writer locks; -> (window, helper(*argv) -> (code, out))"""
        window, _proxy = self.codex_window()  # registered as vsc-cx1: stands for the host Jim registered once
        body = "#!/bin/sh\necho p1\n" + "".join(
            f'echo "n{self.home}/.codex/thread-writer-locks/{t}.lock"\n' for t in locks
        )
        self.make("lsof", body)

        def ask(*argv):
            done = subprocess.run(
                [
                    sys.executable,
                    "-I",
                    str(MAC / "agent_sessions.py"),
                    "--home",
                    str(self.home),
                    "--ps",
                    str(self.home / "ps"),
                    "--lsof",
                    str(self.home / "lsof"),
                    *argv,
                ],
                capture_output=True,
                timeout=30,
                check=False,
                env={**os.environ, "FAKE_HOME": str(self.home)},
            )
            return done.returncode, done.stdout.decode().strip()

        return window, ask

    def record_thread(self, thread, agent, ticket="LIFE-1187"):
        folder = self.home / ".lifeos" / "agent-start" / "vscode-codex"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{thread}.json").write_text(
            json.dumps({"agent": agent, "ticket": ticket, "key": "k1", "thread": thread, "started": 1.0})
        )

    def test_a_thread_on_a_shared_codex_host_is_never_named_by_the_hosts_registered_name(self):
        window, ask = self.shared_host([self.THREAD, self.THREAD3, self.THREAD4])
        pid = str(window.pid)
        # before: the host's own name answered for every thread on it (a thread of another window said vsc-cx1)
        self.record_thread(self.THREAD3, "vsc-cx1")
        self.assertEqual(ask("whoami", f"1,{pid}", self.THREAD3), (0, "vsc-cx1"))  # its own record wins
        self.assertEqual(ask("whoami", f"1,{pid}", self.THREAD4), (0, ""))  # no record: nothing, not the host's name
        self.assertEqual(ask("whoami", f"1,{pid}"), (0, ""))  # no thread id given: nothing either

    def test_a_threads_record_is_not_believed_unless_a_process_of_the_asker_holds_that_threads_lock(self):
        window, ask = self.shared_host([self.THREAD, self.THREAD4])
        self.record_thread(self.THREAD3, "vsc-cx1")  # its lock is not held by this process
        self.assertEqual(ask("whoami", f"1,{window.pid}", self.THREAD3), (0, ""))

    def test_a_thread_on_a_shared_host_registers_its_own_name_once_and_never_the_hosts(self):
        window, ask = self.shared_host([self.THREAD, self.THREAD3])
        pid = str(window.pid)
        code, line = ask("register", "vsc", "cx", "vscode", f"1,{pid}", self.THREAD3)
        self.assertEqual(code, 0)
        name = line.split()[1]
        self.assertEqual(name, "vsc-cx1")  # the fixed slot, taken by the thread (the host row holds none)
        self.assertEqual(ask("whoami", f"1,{pid}", self.THREAD3), (0, name))
        self.assertEqual(
            ask("register", "vsc", "cx", "vscode", f"1,{pid}", self.THREAD3)[1].split()[1], name
        )  # a repeat: same name
        # the second fixed slot takes the next thread (two per surface), never a third number
        second = ask("register", "vsc", "cx", "vscode", f"1,{pid}", self.THREAD)
        self.assertEqual((second[0], second[1].split()[1]), (0, "vsc-cx2"))
        self.assertEqual(ask("whoami", f"1,{pid}", self.THREAD), (0, "vsc-cx2"))
        # the host registers no thread, and a thread it does not hold is refused
        self.assertEqual(
            ask("register", "vsc", "cx", "vscode", f"1,{pid}", self.THREAD4), (2, "refused shared_codex_host")
        )
        self.assertEqual(ask("register", "vsc", "cx", "vscode", f"1,{pid}"), (2, "refused shared_codex_host"))

    def test_a_legacy_host_entry_and_a_replacement_thread_never_list_one_slot_twice(self):
        window, ask = self.shared_host([self.THREAD, self.THREAD3])
        self.assertEqual(ask("list")[1].count("vsc-cx1"), 1)  # the host row alone
        self.record_thread(self.THREAD3, "vsc-cx1")  # the replacement thread takes the same slot
        # the helper lists thread rows only while Codex's own owner discovery or a young record says the thread is open
        code, text = ask("list")
        rows = [line for line in text.splitlines() if line.startswith("vsc-cx1")]
        self.assertLessEqual(len(rows), 1, text)
        self.assertIsNone(window.poll(), "the shared host process is never stopped")

    def test_a_note_of_the_task_a_window_was_last_handed_replaces_its_first_dispatch_only_while_it_is_the_same_window(
        self,
    ):
        import importlib.util

        spec = importlib.util.spec_from_file_location("agent_sessions_attr", HELPER)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        mod.STATE = str(self.home / "state")
        stamps = {"64582": "Sat Dec 5 13:00:00 2026"}
        mod.started_of = lambda pid: stamps.get(str(pid))
        row = {"id": "64582", "agent": "orca-cx1", "ticket": "LIFE-1176", "key": "first"}
        mod.note_attribution(row, "LIFE-1140", "second")
        rows = [dict(row)]
        mod.overlay_attribution(rows)
        self.assertEqual((rows[0]["ticket"], rows[0]["key"]), ("LIFE-1140", "second"))
        stamps["64582"] = "Sat Dec 5 15:00:00 2026"  # the pid is reused by another process: the note is ignored
        rows = [dict(row)]
        mod.overlay_attribution(rows)
        self.assertEqual((rows[0]["ticket"], rows[0]["key"]), ("LIFE-1176", "first"))

    def test_a_single_thread_codex_process_is_named_as_before(self):
        window, ask = self.shared_host([self.THREAD])
        self.assertEqual(ask("whoami", str(window.pid), self.THREAD), (0, "vsc-cx1"))
        self.assertEqual(ask("whoami", str(window.pid)), (0, "vsc-cx1"))

    def test_the_installed_helper_prints_the_same_derived_id_with_no_checkout_involved(self):
        for var, kind in (("CODEX_THREAD_ID", "codex"), ("CLAUDE_CODE_SESSION_ID", "claude-code")):
            env = {"PATH": os.environ["PATH"], var: self.THREAD}
            done = subprocess.run(
                [sys.executable, "-I", str(MAC / "agent_sessions.py"), "concord-id"],
                capture_output=True,
                text=True,
                env=env,
            )
            self.assertEqual(
                (done.returncode, done.stdout.strip()),
                (0, f"{kind}:" + hashlib.sha256(self.THREAD.encode()).hexdigest()[:8]),
            )
        none = subprocess.run(
            [sys.executable, "-I", str(MAC / "agent_sessions.py"), "concord-id"],
            capture_output=True,
            text=True,
            env={"PATH": os.environ["PATH"]},
        )
        self.assertEqual((none.returncode, none.stdout.strip()), (2, "refused no_session_id"))

    def test_the_concord_id_command_needs_a_runtime_session_id_and_never_a_typed_one(self):
        name_sh = pathlib.Path(__file__).resolve().parents[2] / "tools" / "agent_name.sh"
        none = subprocess.run(
            ["sh", str(name_sh), "--concord-id"], capture_output=True, text=True, env={"PATH": os.environ["PATH"]}
        )
        self.assertEqual((none.returncode, none.stdout), (2, ""))
        typed = subprocess.run(
            ["sh", str(name_sh), "--concord-id", "codex:12345678"],
            capture_output=True,
            text=True,
            env={"PATH": os.environ["PATH"], "CODEX_THREAD_ID": self.THREAD},
        )
        self.assertNotIn("12345678", typed.stdout)  # an argument is ignored: the id comes from the environment

    def test_two_windows_sharing_one_credential_are_told_apart_by_their_own_clients(self):
        first, proxy_one = self.stdio_window()
        second, proxy_two = self.stdio_window()
        one = self.attest("mac-claude-code", proxy_one, self.start_of(proxy_one))[1]
        two = self.attest("mac-claude-code", proxy_two, self.start_of(proxy_two))[1]
        self.assertEqual((one.split()[2], two.split()[2]), (str(first.pid), str(second.pid)))
        self.assertNotEqual(one.split()[1], two.split()[1])

    def test_a_wrong_credential_a_reused_pid_a_gone_process_and_a_stranger_are_refused(self):
        window, proxy = self.stdio_window()
        start = self.start_of(proxy)
        self.assertEqual(self.attest("codex", proxy, start), (14, "refused credential_mismatch"))
        self.assertEqual(self.attest("mac-claude-code", proxy, "Mon_Jan_1_00:00:00_2001"), (13, "refused proxy_reused"))
        os.kill(proxy, 9)
        time.sleep(0.3)
        self.assertEqual(self.attest("mac-claude-code", proxy, start), (12, "refused proxy_gone"))
        # a client that runs under no registered window (never registered, or started by something else)
        loose, loose_proxy = self.stdio_window(register=False)
        self.assertEqual(
            self.attest("mac-claude-code", loose_proxy, self.start_of(loose_proxy)), (11, "refused no_window")
        )
        stranger = subprocess.Popen(
            [str(self.home / "win" / "proxy"), "--credential", "mac-claude-code"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        self.spawned.append(stranger)
        self.assertEqual(
            self.attest("mac-claude-code", stranger.pid, self.start_of(stranger.pid)), (11, "refused no_window")
        )

    def test_bad_input_is_refused_and_a_caller_supplied_ancestor_list_is_not_a_thing(self):
        _window, proxy = self.stdio_window()
        start = self.start_of(proxy)
        for args in (
            ("Mac", str(proxy), start),
            ("mac-claude-code", "x", start),
            ("mac-claude-code", str(proxy), "a b"),
            ("mac-claude-code", str(proxy)),
        ):
            self.assertEqual(self.helper("attest", *args).returncode != 0, True, args)

    def test_the_forced_command_routes_attest_only_with_exact_arguments(self):
        window, proxy = self.stdio_window()
        good = self.run_script(f"attest mac-claude-code {proxy} {self.start_of(proxy)}")
        self.assertEqual((good.returncode, self.out(good).split()[:2]), (0, ["attested", "app-cc1"]))
        for command in (
            "attest",
            f"attest mac-claude-code {proxy}",
            f"attest MAC {proxy} Fri_Dec_4_20:58:10_2026",
            f"attest mac-claude-code x Fri_Dec_4_20:58:10_2026",
            f"attest mac-claude-code {proxy} Fri;Dec;4;20:58:10;2026",
            f"attest mac-claude-code {proxy} Fri_Dec_4_20:58:10_2026 extra",
        ):
            bad = self.run_script(command)
            self.assertEqual((bad.returncode, self.out(bad)), (2, "refused bad_request"), command)
