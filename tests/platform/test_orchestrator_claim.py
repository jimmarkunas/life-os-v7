"""(synthetic): dispatch is the claim. The server takes the Concord claim for the window the Mac proves, before anything is delivered."""

import unittest

from lifeos.platform import orchestrator as O
from tests.platform.test_orchestrator import ARGS, state

HOLDER = "claude-code:0600a342"


class ScriptedGate:
    """A gateway double that answers each operation from its own script and records the order of calls."""

    def __init__(self, claim=None, dispatch=None, claim_reply=None):
        self.calls = []
        self.claim = claim or {"state": "claimed", "ticket": "LIFE-987", "holder": HOLDER}
        self.dispatch = dispatch or {
            "delivered": True,
            "state": "message_only",
            "agent": "orca-cc1",
            "claim": "accepted",
        }
        self.claim_reply = claim_reply

    def __call__(self, op, client, args):
        self.calls.append((op, client, args))
        if op == "agent_claim":
            return self.claim_reply or {"ok": True, "data": self.claim}
        if op == "agent_dispatch":
            return {"ok": True, "data": self.dispatch}
        return {"ok": True, "data": {}}

    def ops(self):
        return [c[0] for c in self.calls]


class Mac:
    def __init__(self, found=None, raises=False):
        self.found, self.raises, self.asked = found or {"holder": HOLDER}, raises, []

    def holder(self, agent, window=None):
        self.asked.append((agent, window))
        if self.raises:
            raise OSError("mac down")
        return self.found

    def start(self, *a, **k):
        return {"state": "failed", "reason": "none_live_window"}

    def sessions(self):
        return {"sessions": []}


class DispatchIsTheClaim(unittest.TestCase):
    def run_dispatch(self, gate, mac, **over):
        st = state(gate, mac=mac)
        return O.run("agent_dispatch", {**ARGS, **over}, st), st

    def test_the_claim_is_taken_for_the_window_the_mac_proves_before_any_delivery(self):
        gate, mac = ScriptedGate(), Mac()
        out, _ = self.run_dispatch(gate, mac)
        self.assertEqual(gate.ops()[:2], ["agent_claim", "agent_dispatch"])
        self.assertEqual(gate.calls[0][2], {"ticket": "LIFE-987", "holder": HOLDER})
        self.assertEqual(gate.calls[1][2]["holder"], HOLDER)
        self.assertEqual((out["claim"], out["claim_holder"], out["delivered"]), ("claimed", HOLDER, True))
        self.assertEqual(mac.asked, [("orca-cc1", None)])

    def test_another_live_holder_refuses_the_dispatch_names_it_and_delivers_nothing(self):
        gate = ScriptedGate(claim={"state": "held_by_other", "ticket": "LIFE-987", "holder": "codex:66bdc69d"})
        out, _ = self.run_dispatch(gate, Mac())
        self.assertEqual(gate.ops(), ["agent_claim"])
        self.assertEqual((out["delivered"], out["answer"]), (False, "refused claim_held_by_other"))
        self.assertEqual(out["held_by"], "codex:66bdc69d")

    def test_every_other_claim_word_refuses_and_a_claim_that_cannot_be_asked_fails_closed(self):
        for word in ("not_permitted", "claim_unconfirmed", "ownerless", "version_changed", "pending_handoff"):
            gate = ScriptedGate(claim={"state": word})
            out, _ = self.run_dispatch(gate, Mac(), idempotency_key=f"k-{word}")
            self.assertEqual(gate.ops(), ["agent_claim"], word)
            self.assertEqual(out["answer"], "refused " + (word if word.startswith("claim_") else f"claim_{word}"), word)
        down = ScriptedGate(claim_reply={"ok": False, "reason": "concord_timeout"})
        out, _ = self.run_dispatch(down, Mac(), idempotency_key="k-down")
        self.assertEqual(down.ops(), ["agent_claim"])
        self.assertEqual(out["answer"], "refused claim_unavailable")

    def test_a_repeat_with_the_same_key_is_a_no_op(self):
        gate = ScriptedGate()
        st = state(gate, mac=Mac())
        O.run("agent_dispatch", ARGS, st)
        again = O.run("agent_dispatch", ARGS, st)
        self.assertEqual(gate.ops().count("agent_claim"), 1)
        self.assertTrue(again["repeat"])

    def test_a_window_the_mac_cannot_prove_takes_the_earlier_route_and_never_invents_a_claim(self):
        for mac in (
            Mac(found={"refused": "no_identity"}),
            Mac(found={"refused": "ambiguous_window"}),
            Mac(raises=True),
        ):
            gate = ScriptedGate(
                dispatch={"delivered": True, "state": "message_only", "agent": "orca-cc1", "claim": "unclaimed"}
            )
            out, _ = self.run_dispatch(gate, mac, idempotency_key=f"k-{id(mac)}")
            self.assertEqual(gate.ops(), ["agent_dispatch"])
            self.assertNotIn("claim", out)

    def test_a_program_starts_a_new_window_without_any_claim_and_a_dry_run_never_claims(self):
        gate = ScriptedGate()
        self.run_dispatch(gate, Mac(), agent="claude", idempotency_key="k-prog")
        self.assertNotIn("agent_claim", gate.ops())
        gate = ScriptedGate()
        st = state(gate, mac=Mac(), ticket={"status": "Agent Go", "labels": ["needs-dry-run"]})
        O.run("agent_dispatch", {**ARGS, "mode": "dry_run", "idempotency_key": "k-dry"}, st)
        self.assertNotIn("agent_claim", gate.ops())

    def test_the_window_id_the_caller_names_is_passed_to_the_mac_not_trusted(self):
        gate, mac = ScriptedGate(), Mac()
        self.run_dispatch(gate, mac, window="12345", idempotency_key="k-win")
        self.assertEqual(mac.asked, [("orca-cc1", "12345")])


if __name__ == "__main__":
    unittest.main()
