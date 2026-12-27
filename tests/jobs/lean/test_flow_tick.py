"""The Jobs tick: one process runs the stages in order, each inside its budget; a stuck stage is stopped or abandoned
and named, never waited on; the summary and the runtime-configuration receipt are counts only.
"""

import io
import signal
import threading
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

from lifeos.jobs import tick
from lifeos.jobs.tick import Step
from tests.lean import rows


def quiet(plan, stages, **kwargs):
    out, timings = io.StringIO(), {}
    with redirect_stdout(out), redirect_stderr(io.StringIO()):
        result = tick.tick(False, plan=plan, stages=stages, timings=timings, **kwargs)
    return result, out.getvalue(), timings


class DeafTimer:
    """A thread timer that never fires: the stage it guards is blocked where the timer cannot reach it."""

    def __init__(self, *args, **kwargs):
        self.daemon = False

    def start(self):
        pass

    def cancel(self):
        pass


class Budgets(unittest.TestCase):
    def test_a_skipped_bulk_stage_prints_its_line_and_its_zero_seconds_in_both_runners(self):
        plan = (Step("b1", 20, bulk=True, group="B"), Step("b2", 20, bulk=True, group="B"))
        stages = {"b1": lambda limit, live: 0, "b2": lambda limit, live: 0}

        def check(runner, kwargs):
            result, out, timings = quiet(plan, stages, budget=30, **kwargs)  # under a minute left: no bulk stage
            self.assertEqual(result, {"b1": "skipped", "b2": "skipped"})
            lines = sorted(line for line in out.splitlines() if line.startswith("stage "))
            self.assertEqual(lines, ["stage b1: skipped 0.0s", "stage b2: skipped 0.0s"])
            self.assertEqual(timings, {"b1": 0.0, "b2": 0.0})

        rows(self, [("sequential", {}), ("side by side", {"concurrency": {"caps": {}, "parallel": 4}})], check)

    def test_a_stage_blocked_in_a_lock_wait_is_stopped_by_its_alarm_on_the_sequential_path(self):
        forever = threading.Event()
        fast_alarm = lambda seconds: signal.setitimer(signal.ITIMER_REAL, seconds / 100)  # noqa: E731
        with mock.patch.object(tick.signal, "alarm", fast_alarm):  # the budget's alarm, a hundred times sooner
            result, _, _ = quiet(
                (Step("stuck", 1), Step("after", 20)),
                {"stuck": lambda limit, live: forever.wait(), "after": lambda limit, live: 0},
            )
        self.assertEqual(result, {"stuck": "timeout", "after": "ok"})

    def test_a_group_stage_blocked_where_the_thread_timer_cannot_reach_it_is_abandoned_and_named(self):
        forever = threading.Event()
        self.addCleanup(forever.set)
        began = time.monotonic()
        with mock.patch.object(tick, "ABANDON_GRACE_SECONDS", 0.05), mock.patch.object(threading, "Timer", DeafTimer):
            result, out, _ = quiet(
                (Step("stuck", 0, group="G"), Step("fine", 20, group="G")),
                {"stuck": lambda limit, live: forever.wait(), "fine": lambda limit, live: 0},
                concurrency={"caps": {}, "parallel": 4},
            )
        self.assertEqual(result, {"stuck": "timeout", "fine": "ok"})
        self.assertIn("stage abandoned: stuck", out)
        self.assertLess(time.monotonic() - began, 3)  # the run stopped waiting for it
        forever.set()  # the stage returns late: its outcome stays the timeout already reported
        for thread in [t for t in threading.enumerate() if t.name == "tick-stuck"]:
            thread.join()
        self.assertEqual(result["stuck"], "timeout")


class Report(unittest.TestCase):
    def test_the_summary_table_lists_every_stage_with_seconds_and_share_and_a_total(self):
        table = tick.summary_table({"a": "ok", "b": "skipped"}, {"a": 30.0}, 120.0)
        for line in ("| a | ok | 30.0 | 25% |", "| b | skipped | 0.0 | 0% |", "| **total** | | **120.0** | |"):
            self.assertIn(line, table)
        self.assertIn("-", tick.summary_table({"a": "ok"}, {"a": 1.0}, 0).splitlines()[4])  # no division by zero

    def test_the_runtime_configuration_receipt_never_fails_the_tick_and_leaks_nothing(self):
        class Out(io.StringIO):
            def reconfigure(self, **kwargs):  # main asks stdout to line-buffer
                pass

        def check(case, receipt, error, present, absent):
            def shadow(environ, **kwargs):
                if error:
                    raise error
                return receipt

            out = Out()
            with (
                mock.patch.object(tick, "tick", return_value={"a": "ok"}),
                mock.patch("lifeos.platform.runtime_config.shadow", side_effect=shadow),
                mock.patch.dict(tick.os.environ, {"LIFEOS_SETTINGS": "off", "GITHUB_STEP_SUMMARY": ""}),
                redirect_stdout(out),
            ):
                self.assertEqual(tick.main([]), 0)
            for text in present:
                self.assertIn(text, out.getvalue())
            for text in absent:
                self.assertNotIn(text, out.getvalue())

        rows(
            self,
            [
                ("off prints nothing", {"status": "off"}, None, [], ["runtime_config:"]),
                (
                    "a failing read is a fixed receipt",
                    None,
                    RuntimeError("synthetic-secret-123"),
                    ['"status": "unreadable:RuntimeError"'],
                    ["synthetic-secret-123"],
                ),
            ],
            check,
        )
