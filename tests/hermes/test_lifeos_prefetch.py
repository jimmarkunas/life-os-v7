"""The lifeos-prefetch pre_llm_call plugin (message planning, trimming, fail-open) and its deploy script."""

import importlib.util
import os
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PLUGIN = os.path.join(ROOT, "hermes", "plugins", "lifeos-prefetch")
spec = importlib.util.spec_from_file_location("lifeos_prefetch_under_test", os.path.join(PLUGIN, "__init__.py"))
lp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(lp)

SNAP = {
    "ok": True,
    "date": "2026-12-07",
    "calendar_personal": {
        "ok": True,
        "data": {
            "results": [
                {
                    "summary": "Gym",
                    "start": "2026-12-07T20:00:00-06:00",
                    "end": "2026-12-07T21:00:00-06:00",
                    "description": "x" * 900,
                }
            ]
        },
    },
    "calendar_bytalos": {"ok": False, "error": "boom"},
    "todoist": {
        "ok": True,
        "data": {
            "tasks": [
                {
                    "content": "Pay bills",
                    "priority": 1,
                    "user_id": "1",
                    "order_key": "a",
                    "due": {"date": "2026-10-17", "string": "Oct 17"},
                },
                {"content": "Call mom", "priority": 3, "due": {"date": "2026-12-07", "string": "Dec 7"}},
            ]
        },
    },
    "jira": {
        "ok": True,
        "data": {
            "issues": [{"key": "JFM-1", "summary": "Do thing", "status": "To Do", "priority": "High", "due": None}]
        },
    },
}
MEM = {"ok": True, "items": [{"text": "[decision] Notion pages: tables", "source": "Jim, Dec 1"}]}


class Plan(unittest.TestCase):
    def test_the_five_measured_prompts(self):
        self.assertEqual(lp.plan("What can you help me with?")["kind"], "greeting")
        self.assertEqual(lp.plan("How do I like my Notion pages?")["kind"], "memory")
        self.assertEqual(lp.plan("What should I focus on today?")["kind"], "day")
        self.assertTrue(lp.plan("What should I focus on today?")["day"])
        self.assertEqual(lp.plan("What did we decide on the delivery-order decision?")["kind"], "memory")
        self.assertEqual(lp.plan("Give me the Unified Intelligence status")["kind"], "memory")
        status = lp.plan("Where are we with Unified Intelligence?")
        self.assertEqual(status["kind"], "status")
        self.assertEqual(status["project"]["ticket"], "LIFE-848")
        self.assertTrue(status["memory"] and not status["day"])
        self.assertNotIn("project", lp.plan("Where are we with the garage cleanup?"))

    def test_anything_else_gets_the_normal_loop(self):
        for msg in (
            "Fix the failing test in lifeos/x.py",
            "",
            None,
            7,
            "hello " + "x" * 700,
            "Summarize this PDF for me please",
        ):
            self.assertIsNone(lp.plan(msg), msg)

    def test_a_long_message_starting_with_hi_is_not_a_greeting(self):
        self.assertIsNone(lp.plan("hi " + "please research the market for enterprise AI governance tools " * 3))


class Fetch(unittest.TestCase):
    def test_both_tools_are_called_and_missing_ones_are_none(self):
        seen = []

        def caller(url, token, name, args, timeout):
            seen.append(name)
            return MEM if name == "memory_recall" else None

        out = lp.fetch({"memory": True, "day": True}, "focus", url="u", token="t", caller=caller)
        self.assertEqual(sorted(seen), ["day_snapshot", "memory_recall"])
        self.assertEqual(out["memory"], MEM)
        self.assertIsNone(out["day"])

    def test_no_token_means_nothing_is_fetched(self):
        called = []
        out = lp.fetch({"memory": True, "day": False}, "q", url="u", token="", caller=lambda *a: called.append(a))
        self.assertEqual(out, {"memory": None})
        self.assertEqual(called, [])


class Render(unittest.TestCase):
    def test_day_block_is_trimmed_and_marks_unknown_sources(self):
        text = lp.render("day", {"memory": MEM, "day": SNAP}, "2026-12-07")
        self.assertTrue(text.startswith(lp.MARK))
        self.assertIn("Gym", text)
        self.assertIn("8 PM-9 PM", text)
        self.assertIn("Bytalos Calendar: unknown", text)
        self.assertIn("Todoist: 2 open, 1 overdue, 1 due today", text)
        self.assertIn("JFM-1", text)
        self.assertNotIn("order_key", text)
        self.assertNotIn("x" * 100, text)
        self.assertLess(len(text), 2500)

    def test_the_block_tells_the_model_the_central_time_and_that_the_snapshot_is_today(self):
        text = lp.render(
            "day", {"memory": MEM, "day": SNAP}, "2026-12-07", "Monday, December 7 2026, 11:25 PM Central (CT)"
        )
        self.assertIn("Now: Monday, December 7 2026, 11:25 PM Central (CT)", text)
        self.assertIn("clock is UTC", text)

    def test_a_status_block_carries_jira_and_the_notion_page_or_says_unknown(self):
        ticket = {"ok": True, "data": {"key": "LIFE-848", "status": "Scoping"}}
        page = {
            "ok": True,
            "data": {
                "title": "Snapshot",
                "revision": {"last_edited_time": "2026-11-28T21:46:00+00:00"},
                "content": "Shared memory | Delivered",
            },
        }
        text = lp.render("status", {"memory": MEM, "ticket": ticket, "page": page})
        self.assertIn("Jira LIFE-848: Scoping", text)
        self.assertIn("Shared memory | Delivered", text)
        self.assertIn("2026-11-28", text)
        bad = lp.render("status", {"ticket": None, "page": {"ok": False}})
        self.assertIn("Jira: unknown", bad)
        self.assertIn("Notion status page: unknown", bad)
        big = {"ok": True, "data": {"title": "T", "content": "y" * 9000}}
        self.assertLess(len(lp.render("status", {"page": big})), 3400)

    def test_failed_sources_say_unknown_not_empty(self):
        text = lp.render("day", {"memory": None, "day": None}, "2026-12-07")
        self.assertIn("Memory: unknown", text)
        self.assertIn("Day snapshot: unknown", text)

    def test_empty_memory_says_nothing_stored(self):
        self.assertIn("nothing stored answers this", lp.render("memory", {"memory": {"ok": True, "items": []}}))

    def test_greeting_context_forbids_tools(self):
        self.assertIn("Make no tool calls", lp.render("greeting", {}))


class Hook(unittest.TestCase):
    def test_hook_fails_open_and_does_not_repeat_itself(self):
        self.assertIsNone(lp.on_pre_llm_call(user_message="Fix the bug in foo.py"))
        self.assertIsNone(lp.on_pre_llm_call(user_message=lp.MARK + " already"))
        self.assertIsNone(lp.on_pre_llm_call(user_message=None))
        out = lp.on_pre_llm_call(user_message="hi")
        self.assertIn("context", out)

    def test_hook_returns_context_from_fetched_data(self):
        original = lp.fetch
        lp.fetch = lambda wants, query, **kw: {"memory": MEM, "day": SNAP}
        try:
            out = lp.on_pre_llm_call(user_message="What should I focus on today?")
        finally:
            lp.fetch = original
        self.assertIn("Todoist:", out["context"])

    def test_a_crash_in_fetch_returns_none(self):
        original = lp.fetch

        def boom(*a, **k):
            raise RuntimeError("x")

        lp.fetch = boom
        try:
            self.assertIsNone(lp.on_pre_llm_call(user_message="What should I focus on today?"))
        finally:
            lp.fetch = original

    def test_register_adds_one_pre_llm_call_hook(self):
        calls = []

        class Ctx:
            def register_hook(self, name, fn):
                calls.append(name)

        lp.register(Ctx())
        self.assertEqual(calls, ["pre_llm_call"])


if __name__ == "__main__":
    unittest.main()


class Deploy(unittest.TestCase):
    def run_script(self, home, *args):
        import subprocess

        return subprocess.run(
            [
                "bash",
                os.path.join(ROOT, "hermes", "deploy_prefetch.sh"),
                "--home",
                home,
                "--owner",
                os.environ.get("USER", "root"),
                *args,
            ],
            capture_output=True,
            text=True,
        )

    def test_dry_run_writes_nothing_and_apply_installs_then_remove_takes_it_out(self):
        import tempfile

        with tempfile.TemporaryDirectory() as home, tempfile.TemporaryDirectory() as bk:
            dry = self.run_script(home)
            self.assertEqual(dry.returncode, 0, dry.stderr)
            self.assertIn("DRY RUN", dry.stdout)
            self.assertFalse(os.path.exists(os.path.join(home, "plugins")))
            done = self.run_script(home, "--apply", "--backup", bk)
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            self.assertIn("read back OK: __init__.py", done.stdout)
            self.assertTrue(os.path.isfile(os.path.join(home, "plugins", "lifeos-prefetch", "plugin.yaml")))
            gone = self.run_script(home, "--remove", "--apply", "--backup", bk + "/r")
            self.assertEqual(gone.returncode, 0, gone.stdout + gone.stderr)
            self.assertFalse(os.path.exists(os.path.join(home, "plugins", "lifeos-prefetch")))

    def test_a_missing_home_is_refused(self):
        out = self.run_script("/nonexistent/hermes-home-xyz")
        self.assertNotEqual(out.returncode, 0)
        self.assertIn("REFUSED", out.stdout)
