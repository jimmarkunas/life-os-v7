"""Followup publishes its own payload and never writes into the Agent Inbox."""

import unittest
from unittest import mock

from lifeos.inbox import agent_inbox, agent_inbox_stage
from tests.inbox.test_followup_stage import Rig


class FollowupInboxDisabled(unittest.TestCase):
    def test_live_followup_run_publishes_without_inbox_writes_or_tile_refresh(self):
        rig = Rig()
        with (
            mock.patch.object(agent_inbox, "send") as send,
            mock.patch.object(agent_inbox_stage, "refresh") as refresh,
        ):
            counts = rig.run()
        send.assert_not_called()
        refresh.assert_not_called()
        self.assertEqual((counts["published"], len(rig.published)), (1, 1))


if __name__ == "__main__":
    unittest.main()
