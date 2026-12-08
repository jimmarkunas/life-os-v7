"""(synthetic): one contract for every surface: dispatch takes the claim, a signed progress post updates it, a completion frees it, and the idle window then gives its name back.
The Concord gateway handlers, the orchestrator and the Buzz hook are the real code; only Concord and the Mac are fakes."""

import unittest
from datetime import datetime

from lifeos.edge.concord import gateway as G
from lifeos.platform import ct_stamp
from lifeos.platform import orchestrator as O
from lifeos.platform import window_assertion as W
from tests.edge.concord.test_gateway import FakeConcord, request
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
    def __init__(self, agent, surface, holder):
        self.agent, self.surface, self.holder_id, self.freed = agent, surface, holder, []

    def holder(self, agent, window=None):
        return {"holder": self.holder_id} if agent == self.agent else {"refused": "none_live"}

    def attest(self, credential, pid, start):
        return {
            "agent": self.agent,
            "id": "4242",
            "surface": self.surface,
            "window_start": start,
            "concord": self.holder_id,
        }

    def free_name(self, agent, window):
        self.freed.append((agent, window))
        return {"freed": f"{agent} {window}"}

    def sessions(self):
        return {
            "sessions": [
                {
                    "agent": self.agent,
                    "ticket": "-",
                    "surface": self.surface,
                    "key": "registered",
                    "id": "4242",
                    "started": "-",
                    "screen": "idle",
                    "last_line_at": "Dec 07, 11:00 PM CT",
                }
            ]
        }

    def start(self, *a, **k):
        return {"state": "failed", "reason": "none_live_window"}


class Gateway:
    """The real claim, note and finish handlers over a fake Concord; dispatch and status answer as the gateway does for a message-only delivery."""

    def __init__(self, world, agent):
        self.world, self.agent, self.calls = world, agent, []

    def __call__(self, op, client, args):
        self.calls.append(op)
        if op in ("agent_claim", "agent_note", "agent_finish"):
            return self.world.ask(op, **args)
        if op == "agent_dispatch":
            return {
                "ok": True,
                "data": {"delivered": True, "state": "message_only", "agent": self.agent, "claim": "accepted"},
            }
        if op == "agent_status":
            owner = self.world.owner
            return {
                "ok": True,
                "data": {"agents": [{"id": owner, "claim": "LIFE-987" if owner else ""}] if owner else []},
            }
        return {"ok": True, "data": {}}


class EverySurface(unittest.TestCase):
    def tearDown(self):
        W._HERE.claim = None

    def test_dispatch_claims_a_post_updates_a_completion_frees_and_the_idle_window_frees_its_name(self):
        for index, (agent, surface, holder) in enumerate(SURFACES):
            with self.subTest(agent):
                world, mac = World(owner="", version=0), Mac(agent, surface, holder)
                gate = Gateway(world, agent)
                st = {**state(gate, mac=mac), "clock": lambda: NOW}
                # 1. dispatch is the claim: taken for the window the Mac proves, before delivery
                out = O.run("agent_dispatch", {**ARGS, "agent": agent, "idempotency_key": f"k-{index}"}, st)
                self.assertEqual((out["claim"], out["claim_holder"], out["delivered"]), ("claimed", holder, True))
                self.assertEqual(world.owner, holder)
                self.assertLess(gate.calls.index("agent_claim"), gate.calls.index("agent_dispatch"))
                # 2. while it holds the claim its name is never given back
                self.assertEqual(
                    O.free_idle_names(
                        mac.sessions()["sessions"], {"_client": "mac-claude-code"}, {**st, "free_swept": 0}
                    ),
                    [],
                )
                # 3. a signed progress post for the case updates the claim
                W._HERE.claim = ("mac-claude-code", 4242, "Mon_Dec__7_23:30:00_2026")
                self.assertEqual(O.window_update("progress", "LIFE-987", "step one", "mac-claude-code", st), "noted")
                self.assertEqual([a["kind"] for n, a in world.calls if n == "update_work"], ["progress"])
                # 4. a completion finishes the work and frees the claim
                self.assertEqual(O.window_update("completion", "LIFE-987", "done", "mac-claude-code", st), "released")
                self.assertEqual(world.owner, "")
                # 5. now idle and claim-free: its name is given back
                freed = O.free_idle_names(
                    mac.sessions()["sessions"], {"_client": "mac-claude-code"}, {**st, "free_swept": 0}
                )
                self.assertEqual(freed, [{"agent": agent, "id": "4242"}])
                self.assertEqual(mac.freed, [(agent, "4242")])

    def test_a_window_that_does_not_hold_the_claim_changes_nothing_on_any_surface(self):
        for agent, surface, holder in SURFACES:
            with self.subTest(agent):
                world = World(owner="claude-code:99999999", version=3, liveness="live")
                st = {**state(Gateway(world, agent), mac=Mac(agent, surface, holder)), "clock": lambda: NOW}
                out = O.run("agent_dispatch", {**ARGS, "agent": agent, "idempotency_key": f"x-{agent}"}, st)
                self.assertEqual((out["delivered"], out["answer"]), (False, "refused claim_held_by_other"))
                W._HERE.claim = ("mac-claude-code", 4242, "Mon_Dec__7_23:30:00_2026")
                self.assertEqual(O.window_update("completion", "LIFE-987", "done", "mac-claude-code", st), "not_holder")
                self.assertEqual(world.owner, "claude-code:99999999")
                self.assertEqual([n for n, _ in world.calls], [])


if __name__ == "__main__":
    unittest.main()
