"""(synthetic): the V8 delivery route on the Mac and at the gateway: a window's project is read from its own folder and git remote, an LOS8 task goes only to a
life-os-v8 window, a LIFE task never to one, and an LOS8 task never makes a V7 checkout."""

import pathlib
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from lifeos.platform import agent_start
from tests.edge.test_agent_start import Base

MAC = pathlib.Path(__file__).resolve().parents[2] / "lifeos" / "edge" / "agent_start" / "mac"
sys.path.insert(0, str(MAC))
import mac_base  # noqa: E402
import mac_report  # noqa: E402
import mac_wake  # noqa: E402

V8 = {
    "agent": "vsc-cc1",
    "ticket": "-",
    "id": "100",
    "surface": "vscode",
    "key": "registered",
    "started": "-",
    "project": "life-os-v8",
}
V7 = {**V8, "agent": "vsc-cc2", "id": "200", "project": "life-os-v7"}


def repo_with_origin(parent, url):
    path = pathlib.Path(parent)
    subprocess.run(["git", "init", "-q", str(path)], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(path), "remote", "add", "origin", url], check=True, capture_output=True)
    return str(path)


class ProjectEvidence(unittest.TestCase):
    def test_the_project_is_the_git_remote_of_the_folder_and_nothing_else(self):
        mac_base._REMOTES.clear()
        with tempfile.TemporaryDirectory() as a, tempfile.TemporaryDirectory() as b, tempfile.TemporaryDirectory() as c:
            self.assertEqual(
                mac_base.project_of_path(repo_with_origin(a, "https://github.com/jimmarkunas/life-os-v8.git")),
                "life-os-v8",
            )
            self.assertEqual(
                mac_base.project_of_path(repo_with_origin(b, "https://github.com/jimmarkunas/life-os-v7")), "life-os-v7"
            )
            self.assertIsNone(mac_base.project_of_path(c))  # no remote, no project, whatever the folder is called

    def test_the_rule_at_delivery(self):
        self.assertTrue(mac_base.project_allows("LOS8-17", "life-os-v8"))
        for project in ("life-os-v7", None):
            self.assertFalse(mac_base.project_allows("LOS8-17", project))
        self.assertFalse(mac_base.project_allows("LIFE-1", "life-os-v8"))
        for project in ("life-os-v7", None):
            self.assertTrue(mac_base.project_allows("LIFE-1", project))

    def test_the_session_line_carries_the_project_to_the_gateway_row(self):
        row = {**V8, "path": None}
        with (
            mock.patch.object(mac_report, "state_of", return_value="idle"),
            mock.patch.object(mac_report, "read_by_transcript", return_value=False),
        ):
            line = mac_report.line(row)
        self.assertIn(" state=idle project=life-os-v8", line)
        self.assertEqual(agent_start.LINE.match(line).group(8), "life-os-v8")
        self.assertIsNone(
            agent_start.LINE.match("vsc-cc2 - vscode registered 5 - state=idle").group(8)
        )  # an older helper's line still parses


class DeliveryProject(unittest.TestCase):
    def deliver(self, rows, ticket, agent="vsc-cc1"):
        task = tempfile.NamedTemporaryFile(suffix=".task")
        task.write(b"New task (dispatch key k-1)")
        task.flush()
        with (
            mock.patch.object(mac_wake.mac_list, "sessions", return_value=(rows, None)),
            mock.patch.object(mac_wake.mac_report, "state_of", return_value="idle"),
            mock.patch.object(mac_wake, "deliver_row", return_value=("delivered", 0)) as sent,
            mock.patch.object(mac_wake.mac_list, "note_attribution"),
        ):
            return mac_wake.deliver(agent, task.name, ticket), sent.call_count

    def test_an_los8_task_goes_to_a_v8_window_and_only_there(self):
        self.assertEqual(self.deliver([V8], "LOS8-17"), (("delivered", 0), 1))
        self.assertEqual(
            self.deliver([{**V7, "agent": "vsc-cc1"}], "LOS8-17"), (("refused wrong_project vsc-cc1", 19), 0)
        )
        self.assertEqual(self.deliver([{**V8, "project": None}], "LOS8-17"), (("refused wrong_project vsc-cc1", 19), 0))

    def test_a_life_task_never_goes_to_a_v8_window_and_is_otherwise_unchanged(self):
        self.assertEqual(self.deliver([V8], "LIFE-1"), (("refused wrong_project vsc-cc1", 19), 0))
        self.assertEqual(self.deliver([{**V7, "agent": "vsc-cc1"}], "LIFE-1"), (("delivered", 0), 1))

    def test_a_window_that_is_gone_is_not_live(self):
        self.assertEqual(self.deliver([], "LOS8-17"), (("refused none_live vsc-cc1", 11), 0))


class StartLos8(Base):
    def test_a_program_never_starts_an_los8_window_and_a_named_window_that_is_not_live_is_refused(self):
        out = self.run_script("start claude LOS8-17 key-1 orca").stdout.decode()
        self.assertIn("refused v8_needs_named_window", out)
        out = self.run_script("start vsc-cc7 LOS8-17 key-2 vscode").stdout.decode()
        self.assertIn("refused none_live_window", out)
        self.assertFalse((self.home / "repo" / ".claude").exists())  # no V7 checkout was made or moved


if __name__ == "__main__":
    unittest.main()
