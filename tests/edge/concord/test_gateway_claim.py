"""(synthetic): the gateway says who holds a ticket before it goes to a window, and never writes: Concord records every gateway call under the gateway's own identity."""

import unittest

from lifeos.edge.concord import gateway as G
from tests.edge.concord.test_gateway import WORKSPACE, FakeConcord, request

HOLDER = "claude-code:0600a342"


class World:
    """A tiny Concord: one task and the calls made on it."""

    def __init__(self, owner="", version=3, liveness="archived", human="Jim"):
        self.owner, self.version, self.liveness, self.human = owner, version, liveness, human
        self.calls = []

    def inspect(self, a):
        if a.get("task_id"):
            if not self.owner and not self.version:
                return "ERROR"
            task = {"taskId": a["task_id"], "owner": self.human, "version": self.version}
            if self.owner:
                task["agentId"] = self.owner
            return {"task": task, "owner_liveness": self.liveness, "pending_handoff": None}
        return WORKSPACE

    def record(self, name):
        def call(a):
            self.calls.append((name, a))
            return {"ok": True}

        return call

    def ask(self, op, **args):
        FakeConcord.tools = {
            "inspect_work": self.inspect,
            **{n: self.record(n) for n in ("start_work", "transfer_work", "update_work", "finish_work")},
        }
        return G.answer(request(op, **args), popen=FakeConcord)


class Claim(unittest.TestCase):
    def test_a_free_ticket_is_said_free_and_nothing_is_written(self):
        world = World(owner="", version=0)
        reply = world.ask("agent_claim", ticket="LIFE-1232", holder=HOLDER)
        self.assertEqual(reply["data"], {"state": "free", "ticket": "LIFE-1232"})
        self.assertEqual(world.calls, [])

    def test_a_ticket_the_window_holds_is_said_already_held(self):
        world = World(owner=HOLDER, version=4)
        reply = world.ask("agent_claim", ticket="LIFE-1232", holder=HOLDER)
        self.assertEqual((reply["data"]["state"], reply["data"]["version"]), ("already_held", 4))
        self.assertEqual(world.calls, [])

    def test_a_live_idle_or_away_holder_is_named_and_changes_nothing(self):
        for liveness in ("live", "idle", "active", "away"):
            world = World(owner="codex:66bdc69d", version=12, liveness=liveness)
            reply = world.ask("agent_claim", ticket="LIFE-1184", holder=HOLDER)
            self.assertEqual(reply["data"]["state"], "held_by_other", liveness)
            self.assertEqual(reply["data"]["holder"], "codex:66bdc69d")
            self.assertEqual(world.calls, [], liveness)

    def test_an_archived_holder_is_recoverable_and_still_nothing_is_written(self):
        world = World(owner="codex:66bdc69d", version=12, liveness="archived")
        reply = world.ask("agent_claim", ticket="LIFE-1184", holder=HOLDER)
        self.assertEqual((reply["data"]["state"], reply["data"]["version"]), ("recoverable", 12))
        self.assertEqual(world.calls, [])

    def test_generic_or_malformed_holders_and_tickets_are_refused_before_concord(self):
        for holder in ("codex", "claude-code", "claude", "orchestrator", "me", "app-cc0", "codex:XYZ"):
            reply = G.answer(request("agent_claim", ticket="LIFE-1", holder=holder), popen=FakeConcord)
            self.assertEqual(reply["reason"], "bad_request", holder)
        for ticket in ("1232", "LIFE-", "life-1232", "LIFE-1232 "):
            reply = G.answer(request("agent_claim", ticket=ticket, holder=HOLDER), popen=FakeConcord)
            self.assertEqual(reply["reason"], "bad_request", ticket)

    def test_the_note_and_finish_operations_are_gone(self):
        for op in ("agent_note", "agent_finish"):
            reply = G.answer(request(op, ticket="LIFE-1", holder=HOLDER), popen=FakeConcord)
            self.assertFalse(reply["ok"], op)


if __name__ == "__main__":
    unittest.main()
