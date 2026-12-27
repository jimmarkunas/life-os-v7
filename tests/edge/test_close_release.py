"""S2 release verification and fail-closed Serve reading."""

import json
import os
import subprocess
import tempfile
import unittest

from lifeos.edge.oracle import close_release as rel
from tests.edge.support import APP_SRC, C, FILES, github

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def real_edge(app=b"CLOSURE = ()\n"):
    """The REAL Edge closure files from this checkout plus a minimal entry point."""
    return {**{p: open(os.path.join(ROOT, p), "rb").read() for p in rel.EDGE if p != rel.APP}, rel.APP: app}


class Stage(unittest.TestCase):
    def test_buzz_release_guard_stops_before_switch_or_disarm_on_failed_checks(self):
        with open(os.path.join(ROOT, "docs", "buzz-remote-mcp-deploy.md")) as handle:
            doc = handle.read()
        release = doc.split("## Reproducible release from one commit (current procedure)", 1)[1].split(
            "**Gateway watch", 1
        )[0]
        arm = release.index("rollback guard failed to arm; stopping before switch")
        listed = release.index("rollback timer is not listed; stopping before switch")
        switch = release.index('ln -sfn "releases/$EXPECTED" /opt/lifeos-buzz-mcp/current')
        self.assertLess(arm, listed)
        self.assertLess(listed, switch)
        self.assertIn("PREVIOUS_FROM_RECORD", release)
        self.assertIn('test "$PREVIOUS" != "$SHA"', release)
        self.assertIn('systemctl is-active --quiet "$ROLLBACK_UNIT.timer"', release)
        self.assertIn("grep -q 'MISSING'", release)
        self.assertIn('grep -Fq "  has $TOOL"', release)
        self.assertIn('test "$EXPECTED" = "$SHA"', release)
        for tool in ("day_snapshot", "calendar_events", "todoist_tasks", "memory_recall"):
            self.assertIn(tool, release)
        self.assertLess(release.index("grep -q 'MISSING'"), release.index("systemctl stop buzz-release-rollback-"))

    def test_the_release_guard_is_called_off_only_by_a_registration_after_the_restart(self):
        with open(os.path.join(ROOT, "docs", "buzz-remote-mcp-deploy.md")) as handle:
            block = handle.read().split("# Refresh Hermes only after", 1)[1].split("\n```", 1)[0].split("\n", 1)[1]
        with open(os.path.join(ROOT, "tools", "hermes_relist.sh")) as handle:
            relist = handle.read().replace("sleep 45", "")
        old = "MCP server 'lifeos-buzz' (HTTP): registered 4 tool(s): " + ", ".join(
            f"mcp__lifeos_buzz__{t}" for t in ("day_snapshot", "calendar_events", "todoist_tasks", "memory_recall")
        )
        for registers, called_off in ((True, True), (False, False)):
            with tempfile.TemporaryDirectory() as folder:
                at = lambda name, folder=folder: os.path.join(folder, name)
                os.mkdir(at("tools")), os.mkdir(at("bin"))
                new = f"echo \"{old}\" >> '{at('log')}'" if registers else ":"
                files = {
                    "log": old + "\n",
                    "tools/hermes_relist.sh": relist.replace(
                        "/var/lib/hermeseval/home/.hermes/logs/agent.log", at("log")
                    ),
                    # the last argument is what would run on Oracle: here, or only noted when it stops the guard
                    "bin/ssh": "#!/bin/sh\nfor c; do :; done\ncase $c in *'systemctl stop'*) touch "
                    f"'{at('off')}';; *) sh -c \"$c\";; esac\n",
                    "bin/sudo": '#!/bin/sh\nexec "$@"\n',
                    "bin/readlink": "#!/bin/sh\necho releases/abc\n",
                    "bin/systemctl": f"#!/bin/sh\ncase $1 in restart) {new};; *) echo active;; esac\n",
                }
                for name, text in files.items():
                    with open(at(name), "w") as handle:
                        handle.write(text)
                    os.chmod(at(name), 0o755)
                env = {"PATH": at("bin") + ":/usr/bin:/bin", "SHA": "abc"}
                done = subprocess.run(["sh", "-euc", block], cwd=folder, env=env, capture_output=True, text=True)
                self.assertEqual((os.path.exists(at("off")), done.returncode == 0), (called_off,) * 2, done.stderr)

    def dest(self):
        return os.path.join(tempfile.mkdtemp(), "tree")

    def test_the_approved_commit_stages_exactly_its_closure_and_checks_clean(self):
        d = self.dest()
        rel.stage(C, d, github(), importer=lambda p: None)
        rel.check(d)
        self.assertEqual(open(os.path.join(d, "MANIFEST")).readline().strip(), f"commit {C}")
        self.assertEqual(
            sorted(os.path.relpath(os.path.join(r, n), d) for r, _, ns in os.walk(d) for n in ns if n != "MANIFEST"),
            sorted(FILES),
        )

    def test_every_untrusted_release_is_refused_before_anything_is_written(self):
        bad_closure = {**FILES, rel.APP: b'CLOSURE = ("../etc/passwd",)\n'}
        cases = [
            ("NOT_A_COMMIT", "abc", github()),
            ("NOT_ON_MAIN", C, github(status="diverged")),
            ("ENTRY_POINT_MISSING", C, github({k: v for k, v in FILES.items() if k != rel.APP})),
            ("NO_CLOSURE", C, github({**FILES, rel.APP: b"x = 1\n"})),
            ("UNSAFE_CLOSURE", C, github(bad_closure)),
            ("NOT_A_REGULAR_FILE", C, github(mode="120000")),  # a symlink in the commit
            ("NOT_A_REGULAR_FILE", C, github({k: v for k, v in FILES.items() if k != "lifeos/hiring/close.py"})),
        ]  # incomplete
        for code, commit, fetch in cases:
            d = self.dest()
            with self.assertRaises(rel.Refused) as caught:
                rel.stage(commit, d, fetch, importer=lambda p: None)
            self.assertTrue(str(caught.exception).startswith(code), (code, str(caught.exception)))
            self.assertFalse(os.path.exists(d))
        swapped = github()
        tampered = lambda url: (
            b"# evil\n" if url.endswith("/lifeos/hiring/close.py") else swapped(url)
        )  # content differs from the commit's tree
        with self.assertRaises(rel.Refused) as caught:
            rel.stage(C, self.dest(), tampered, importer=lambda p: None)
        self.assertTrue(str(caught.exception).startswith("CONTENT_MISMATCH"))

    def test_an_incomplete_import_closure_is_refused(self):
        rel.stage(C, self.dest(), github(real_edge()))
        leaky = real_edge(b'import lifeos.hiring.not_declared\nCLOSURE = ()\n')
        with self.assertRaises(rel.Refused) as caught:
            rel.stage(C, self.dest(), github(leaky))
        self.assertEqual(str(caught.exception), "CLOSURE_INCOMPLETE")

    def test_the_real_import_check_leaves_the_staged_tree_exactly_as_the_manifest_says(self):
        app = open(os.path.join(ROOT, rel.APP), "rb").read()
        files = {
            p: open(os.path.join(ROOT, p), "rb").read() for p in rel.closure(app)
        }  # the real Career application and its whole closure
        d = self.dest()
        rel.stage(C, d, github(files))
        rel.check(d)  # ...
        self.assertEqual([n for _, _, names in os.walk(d) for n in names if n.endswith((".pyc", ".pyo"))], [])
        self.assertEqual([n for _, dirs, _ in os.walk(d) for n in dirs if n == "__pycache__"], [])

    def test_check_refuses_an_extra_file_a_changed_file_or_a_symlink(self):
        for damage in (
            lambda d: open(os.path.join(d, "lifeos", "extra.py"), "w").write("x"),
            lambda d: open(os.path.join(d, "lifeos", "hiring", "close.py"), "w").write("# changed"),
            lambda d: os.symlink("/etc/passwd", os.path.join(d, "lifeos", "link")),
        ):
            d = self.dest()
            rel.stage(C, d, github(), importer=lambda p: None)
            damage(d)
            self.assertRaises(rel.Refused, rel.check, d)


class ServeState(unittest.TestCase):
    OURS = {"TCPForward": "127.0.0.1:47344", "ProxyProtocol": 2, "TerminateTLS": "edge.example.invalid"}

    def test_only_a_well_formed_status_can_say_free(self):
        gateway = {"TCP": {"443": {"HTTPS": True}, "47341": {"TCPForward": "127.0.0.1:47342", "ProxyProtocol": 2}}}
        cases = [
            ("", "unknown"),
            ("not json", "unknown"),
            ("[]", "unknown"),
            ('{"TCP": []}', "unknown"),
            (json.dumps(gateway), "free"),
            (json.dumps({"TCP": {**gateway["TCP"], "47443": self.OURS}}), "ours"),
            (json.dumps({"TCP": {"47443": {**self.OURS, "TCPForward": "127.0.0.1:9999"}}}), "other"),  # foreign owner
            (
                json.dumps({"TCP": {"47443": {"TCPForward": "127.0.0.1:47344", "ProxyProtocol": 2}}}),
                "other",
            ),  # no TLS termination
            (json.dumps({"TCP": {"47443": self.OURS}, "AllowFunnel": {"edge.example.invalid:47443": True}}), "other"),
            (json.dumps({"Web": {"edge.example.invalid:47443": {}}}), "other"),
        ]
        for text, want in cases:
            self.assertEqual(rel.serve_state(text), want, text)


if __name__ == "__main__":
    unittest.main()


class IsolatedTree(unittest.TestCase):
    """The REAL Edge files, staged alone with a minimal entry point: they import and build the real GET client with
    nothing outside the tree.
    """

    def real(self):
        return real_edge()

    def test_the_edge_closure_alone_imports_and_builds_the_get_client(self):
        rel.stage(
            C, os.path.join(tempfile.mkdtemp(), "tree"), github(self.real())
        )  # the real isolated import + dry client construction

    def test_a_tree_without_the_notion_transport_or_limits_is_incomplete(self):
        for missing in ("lifeos/platform/limits.py", "lifeos/platform/notion/notion_client.py"):
            d = tempfile.mkdtemp()
            for p, data in self.real().items():
                if p != missing:
                    os.makedirs(os.path.join(d, os.path.dirname(p)), exist_ok=True)
                    open(os.path.join(d, p), "wb").write(data)
            with self.assertRaises(rel.Refused):
                rel.imports(d)


class AutoRelease(unittest.TestCase):
    """the hourly data run is reported and never blocks."""

    RUN = {
        "head_sha": C,
        "head_branch": "main",
        "path": ".github/workflows/pr-tests.yml",
        "event": "push",
        "status": "completed",
        "conclusion": "success",
        "id": 1,
        "run_attempt": 1,
    }
    HOURLY = {
        "head_sha": C,
        "head_branch": "main",
        "path": ".github/workflows/hourly.yml",
        "event": "workflow_dispatch",
        "status": "completed",
        "conclusion": "failure",
        "id": 9,
        "run_attempt": 1,
    }

    FLAG_URL = f"https://api.github.com/repos/{rel.REPO}/issues?state=open&labels=release-paused&per_page=30"

    def fetch(self, sha=C, runs=(RUN,), hourly=(), flag=()):
        urls = {
            self.FLAG_URL: json.dumps(list(flag)).encode(),
            f"https://api.github.com/repos/{rel.REPO}/commits/main": json.dumps({"sha": sha}).encode(),
            f"https://api.github.com/repos/{rel.REPO}/actions/workflows/pr-tests.yml/runs?branch=main&head_sha={sha}&per_page=20": json.dumps(
                {"workflow_runs": list(runs)}
            ).encode(),
            f"https://api.github.com/repos/{rel.REPO}/actions/workflows/hourly.yml/runs?branch=main&head_sha={sha}&per_page=20": json.dumps(
                {"workflow_runs": list(hourly)}
            ).encode(),
        }
        return urls.__getitem__

    def test_only_a_head_with_green_ci_on_main_releases(self):
        R = self.RUN
        self.assertEqual(rel.latest(self.fetch()), C)
        refused = [
            dict(runs=()),
            dict(runs=({**R, "conclusion": "failure"},)),
            dict(runs=({**R, "conclusion": "cancelled"},)),
            dict(runs=({**R, "status": "in_progress", "conclusion": None},)),
            dict(runs=({**R, "head_branch": "feature"},)),
            dict(runs=({**R, "head_sha": "b" * 40},)),
            dict(runs=({**R, "path": ".github/workflows/other.yml"},)),
            dict(runs=(R, {**R, "id": 2, "conclusion": "failure"})),
            dict(runs=(R, {**R, "id": 2, "status": "queued", "conclusion": None})),
        ]
        for kw in refused:
            with self.assertRaises(rel.Refused, msg=str(kw)):
                rel.latest(self.fetch(**kw))
        with self.assertRaises(rel.Refused):
            rel.latest(self.fetch(sha="main"))

    PAUSED = {"number": 7, "state": "open", "title": "Release paused", "labels": [{"name": "release-paused"}]}

    def test_an_open_release_paused_issue_holds_a_green_head_and_none_lets_it_go(self):
        """a failed proof run opens the flag"""
        self.assertEqual(rel.latest(self.fetch(flag=())), C)
        for flag in ((self.PAUSED,), (self.PAUSED, {**self.PAUSED, "number": 8})):  # one issue, or two: still paused
            with self.assertRaises(rel.Refused) as held:
                rel.latest(self.fetch(flag=flag))
            self.assertEqual(str(held.exception), "PROOF_PAUSED")

    def test_a_pull_request_that_carries_the_label_is_not_the_flag(self):
        self.assertEqual(rel.latest(self.fetch(flag=({**self.PAUSED, "pull_request": {"url": "x"}},))), C)

    def test_a_flag_that_cannot_be_read_never_deploys(self):
        """An unknown state is not a clear state: a failed read, or an answer that is not a list of issues, refuses with
        PROOF_STATE_UNREADABLE.
        """
        good = self.fetch()
        full_page = json.dumps([{**self.PAUSED, "number": n, "pull_request": {"url": "x"}} for n in range(30)]).encode()
        for answer in (
            OSError("down"),
            TimeoutError("slow"),
            b"not json",
            b"{}",
            b'{"message": "API rate limit exceeded"}',
            b"[1, 2]",
            b"null",
            full_page,
        ):

            def fetch(url, answer=answer):
                if url != self.FLAG_URL:
                    return good(url)
                if isinstance(answer, Exception):
                    raise answer
                return answer

            with self.assertRaises(rel.Refused, msg=repr(answer)[:40]) as held:
                rel.latest(fetch)
            self.assertEqual(str(held.exception), "PROOF_STATE_UNREADABLE", repr(answer)[:40])

    def test_a_head_that_is_not_green_is_still_just_not_green_whatever_the_flag_says(self):
        with self.assertRaises(rel.Refused) as held:
            rel.latest(self.fetch(runs=({**self.RUN, "conclusion": "failure"},), flag=(self.PAUSED,)))
        self.assertEqual(str(held.exception), "NOT_GREEN")

    def test_latest_tells_the_shell_which_refusal_it_was_by_exit_status(self):
        """install-close.sh auto reads status 3 (paused) and 4 (flag unreadable)"""
        import io
        from contextlib import redirect_stderr
        from unittest import mock

        for code, status in (("PROOF_PAUSED", 3), ("PROOF_STATE_UNREADABLE", 4)):
            err = io.StringIO()
            with (
                mock.patch.object(rel, "latest", side_effect=rel.Refused(code)),
                redirect_stderr(err),
                self.assertRaises(SystemExit) as out,
            ):
                rel.main(["latest"])
            self.assertEqual((out.exception.code, err.getvalue().strip()), (status, f"REFUSED: {code}"))

    def test_the_flag_label_is_the_one_the_proof_run_writes(self):
        from lifeos.platform import release_proof

        self.assertEqual(rel.FLAG_LABEL, release_proof.FLAG_LABEL)
        self.assertEqual(rel.PROOF_EXIT, {"PROOF_PAUSED": 3, "PROOF_STATE_UNREADABLE": 4})

    def test_a_pull_request_run_never_counts(self):
        with self.assertRaises(rel.Refused):
            rel.latest(self.fetch(runs=({**self.RUN, "event": "pull_request"},)))

    def test_a_red_hourly_run_does_not_block_a_green_ci_head_and_is_only_reported(self):
        red, running = self.HOURLY, {**self.HOURLY, "status": "in_progress", "conclusion": None}
        for hourly, said in (
            ((red,), "red"),
            ((running,), "running"),
            ((), "none"),
            (({**red, "conclusion": "success"},), "green"),
        ):
            fetch = self.fetch(hourly=hourly)
            self.assertEqual(rel.latest(fetch), C, said)  # the hourly result never decides the deploy
            self.assertEqual(rel.hourly_report(C, fetch), said)

    def test_a_green_hourly_run_does_not_release_a_red_ci_head(self):
        green_hourly = {**self.HOURLY, "conclusion": "success"}
        with self.assertRaises(rel.Refused):
            rel.latest(self.fetch(runs=({**self.RUN, "conclusion": "failure"},), hourly=(green_hourly,)))

    def test_an_unreadable_hourly_report_says_unknown_and_never_raises(self):
        self.assertEqual(rel.hourly_report(C, lambda url: (_ for _ in ()).throw(OSError("down"))), "unknown")

    def test_the_two_hour_stall_decision_is_made_by_close_release_not_by_shell_arithmetic(self):
        """item 5: the decision lives in a function a unit test can run."""
        self.assertEqual(rel.waiting(1000, ""), (1000, False))  # no marker yet: the wait starts now
        self.assertEqual(rel.waiting(1000, "abc"), (1000, False))  # anything but digits reads as no marker
        self.assertEqual(rel.waiting(1000 + 7199, "1000"), (1000, False))
        self.assertEqual(rel.waiting(1000 + 7200, "1000"), (1000, True))  # exactly two hours: stalled
        self.assertEqual(rel.waiting(5000, "9000"), (5000, False))
        self.assertEqual(rel.waiting(1000 + 7200, 1000), (1000, True))

    def test_the_stall_command_prints_the_marker_and_the_verdict_for_the_shell(self):
        import io
        from contextlib import redirect_stdout

        out = io.StringIO()
        with redirect_stdout(out):
            rel.main(["wait", "9000", "1000"])
        self.assertEqual(out.getvalue().split(), ["1000", "1"])

    def test_the_updater_still_clears_both_markers_as_soon_as_a_green_head_is_read(self):
        text = open(os.path.join(os.path.dirname(rel.__file__), "install-close.sh")).read()
        self.assertLess(
            text.index('rm -f "$ETC/auto.waiting"'), text.index('if read -r held _ 2>/dev/null < "$ETC/auto.hold"')
        )  # cleared as soon as a green head is read

    def test_a_commit_that_does_not_touch_the_closure_is_not_a_release(self):
        a, b = os.path.join(tempfile.mkdtemp(), "a"), os.path.join(tempfile.mkdtemp(), "b")
        rel.stage(C, a, github(), importer=lambda p: None)
        rel.stage(C, b, github(), importer=lambda p: None)
        with open(os.path.join(b, "MANIFEST")) as f:
            body = f.read().splitlines()[1:]
        with open(os.path.join(b, "MANIFEST"), "w") as f:
            f.write("commit " + "b" * 40 + "\n" + "".join(line + "\n" for line in body))
        self.assertTrue(rel.same(a, b))  # another commit, the same files
        changed = {**FILES, "lifeos/hiring/close.py": b"# changed\n"}
        c = os.path.join(tempfile.mkdtemp(), "c")
        rel.stage(C, c, github(changed), importer=lambda p: None)
        self.assertFalse(rel.same(a, c))

    def test_the_install_script_knows_the_settings_credential_and_loads_it_into_the_unit(self):
        script = open(os.path.join(ROOT, "lifeos/edge/oracle/install-close.sh")).read()
        for text in (
            "bwsalerts)",
            "bwsalerts-off)",
            "ghvars-off)",
            "LoadCredentialEncrypted=bwsalerts:$CREDS/lifeos-close.bwsalerts",
            "LIFE OS ALERTS only",
        ):
            self.assertIn(text, script)

    def test_the_auto_step_restores_the_live_tree_and_never_updates_the_updater(self):
        script = open(os.path.join(ROOT, "lifeos/edge/oracle/install-close.sh")).read()
        auto = script.split("  auto)", 1)[1].split("  auto-units)", 1)[0]
        self.assertIn('LIFEOS_CLOSE_AUTO=1 "$0" install "$commit"', auto)
        self.assertIn('ln -sfn "$cur"', auto)
        self.assertIn('ln -sfn "$prev"', auto)  # and its own previous tree is kept
        self.assertNotIn('"$0" rollback', auto)
        self.assertEqual(auto.count('> "$ETC/auto.attempts"'), 2)  # a stage or an install counts (before the switch)
        self.assertIn("case \"$n\" in ''|*[!0-9]*|???*) n=0", auto)  # a malformed or huge count is never fatal
        self.assertLess(auto.index("auto.pending\"; then"), auto.index("latest"))
        self.assertIn("RESTORE VERIFY FAILED", auto)
        self.assertIn("the first install is Jim's by hand", auto)
        self.assertIn('[ "$(serve_state)" = ours ]', auto)  # never re-adds a service Jim uninstalled
        self.assertIn("flock -n 9", auto)
        self.assertIn("trap", auto)
        install = script.split("  install)", 1)[1].split("  auto)", 1)[0]
        self.assertNotIn("export", install)
        self.assertIn('"${LIFEOS_CLOSE_AUTO:-}" != 1 ] || [ "$st" = ours ]', install)
        self.assertIn(
            'remember "$OPT/current"', script.split("  rollback)", 1)[1]
        )  # rolled-back code was live: never brought back
        self.assertIn('"$0" verify && remember "$dest"', install)  # every install remembers what went live
        self.assertIn('if seen "$probe"; then', auto)
        uninstall = script.split("  uninstall)", 1)[1]
        self.assertIn("disable --now lifeos-close-release.timer", uninstall)
        self.assertIn("flock -w 120 9", uninstall.split(";;", 1)[0])  # waits out a running release
        units = script.split("  auto-units)", 1)[1].split(";;", 1)[0]
        self.assertIn('ExecStart=$OPT/bin/install-close.sh auto', units)
