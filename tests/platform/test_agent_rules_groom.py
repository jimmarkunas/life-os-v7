from datetime import datetime, timezone
from io import StringIO
from contextlib import redirect_stdout
import unittest

from lifeos.platform import agent_rules_groom as G


class _AgentRulesGroom(unittest.TestCase):
    def test_daily_slot_uses_central_time_across_the_utc_boundary(self):
        self.assertTrue(G.due(datetime(2026, 12, 15, 6, 20, tzinfo=timezone.utc)))
        self.assertFalse(G.due(datetime(2026, 12, 15, 7, 20, tzinfo=timezone.utc)))

    def test_non_daily_ticks_do_not_call_the_generator(self):
        called = []
        output = StringIO()
        with redirect_stdout(output):
            result = G.run(datetime(2026, 12, 15, 18, 0, tzinfo=timezone.utc), lambda: called.append(True) or 0)
        self.assertEqual(result, 0)
        self.assertEqual(called, [])
        self.assertIn("not_due", output.getvalue())

    def test_daily_tick_calls_the_generator_once_and_reports_its_result(self):
        called = []
        output = StringIO()
        with redirect_stdout(output):
            result = G.run(datetime(2026, 12, 15, 6, 20, tzinfo=timezone.utc), lambda: called.append(True) or 0)
        self.assertEqual(result, 0)
        self.assertEqual(called, [True])
        self.assertIn("agent-rules-groom: ok", output.getvalue())

    def test_nonzero_generator_result_fails_the_stage(self):
        output = StringIO()
        with redirect_stdout(output):
            result = G.run(datetime(2026, 12, 15, 6, 20, tzinfo=timezone.utc), lambda: 1)
        self.assertEqual(result, 1)
        self.assertIn("agent-rules-groom: failed", output.getvalue())

    def test_missing_s05_generator_is_a_safe_stub_noop(self):
        output = StringIO()
        old_import = G.importlib.import_module
        try:
            G.importlib.import_module = lambda name: (_ for _ in ()).throw(ImportError(name))
            with redirect_stdout(output):
                result = G.run(datetime(2026, 12, 15, 6, 20, tzinfo=timezone.utc))
        finally:
            G.importlib.import_module = old_import
        self.assertEqual(result, 0)
        self.assertIn("generator_not_merged", output.getvalue())


if __name__ == "__main__":
    unittest.main()
