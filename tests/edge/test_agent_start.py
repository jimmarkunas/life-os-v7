"""(synthetic): the Mac start-agent forced command and its session helper, run in a temporary home against a fake Orca, a fake Claude session list and
a fake desktop session: every agent starts where Jim can see it, what is running is asked of the fake system each time, cancel says gone only when it
is gone, and nothing starts hidden."""

import json
import os
import pathlib
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.parse

MAC = pathlib.Path(__file__).resolve().parents[2] / "lifeos" / "edge" / "agent_start" / "mac"
SCRIPT = MAC / "start-agent"

FAKE_ORCA = r"""#!/usr/bin/env python3
import json, os, sys
home = os.environ["FAKE_HOME"]
state = os.path.join(home, "orca-terminals.json")
rows = json.load(open(state)) if os.path.exists(state) else []
a = sys.argv[1:]
def save(): json.dump(rows, open(state, "w"))
def arg(name):
    return a[a.index(name) + 1] if name in a else None
open(os.path.join(home, "orca-calls.log"), "a").write(json.dumps(a) + " via_asuser=" + os.environ.get("FAKE_VIA_ASUSER", "0") + "\n")
if os.path.exists(os.path.join(home, "orca-needs-asuser")) and os.environ.get("FAKE_VIA_ASUSER") != "1":
    sys.stderr.write("Could not switch to audit session: Operation not permitted\n"); sys.exit(1)
if os.path.exists(os.path.join(home, "orca-create-fails")) and a[:2] == ["terminal", "create"]:
    sys.exit(1)
if a[:1] == ["status"]:
    if os.path.exists(os.path.join(home, "orca-off")):
        print("appRunning: false")
    else:
        print("appRunning: true")
elif a[:2] == ["terminal", "create"]:
    rows.append({"handle": "term_%d" % (len(rows) + 1), "title": "MC01" if "--title" in a else None, "paneTitle": arg("--title"), "connected": not os.path.exists(os.path.join(home, "orca-dies")), "orphaned": False, "lastOutputAt": 1795949550230, "command": arg("--command"), "args": a})
    save(); print(json.dumps({"ok": True, "result": {"terminal": {"handle": rows[-1]["handle"]}}}))
elif a[:2] == ["terminal", "list"]:
    print(json.dumps({"ok": True, "result": {"terminals": rows}}))
elif a[:2] == ["terminal", "read"]:
    print(json.dumps({"ok": True, "result": {"terminal": {"tail": ["first line", "second line"]}}}))
elif a[:2] == ["terminal", "close"]:
    if not os.path.exists(os.path.join(home, "orca-stuck")):
        rows[:] = [r for r in rows if r["handle"] != arg("--terminal")]
        save()
    print(json.dumps({"ok": True}))
else:
    sys.exit(2)
"""

FAKE_CLAUDE = r"""#!/usr/bin/env python3
import json, os, sys
home = os.environ["FAKE_HOME"]
if sys.argv[1:2] != ["agents"]:
    sys.exit(2)
path = os.path.join(home, "claude-agents.json")
rows = json.load(open(path)) if os.path.exists(path) else []
alive = []
for r in rows:  # the real list only holds sessions whose process is still there
    try:
        os.kill(r["pid"], 0)
        alive.append(r)
    except OSError:
        pass
print(json.dumps(alive))
"""


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = pathlib.Path(self.tmp.name)
        (self.home / "repo").mkdir()
        self.state = self.home / ".lifeos" / "agent-start"
        secret = self.state / "secret"
        secret.mkdir(parents=True)
        secret.chmod(0o700)
        for name, body in (("oauth-token", "sk-ant-oat-test-token-value"), ("atlassian-mcp.json", "{}")):
            (secret / name).write_text(body)
            (secret / name).chmod(0o600)
        self.secret = secret
        self.make("orca", FAKE_ORCA)
        self.make("claude", FAKE_CLAUDE)
        self.make(
            "open",
            '#!/bin/sh\n[ -e "$FAKE_HOME/open-fails" ] && exit 1\nprintf "%s\\n" "$1" >> "$FAKE_HOME/opened.log"\n',
        )
        self.make("pgrep", '#!/bin/sh\n[ -e "$FAKE_HOME/app-off" ] && exit 1\nexit 0\n')
        self.make("asuser", '#!/bin/sh\n[ -e "$FAKE_HOME/no-gui" ] && exit 1\nFAKE_VIA_ASUSER=1 exec "$@"\n')
        self.make("codex", "#!/bin/sh\nexit 0\n")
        self.spawned = []
        self.addCleanup(lambda: [p.kill() for p in self.spawned])

    def make(self, name, body):
        path = self.home / name
        path.write_text(body)
        path.chmod(0o755)

    def env(self, command):
        return {
            "PATH": "/usr/bin:/bin",
            "HOME": str(self.home),
            "FAKE_HOME": str(self.home),
            "LIFEOS_AGENT_START_HOME": str(self.home),
            "LIFEOS_AGENT_START_BIN": str(MAC),
            "LIFEOS_AGENT_START_REPO": str(self.home / "repo"),
            "LIFEOS_AGENT_START_CLAUDE": str(self.home / "claude"),
            "LIFEOS_AGENT_START_CODEX": str(self.home / "codex"),
            "LIFEOS_AGENT_START_ORCA": str(self.home / "orca"),
            "LIFEOS_AGENT_START_OPEN": str(self.home / "open"),
            "LIFEOS_AGENT_START_PGREP": str(self.home / "pgrep"),
            "LIFEOS_AGENT_START_ASUSER": str(self.home / "asuser"),
            "LIFEOS_AGENT_START_PYTHON": sys.executable,
            "LIFEOS_AGENT_START_SETTLE": "0",
            "SSH_ORIGINAL_COMMAND": command,
        }

    def run_script(self, command, text="do it"):
        return subprocess.run(
            ["/bin/sh", str(SCRIPT)],
            input=text.encode(),
            env=self.env(command),
            capture_output=True,
            timeout=30,
            check=False,
        )

    def out(self, done):
        return done.stdout.decode().strip()

    def terminals(self):
        path = self.home / "orca-terminals.json"
        return json.loads(path.read_text()) if path.exists() else []

    def sleeper(self):
        proc = subprocess.Popen(["sleep", "60"])
        self.spawned.append(proc)
        threading.Thread(target=proc.wait, daemon=True).start()  # reaped when it ends, as the app does for its sessions
        return proc

    def claude_session(self, agent="oc", ticket="LIFE-9", key="k1", surface="vscode", session="aaaaaaaa-1111"):
        """A live app session: a real process, listed by the fake `claude agents`, with its transcript holding the marker."""
        proc = self.sleeper()
        listing = self.home / "claude-agents.json"
        rows = json.loads(listing.read_text()) if listing.exists() else []
        rows.append({"pid": proc.pid, "kind": "interactive", "sessionId": session, "startedAt": 1795949550230})
        listing.write_text(json.dumps(rows))
        projects = self.home / ".claude" / "projects" / "p"
        projects.mkdir(parents=True, exist_ok=True)
        marker = f"lifeos-agent={agent}:{ticket}:{key} lifeos-surface={surface}"
        (projects / f"{session}.jsonl").write_text(
            json.dumps({"message": {"role": "user", "content": f"You were started ({marker}). Do the task."}})
            + "\n"
            + json.dumps(
                {"message": {"role": "assistant", "content": [{"type": "text", "text": "reading the ticket"}]}}
            )
            + "\n"
        )
        return proc


class Refusals(Base):
    def test_it_refuses_anything_that_is_not_one_of_the_four_fixed_verbs(self):
        for bad in (
            "",
            "oc",
            "oc LIFE-1 k",
            "bash -c id",
            "list extra",
            "status",
            "status root",
            "status oc extra",
            "cancel",
            "cancel root",
            "start",
            "start oc LIFE-1",
            "start root LIFE-1 k",
            "start oc LIFE-x k",
            "start oc LIFE-1 k;ls",
            "start oc LIFE-1 *",
            "start oc LIFE-1234567 k",
            "start oc LIFE-1 k terminal",
            "start oc LIFE-1 k orca extra",
        ):
            done = self.run_script(bad)
            self.assertEqual(done.returncode, 2, bad)
            self.assertTrue(done.stdout.startswith(b"refused"), bad)
        self.assertEqual(self.terminals(), [])

    def test_the_kill_switch_stops_every_start_but_never_list_status_or_cancel(self):
        (self.state / "DISABLED").write_text("")
        for surface in ("orca", "vscode", "claude-app"):
            done = self.run_script(f"start oc LIFE-1 k {surface}")
            self.assertEqual((done.returncode, self.out(done)), (4, "refused start_disabled"), surface)
        self.assertEqual(self.terminals(), [])
        self.assertFalse((self.home / "opened.log").exists())
        self.assertEqual(self.out(self.run_script("list")), "none_live")
        self.assertEqual(self.out(self.run_script("cancel oc")), "none_live oc")
        self.assertEqual(self.run_script("status oc").returncode, 0)

    def test_cloud_and_codex_outside_orca_are_unsupported_and_start_nothing(self):
        for command in (
            "start oc LIFE-1 k cloud",
            "start codex LIFE-1 k",
            "start codex LIFE-1 k vscode",
            "start codex LIFE-1 k claude-app",
        ):
            done = self.run_script(command)
            self.assertEqual((done.returncode, self.out(done)), (7, "refused surface_unsupported"), command)
        self.assertEqual(self.terminals(), [])
        self.assertFalse((self.home / "opened.log").exists())


class Orca(Base):
    def test_an_orca_start_opens_one_visible_tab_with_the_marker_and_never_headless(self):
        done = self.run_script("start oc LIFE-9 key-1 orca", "the task text")
        self.assertEqual((done.returncode, self.out(done)), (0, "started oc orca"))
        tab = self.terminals()[0]
        self.assertEqual(tab["paneTitle"], "lifeos-agent=oc:LIFE-9:key-1 lifeos-surface=orca")
        self.assertIn("--focus", tab["args"])  # revealed, so Jim sees it
        self.assertEqual(tab["title"], "MC01")  # the agent renamed the tab; the marker still finds it
        command = tab["command"]
        for needed in (
            "--permission-mode dontAsk",
            "--allowedTools",
            "mcp__atlassian__*",
            "--disallowedTools",
            "Bash(sudo:*)",
            "exec",
        ):
            self.assertIn(needed, command)
        for forbidden in (" -p ", "--max-turns", "nohup", "sk-ant-oat-test-token-value"):
            self.assertNotIn(forbidden, command)
        self.assertIn(
            "$(cat '" + str(self.secret / "oauth-token") + "')", command
        )  # the token is read when the agent starts, never typed
        prompt = (self.state / "prompts" / "oc-LIFE-9.txt").read_text()
        self.assertIn("lifeos-agent=oc:LIFE-9:key-1", prompt)
        self.assertIn("the task text", prompt)
        self.assertNotIn("sk-ant-oat-test-token-value", prompt)
        self.assertIn("started oc LIFE-9 key key-1 surface orca", (self.state / "start.log").read_text())

    def test_a_second_start_for_the_same_agent_is_refused_from_the_real_tab_list_and_another_agent_may_start(self):
        self.assertEqual(self.run_script("start mc02 LIFE-1 k1 orca").returncode, 0)
        second = self.run_script("start mc02 LIFE-2 k2 orca")
        self.assertEqual((second.returncode, self.out(second)), (3, "refused session_live"))
        self.assertEqual(len(self.terminals()), 1)
        self.assertEqual(self.run_script("start oc LIFE-3 k3 orca").returncode, 0)
        self.assertEqual(len(self.terminals()), 2)
        rows = self.terminals()
        rows[0]["connected"] = False
        (self.home / "orca-terminals.json").write_text(json.dumps(rows))  # a tab whose process ended is no longer live
        self.assertEqual(self.run_script("start mc02 LIFE-4 k4 orca").returncode, 0)

    def test_orca_not_running_and_no_desktop_session_are_refused_and_start_nothing(self):
        (self.home / "orca-off").write_text("")
        done = self.run_script("start oc LIFE-1 k orca")
        self.assertEqual((done.returncode, self.out(done)), (7, "refused orca_not_running"))
        (self.home / "orca-off").unlink()
        (self.home / "orca-create-fails").write_text("")
        done = self.run_script("start oc LIFE-1 k orca")
        self.assertEqual((done.returncode, self.out(done)), (7, "refused no_gui_session"))
        self.assertEqual(self.terminals(), [])

    def test_the_forced_ssh_session_reaches_orca_directly_and_asuser_is_only_the_fallback(self):
        # from the forced ssh command `launchctl asuser` is not permitted (two no_gui_session refusals with Jim logged in): it must not be needed
        (self.home / "no-gui").write_text("")  # asuser always fails here
        done = self.run_script("start oc LIFE-1 k orca")
        self.assertEqual((done.returncode, self.out(done)), (0, "started oc orca"))
        calls = (self.home / "orca-calls.log").read_text().splitlines()
        self.assertTrue(all(line.endswith("via_asuser=0") for line in calls), calls)
        # and where Orca can only be reached through the desktop session, the fallback does it
        (self.home / "no-gui").unlink()
        (self.home / "orca-needs-asuser").write_text("")
        (self.home / "orca-terminals.json").write_text("[]")
        done = self.run_script("start oc LIFE-2 k2 orca")
        self.assertEqual((done.returncode, self.out(done)), (0, "started oc orca"))
        self.assertTrue((self.home / "orca-calls.log").read_text().splitlines()[-1].endswith("via_asuser=1"))
        # both routes failing says so, with the real error in the log
        (self.home / "no-gui").write_text("")
        (self.home / "orca-terminals.json").write_text("[]")
        done = self.run_script("start oc LIFE-3 k3 orca")
        self.assertEqual((done.returncode, self.out(done)), (7, "refused orca_not_running"))
        self.assertIn("Operation not permitted", (self.state / "start.log").read_text())

    def test_a_tab_whose_agent_dies_at_once_is_session_exited_not_started(self):
        (self.home / "orca-dies").write_text("")
        done = self.run_script("start oc LIFE-1 k orca")
        self.assertEqual((done.returncode, self.out(done)), (6, "refused session_exited"))

    def test_the_sign_in_files_and_the_codex_home_are_checked_before_any_tab_opens(self):
        (self.secret / "oauth-token").chmod(0o644)
        self.assertEqual(self.out(self.run_script("start oc LIFE-1 k orca")), "refused token_permissions")
        (self.secret / "oauth-token").chmod(0o600)
        (self.secret / "atlassian-mcp.json").unlink()
        self.assertEqual(self.out(self.run_script("start oc LIFE-1 k orca")), "refused no_jira")
        (self.secret / "oauth-token").unlink()
        self.assertEqual(self.out(self.run_script("start oc LIFE-1 k orca")), "refused no_token")
        self.assertEqual(self.out(self.run_script("start codex LIFE-1 k orca")), "refused no_codex_home")
        self.assertEqual(self.terminals(), [])

    def test_codex_runs_in_orca_with_its_own_minimal_home(self):
        home = self.state / "codex-home"
        home.mkdir()
        (home / "config.toml").write_text("")
        (home / "auth.json").write_text("{}")
        done = self.run_script("start codex LIFE-5 k5 orca")
        self.assertEqual((done.returncode, self.out(done)), (0, "started codex orca"))
        command = self.terminals()[0]["command"]
        self.assertIn("CODEX_HOME='" + str(home) + "'", command)
        self.assertIn("--sandbox workspace-write", command)
        self.assertNotIn("CLAUDE_CODE_OAUTH_TOKEN", command)


class Attended(Base):
    def test_vscode_opens_the_claude_code_link_with_the_prompt_and_stops_at_waiting_for_jim(self):
        done = self.run_script("start oc LIFE-9 key-9 vscode", "task body")
        self.assertEqual(done.returncode, 0)
        self.assertEqual(
            self.out(done), "waiting_for_jim oc vscode VS Code: press Enter in the Claude Code tab to send the prompt"
        )
        url = (self.home / "opened.log").read_text().strip()
        self.assertTrue(url.startswith("vscode://anthropic.claude-code/open?prompt="))
        prompt = urllib.parse.unquote(url.split("prompt=", 1)[1])
        self.assertIn("lifeos-agent=oc:LIFE-9:key-9 lifeos-surface=vscode", prompt)
        self.assertIn("task body", prompt)
        self.assertEqual(self.terminals(), [])

    def test_the_claude_app_gets_the_folder_and_the_prompt_and_the_default_surface_follows_the_agent(self):
        done = self.run_script("start mc01 LIFE-9 key-9", "task body")  # no surface: mc01 defaults to the Claude app
        self.assertEqual(
            self.out(done), "waiting_for_jim mc01 claude-app Claude app: confirm the folder dialog, then press Enter"
        )
        url = (self.home / "opened.log").read_text().strip()
        self.assertTrue(url.startswith("claude://code/new?prompt="))
        self.assertIn("&folder=" + urllib.parse.quote(str(self.home / "repo"), safe=""), url)
        self.run_script("start oc LIFE-9 key-9")  # oc defaults to VS Code
        self.assertTrue((self.home / "opened.log").read_text().splitlines()[-1].startswith("vscode://"))

    def test_an_app_that_is_not_running_or_no_desktop_session_opens_nothing(self):
        (self.home / "app-off").write_text("")
        done = self.run_script("start oc LIFE-1 k vscode")
        self.assertEqual((done.returncode, self.out(done)), (7, "refused app_not_running"))
        (self.home / "app-off").unlink()
        (self.home / "open-fails").write_text("")
        done = self.run_script("start oc LIFE-1 k vscode")
        self.assertEqual((done.returncode, self.out(done)), (7, "refused no_gui_session"))
        self.assertFalse((self.home / "opened.log").exists())

    def test_an_attended_link_opens_directly_without_asuser(self):
        (self.home / "no-gui").write_text("")  # asuser always fails here
        done = self.run_script("start mc01 LIFE-1 k claude-app")
        self.assertEqual(done.returncode, 0)
        self.assertEqual(len((self.home / "opened.log").read_text().splitlines()), 1)  # opened once, not retried

    def test_an_attended_text_is_cut_short_so_the_link_stays_small(self):
        self.run_script("start oc LIFE-9 k vscode", "x" * 4000)
        url = (self.home / "opened.log").read_text().strip()
        self.assertLess(urllib.parse.unquote(url).count("x"), 1600)


class SeeAndCancel(Base):
    def test_list_status_and_cancel_ask_the_real_system_for_an_orca_tab(self):
        self.run_script("start oc LIFE-9 key-1 orca")
        listed = self.out(self.run_script("list"))
        self.assertRegex(listed, r"^oc LIFE-9 orca key-1 term_1 [A-Z][a-z]{2} \d\d, \d\d:\d\d [AP]M CT$")
        status = self.out(self.run_script("status oc")).splitlines()
        self.assertEqual(status[1:], ["first line", "second line"])
        self.assertEqual(self.out(self.run_script("cancel oc")), "cancelled oc orca term_1 gone")
        self.assertEqual(self.terminals(), [])
        self.assertEqual(self.out(self.run_script("list")), "none_live")
        self.assertEqual(self.out(self.run_script("cancel oc")), "none_live oc")

    def test_an_app_session_is_found_by_its_marker_listed_and_cancelled_by_its_own_process(self):
        proc = self.claude_session("mc01", "LIFE-9", "k1", "claude-app")
        self.claude_session("mc02", "LIFE-8", "k2", "vscode", session="bbbbbbbb-2222")
        listed = self.out(self.run_script("list")).splitlines()
        self.assertEqual(len(listed), 2)
        self.assertIn(f"mc01 LIFE-9 claude-app k1 {proc.pid} ", listed[0] + " ")
        status = self.out(self.run_script("status mc01")).splitlines()
        self.assertIn("reading the ticket", status)
        answer = self.out(self.run_script("cancel mc01"))
        self.assertEqual(answer, f"cancelled mc01 claude-app {proc.pid} gone")
        proc.wait(timeout=5)
        self.assertIsNotNone(proc.poll())
        self.assertEqual(
            len(self.out(self.run_script("list")).splitlines()), 1
        )  # the other agent's session is untouched

    def test_a_session_without_the_marker_or_an_orca_session_in_the_claude_list_is_never_listed_twice(self):
        self.claude_session(
            "oc", "LIFE-9", "k1", "orca"
        )  # an Orca session also shows in `claude agents`: Orca's own tab is the one record
        self.assertEqual(self.out(self.run_script("list")), "none_live")
        proc = self.sleeper()
        (self.home / "claude-agents.json").write_text(
            json.dumps([{"pid": proc.pid, "kind": "interactive", "sessionId": "cccccccc-3333", "startedAt": 1}])
        )
        self.assertEqual(
            self.out(self.run_script("list")), "none_live"
        )  # Jim's own sessions are never listed, so never cancelled

    def test_a_tab_that_will_not_close_is_cancel_failed_never_gone(self):
        self.run_script("start oc LIFE-9 key-1 orca")
        (self.home / "orca-stuck").write_text("")
        done = self.run_script("cancel oc")
        self.assertEqual((done.returncode, self.out(done)), (9, "cancel_failed oc orca term_1 still_alive"))
        self.assertEqual(len(self.terminals()), 1)

    def test_no_pidfile_or_other_record_of_liveness_is_kept(self):
        self.run_script("start oc LIFE-9 key-1 orca")
        self.assertEqual(list(self.state.glob("*.pid")), [])


class Helper(unittest.TestCase):
    def test_the_link_quotes_the_whole_prompt_and_nothing_in_it_becomes_part_of_the_command(self):
        with tempfile.TemporaryDirectory() as tmp:
            prompt = pathlib.Path(tmp) / "p.txt"
            prompt.write_text("a b&c=d; $(rm -rf /) `x` \n\u2713")
            done = subprocess.run(
                [sys.executable, "-I", str(MAC / "agent_sessions.py"), "link", "vscode", str(prompt), "/x y"],
                capture_output=True,
                check=False,
            )
            url = done.stdout.decode().strip()
            self.assertEqual(urllib.parse.unquote(url.split("prompt=", 1)[1]), prompt.read_text())
            self.assertNotIn(" ", url)
            self.assertNotIn(";", url)

    def test_an_unknown_verb_or_agent_is_refused(self):
        for argv in (["wipe"], ["live", "root"], ["cancel"], ["link", "terminal", "/dev/null", "/"]):
            done = subprocess.run(
                [sys.executable, "-I", str(MAC / "agent_sessions.py"), *argv], capture_output=True, check=False
            )
            self.assertEqual(done.returncode, 2, argv)


if __name__ == "__main__":
    unittest.main()
