"""(synthetic): an idle window gives its name back with one guarded verb; a working or tab-owned window never does."""

import importlib.util
import os
import pathlib
import tempfile
import unittest

HELPER = pathlib.Path(__file__).resolve().parents[2] / "lifeos" / "edge" / "agent_start" / "mac" / "agent_sessions.py"


class FreeName(unittest.TestCase):
    def setUp(self):
        spec = importlib.util.spec_from_file_location("agent_sessions_free", HELPER)
        self.mod = mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        self.dir = tempfile.TemporaryDirectory()
        base = pathlib.Path(self.dir.name)
        mod.REGISTRY = str(base / "registered")
        mod.STATE = str(base / "state")
        os.makedirs(mod.REGISTRY)
        os.makedirs(os.path.join(mod.STATE, mod.VSCODE_THREADS))
        (base / "registered" / "4242").write_text("app-cc2\nWed\nclaude-app\n")
        self.thread_file = pathlib.Path(mod.STATE, mod.VSCODE_THREADS, "t1.json")
        self.thread_file.write_text("{}")
        self.rows = [
            {"agent": "app-cc2", "id": "4242", "registered": True, "surface": "claude-app"},
            {"agent": "vsc-cx1", "id": "88", "thread": "t1", "surface": "vscode"},
            {"agent": "orca-cc1", "id": "7", "surface": "orca", "key": "k"},
        ]
        mod.sessions = lambda: (self.rows, False)
        self.state = {"4242": "idle", "88": "finished", "7": "idle"}
        mod.state_of = lambda row: self.state[row["id"]]
        self.real_wanted = mod.wanted_slots
        mod.wanted_slots = lambda: [
            "app-cc",
            "vsc-cx",
            "vsc-cc",
        ]  # a fresh chat asked for these slots: a fixed name is given back only then
        self.base = base

    def tearDown(self):
        self.dir.cleanup()

    def test_an_idle_registered_window_gives_its_name_back_and_its_record_is_kept_as_evidence(self):
        self.assertEqual(self.mod.free_name("app-cc2", "4242"), ("freed app-cc2 4242", 0))
        self.assertFalse((self.base / "registered" / "4242").exists())
        self.assertTrue((self.base / "registered-retired" / "4242").exists())

    def test_a_finished_codex_thread_named_here_gives_its_name_back(self):
        self.assertEqual(self.mod.free_name("vsc-cx1", "88")[0], "freed vsc-cx1 88")
        self.assertFalse(self.thread_file.exists())
        self.assertTrue((self.thread_file.parent / "retired" / "t1.json").exists())

    def test_a_working_or_unreadable_window_keeps_its_name(self):
        for word in ("working", "unknown", "unreadable"):
            self.state["4242"] = word
            self.assertEqual(self.mod.free_name("app-cc2", "4242"), ("refused not_idle app-cc2", 13), word)
        self.assertTrue((self.base / "registered" / "4242").exists())

    def test_a_window_started_from_here_is_owned_by_its_tab_and_is_never_freed_by_this(self):
        self.assertEqual(self.mod.free_name("orca-cc1", "7"), ("refused not_registered orca-cc1", 12))

    def test_a_window_gives_up_its_own_name_and_only_its_own(self):
        self.assertEqual(self.mod.free_self(["999", "4242"]), ("freed app-cc2 4242", 0))
        self.assertTrue((self.base / "registered-retired" / "4242").exists())
        self.rows = [r for r in self.rows if r["id"] != "4242"]  # the live list no longer shows it
        self.mod.sessions = lambda: (self.rows, False)
        self.assertEqual(self.mod.free_self(["4242"])[0], "refused no_name")  # already unnamed: nothing else is touched
        self.assertEqual(
            self.mod.free_self(["7"]), ("refused not_registered orca-cc1", 12)
        )  # a tab-owned name is never given up this way

    def test_a_fixed_slot_with_every_holder_live_leaves_one_marker_and_a_taken_name_clears_it(self):
        self.mod.wanted_slots = self.real_wanted
        self.mod.mark_wanted("vsc", "cc")
        self.assertEqual(self.mod.wanted_slots(), ["vsc-cc"])
        self.mod.clear_wanted("vsc", "cc")
        self.assertEqual(self.mod.wanted_slots(), [])
        self.mod.mark_wanted("orca", "cc")  # Orca numbering is dynamic: never a waiting slot
        self.mod.mark_wanted("app", "cx")  # no such slot
        self.assertEqual(self.mod.wanted_slots(), [])

    def test_a_name_nobody_holds_or_a_bad_request_is_refused_and_changes_nothing(self):
        self.assertEqual(self.mod.free_name("app-cc2", "999")[0], "refused none_live app-cc2")
        self.assertEqual(self.mod.free_name("app-cc3", "4242")[1], 2)
        self.assertEqual(self.mod.free_name("app-cc2", "x")[1], 2)
        self.assertTrue((self.base / "registered" / "4242").exists())


if __name__ == "__main__":
    unittest.main()
