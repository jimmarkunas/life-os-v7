"""The Jobs tick: one process runs the stages in order, each inside its budget; a stuck stage is stopped or abandoned
and named, never waited on; the summary and the runtime-configuration receipt are counts only. Nothing waits for real:
the alarm is raised by the stage it stops, and the abandon grace is zero.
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

SIDE_BY_SIDE = {"caps": {}, "parallel": 4}


def quiet(plan, stages, **kwargs):
    out, timings = io.StringIO(), {}
    with redirect_stdout(out), redirect_stderr(io.StringIO()):
        result = tick.tick(False, plan=plan, stages=stages, timings=timings, **kwargs)
    return result, out.getvalue(), timings


class Tick(unittest.TestCase):
    def test_a_skipped_bulk_stage_prints_its_line_and_its_zero_seconds_in_both_runners(self):
        plan, stages = (Step("b1", 20, bulk=True, group="B"), Step("b2", 20, bulk=True, group="B")), {}

        def check(runner, kwargs):
            result, out, timings = quiet(plan, stages, budget=30, **kwargs)  # under a minute left: no bulk stage
            lines = sorted(line for line in out.splitlines() if line.startswith("stage "))
            self.assertEqual((result, timings), ({"b1": "skipped", "b2": "skipped"}, {"b1": 0.0, "b2": 0.0}))
            self.assertEqual(lines, ["stage b1: skipped 0.0s", "stage b2: skipped 0.0s"])

        rows(self, [("sequential", {}), ("side by side", {"concurrency": SIDE_BY_SIDE})], check)

    def test_a_stage_blocked_in_a_lock_wait_is_stopped_by_its_alarm_on_the_sequential_path(self):
        armed, stages = [], {"stuck": lambda limit, live: signal.raise_signal(signal.SIGALRM)}  # its alarm goes off
        with mock.patch.object(tick.signal, "alarm", armed.append):
            result, _, _ = quiet((Step("stuck", 1), Step("after", 20)), stages | {"after": lambda limit, live: 0})
        self.assertEqual((result, armed[:2], armed[-1]), ({"stuck": "timeout", "after": "ok"}, [1, 0], 0))

    def test_a_group_stage_blocked_where_the_thread_timer_cannot_reach_it_is_abandoned_and_named(self):
        forever, began = threading.Event(), time.monotonic()
        self.addCleanup(forever.set)
        stages = {"stuck": lambda limit, live: forever.wait(), "fine": lambda limit, live: 0}
        plan = (Step("stuck", 0, group="G"), Step("fine", 20, group="G"))
        with mock.patch.object(tick, "ABANDON_GRACE_SECONDS", 0), mock.patch.object(threading, "Timer"):  # never fires
            result, out, _ = quiet(plan, stages, concurrency=SIDE_BY_SIDE)
        self.assertEqual(result, {"stuck": "timeout", "fine": "ok"})
        self.assertIn("stage abandoned: stuck", out)
        self.assertLess(time.monotonic() - began, 3)  # the run stopped waiting for it
        forever.set()  # the stage returns late: its outcome stays the timeout already reported
        for thread in [t for t in threading.enumerate() if t.name == "tick-stuck"]:
            thread.join()
        self.assertEqual(result["stuck"], "timeout")

    def test_the_summary_table_lists_every_stage_with_seconds_and_share_and_a_total(self):
        table = tick.summary_table({"a": "ok", "b": "skipped"}, {"a": 30.0}, 120.0)
        for line in ("| a | ok | 30.0 | 25% |", "| b | skipped | 0.0 | 0% |", "| **total** | | **120.0** | |"):
            self.assertIn(line, table)
        self.assertIn("-", tick.summary_table({"a": "ok"}, {"a": 1.0}, 0).splitlines()[4])  # no division by zero

    def test_the_runtime_configuration_receipt_never_fails_the_tick_and_leaks_nothing(self):
        def check(case, receipt, error, shown, hidden):
            out = io.StringIO()
            out.reconfigure = lambda **kwargs: None  # main asks stdout to line-buffer
            with (
                mock.patch.object(tick, "tick", return_value={"a": "ok"}),
                mock.patch("lifeos.platform.runtime_config.shadow", return_value=receipt, side_effect=error),
                mock.patch.dict(tick.os.environ, {"LIFEOS_SETTINGS": "off", "GITHUB_STEP_SUMMARY": ""}),
                redirect_stdout(out),
            ):
                self.assertEqual(tick.main([]), 0)
            self.assertEqual((shown in out.getvalue(), hidden in out.getvalue()), (True, False))

        secret = RuntimeError("synthetic-secret-123")
        failing = ("a failing read is a fixed receipt", None, secret, '"status": "unreadable:RuntimeError"')
        off = ("off prints nothing", {"status": "off"}, None, "", "runtime_config:")
        rows(self, [off, (*failing, str(secret))], check)
