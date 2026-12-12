"""(synthetic): a session knows its exact name (a start's marker or its own registration beats the app guess), a window Jim started himself is listed by
its real name but never stopped from here, and a start is refused while a registered window holds the name. Same fakes as test_agent_start."""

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

    def test_a_window_registers_and_is_listed_by_its_real_name_and_can_be_cancelled(self):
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
        self.assertEqual((done.returncode, self.out(done)), (0, f"cancelled app-cc1 claude-app {proc.pid} gone"))
        self.assertIsNotNone(proc.wait(timeout=10))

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

    def test_renaming_to_the_same_name_changes_nothing(self):
        proc = self.registered_window()
        self.assertEqual(
            self.rename("app-cc1", "app-cc1"), (0, f"renamed app-cc1 app-cc1 claude-app {proc.pid} unchanged")
        )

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

    def test_a_rename_still_works_when_starts_are_switched_off(self):
        self.registered_window()
        (self.state / "DISABLED").write_text("")
        self.assertEqual(self.rename("app-cc1", "app-cc2")[0], 0)


class NameScript(Base):
    def name(self, **env):
        return self.name_for([], **env)

    def name_for(self, args, **env):
        base = {
            "PATH": "/usr/bin:/bin",
            "HOME": str(self.home),
            "LIFEOS_AGENT_PYTHON": sys.executable,
            "LIFEOS_AGENT_HELPER": str(MAC / "agent_sessions.py"),
        }
        done = subprocess.run(
            ["/bin/sh", str(NAME_SH), *args], env={**base, **env}, capture_output=True, timeout=30, check=False
        )
        return done.stdout.decode().strip()

    def test_an_exported_name_comes_first_and_the_app_never_guesses_one(self):
        self.assertEqual(self.name(LIFEOS_AGENT="ORCA-CC1", TERM_PROGRAM="vscode"), "ORCA-CC1")
        self.assertEqual(self.name(LIFEOS_AGENT="app-cc2"), "APP-CC2")  # case does not matter
        self.assertEqual(self.name(LIFEOS_AGENT="vsc-cx1"), "VSC-CX1")
        self.assertEqual(self.name(LIFEOS_AGENT="orca-cx12"), "ORCA-CX12")  # Orca numbering is dynamic
        self.assertEqual(self.name(TERM_PROGRAM="vscode"), "UNKNOWN")
        self.assertEqual(self.name(__CFBundleIdentifier="com.anthropic.claudefordesktop"), "UNKNOWN")
        self.assertEqual(self.name(), "UNKNOWN")
        for bad in ("a b", "x;ls", "-lead", "a" * 41):
            self.assertEqual(self.name(LIFEOS_AGENT=bad, TERM_PROGRAM="vscode"), "UNKNOWN", bad)

    def test_a_window_started_with_its_name_registers_without_reading_processes(self):
        self.assertEqual(
            self.name_for(["--register"], LIFEOS_AGENT="ORCA-CX2", TERM_PROGRAM="vscode"), "registered orca-cx2 -"
        )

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

    def test_chat_stops_a_live_window_and_it_is_gone(self):
        proc = self.vsc_window([self.said("hello", "2026-12-01T21:00:00.000Z")])
        done = self.run_script("cancel vsc-cc1")
        self.assertEqual((done.returncode, self.out(done)), (0, f"cancelled vsc-cc1 vscode {proc.pid} gone"))
        proc.wait(timeout=10)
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
            "win/lifeos_mcp_stdio.py", f"#!{sys.executable}\nimport time\ntime.sleep(3600)\n"
        )  # not /bin/sh: macOS hides the environment of its own binaries
        self.make(
            "win/claude",
            '#!/bin/sh\n"$FAKE_HOME/win/lifeos_mcp_stdio.py" --credential "$CRED" &\necho $! > "$FAKE_HOME/proxy.pid"\ni=0; while [ $i -lt 900 ]; do sleep 1; i=$((i+1)); done\n',
        )

    def start_of(self, pid):
        out = subprocess.run(["/bin/ps", "-o", "lstart=", "-p", str(pid)], capture_output=True, text=True).stdout
        return "_".join(out.split())

    # --- a Codex window started in Orca: its identity is the one thread its own process holds a writer lock for ---

    THREAD = "aaaaaaaa-0000-4000-8000-000000000001"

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

    def test_window_of_names_the_window_only_for_the_same_bridge_process_holding_that_credential(self):
        _, bridge = self.codex_window()
        ask = lambda cred, start: self.helper("window", cred, str(bridge), start).stdout.decode().strip()
        self.assertRegex(ask("codex", self.start_of(bridge)), r"^vsc-cx\d+$")  # the window it was registered as
        self.assertEqual(ask("codex", "Mon_Jan__1_00:00:00_2001"), "")  # another start time: a reused pid
        self.assertEqual(ask("mac-claude-code", self.start_of(bridge)), "")  # a command line holding another credential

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

    def test_a_codex_chat_takes_a_name_it_is_told_through_its_own_thread_record_not_refused_as_a_shared_host(self):
        window, ask = self.shared_host([self.THREAD, self.THREAD3])
        pid = str(window.pid)
        self.assertEqual(ask("register", "vsc", "cx", "vscode", f"1,{pid}", self.THREAD3)[1].split()[1], "vsc-cx1")
        self.assertEqual(ask("take", "vsc-cx2", f"1,{pid}", "vscode", self.THREAD3), (0, "VSC-CX2"))
        self.assertEqual(ask("whoami", f"1,{pid}", self.THREAD3), (0, "vsc-cx2"))
        self.assertEqual(
            ask("take", "vsc-cx2", f"1,{pid}", "vscode", self.THREAD3), (0, "VSC-CX2")
        )  # a repeat changes nothing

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

        for name in [n for n in sys.modules if n.startswith("mac_")]:  # its own settings
            del sys.modules[name]
        spec = importlib.util.spec_from_file_location("agent_sessions_attr", HELPER)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        mod.mac_base.STATE = str(self.home / "state")
        stamps = {"64582": "Sat Dec 5 13:00:00 2026"}
        mod.mac_base.started_of = lambda pid: stamps.get(str(pid))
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


class CodexRename(unittest.TestCase):
    def test_a_codex_chat_is_renamed_by_rewriting_its_thread_record_not_by_asking_ps_about_its_thread_derived_id(self):
        import importlib.util
        import tempfile

        for name in [n for n in sys.modules if n.startswith("mac_")]:  # its own settings
            del sys.modules[name]
        spec = importlib.util.spec_from_file_location("agent_sessions_rename", HELPER)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        thread = "11111111-2222-4333-8444-555555555555"
        with tempfile.TemporaryDirectory() as tmp:
            mod.mac_base.STATE = tmp
            folder = pathlib.Path(tmp) / mod.mac_name.VSCODE_THREADS
            folder.mkdir()
            rec = {"agent": "vsc-cx2", "ticket": "-", "key": "registered", "thread": thread, "started": 1.0}
            (folder / (thread + ".json")).write_text(json.dumps(rec))
            row = {"agent": "vsc-cx2", "id": "92196158", "surface": "vscode", "thread": thread}
            self.assertTrue(mod.write_name(row, "vsc-cx1"))
            now = json.loads((folder / (thread + ".json")).read_text())
            self.assertEqual((now["agent"], now["key"], now["thread"]), ("vsc-cx1", "registered", thread))
            self.assertEqual(mod.slot_thread.__name__, "slot_thread")
            slot = json.loads((pathlib.Path(tmp) / mod.mac_name.VSCODE_SLOTS / "vsc-cx1.json").read_text())
            self.assertEqual(slot["thread"], thread)
            self.assertFalse(mod.write_name({**row, "thread": "11111111-2222-4333-8444-666666666666"}, "vsc-cx3"))


class BridgeEnvironment(unittest.TestCase):
    def test_the_session_id_is_read_from_the_asking_process_itself_never_from_the_helper(self):
        sys.path.insert(0, str(MAC))
        try:
            import mac_name
        finally:
            sys.path.remove(str(MAC))
        proc = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(30)"],
            env={**os.environ, "ORCA_AGENT_SESSION_ID": "sid-from-the-bridge-1"},
        )
        self.addCleanup(proc.kill)
        os.environ.pop("ORCA_AGENT_SESSION_ID", None)
        self.assertEqual(mac_name.env_of(proc.pid, "ORCA_AGENT_SESSION_ID"), "sid-from-the-bridge-1")
        self.assertEqual(mac_name.env_of(proc.pid, "ORCA_NO_SUCH_VARIABLE"), "")
