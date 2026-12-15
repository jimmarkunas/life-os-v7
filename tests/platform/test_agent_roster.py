"""the window roster is a copy of the Agent Directory's Agent Session rows, never a typed list."""

import json
import os
import re
import tempfile
import unittest

from lifeos.platform import agent_roster

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DIRECTORY = (  # rows as the gateway's notion_rows returns them (select and text values)
    {
        "Agent ID": "app-cc1",
        "Record Type": "Agent Session",
        "Interface": "Mac App",
        "Discovery State": "Identified",
        "Commit Right": "Yes",
    },
    {
        "Agent ID": "vsc-cx1",
        "Record Type": "Agent Session",
        "Interface": "VS Code",
        "Discovery State": "Identified",
        "Commit Right": "Yes",
    },
    {
        "Agent ID": "orca-cx9",
        "Record Type": "Agent Session",
        "Interface": "Orca",
        "Discovery State": "Identified",
        "Commit Right": "No",
    },
    {
        "Agent ID": "old-win",
        "Record Type": "Agent Session",
        "Interface": "Orca",
        "Discovery State": "Retired",
        "Commit Right": "Yes",
    },
    {
        "Agent ID": "orca_agent_codex",
        "Record Type": "Agent Session",
        "Interface": "Orca",
        "Discovery State": "Identified",
    },
    {"Agent ID": "chat-cl1", "Record Type": "Community Identity", "Interface": "Buzz", "Discovery State": "Identified"},
)


class Roster(unittest.TestCase):
    def test_only_live_windows_with_a_name_are_kept(self):
        got = {a["agent"]: a for a in agent_roster.from_rows(DIRECTORY)["agents"]}
        self.assertEqual(sorted(got), ["app-cc1", "orca-cx9", "vsc-cx1"])
        self.assertEqual(got["app-cc1"], {"agent": "app-cc1", "surface": "claude-app", "commit": True})
        self.assertFalse(got["orca-cx9"]["commit"])  # a row without Commit Right = Yes has no commit right

    def test_adding_one_row_adds_one_agent_and_nothing_else_changes(self):
        before = agent_roster.from_rows(DIRECTORY)["agents"]
        new = {"Agent ID": "vsc-cc7", "Record Type": "Agent Session", "Interface": "VS Code", "Commit Right": "Yes"}
        after = agent_roster.from_rows(DIRECTORY + (new,))["agents"]
        self.assertEqual(
            [a for a in after if a not in before], [{"agent": "vsc-cc7", "surface": "vscode", "commit": True}]
        )
        self.assertEqual(len(after), len(before) + 1)

    def test_checked_in_copy_is_well_formed(self):
        self.assertEqual(agent_roster.problems(), [])

    def test_a_bad_copy_is_refused(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "r.json")
            for bad in (
                {"agents": []},
                {"agents": [{"agent": "B", "surface": "orca", "commit": True}]},
                {"agents": [{"agent": "abc-1", "surface": "x", "commit": True}]},
            ):
                with open(path, "w") as f:
                    json.dump(bad, f)
                self.assertTrue(agent_roster.problems(path), bad)

    def test_register_is_refused_without_commit_right(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "r.json")
            with open(path, "w") as f:
                json.dump(agent_roster.from_rows(DIRECTORY), f)
            with self.assertRaises(SystemExit):
                agent_roster.register(d, "orca-cx9", "LIFE-1", "k", path=path, state=d)
            with self.assertRaises(SystemExit):
                agent_roster.register(d, "nobody-1", "LIFE-1", "k", path=path, state=d)

    def test_no_file_keeps_a_hand_written_list_of_window_names(self):
        names = set(agent_roster.names())
        for rel in (
            "lifeos/platform/buzz/window_keys.py",
            "lifeos/platform/orchestrator.py",
            "lifeos/platform/native_first.py",
            "lifeos/edge/agent_start/mac/mac_name.py",
            "lifeos/edge/agent_start/mac/mac_base.py",
            "tools/agent_name.sh",
        ):
            text = open(os.path.join(ROOT, rel), encoding="utf-8").read()
            listed = [n for n in names if re.search(rf"""["']{re.escape(n)}["']""", text)]
            self.assertEqual(listed, [], f"{rel} types window names")


if __name__ == "__main__":
    unittest.main()
