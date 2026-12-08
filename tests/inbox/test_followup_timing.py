"""the followup stage reuses one store connection for the whole run and prints where its time went."""

import unittest
from contextlib import contextmanager
from unittest import mock

from lifeos.inbox import followup_stage as S
from lifeos.inbox.followup_wiring import SharedConnection
from tests.inbox.test_followup_stage import Rig


class Opener:
    def __init__(self):
        self.opened, self.closed = 0, 0

    @contextmanager
    def __call__(self):
        self.opened += 1
        try:
            yield f"connection-{self.opened}"
        finally:
            self.closed += 1


class OneConnection(unittest.TestCase):
    def test_every_use_gets_the_first_connection_until_close_and_nothing_opens_before_the_first_use(self):
        opener = Opener()
        shared = SharedConnection(opener)
        self.assertEqual(opener.opened, 0)
        seen = []
        for _ in range(40):
            with shared.connect() as connection:
                seen.append(connection)
        self.assertEqual((set(seen), opener.opened, opener.closed), ({"connection-1"}, 1, 0))
        shared.close()
        self.assertEqual(opener.closed, 1)
        with shared.connect() as connection:
            self.assertEqual(connection, "connection-2")
        shared.close()
        self.assertEqual(opener.closed, 2)

    def test_a_close_with_nothing_opened_does_nothing(self):
        opener = Opener()
        SharedConnection(opener).close()
        self.assertEqual((opener.opened, opener.closed), (0, 0))

    def test_the_run_closes_the_connection_even_when_it_fails(self):
        rig = Rig()
        closed = []
        rig.wiring = S.Wiring(**{**rig.wiring.__dict__, "close": lambda: closed.append(1)})
        rig.run()
        self.assertEqual(closed, [1])
        with mock.patch.object(S, "_run", side_effect=RuntimeError("boom")), self.assertRaises(RuntimeError):
            S.run(10, True, rig.wiring)
        self.assertEqual(closed, [1, 1])


class TimingLine(unittest.TestCase):
    def test_parts_are_listed_slowest_first_with_their_calls_and_the_rest_is_other(self):
        ticks = iter([0.0, 2.0, 10.0, 10.5, 11.0, 13.0])
        timer = S.Timer(clock=lambda: next(ticks))
        timer.wrap("audit", lambda: None)()
        timer.wrap("store_threads", lambda: None)()
        timer.wrap("store_threads", lambda: None)()
        self.assertEqual(timer.line(5.0), "followup-timing total=5.0 store_threads=2.5/2 audit=2.0/1 other=0.5")

    def test_a_failing_call_is_still_timed_and_its_error_still_raised(self):
        ticks = iter([0.0, 3.0])
        timer = S.Timer(clock=lambda: next(ticks))

        def broken():
            raise ValueError("x")

        with self.assertRaises(ValueError):
            timer.wrap("read_gmail", broken)()
        self.assertEqual(timer.spent, {"read_gmail": (3.0, 1)})

    def test_a_run_prints_one_timing_line_naming_reads_store_calls_and_audit(self):
        rig = Rig()
        with mock.patch("builtins.print") as said:
            rig.run()
        lines = [c.args[0] for c in said.call_args_list if str(c.args[0]).startswith("followup-timing ")]
        self.assertEqual(len(lines), 1)
        for part in (
            "read_gmail=",
            "read_jira=",
            "store_cursor_for=",
            "store_threads=",
            "store_accept=",
            "audit=",
            "sink=",
        ):
            self.assertIn(part, lines[0])
