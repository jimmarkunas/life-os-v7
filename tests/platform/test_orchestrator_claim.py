"""(synthetic): a dispatch to a named window is refused when another live window holds the ticket, and otherwise goes the earlier way; the server never invents a claim."""

import unittest

from lifeos.platform import orchestrator as O
from tests.platform.test_orchestrator import ARGS, state

HOLDER = "claude-code:0600a342"


class ScriptedGate:
    def __init__(self, claim=None, dispatch=None, claim_reply=None):
        self.calls = []
        self.claim = claim or {"state": "free", "ticket": "LIFE-987"}
        self.dispatch = dispatch or {
            "delivered": True,
            "state": "message_only",
            "agent": "orca-cc1",
            "claim": "unclaimed",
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


class DispatchChecksTheHolder(unittest.TestCase):
    def run_dispatch(self, gate, mac, **over):
        st = state(gate, mac=mac)
        return O.run("agent_dispatch", {**ARGS, **over}, st), st

    def test_a_free_ticket_is_asked_about_first_and_then_goes_the_earlier_way_with_no_claim_invented(self):
        gate, mac = ScriptedGate(), Mac()
        out, _ = self.run_dispatch(gate, mac)
        self.assertEqual(gate.ops()[:2], ["agent_claim", "agent_dispatch"])
        self.assertEqual(gate.calls[0][2], {"ticket": "LIFE-987", "holder": HOLDER})
        self.assertNotIn("holder", gate.calls[1][2])
        self.assertNotIn("claim", out)
        self.assertEqual(
            mac.asked, [("orca-cc1", None)] * 2
        )  # once for the check, once more for the act-as proof of the same dispatch

    def test_another_live_holder_refuses_the_dispatch_names_it_and_delivers_nothing(self):
        gate = ScriptedGate(claim={"state": "held_by_other", "ticket": "LIFE-987", "holder": "codex:66bdc69d"})
        out, _ = self.run_dispatch(gate, Mac())
        self.assertEqual(gate.ops(), ["agent_claim"])
        self.assertEqual((out["delivered"], out["answer"]), (False, "refused claim_held_by_other"))
        self.assertEqual(out["held_by"], "codex:66bdc69d")

    def test_a_window_that_already_holds_the_ticket_is_dispatched_to_and_named_as_holder(self):
        gate = ScriptedGate(claim={"state": "already_held", "ticket": "LIFE-987", "holder": HOLDER})
        out, _ = self.run_dispatch(gate, Mac())
        self.assertEqual(gate.calls[1][2]["holder"], HOLDER)
        self.assertEqual((out["claim_holder"], out["delivered"]), (HOLDER, True))

    def test_every_other_answer_or_an_unreachable_store_goes_the_earlier_way(self):
        for index, word in enumerate(
            ("recoverable", "free", "not_permitted", "claim_unconfirmed", "ownerless", "weird")
        ):
            gate = ScriptedGate(claim={"state": word})
            out, _ = self.run_dispatch(gate, Mac(), idempotency_key=f"k-{index}")
            self.assertEqual(gate.ops(), ["agent_claim", "agent_dispatch"], word)
            self.assertTrue(out["delivered"], word)
        down = ScriptedGate(claim_reply={"ok": False, "reason": "concord_timeout"})
        out, _ = self.run_dispatch(down, Mac(), idempotency_key="k-down")
        self.assertEqual(down.ops(), ["agent_claim", "agent_dispatch"])
        self.assertTrue(out["delivered"])

    def test_a_repeat_with_the_same_key_is_a_no_op(self):
        gate = ScriptedGate()
        st = state(gate, mac=Mac())
        O.run("agent_dispatch", ARGS, st)
        again = O.run("agent_dispatch", ARGS, st)
        self.assertEqual(gate.ops().count("agent_claim"), 1)
        self.assertTrue(again["repeat"])

    def test_a_window_the_mac_cannot_prove_is_never_asked_about(self):
        for index, mac in enumerate(
            (Mac(found={"refused": "no_identity"}), Mac(found={"refused": "ambiguous_window"}), Mac(raises=True))
        ):
            gate = ScriptedGate()
            out, _ = self.run_dispatch(gate, mac, idempotency_key=f"u-{index}")
            self.assertEqual(gate.ops(), ["agent_dispatch"])
            self.assertNotIn("claim_holder", out)

    def test_a_program_starts_a_new_window_without_any_question_and_a_dry_run_never_asks(self):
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
        self.assertEqual(mac.asked, [("orca-cc1", "12345")] * 2)


if __name__ == "__main__":
    unittest.main()
