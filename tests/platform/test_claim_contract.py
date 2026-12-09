"""(synthetic): one contract for every surface: a dispatch never lands on a ticket another live window holds, and an idle claim-free window gives its name back.
The Concord gateway handler, the orchestrator and the name sweep are the real code; only Concord and the Mac are fakes."""

import unittest
from datetime import datetime

from lifeos.platform import ct_stamp
from lifeos.platform import orchestrator as O
from tests.edge.concord.test_gateway_claim import World
from tests.platform.test_orchestrator import ARGS, state

NOW = datetime(2026, 12, 8, 1, 0, tzinfo=ct_stamp.CENTRAL)
SURFACES = (
    ("orca-cc1", "orca", "claude-code:aaaa0001"),
    ("orca-cx1", "orca", "codex:bbbb0002"),
    ("vsc-cc1", "vscode", "claude-code:cccc0003"),
    ("vsc-cx1", "vscode", "codex:dddd0004"),
    ("app-cc1", "claude-app", "claude-code:eeee0005"),
)


class Mac:
    def __init__(self, agent, holder):
        self.agent, self.holder_id, self.freed = agent, holder, []

    def holder(self, agent, window=None):
        return {"holder": self.holder_id} if agent == self.agent else {"refused": "none_live"}

    def free_name(self, agent, window):
        self.freed.append((agent, window))
        return {"freed": f"{agent} {window}"}

    def sessions(self):
        return {"sessions": []}

    def start(self, *a, **k):
        return {"state": "failed", "reason": "none_live_window"}


class Gateway:
    """The real claim check over a fake Concord; dispatch and status answer as the gateway does."""

    def __init__(self, world, agent, claims=None):
        self.world, self.agent, self.calls, self.claims = world, agent, [], claims or []

    def __call__(self, op, client, args):
        self.calls.append(op)
        if op == "agent_claim":
            return self.world.ask(op, **args)
        if op == "agent_dispatch":
            return {
                "ok": True,
                "data": {"delivered": True, "state": "message_only", "agent": self.agent, "claim": "unclaimed"},
            }
        if op == "agent_status":
            return {"ok": True, "data": {"agents": self.claims}}
        return {"ok": True, "data": {}}


def idle(agent):
    return {
        "agent": agent,
        "ticket": "-",
        "surface": "x",
        "key": "registered",
        "id": "4242",
        "started": "-",
        "screen": "idle",
        "last_line_at": "Dec 07, 11:00 PM CT",
    }


class EverySurface(unittest.TestCase):
    def test_a_ticket_another_window_holds_is_never_dispatched_to_and_a_free_one_goes_through(self):
        for index, (agent, _surface, holder) in enumerate(SURFACES):
            with self.subTest(agent):
                held = World(owner="claude-code:99999999", version=3, liveness="live")
                gate = Gateway(held, agent)
                st = state(gate, mac=Mac(agent, holder))
                out = O.run("agent_dispatch", {**ARGS, "agent": agent, "idempotency_key": f"h-{index}"}, st)
                self.assertEqual((out["delivered"], out["answer"]), (False, "refused claim_held_by_other"))
                self.assertEqual(gate.calls, ["agent_claim"])
                free = World(owner="", version=0)
                gate = Gateway(free, agent)
                st = state(gate, mac=Mac(agent, holder))
                out = O.run("agent_dispatch", {**ARGS, "agent": agent, "idempotency_key": f"f-{index}"}, st)
                self.assertTrue(out["delivered"])
                self.assertEqual(gate.calls, ["agent_claim", "agent_dispatch"])
                self.assertEqual(free.calls, [])  # nothing is written to Concord on a window's behalf

    def test_an_idle_claim_free_window_gives_its_name_back_and_a_claim_holder_keeps_it(self):
        for agent, _surface, holder in SURFACES:
            with self.subTest(agent):
                mac = Mac(agent, holder)
                gate = Gateway(World(), agent, [{"id": holder, "claim": ""}])
                st = {**state(gate, mac=mac), "clock": lambda: NOW}
                freed = O.free_idle_names([idle(agent)], {"_client": "mac-claude-code"}, st)
                if O.FIXED_NAME.fullmatch(agent):  # a fixed named window keeps its name through the idle sweep
                    self.assertEqual((freed, mac.freed), ([], []))
                    continue
                self.assertEqual((freed, mac.freed), ([{"agent": agent, "id": "4242"}], [(agent, "4242")]))
                keeps = Mac(agent, holder)
                gate = Gateway(World(), agent, [{"id": holder, "claim": "LIFE-9"}])
                st = {**state(gate, mac=keeps), "clock": lambda: NOW}
                self.assertEqual(O.free_idle_names([idle(agent)], {"_client": "mac-claude-code"}, st), [])
                self.assertEqual(keeps.freed, [])


if __name__ == "__main__":
    unittest.main()
