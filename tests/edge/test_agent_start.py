"""(synthetic): the Mac start-agent forced command and its session helper, run in a temporary home against a fake Orca, a fake Claude session list and
a fake desktop session: every agent starts where Jim can see it, what is running is asked of the fake system each time, cancel says gone only when it
is gone, and nothing starts hidden."""

import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.parse

MAC = pathlib.Path(__file__).resolve().parents[2] / "lifeos" / "edge" / "agent_start" / "mac"
SCRIPT = MAC / "start-agent"
ROOT = MAC.parents[3]
CODEX_CLI = shutil.which("codex") or str(pathlib.Path.home() / ".local/bin/codex")

FAKE_ORCA = r"""#!/usr/bin/env python3
import json, os, signal, subprocess, sys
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
    print("appRunning: false" if os.path.exists(os.path.join(home, "orca-off")) else "appRunning: true")
elif a[:2] == ["terminal", "create"]:
    # the new Orca reports no paneTitle; the agent (Claude) renames its tab, so the title may no longer carry the marker
    pid = None
    if not os.path.exists(os.path.join(home, "orca-dies")):
        # the agent: a process named claude whose command line holds the whole prompt, as the real one does
        prompt = arg("--title")
        cmd = [os.path.join(home, "agent-bin", "claude"), prompt]
        if os.path.exists(os.path.join(home, "orca-late")):  # the agent shows up only after a while, as a real one can
            cmd = ["/bin/sh", "-c", 'sleep 1; exec "$0" "$@"'] + cmd
        pid = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True).pid
    lost = os.path.exists(os.path.join(home, "orca-title-lost"))
    rows.append({"handle": "term_%d" % (len(rows) + 1), "title": "ORCA-CC1" if lost else arg("--title"), "connected": True, "orphaned": False, "lastOutputAt": 1795949550230, "command": arg("--command"), "args": a, "pid": pid})
    save(); print(json.dumps({"ok": True, "result": {"terminal": {"handle": rows[-1]["handle"]}}}))
elif a[:2] == ["orchestration", "run-create"]:
    print(json.dumps({"ok": True, "result": {"runId": "run_1"}}))
elif a[:2] == ["orchestration", "task-create"]:
    open(os.path.join(home, "orca-tasks.log"), "a").write(json.dumps({"title": arg("--task-title"), "spec": arg("--spec")}) + "\n")
    print(json.dumps({"ok": True, "result": {"taskId": "task_1"}}))
elif a[:2] == ["agent", "launch"]:
    if os.path.exists(os.path.join(home, "worker-start-fails")):
        print(json.dumps({"ok": False, "error": {"code": "runtime_unavailable"}})); sys.exit(1)
    open(os.path.join(home, "orca-launches.log"), "a").write(json.dumps({"agent": arg("--agent"), "worktree": arg("--worktree"), "prompt": arg("--prompt"), "focus": "--focus" in a}) + "\n")
    print(json.dumps({"ok": True, "result": {"outcome": {"kind": "structured"}}}))
elif a[:2] == ["orchestration", "worker-start"]:
    if os.path.exists(os.path.join(home, "worker-start-fails")):
        print(json.dumps({"ok": False, "error": {"code": "runtime_unavailable"}})); sys.exit(1)
    print(json.dumps({"ok": True, "result": {"dispatch": {"id": "ctx_1"}, "outcome": {"kind": "structured"}}}))
elif a[:2] == ["terminal", "list"]:
    print(json.dumps({"ok": True, "result": {"terminals": rows}}))
elif a[:2] == ["terminal", "send"]:
    log = os.path.join(home, "send.log")
    open(log, "a").write(json.dumps(a) + "\n")
    if os.path.exists(os.path.join(home, "send-stale-once")) and "--retry-request" not in a:
        os.remove(os.path.join(home, "send-stale-once"))
        print(json.dumps({"id": "req-9", "ok": False, "error": {"code": "terminal_handle_stale"}})); sys.exit(1)
    if os.path.exists(os.path.join(home, "send-always-fails")):
        print(json.dumps({"id": "req-1", "ok": False, "error": {"code": "terminal_handle_stale"}})); sys.exit(1)
    if os.path.exists(os.path.join(home, "send-fails-once")) and "--retry-request" not in a:
        os.remove(os.path.join(home, "send-fails-once"))
        open(os.path.join(home, "sent-text"), "a").write(arg("--text") + "\n")  # typed, but the receipt was lost
        print(json.dumps({"id": "req-7", "ok": False, "error": {"code": "transport_failed"}})); sys.exit(1)
    if "--text" in a:
        open(os.path.join(home, "sent-text"), "a").write(arg("--text") + "\n")
    print(json.dumps({"id": "req-7", "ok": True, "result": {"send": {"accepted": True}}}))
elif a[:2] == ["terminal", "read"]:
    tail = ["first line", "second line"]
    sent = os.path.join(home, "sent-text")
    if os.path.exists(sent) and not os.path.exists(os.path.join(home, "send-not-shown")):
        tail += open(sent).read().splitlines()
    if os.path.exists(os.path.join(home, "screen-finished")):
        tail += ["Worked for 1m 2s", "\u203a "]
    print(json.dumps({"ok": True, "result": {"terminal": {"tail": tail}}}))
elif a[:2] == ["terminal", "close"]:
    for r in rows:
        if r["handle"] == arg("--terminal") and r.get("pid"):
            try: os.kill(r["pid"], signal.SIGKILL)
            except OSError: pass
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
        (self.state / "ORCA_TERMINAL").write_text(
            ""
        )  # the terminal-tab tests below use the rollback route; Chat covers the chat route
        self.make("orca", FAKE_ORCA)
        self.make("claude", FAKE_CLAUDE)
        self.make(
            "open",
            '#!/bin/sh\nif [ "$1" = "-a" ]; then echo "$2" >> "$FAKE_HOME/launched.log"; [ -e "$FAKE_HOME/orca-wont-launch" ] || rm -f "$FAKE_HOME/orca-off"; exit 0; fi\n[ -e "$FAKE_HOME/open-fails" ] && exit 1\nprintf "%s\\n" "$1" >> "$FAKE_HOME/opened.log"\n',
        )
        self.make("pgrep", '#!/bin/sh\n[ -e "$FAKE_HOME/app-off" ] && exit 1\nexit 0\n')
        self.make("asuser", '#!/bin/sh\n[ -e "$FAKE_HOME/no-gui" ] && exit 1\nFAKE_VIA_ASUSER=1 exec "$@"\n')
        self.make("codex", "#!/bin/sh\nexit 0\n")
        (self.home / "selfcheck.py").write_text('import sys\nprint("OK fake buzz pilot writable for " + sys.argv[2])\n')
        (self.home / "agent-bin").mkdir()
        # the process table as the helper sees it: only this test's fake agents, never a real agent running on the machine
        self.make(
            "ps",
            '#!/bin/sh\n[ "$1" = "-o" ] || [ "$1" = "-E" ] && exec /bin/ps "$@"\n/bin/ps -axo pid=,command= | grep -F "$FAKE_HOME/agent-bin/claude"\ntrue\n',
        )
        self.make(
            "agent-bin/claude", "#!/bin/sh\ni=0; while [ $i -lt 900 ]; do sleep 1; i=$((i+1)); done\n"
        )  # the fake agent: a process named claude
        self.spawned = []
        self.addCleanup(self.kill_everything)

    def end_agents(self):
        """End every fake agent and forget the tabs (the agent's process is what is live)."""
        self.kill_everything()
        (self.home / "orca-terminals.json").write_text("[]")
        time.sleep(0.3)

    def kill_everything(self):
        for p in self.spawned:
            p.kill()
        pids = {row["pid"] for row in self.terminals() if row.get("pid")}
        pids |= set(
            self.stubs()
        )  # a test that wiped the tab list still leaves its fake agent running: find it by its own path
        for pid in pids:
            if pid > 0:  # never kill(0, ...): that is the whole process group
                try:
                    os.kill(pid, 9)
                except OSError:
                    pass

    def stubs(self):
        """-> the pids of this test's own fake agents still running (their command starts with this test's temporary agent-bin path)."""
        out = subprocess.run(["/bin/ps", "-axo", "pid=,command="], capture_output=True, check=False).stdout.decode()
        mine = str(self.home / "agent-bin" / "claude")
        return [int(x.split()[0]) for x in out.splitlines() if len(x.split()) > 2 and x.split()[2] == mine]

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
            "LIFEOS_AGENT_START_SELFCHECK": str(self.home / "selfcheck.py"),  # never the real Keychain or Oracle
            "LIFEOS_AGENT_START_SETTLE": "0",
            "LIFEOS_AGENT_START_WAIT": "0",
            "LIFEOS_AGENT_START_ORCA_WAIT": "2",
            "LIFEOS_AGENT_START_ORCA_SETTLE": "0",
            "LIFEOS_AGENT_START_POLL": "0.05",
            "LIFEOS_AGENT_START_PS": str(self.home / "ps"),
            **getattr(self, "extra_env", {}),
            "SSH_ORIGINAL_COMMAND": command,
        }

    def ensure_repo(self):
        """A Codex start makes a worktree on the host, so its repository must be a real one with an origin/main (made once, only for those tests)."""
        repo = self.home / "repo"
        if (repo / ".git").exists():
            return
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env.update(
            GIT_AUTHOR_NAME="t",
            GIT_AUTHOR_EMAIL="t@example.com",
            GIT_COMMITTER_NAME="t",
            GIT_COMMITTER_EMAIL="t@example.com",
        )
        origin = self.home / "origin.git"
        for args, cwd in (
            (["init", "-q", "--bare", "-b", "main", str(origin)], self.home),
            (["clone", "-q", str(origin), str(repo)], self.home),
        ):
            subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, env=env)
        (repo / "tools").mkdir()
        (repo / "tools/install_hooks.sh").write_text((ROOT / "tools/install_hooks.sh").read_text())
        (repo / ".gitignore").write_text(".claude/worktrees/\n")
        for args in (
            ["add", "-A"],
            ["commit", "-qm", "init"],
            ["push", "-q", "origin", "HEAD:main"],
            ["fetch", "-q", "origin", "main"],
        ):
            subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, env=env)

    def git(self, *args, cwd=None):
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        return subprocess.run(
            ["git", *args], cwd=cwd or self.home / "repo", capture_output=True, text=True, env=env
        ).stdout.strip()

    def run_script(self, command, text="do it"):
        if command.startswith("start codex"):
            self.ensure_repo()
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

    def helper(self, *argv):
        return subprocess.run(
            [
                sys.executable,
                "-I",
                str(MAC / "agent_sessions.py"),
                "--home",
                str(self.home),
                "--ps",
                str(self.home / "ps"),
                *argv,
            ],
            capture_output=True,
            timeout=30,
            check=False,
            env={**os.environ, "FAKE_HOME": str(self.home)},
        )

    def window(self):
        """A window Jim started himself: a process named claude, with no marker."""
        proc = subprocess.Popen(
            [str(self.home / "agent-bin" / "claude")], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL
        )
        self.spawned.append(proc)
        threading.Thread(target=proc.wait, daemon=True).start()
        return proc

    def claude_session(
        self, agent="vsc-cc1", ticket="LIFE-9", key="k1", surface="vscode", session="aaaaaaaa-1111", proc=None
    ):
        """A live app session: a real process, listed by the fake `claude agents`, with its transcript holding the marker."""
        proc = proc or self.sleeper()
        listing = self.home / "claude-agents.json"
        rows = json.loads(listing.read_text()) if listing.exists() else []
        rows.append({"pid": proc.pid, "kind": "interactive", "sessionId": session, "startedAt": 1795949550230})
        listing.write_text(json.dumps(rows))
        projects = self.home / ".claude" / "projects" / "p"
        projects.mkdir(parents=True, exist_ok=True)
        marker = f"lifeos-agent={agent}:{ticket}:{key} lifeos-surface={surface}"
        (projects / f"{session}.jsonl").write_text(
            json.dumps(
                {"type": "user", "message": {"role": "user", "content": f"You were started ({marker}). Do the task."}}
            )
            + "\n"
            + json.dumps(
                {
                    "type": "assistant",
                    "message": {"role": "assistant", "content": [{"type": "text", "text": "reading the ticket"}]},
                }
            )
            + "\n"
        )
        return proc


class Refusals(Base):
    def test_it_refuses_anything_that_is_not_one_of_the_four_fixed_verbs(self):
        for bad in (
            "",
            "orca-cc1",
            "orca-cc1 LIFE-1 k",
            "bash -c id",
            "list extra",
            "status",
            "status Root;ls",
            "status orca-cc1 extra",
            "cancel",
            "cancel Root;ls",
            "start",
            "start claude LIFE-1",
            "start Root;ls LIFE-1 k",
            "start claude LIFE-x k",
            "start claude LIFE-1 k;ls",
            "start claude LIFE-1 *",
            "start claude LIFE-1234567 k",
            "start claude LIFE-1 k terminal",
            "start claude LIFE-1 k orca extra",
            "start Orca;ls LIFE-1 k",
            "start -orca LIFE-1 k",
        ):
            done = self.run_script(bad)
            self.assertEqual(done.returncode, 2, bad)
            self.assertTrue(done.stdout.startswith(b"refused"), bad)
        self.assertEqual(self.terminals(), [])

    def test_the_old_agent_names_are_gone_for_every_verb(self):
        for old in ("OC", "ORCA-CC1", "x;ls"):
            for command in (f"start {old} LIFE-1 k", f"status {old}", f"cancel {old}"):
                done = self.run_script(command)
                self.assertEqual((done.returncode, self.out(done)), (2, "refused unknown_agent"), command)
        self.assertEqual(self.terminals(), [])
        for argv in (["live", "OC"], ["status", "x;ls"], ["cancel", "ORCA-CC1"], ["deliver", "OC", "/dev/null"]):
            self.assertEqual(self.helper(*argv).returncode, 2, argv)

    def test_a_window_id_never_goes_with_a_program_start(self):
        for command in ("start claude LIFE-1 k 123", "start claude LIFE-1 k orca 123", "start codex LIFE-1 k orca 123"):
            done = self.run_script(command)
            self.assertEqual((done.returncode, self.out(done)), (2, "refused bad_request"), command)
        self.assertEqual(self.terminals(), [])

    def test_the_kill_switch_stops_every_start_but_never_list_status_or_cancel(self):
        (self.state / "DISABLED").write_text("")
        for surface in ("orca", "vscode", "claude-app"):
            done = self.run_script(f"start claude LIFE-1 k {surface}")
            self.assertEqual((done.returncode, self.out(done)), (4, "refused start_disabled"), surface)
        self.assertEqual(self.terminals(), [])
        self.assertFalse((self.home / "opened.log").exists())
        self.assertEqual(self.out(self.run_script("list")), "none_live")
        self.assertEqual(self.out(self.run_script("cancel orca-cc1")), "none_live orca-cc1")
        self.assertEqual(self.run_script("status orca-cc1").returncode, 0)

    def test_natives_verb_answers_one_json_line_even_when_start_is_disabled(self):
        (self.state / "DISABLED").write_text("")
        done = self.run_script("natives")
        self.assertEqual((done.returncode, self.out(done)), (0, "{}"))
        self.assertEqual(self.out(self.run_script("natives extra")), "refused bad_request")

    def test_cloud_and_codex_in_the_claude_app_are_unsupported_and_start_nothing(self):
        for command in (
            "start claude LIFE-1 k cloud",
            "start codex LIFE-1 k claude-app",
        ):
            done = self.run_script(command)
            self.assertEqual((done.returncode, self.out(done)), (7, "refused surface_unsupported"), command)
        self.assertEqual(self.terminals(), [])
        self.assertFalse((self.home / "opened.log").exists())

    def test_codex_in_vs_code_starts_through_its_own_link_and_ipc_and_answers_waiting_for_jim(self):
        from lifeos.platform.agent_start import WAITING

        done = self.run_script("start codex LIFE-1 k vscode", text="x" * 3000)
        answer = self.out(done)
        self.assertEqual(done.returncode, 0)
        self.assertTrue(answer.startswith("waiting_for_jim vsc-cx1 vscode VS Code: "), answer)
        self.assertTrue(WAITING.match(answer), answer)
        prompt = (self.state / "prompts" / "vsc-cx1-LIFE-1.txt").read_text()
        self.assertIn("x" * 3000, prompt)  # through Codex's IPC, not a link: the longer dispatch text is kept
        self.assertIn("Do not run tools/end_session.sh here", prompt)
        self.assertIn("lifeos-agent=vsc-cx1:LIFE-1:k lifeos-surface=vscode", prompt)
        (self.home / "app-off").write_text("")
        self.assertEqual(self.out(self.run_script("start codex LIFE-1 k2 vscode")), "refused app_not_running")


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
            "--name 'ORCA-CC1 lifeos-agent=orca-cc1:LIFE-9:key-1'",  # the tab's name carries the marker, so the tab can be found to close it
        ):
            self.assertIn(needed, command)
        for forbidden in (" -p ", "--max-turns", "nohup", "sk-ant-oat-test-token-value"):
            self.assertNotIn(forbidden, command)
        self.assertNotIn("--dangerously-skip-permissions", command)
        self.assertIn(
            "$(cat '" + str(self.secret / "oauth-token") + "')", command
        )  # the token is read when the agent starts, never typed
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
        self.assertEqual(len(self.terminals()), 2)  # no third tab
        sends = [json.loads(x) for x in (self.home / "send.log").read_text().splitlines()]
        self.assertEqual(len(sends), 1)
        self.assertEqual(sends[0][sends[0].index("--terminal") + 1], "term_2")  # orca-cc1 was not touched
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
        self.assertIn("LIFEOS_AGENT='ORCA-CX1' ", command)  # the name travels with it: its sandbox cannot run ps
        prompt = (self.state / "prompts" / "orca-cx1-LIFE-5.txt").read_text()
        self.assertIn("task id LIFE-5/ORCA-CX1", prompt)  # its own lane, so other windows can work the same ticket
        self.assertIn(f"{wt} on branch life/LIFE-5/orca-cx1", prompt)
        self.assertIn(f"{MAC}/lifeos-git add", prompt)
        self.assertEqual(self.git("status", "--porcelain"), "")  # the primary checkout's own files were not touched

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
        self.assertTrue(wt.is_dir())  # refused, never moved or removed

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
            f"echo x > '{repo}/outside.txt'",  # the primary checkout
            f"echo x > '{self.home}/elsewhere.txt'",  # another host directory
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
        for argv in (["wipe"], ["live", "Root;ls"], ["cancel"], ["link", "terminal", "/dev/null", "/"]):
            done = subprocess.run(
                [sys.executable, "-I", str(MAC / "agent_sessions.py"), *argv], capture_output=True, check=False
            )
            self.assertEqual(done.returncode, 2, argv)


if __name__ == "__main__":
    unittest.main()


class MovedToChat(Base):
    """Jim, Nov 30 2026: agents open as Orca terminal tabs and Jim moves them to Orca's chat view. Orca then resumes the session as a stream-json
    process with no marker on its command line; it must still be listed, named and stopped from Chat (found by its transcript)."""

    def chat_session(self):
        proc = self.claude_session("orca-cc1", "LIFE-1153", "k1", "orca", session="cccccccc-3333")
        listing = self.home / "claude-agents.json"
        rows = json.loads(listing.read_text())
        rows[-1]["kind"] = "sdk"  # Orca's chat runs it as --input-format stream-json, not an interactive terminal
        listing.write_text(json.dumps(rows))
        return proc

    def test_a_session_moved_to_chat_is_listed_by_its_marker(self):
        proc = self.chat_session()
        self.assertIn(f"orca-cc1 LIFE-1153 orca k1 {proc.pid} ", self.out(self.run_script("list")) + " ")

    def test_a_fake_agent_from_another_temporary_folder_is_never_listed_as_a_window(self):
        """Another test's `<tmp>/agent-bin/claude` is a real process with a marker, so a real listing used to show it."""
        mine = f"{self.home}/agent-bin/claude"
        other = "/private/tmp/some-other-test/agent-bin/claude"
        mark = "lifeos-agent=%s:LIFE-9:key-1 lifeos-surface=orca"
        self.make(
            "ps",
            f'#!/bin/sh\n[ "$1" = "-o" ] || [ "$1" = "-E" ] && exec /bin/ps "$@"\n'
            f'echo "71001 /bin/sh {mine} {mark % "orca-cc1"}"\necho "71002 /bin/sh {other} {mark % "orca-cc9"}"\n',
        )
        listed = self.out(self.run_script("list"))
        self.assertIn("orca-cc1 LIFE-9 orca key-1 71001", listed)
        self.assertNotIn("orca-cc9", listed)

    def test_a_session_moved_to_chat_can_be_cancelled(self):
        proc = self.chat_session()
        self.assertEqual(self.out(self.run_script("cancel orca-cc1")), f"cancelled orca-cc1 orca {proc.pid} gone")

    def test_a_session_moved_to_chat_still_knows_its_name(self):
        proc = self.chat_session()
        named = subprocess.run(
            [
                sys.executable,
                "-I",
                str(MAC / "agent_sessions.py"),
                "--home",
                str(self.home),
                "--ps",
                str(self.home / "ps"),
            ]
            + ["--claude", str(self.home / "claude"), "--orca", str(self.home / "orca"), "whoami", str(proc.pid)],
            capture_output=True,
            text=True,
            timeout=30,
            env={**os.environ, "FAKE_HOME": str(self.home)},
        )
        self.assertEqual(named.stdout.strip(), "orca-cc1", named.stderr)


class Models(Base):
    """Jim, Nov 30 2026: every task starts on Sonnet 5.5 (Claude) or Luna 6.1 on medium (Codex)."""

    def test_claude_starts_on_sonnet_5_5(self):
        self.assertEqual(self.run_script("start claude LIFE-9 key-1 orca").returncode, 0)
        self.assertIn("--model claude-sonnet-5-5", self.terminals()[0]["command"])

    def test_codex_starts_on_luna_at_medium_effort(self):
        home = self.state / "codex-home"
        home.mkdir()
        (home / "config.toml").write_text("")
        (home / "auth.json").write_text("{}")
        self.assertEqual(self.run_script("start codex LIFE-5 k5 orca").returncode, 0)
        self.assertIn("-m gpt-6-luna -c model_reasoning_effort=medium", self.terminals()[0]["command"])


class TokenGuardrails(Base):
    """Jim, Nov 30 2026: one window per ticket, an early auto-compact, the 150 million token hook and the end-of-ticket exit."""

    def test_a_claude_start_sets_the_40_percent_compact_the_guard_flag_and_the_hook_settings(self):
        self.assertEqual(self.run_script("start claude LIFE-9 key-1 orca").returncode, 0)
        command = self.terminals()[0]["command"]
        self.assertIn("CLAUDE_AUTOCOMPACT_PCT_OVERRIDE=40 LIFEOS_TOKEN_GUARD=1 exec", command)
        self.assertIn(f"--settings '{MAC}/token-guard-settings.json'", command)
        hooks = json.loads((MAC / "token-guard-settings.json").read_text())["hooks"]
        self.assertEqual(sorted(hooks), ["PostToolUse", "UserPromptSubmit"])
        for event in hooks.values():
            self.assertIn("session_tokens.py\" --hook", event[0]["hooks"][0]["command"])
            self.assertIn("LIFEOS_TOKEN_GUARD", event[0]["hooks"][0]["command"])  # silent in Jim's own windows

    def test_the_start_prompt_tells_the_agent_to_end_its_window_and_report_tokens(self):
        self.assertEqual(self.run_script("start claude LIFE-9 key-1 orca").returncode, 0)
        prompt = (self.state / "prompts" / "orca-cc1-LIFE-9.txt").read_text()
        for needed in (
            "sh tools/end_session.sh",
            "tools/session_tokens.py --own --line",
            "150 million tokens",
            "One window per ticket",
            "Chat reads your last text with agent_reply), and only then run 'sh tools/end_session.sh'",
            "Buzz self-check at start: OK fake buzz pilot writable for mac-claude-code",
        ):
            self.assertIn(needed, prompt)
        self.assertIn("buzz self-check", (self.state / "start.log").read_text())


class EndSession(unittest.TestCase):
    """tools/end_session.sh stops only a session the orchestrator started."""

    SCRIPT = pathlib.Path(__file__).resolve().parents[2] / "tools" / "end_session.sh"

    def run_it(self, *args, ps="/bin/ps"):
        return subprocess.run(
            ["/bin/sh", str(self.SCRIPT), *args],
            capture_output=True,
            text=True,
            timeout=30,
            env={**os.environ, "LIFEOS_END_PS": ps},
        )

    def test_a_window_that_was_not_dispatched_is_never_touched(self):
        with (
            tempfile.TemporaryDirectory() as tmp
        ):  # a process table where nothing carries the marker (this test may itself run in a dispatched window)
            ps = pathlib.Path(tmp) / "ps"
            ps.write_text('#!/bin/sh\n[ "$2" = "command=" ] && echo "/bin/zsh -l" || echo 1\n')
            ps.chmod(0o755)
            done = self.run_it("--dry-run", ps=str(ps))
        self.assertEqual(done.returncode, 3)
        self.assertIn("not_dispatched", done.stdout)

    def test_a_dispatched_session_is_found_by_its_marker_and_stopped(self):
        with tempfile.TemporaryDirectory() as tmp:
            agent = pathlib.Path(tmp) / "claude"
            agent.symlink_to(
                "/bin/sh"
            )  # a process named claude (its command line starts with the path ending in claude)
            # the dispatched agent: its command line carries the marker, and this script runs as its child
            proc = subprocess.Popen(
                [str(agent), "-c", f"/bin/sh {self.SCRIPT} --dry-run; echo done $0", "lifeos-agent=orca-cc9:LIFE-1:k"],
                stdout=subprocess.PIPE,
                text=True,
                env={**os.environ, "LIFEOS_END_PS": "/bin/ps"},
            )
            out, _ = proc.communicate(timeout=30)
            self.assertIn("would_end", out)
            self.assertEqual(proc.returncode, 0)


class NamedWindow(Base):
    """Jim, Nov 30 2026: with several windows of one agent, message and stop go to the window named by its id, never the first listed."""

    def test_cancel_with_an_id_stops_only_that_window(self):
        first = self.claude_session("vsc-cc1", "LIFE-9", "k1", "vscode", session="aaaaaaaa-1111")
        second = self.claude_session("vsc-cc1", "LIFE-9", "k2", "vscode", session="bbbbbbbb-2222")
        done = self.run_script(f"cancel vsc-cc1 {second.pid}")
        self.assertEqual(self.out(done), f"cancelled vsc-cc1 vscode {second.pid} gone")
        self.assertIsNone(first.poll())  # the first window is untouched
        self.assertIn(str(first.pid), self.out(self.run_script("list")))

    def test_a_bad_window_id_is_refused(self):
        self.assertEqual(self.run_script("cancel vsc-cc1 12ab").returncode, 2)
        self.assertEqual(self.run_script("status vsc-cc1 123456789").returncode, 2)

    def test_a_named_window_that_is_gone_is_refused_never_replaced_by_a_new_start(self):
        done = self.run_script("start vsc-cc1 LIFE-9 k3 99999", "for that window only")
        self.assertEqual((done.returncode, self.out(done)), (3, "refused none_live_window"))
        self.assertEqual(self.terminals(), [])


class Allowlist(Base):
    """Jim, Nov 30 2026: "Allow agents cd and worktrees". Nothing else widens: ssh, scp, sudo, curl, rm -rf, chmod and chown stay denied."""

    def test_a_started_agent_may_cd_and_use_its_own_worktree_and_nothing_else_widens(self):
        self.assertEqual(self.run_script("start claude LIFE-9 key-1 orca").returncode, 0)
        command = self.terminals()[0]["command"]
        for allowed in ("'Bash(cd:*)'", " EnterWorktree ", " ExitWorktree "):
            self.assertIn(allowed, command)
        for denied in ("'Bash(sudo:*)'", "'Bash(curl:*)'", "'Bash(rm -rf:*)'", "'Bash(chmod:*)'", "'Bash(chown:*)'"):
            self.assertIn(denied, command.split("--disallowedTools", 1)[1])

    def test_a_started_claude_window_may_publish_read_and_list_capabilities_on_buzz_and_nothing_else(self):
        # Jim, Dec 7 2026: a dispatched turn ends with one signed Buzz completion or blocker (buzz_publish), and its own start text sends it to
        # buzz_read list_channels for the channel id and to buzz_capabilities: the same existing key, the other two read-only tools
        self.assertEqual(self.run_script("start claude LIFE-9 key-5 orca").returncode, 0)
        allowed = self.terminals()[0]["command"].split("--disallowedTools", 1)[0]
        for tool in ("buzz_publish", "buzz_read", "buzz_capabilities"):
            self.assertIn(f"'mcp__lifeos-buzz__{tool}'", allowed)
        self.assertNotIn("mcp__lifeos-buzz__*", allowed)
        self.assertNotIn("memory_", allowed)
        self.assertNotIn("buzz_post_message", allowed)

    def test_a_keychain_the_ssh_session_cannot_unlock_is_not_told_to_the_window_as_a_missing_key(self):
        (self.home / "selfcheck.py").write_text(
            'print("MISSING Keychain item lifeos-mcp-mac-claude-code (service lifeos-mcp-mac-claude-code, account lifeos-mcp)")\n'
        )
        self.assertEqual(self.run_script("start claude LIFE-9 key-7 orca").returncode, 0)
        prompt = (self.state / "prompts" / "orca-cc1-LIFE-9.txt").read_text()
        self.assertIn("NOT CHECKED here", prompt)
        self.assertIn("call buzz_capabilities once", prompt)

    def test_the_self_check_asks_through_the_desktop_session_first_and_falls_back_to_the_direct_read(self):
        (self.home / "selfcheck.py").write_text(
            'import os\nprint("OK desktop" if os.environ.get("FAKE_VIA_ASUSER") == "1" else "MISSING Keychain item x")\n'
        )
        self.assertEqual(self.run_script("start claude LIFE-9 key-8 orca").returncode, 0)
        self.assertIn(
            "Buzz self-check at start: OK desktop", (self.state / "prompts" / "orca-cc1-LIFE-9.txt").read_text()
        )
        (self.home / "no-gui").write_text("")  # no desktop session: the direct read answers
        (self.home / "selfcheck.py").write_text('print("OK direct")\n')
        self.assertEqual(self.run_script("start claude LIFE-9 key-9 orca").returncode, 0)

    def test_the_report_channel_is_the_projects_one_agreed_channel_with_no_silent_fallback(self):
        # Jim's ChatGPT lead reads life-os-test; a report on another channel cannot wake it (Dec 7 2026)
        self.assertEqual(self.run_script("start claude LIFE-9 key-7 orca").returncode, 0)
        prompt = (self.state / "prompts" / "orca-cc1-LIFE-9.txt").read_text()
        self.assertIn("this workstream: life-os-test", prompt)
        self.assertIn("never another channel and no silent fallback", prompt)
        self.assertNotIn("LIFE OS pilot (LIFE-870)", prompt)

    def test_repo_scripts_are_allowed_by_full_path_too_and_the_agent_is_told_a_refusal_is_one_command(self):
        # Dec 3 2026: orca-cc1 ran `sh <repo>/tools/agent_name.sh`; only `sh tools/*` was allowed, dontAsk refused it,
        # and the agent took that as "Bash is denied in this session"
        self.assertEqual(self.run_script("start claude LIFE-9 key-3 orca").returncode, 0)
        allowed = self.terminals()[0]["command"].split("--disallowedTools", 1)[0]
        repo = str(self.home / "repo")
        for rule in (
            "'Bash(sh tools/*)'",
            f"'Bash(sh {repo}/tools/*)'",
            f"'Bash(sh {repo}/.claude/worktrees/*/tools/*)'",
        ):
            self.assertIn(rule, allowed)
        self.assertNotIn("'Bash(sh:*)'", allowed)  # scripts outside the repo stay unallowed
        prompt = (self.state / "prompts" / "orca-cc1-LIFE-9.txt").read_text()
        self.assertIn("not that Bash is off", prompt)
        self.assertIn("python3 -m lifeos.platform.ct_stamp", prompt)

    def test_the_local_test_gate_runs_on_the_repos_python_from_a_worktree_inside_the_repo(self):
        # Dec 3 2026 (Jim: "go, including the test-local permission"): a dispatched window made its worktree outside the repo, where
        # every command was refused, its python3 was the Mac's 3.9, and `sh scripts/test-local` was not allowed
        self.assertEqual(self.run_script("start claude LIFE-9 key-4 orca").returncode, 0)
        command = self.terminals()[0]["command"]
        allowed = command.split("--disallowedTools", 1)[0]
        repo = str(self.home / "repo")
        self.assertIn(f"PATH='{repo}/.venv/bin':", command)
        for rule in ("'Bash(sh scripts/test-local:*)'", f"'Bash(sh {repo}/.claude/worktrees/*/scripts/test-local:*)'"):
            self.assertIn(rule, allowed)
        self.assertNotIn("'Bash(sh scripts/*)'", allowed)  # only the test gate, no other script folder
        prompt = (self.state / "prompts" / "orca-cc1-LIFE-9.txt").read_text()
        self.assertIn("EnterWorktree tool", prompt)
        self.assertIn("Never 'git worktree add' outside this folder", prompt)

    def test_ssh_and_scp_reach_only_the_oracle_alias_and_every_other_host_stays_unallowed(self):
        # Jim, Nov 30 2026: same Oracle access as OC in VS Code (host alias lifeos-edge-01 from ~/.ssh/config). dontAsk refuses anything not allowed.
        # Dec 4 2026 the host may also follow the harmless `-o BatchMode=yes` / `-o ConnectTimeout=N` pairs agents write.
        self.assertEqual(self.run_script("start claude LIFE-9 key-2 orca").returncode, 0)
        allowed, denied = self.terminals()[0]["command"].split("--disallowedTools", 1)
        for rule in (
            "'Bash(ssh lifeos-edge-01:*)'",
            "'Bash(ssh opc@lifeos-edge-01:*)'",
            "'Bash(scp lifeos-edge-01:*)'",
            "'Bash(scp opc@lifeos-edge-01:*)'",
            "'Bash(ssh -o BatchMode=yes opc@lifeos-edge-01:*)'",
            "'Bash(ssh -o BatchMode=yes -o ConnectTimeout=10 opc@lifeos-edge-01:*)'",
            "'Bash(ssh -o ConnectTimeout=10 -o BatchMode=yes lifeos-edge-01:*)'",
        ):
            self.assertIn(rule, allowed)
        self.assertRegex(allowed, r"'Bash\(/[^ ']*/lifeos-ssh:\*\)'")  # the guarded wrapper, by absolute path
        self.assertNotIn("Bash(ssh:*)", allowed + denied)
        self.assertNotIn("Bash(scp:*)", allowed + denied)
        rules = [r for r in allowed.split("'") if r.startswith(("Bash(ssh", "Bash(scp"))]
        self.assertTrue(rules)
        for rule in rules:  # every ssh/scp rule is a literal prefix naming one of the two aliases: no wildcard that could also match `-o ProxyCommand=x`
            body = rule[len("Bash(") : -len(":*)")]
            self.assertNotIn("*", body, rule)
            self.assertTrue(body.endswith(("lifeos-edge-01", "opc@lifeos-edge-01")), rule)
            for option in body.split(" -o ")[1:]:
                self.assertRegex(option.split(" ")[0], r"^(BatchMode=yes|ConnectTimeout=(5|10|15|30))$", rule)
        self.assertNotIn("Bash(scp *", allowed)  # the old `scp * host:*` rules never matched
        for rule in ("'Bash(ssh *ProxyCommand*)'", "'Bash(ssh *LocalCommand*)'", "'Bash(ssh *ProxyJump*)'"):
            self.assertIn(rule, denied)
        prompt = (self.state / "prompts" / "orca-cc1-LIFE-9.txt").read_text()
        self.assertIn("ssh opc@lifeos-edge-01 <command>", prompt)
