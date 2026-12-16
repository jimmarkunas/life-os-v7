"""the followup stage reuses one store connection; tick-level timing is provided by the job runner."""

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
