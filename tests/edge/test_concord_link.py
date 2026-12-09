"""(synthetic): a registered window is linked in Concord by name: start_work as its own proved id with owner Jim, the claims its slot's earlier id held move to it, the id is
recorded, and the list says `unlinked` for a window with none. The Concord session and the Mac's records are faked."""

import importlib.util
import json
import os
import pathlib
import tempfile
import unittest

HELPER = pathlib.Path(__file__).resolve().parents[2] / "lifeos" / "edge" / "agent_start" / "mac" / "agent_sessions.py"
NEW, OLD = "claude-code:aaaaaaaa", "claude-code:bbbbbbbb"


class Fake:
    """A Concord store: tasks {id: {holder, owner, version, pending}}, and the calls made."""

    def __init__(self, tasks, refuse=()):
        self.tasks, self.calls, self.refuse, self.closed = tasks, [], set(refuse), False

    def call(self, tool, args):
        self.calls.append((tool, args))
        if tool in self.refuse:
            raise self.mod.ConcordFailed("refused")
        if tool == "start_work":
            self.tasks[args["task_id"]] = {
                "holder": args["agent_id"],
                "owner": args["owner"],
                "version": 1,
                "pending": False,
            }
            return {}
        if tool == "inspect_work" and "task_id" not in args:
            return {"active": [{"agentId": t["holder"], "taskId": k} for k, t in self.tasks.items()]}
        if tool == "inspect_work":
            t = self.tasks[args["task_id"]]
            return {
                "task": {"agentId": t["holder"], "owner": t["owner"], "version": t["version"]},
                "pending_handoff": t["pending"] or None,
            }
        if tool == "transfer_work":
            t = self.tasks[args["task_id"]]
            assert args["expected_version"] == t["version"]
            if args["action"] == "reassign":
                assert args["force"] is True
                t["assigned"] = args["to_agent_id"]
            else:
                t["holder"] = t.pop("assigned")
            t["version"] += 1
            return {}
        if tool == "finish_work":
            t = self.tasks[args["task_id"]]
            assert args["expected_version"] == t["version"] and args["outcome"] == "closed"
            self.tasks.pop(args["task_id"])
            return {}
        return {}

    def close(self):
        self.closed = True


class Link(unittest.TestCase):
    def setUp(self):
        spec = importlib.util.spec_from_file_location("agent_sessions_link", HELPER)
        self.mod = mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        Fake.mod = mod
        self.dir = tempfile.TemporaryDirectory()
        base = pathlib.Path(self.dir.name)
        mod.REGISTRY, mod.STATE = str(base / "registered"), str(base / "state")
        os.makedirs(mod.REGISTRY)
        os.makedirs(mod.STATE)
        (pathlib.Path(mod.STATE) / mod.CLAIMS_FLAG).write_text("")  # these tests are about the claim moves: claims on
        (base / "registered" / "4242").write_text("app-cc1\nWed\nclaude-app\nnative jira native 2026-12-08T19:55:04Z\n")
        self.rows = [
            {
                "agent": "app-cc1",
                "id": "4242",
                "registered": True,
                "surface": "claude-app",
                "ticket": "-",
                "key": "registered",
            }
        ]
        mod.sessions = lambda: (self.rows, False)
        mod.holder_of = lambda agent, pid=None: (NEW, 0)
        mod.started_of = lambda pid: "Wed"
        self.base = base

    def tearDown(self):
        self.dir.cleanup()

    def use(self, fake):
        self.mod.concord_open = lambda agent_id: fake
        return fake

    def test_register_start_work_as_its_own_id_with_owner_jim_and_the_id_is_recorded(self):
        fake = self.use(Fake({}))
        self.assertEqual(self.mod.link_concord("app-cc1", "4242"), (f"linked app-cc1 {NEW} moved=0", 0))
        tool, args = fake.calls[0]
        self.assertEqual(
            (tool, args["owner"], args["agent_id"], args["kind"]), ("start_work", "Jim", NEW, "claude-code")
        )
        self.assertEqual(args["task_id"], "window/app-cc1/aaaaaaaa")
        self.assertTrue(fake.closed)
        entry = (self.base / "registered" / "4242").read_text()
        self.assertIn(f"concord {NEW}\n", entry)
        self.assertIn("native jira native", entry)  # the rest of the entry is kept
        self.assertEqual(self.mod.ids(), [f"app-cc1 4242 {NEW}"])

    def test_a_window_with_no_recorded_id_is_listed_unlinked(self):
        self.assertEqual(self.mod.ids(), ["app-cc1 4242 unlinked"])

    def test_re_register_after_a_restart_moves_the_earlier_ids_claims_to_the_new_id_and_notes_the_takeover(self):
        os.makedirs(os.path.join(self.mod.STATE, self.mod.CONCORD_IDS))
        pathlib.Path(self.mod.STATE, self.mod.CONCORD_IDS, "app-cc1").write_text(OLD)
        fake = self.use(
            Fake(
                {
                    "LIFE-7": {"holder": OLD, "owner": "Jim", "version": 4, "pending": False},
                    "LIFE-8": {"holder": OLD, "owner": None, "version": 2, "pending": False},  # ownerless: left alone
                    "LIFE-9": {
                        "holder": OLD,
                        "owner": "Jim",
                        "version": 1,
                        "pending": True,
                    },  # handoff pending: left alone
                    "LIFE-3": {"holder": "claude-code:cccccccc", "owner": "Jim", "version": 1, "pending": False},
                }
            )
        )
        self.assertEqual(self.mod.link_concord("app-cc1", "4242"), (f"linked app-cc1 {NEW} moved=1", 0))
        self.assertEqual(
            {k: v["holder"] for k, v in fake.tasks.items() if k.startswith("LIFE")},
            {"LIFE-7": NEW, "LIFE-8": OLD, "LIFE-9": OLD, "LIFE-3": "claude-code:cccccccc"},
        )
        notes = [a for t, a in fake.calls if t == "update_work"]
        self.assertEqual([(n["task_id"], n["kind"]) for n in notes], [("LIFE-7", "decision")])
        self.assertIn("[takeover]", notes[0]["content"])
        self.assertEqual(pathlib.Path(self.mod.STATE, self.mod.CONCORD_IDS, "app-cc1").read_text(), NEW)

    def test_the_earlier_id_is_found_from_concord_when_nothing_was_recorded(self):
        fake = self.use(
            Fake({"window/app-cc1/bbbbbbbb": {"holder": OLD, "owner": "Jim", "version": 1, "pending": False}})
        )
        self.assertEqual(self.mod.link_concord("app-cc1", "4242")[0], f"linked app-cc1 {NEW} moved=0")
        self.assertEqual(
            list(fake.tasks), ["window/app-cc1/aaaaaaaa"]
        )  # the older window record moved here, then was retired

    def test_a_slot_holding_two_window_records_keeps_only_its_own_and_other_slots_and_claims_stay(self):
        fake = self.use(
            Fake(
                {
                    "window/app-cc1/bbbbbbbb": {"holder": NEW, "owner": "Jim", "version": 3, "pending": False},
                    "window/app-cc2/bbbbbbbb": {"holder": NEW, "owner": "Jim", "version": 1, "pending": False},
                    "window/app-cc1/cccccccc": {"holder": OLD, "owner": "Jim", "version": 1, "pending": False},
                    "LIFE-7": {"holder": NEW, "owner": "Jim", "version": 1, "pending": False},
                }
            )
        )
        self.mod.link_concord("app-cc1", "4242")
        self.assertEqual(
            sorted(fake.tasks), ["LIFE-7", "window/app-cc1/aaaaaaaa", "window/app-cc2/bbbbbbbb"]
        )  # both older records of this slot are gone, a claim and another slot's record stay

    def test_a_link_run_twice_moves_nothing_the_second_time(self):
        self.use(Fake({}))
        self.mod.link_concord("app-cc1", "4242")
        self.assertEqual(self.mod.link_concord("app-cc1", "4242")[0], f"linked app-cc1 {NEW} moved=0")

    def test_a_refused_or_unreachable_concord_leaves_the_window_unlinked(self):
        self.use(Fake({}, refuse=("start_work",)))
        self.assertEqual(self.mod.link_concord("app-cc1", "4242"), ("refused concord_refused app-cc1", 20))
        self.assertEqual(self.mod.ids(), ["app-cc1 4242 unlinked"])

        def down(agent_id):
            raise self.mod.ConcordFailed("unreachable")

        self.mod.concord_open = down
        self.assertEqual(self.mod.link_concord("app-cc1", "4242"), ("refused concord_unreachable app-cc1", 20))

    def test_a_window_with_no_provable_id_is_refused_and_nothing_is_called(self):
        self.mod.holder_of = lambda agent, pid=None: ("refused no_identity app-cc1", 12)
        self.assertEqual(self.mod.link_concord("app-cc1", "4242"), ("refused no_identity app-cc1", 12))

    def test_a_rename_and_a_native_note_keep_the_recorded_id(self):
        self.use(Fake({}))
        self.mod.link_concord("app-cc1", "4242")
        self.mod.set_native(["4242"], "notion=native")
        self.assertEqual(self.mod.ids(), [f"app-cc1 4242 {NEW}"])

    def test_the_codex_opening_turn_names_the_model_and_a_delivery_does_not(self):
        sent = self.mod.start_turn_params("t", "hi", self.mod.CODEX_MODEL)
        self.assertEqual(sent["turnStart"]["request"]["model"], "gpt-6-luna")
        self.mod.thread_model = lambda thread: None
        self.assertNotIn("model", self.mod.start_turn_params("t", "hi")["turnStart"]["request"])

    def test_the_register_verb_links_the_window_itself_so_an_old_checkouts_script_is_linked_too(self):
        import contextlib
        import io

        self.use(Fake({}))
        self.mod.register = lambda place, prog, pids, surface, thread="": ("registered app-cc1 4242", 0)
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = self.mod.main(["x", "register", "app", "cc", "claude-app", "4242"])
        self.assertEqual((code, out.getvalue().strip()), (0, "registered app-cc1 4242"))
        self.assertTrue(err.getvalue().strip().endswith(f"concord: linked app-cc1 {NEW} moved=0"))
        self.mod.register = lambda *a, **k: ("refused no_free_name", 2)
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err := io.StringIO()):
            self.assertEqual(self.mod.main(["x", "register", "app", "cc", "claude-app", "4242"]), 2)
        self.assertEqual(err.getvalue(), "")

    def test_a_window_that_inherited_another_sessions_id_in_its_environment_is_still_derived_from_its_own_record(self):
        import datetime
        import hashlib

        sess = pathlib.Path(self.dir.name) / "sessions"
        sess.mkdir()
        mine, stale = "66666666-6666-4666-8666-666666666666", "77777777-7777-4777-8777-777777777777"
        when = datetime.datetime(2026, 12, 8, 17, 35, 2)
        (sess / "31341.json").write_text(
            json.dumps({"pid": 31341, "sessionId": mine, "startedAt": int(when.timestamp() * 1000) + 2000})
        )
        self.mod.SESSIONS = str(sess)
        self.mod.started_of = lambda pid: when.strftime("%a %b %d %X %Y")
        self.mod.run = lambda argv: f"claude --x CLAUDE_CODE_SESSION_ID={stale} HOME=/h"
        derived = "claude-code:" + hashlib.sha256(mine.encode()).hexdigest()[:8]
        self.assertEqual(self.mod.concord_id("31341", "31341", "vsc-cc1"), derived)  # the window's own process
        self.assertEqual(self.mod.concord_id("31341", "31342", "vsc-cc1"), "-")  # a client that names another session


if __name__ == "__main__":
    unittest.main()
