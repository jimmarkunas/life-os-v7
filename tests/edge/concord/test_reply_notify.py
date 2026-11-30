"""(synthetic): reply-notify sends one Concord prompt to an open session, never starts one, honors the kill switch and dedups by event id."""

import os
import tempfile
import unittest

from lifeos.edge.concord import reply_notify as R
from tests.edge.concord.test_gateway import WORKSPACE, FakeConcord


COMMS = {"communications": [{"agentId": "app-cc2", "promptable": True}, {"agentId": "orca-cc1", "promptable": False}]}
WORKSPACE = {**WORKSPACE, **COMMS}


def run(event="evt-1", recipient="app-cc2", switch="/nonexistent/DISABLED", workspace=WORKSPACE, update=None):
    sent = []

    def prompt(args):
        sent.append(args)
        return update(args) if update else {"messageId": "m1", "deliveryStatus": "delivered"}

    FakeConcord.tools = {"inspect_work": lambda a: workspace, "update_work": prompt}
    return R.notify(event, recipient, "app-cc1", switch=switch, popen=FakeConcord), sent


class ReplyNotify(unittest.TestCase):
    def test_open_session_gets_one_prompt_with_receipt(self):
        word, sent = run()
        self.assertEqual(word, "delivered")
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0]["operation"], "prompt")
        self.assertEqual(sent[0]["to_agent_id"], "app-cc2")
        self.assertEqual(sent[0]["idempotency_key"], "buzz-notify:evt-1:app-cc2")
        self.assertIn("Read Buzz event evt-1", sent[0]["content"])

    def test_online_but_not_promptable_is_not_reachable(self):
        word, sent = run(recipient="orca-cc1")
        self.assertEqual((word, sent), ("not_reachable", []))

    def test_read_receipt(self):
        word, _ = run(update=lambda a: {"messageId": "m1", "status": "read"})
        self.assertEqual(word, "read")

    def test_closed_session_is_not_reachable_and_nothing_sent(self):
        word, sent = run(recipient="app-cc1")  # offline in the workspace
        self.assertEqual((word, sent), ("not_reachable", []))
        word, sent = run(recipient="orca-cx1")  # absent
        self.assertEqual((word, sent), ("not_reachable", []))
        self.assertNotIn("start_work", [c[0] for c in FakeConcord.last.calls])

    def test_kill_switch_sends_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            switch = os.path.join(d, "DISABLED")
            open(switch, "w").close()
            word, sent = run(switch=switch)
        self.assertEqual((word, sent), ("disabled", []))

    def test_same_event_twice_uses_one_key(self):
        seen = {}

        def dedup(args):
            first = args["idempotency_key"] not in seen
            seen[args["idempotency_key"]] = True
            return {"messageId": "m1", "deliveryStatus": "delivered", "duplicate": not first}

        _, a = run(update=dedup)
        _, b = run(update=dedup)
        self.assertEqual(a[0]["idempotency_key"], b[0]["idempotency_key"])
        self.assertEqual(len(seen), 1)

    def test_exact_session_id_is_looked_up_and_prompted(self):
        ws = {
            "presence": [{"agentId": "claude-code:1a2b3c4d", "status": "active", "liveness": "live"}],
            "communications": [{"agentId": "claude-code:1a2b3c4d", "promptable": True}],
        }
        word, sent = run(recipient="claude-code:1a2b3c4d", workspace=ws)
        self.assertEqual((word, len(sent)), ("delivered", 1))
        self.assertEqual(sent[0]["to_agent_id"], "claude-code:1a2b3c4d")
        self.assertEqual(sent[0]["idempotency_key"], "buzz-notify:evt-1:claude-code:1a2b3c4d")

    def test_exact_session_id_not_promptable_sends_nothing(self):
        ws = {
            "presence": [{"agentId": "claude-code:1a2b3c4d", "status": "active", "liveness": "live"}],
            "communications": [{"agentId": "claude-code:1a2b3c4d", "promptable": False}],
        }
        self.assertEqual(run(recipient="claude-code:1a2b3c4d", workspace=ws), ("not_reachable", []))
        self.assertEqual(run(recipient="claude-code:zzzz")[0], "bad_request")

    def test_a_window_name_is_accepted_and_an_old_agent_name_is_refused_before_concord_starts(self):
        FakeConcord.last = None
        for old in ("oc", "mc01", "mc02", "codex", "claude"):
            self.assertEqual(run(recipient=old), ("bad_request", []))
        self.assertIsNone(FakeConcord.last)
        for name in ("orca-cc1", "app-cc2", "vsc-cx1", "orca-cx99"):
            self.assertNotEqual(run(recipient=name)[0], "bad_request", name)

    def test_bad_input_and_failure(self):
        self.assertEqual(run(event="bad event!")[0], "bad_request")
        self.assertEqual(run(recipient="nobody")[0], "bad_request")
        self.assertEqual(run(recipient="orca-cc0")[0], "bad_request")
        self.assertEqual(run(recipient="desk-cc1")[0], "bad_request")
        self.assertEqual(run(update=lambda a: "ERROR")[0], "failed")


if __name__ == "__main__":
    unittest.main()
