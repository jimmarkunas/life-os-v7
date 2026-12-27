"""The Jobs tick: one process runs the stages in order, each inside its budget; a stuck stage is stopped or abandoned
and named, never waited on; the summary and the runtime-configuration receipt are counts only. Nothing waits for real:
the alarm is raised by the stage it stops, and the abandon grace is zero.
"""

import io
import json
import threading
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

from lifeos.jobs import tick
from lifeos.jobs.tick import Step
from tests.lean import example, rows


def quiet(plan, stages, **kwargs):
    out, timings = io.StringIO(), {}
    with redirect_stdout(out), redirect_stderr(io.StringIO()):
        result = tick.tick(False, plan=plan, stages=stages, timings=timings, **kwargs)
    return result, out.getvalue(), timings


class Tick(unittest.TestCase):
    def ran(self, steps, budget=2100, quick=False, caps=None, parallel=4):
        """One tick over `steps` [name, budget, options, what its stage does]: each outcome, the --limit each stage got,
        the alarms set. A stage takes the seconds it is told, `meet`s another at work, looks for one in vain when
        `alone`, or stays `busy` until it is stopped."""
        clock, given, armed, both = [0.0], [], [], threading.Barrier(2)

        def stage(name, does):
            def work(limit, live):
                while does == "busy":
                    time.sleep(0.001)
                given.append([name, limit])
                if does in ("meet", "alone"):
                    try:
                        both.wait(5 if does == "meet" else 0.1)
                    except threading.BrokenBarrierError:
                        return 1
                clock[0] += does if isinstance(does, (int, float)) else 0
                return does if isinstance(does, dict) else 0

            return work

        plan = tuple(Step(name, seconds, **{k: v for k, v in kw.items()}) for name, seconds, kw, _ in steps)
        stages, together = {name: stage(name, does) for name, _, _, does in steps}, {"caps": caps, "parallel": parallel}
        with mock.patch.object(tick, "EARLY_START_DELAY", 0), mock.patch.object(tick.signal, "alarm", armed.append):
            more = {"clock": lambda: clock[0], "budget": budget, "quick": quick}
            result, _, _ = quiet(plan, stages, concurrency=None if caps is None else together, **more)
        return [result, sorted(given), [seconds for seconds in armed if seconds]]

    def ended(self, outcome, bulk=(), not_due=()):
        """The exit code of a run whose stages end as `outcome`, and the line it prints for them."""
        out, full = io.StringIO(), tuple(Step(name, 1, bulk=name in bulk) for name in [*outcome, *not_due])
        out.reconfigure = lambda **kwargs: None
        with (
            mock.patch.object(tick, "tick", return_value=dict(outcome)),
            mock.patch.object(tick, "planned", lambda: full),
            mock.patch(
                "lifeos.platform.gate.due.split_plan", lambda plan: (plan, [(Step(n, 1), "x") for n in not_due])
            ),
            mock.patch("lifeos.platform.runtime_config.shadow", return_value={"status": "off"}),
            mock.patch.dict(tick.os.environ, {"LIFEOS_SETTINGS": "off", "GITHUB_STEP_SUMMARY": ""}),
            redirect_stdout(out),
        ):
            code = tick.main([])
        return [code, next(line for line in out.getvalue().splitlines() if line.startswith("tick: {"))]

    def set_by(self, environ, given=True):
        """The caps, the parallel count and the last planned stages under these settings."""
        with mock.patch.dict(tick.os.environ, {} if given else environ):
            environ = environ if given else None
            return [tick.concurrency_from_env(environ), [step.name for step in tick.planned(environ)][-6:]]

    def test_each_stage_gets_its_time_its_limit_and_its_turn(self):
        def case(name, helper, args, want):
            self.assertEqual(json.loads(json.dumps(getattr(self, helper)(*args))), want)

        rows(self, example("store_cases", "tick"), case)

    def test_the_summary_shows_each_stage_with_its_share_and_no_share_of_nothing(self):
        for total, share in ((120.0, "25%"), (0, "-")):
            table = tick.summary_table({"a": "ok"}, {"a": 30.0}, total)
            self.assertIn(f"| a | ok | 30.0 | {share} |", table)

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
