import pathlib
import sys
import tempfile
import unittest
from unittest import mock

MAC = pathlib.Path(__file__).resolve().parents[2] / "lifeos" / "edge" / "agent_start" / "mac"
sys.path.insert(0, str(MAC))
import mac_base  # noqa: E402
import mac_list  # noqa: E402
import mac_wake  # noqa: E402

ROW = {"agent": "orca-cx2", "ticket": "LIFE-9", "id": "1", "chat": "sid-1", "worktree": "wt::/p", "surface": "orca"}


class CardLabel(unittest.TestCase):
    """A task delivered to an Orca chat retitles its card <AGENT> · <TICKET> · and shows the ticket on the worktree line."""

    def test_a_delivered_task_retitles_the_chat_and_the_worktree_line(self):
        task = tempfile.NamedTemporaryFile(suffix=".task")
        task.write(b"New task (dispatch key k-1)")
        task.flush()
        calls = []
        with (
            mock.patch.object(mac_list, "sessions", return_value=([ROW], None)),
            mock.patch.object(mac_wake.mac_report, "state_of", return_value="idle"),
            mock.patch.object(mac_wake, "deliver_row", return_value=("delivered", 0)),
            mock.patch.object(mac_list, "note_attribution"),
            mock.patch.object(mac_base, "run", side_effect=lambda argv: calls.append(argv)),
        ):
            self.assertEqual(mac_wake.deliver("orca-cx2", task.name, "LIFE-9"), ("delivered", 0))
        tail = [c[1:] for c in calls]
        self.assertIn(["chat", "rename", "--session", "sid-1", "--name", "ORCA-CX2 · LIFE-9 · new task"], tail)
        self.assertIn(["worktree", "set", "--worktree", "id:wt::/p", "--display-name", "LIFE-9"], tail)


if __name__ == "__main__":
    unittest.main()
