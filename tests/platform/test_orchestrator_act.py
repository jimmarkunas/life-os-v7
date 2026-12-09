"""(synthetic): the orchestrator asks the gateway to claim for the ONE window the Mac proves in the same dispatch, and a takeover is the chats' alone."""

import unittest

from lifeos.platform import orchestrator as O
from tests.platform.test_orchestrator import ARGS, state

HOLDER = "claude-code:0600a342"
OLD = "codex:66bdc69d"
LIVE = {"sessions": [{"agent": "orca-cc1", "id": "4242", "screen": "idle", "key": "k", "ticket": "-"}]}


class Gate:
    def __init__(self, claim=None, act=None, act_reply=None):
        self.calls = []
        self.claim = claim or {"state": "free", "ticket": "LIFE-987"}
        self.act = act or {"state": "claimed", "ticket": "LIFE-987", "holder": HOLDER, "version": 6}
        self.act_reply = act_reply

    def __call__(self, op, client, args):
        self.calls.append((op, client, args))
        if op == "agent_claim":
            return {"ok": True, "data": self.claim}
        if op == "agent_act":
            return self.act_reply or {"ok": True, "data": self.act}
        if op == "agent_dispatch":
            return {"ok": True, "data": {"delivered": True, "state": "message_only", "agent": "orca-cc1"}}
        return {"ok": True, "data": {}}

    def ops(self):
        return [c[0] for c in self.calls]


class Mac:
    def __init__(self, found=None, listed=None):
        self.found = found or {"holder": HOLDER}
        self.listed = LIVE if listed is None else listed

    def holder(self, agent, window=None):
        return self.found

    def sessions(self):
        return self.listed

    def start(self, *a, **k):
        return {"state": "failed", "reason": "none_live_window"}


def go(gate, mac, **over):
    notes = []
    st = state(gate, mac=mac, notes=notes)
    return O.run("agent_dispatch", {**ARGS, **over}, st), notes


class Claim(unittest.TestCase):
    def test_after_a_delivery_the_proven_window_is_claimed_for_and_the_answer_says_so(self):
        gate = Gate()
        out, _ = go(gate, Mac())
        self.assertEqual(gate.ops(), ["agent_claim", "agent_dispatch", "agent_act"])
        self.assertEqual(gate.calls[2][2], {"ticket": "LIFE-987", "holder": HOLDER, "key": "idem-1"})
        self.assertEqual((out["claim"], out["claim_holder"], out["delivered"]), ("claimed", HOLDER, True))

    def test_a_missing_partial_or_errored_list_or_no_live_row_or_no_proven_id_claims_nothing(self):
        for mac in (
            Mac(listed={"error": "ssh_failed"}),
            Mac(listed={"sessions": LIVE["sessions"], "partial": True}),
            Mac(listed={"sessions": []}),
            Mac(listed={"sessions": [{"agent": "orca-cc2", "id": "1", "screen": "idle"}]}),
            Mac(listed={"sessions": [{"agent": "orca-cc1", "id": "1", "screen": "unreadable"}]}),
            Mac(found={"refused": "none_live"}),
        ):
            gate = Gate()
            out, _ = go(gate, mac)
            self.assertNotIn("agent_act", gate.ops())
            self.assertNotIn("claim", out)
            self.assertTrue(out["delivered"])

    def test_a_disabled_grant_or_a_refusal_leaves_the_window_to_claim_for_itself(self):
        for reply in (
            {"ok": False, "reason": "act_as_disabled"},
            {"ok": True, "data": {"state": "not_permitted"}},
            {"ok": False, "reason": "gateway_failed"},
        ):
            out, _ = go(Gate(act_reply=reply), Mac())
            self.assertNotIn("claim", out)
            self.assertTrue(out["delivered"])

    def test_a_delivery_through_the_live_session_path_still_claims_and_a_refusal_is_said(self):
        class Offline(Gate):
            def __call__(self, op, client, args):
                if op == "agent_dispatch":
                    self.calls.append((op, client, args))
                    return {
                        "ok": True,
                        "data": {"delivered": False, "state": "not_delivered", "reason": "agent_offline"},
                    }
                return super().__call__(op, client, args)

        class Live(Mac):
            def start(self, *a, **k):
                return {
                    "state": "delivered",
                    "surface": "claude-app",
                    "id": "4242",
                    "via": "socket",
                    "confirmed": False,
                }

        gate = Offline()
        out, _ = go(gate, Live())
        self.assertEqual((out["claim"], out["claim_holder"]), ("claimed", HOLDER))
        out, _ = go(Offline(), Live(listed={"sessions": LIVE["sessions"], "partial": True}))
        self.assertNotIn("claim", out)
        self.assertEqual(out["claim_not_taken"], "unproven_list_partial")

    def test_a_window_that_already_holds_the_ticket_gets_no_second_claim(self):
        gate = Gate(claim={"state": "already_held", "ticket": "LIFE-987", "holder": HOLDER})
        out, _ = go(gate, Mac())
        self.assertNotIn("agent_act", gate.ops())
        self.assertEqual(out["claim_holder"], HOLDER)


class Takeover(unittest.TestCase):
    TAKEN = {
        "state": "taken_over",
        "ticket": "LIFE-987",
        "holder": HOLDER,
        "version": 9,
        "from": OLD,
        "from_version": 7,
        "stop_sent": True,
    }

    def test_a_chat_takes_the_claim_first_then_delivers_and_the_ticket_line_records_it(self):
        gate = Gate(claim={"state": "held_by_other", "ticket": "LIFE-987", "holder": OLD}, act=self.TAKEN)
        out, notes = go(gate, Mac(), takeover="true")
        self.assertEqual(gate.ops(), ["agent_claim", "agent_act", "agent_dispatch"])
        self.assertTrue(gate.calls[1][2]["takeover"])
        self.assertEqual((out["claim"], out["claim_holder"], out["delivered"]), ("taken_over", HOLDER, True))
        self.assertEqual(
            (out["takeover"]["from"], out["takeover"]["from_version"], out["takeover"]["stop_sent"]), (OLD, 7, True)
        )
        self.assertEqual(len(notes), 1)
        for part in ("Owner-directed takeover", "CT", OLD, "version 7", HOLDER, "idem-1"):
            self.assertIn(part, notes[0][1])

    def test_codex_may_ask_like_the_chats_and_it_is_recorded_as_a_takeover(self):
        gate = Gate(claim={"state": "held_by_other", "ticket": "LIFE-987", "holder": OLD}, act=self.TAKEN)
        out, notes = go(gate, Mac(), takeover="true", _client="codex")
        self.assertEqual(gate.ops(), ["agent_claim", "agent_act", "agent_dispatch"])
        self.assertEqual((out["claim"], out["claim_holder"]), ("taken_over", HOLDER))
        self.assertIn("Owner-directed takeover", notes[0][1])

    def test_a_claude_code_credential_may_not_ask_and_nothing_is_called(self):
        for caller in ("mac-claude-code", "oracle-claude-code"):
            gate = Gate(claim={"state": "held_by_other", "holder": OLD})
            with self.assertRaises(O.OrchestratorError) as raised:
                go(gate, Mac(), takeover="true", _client=caller)
            self.assertEqual(raised.exception.reason, "takeover_not_allowed")
            self.assertEqual(gate.calls, [])

    def test_a_program_or_a_bad_value_is_invalid(self):
        for over in ({"agent": "claude"}, {"takeover": "yes"}):
            with self.assertRaises(O.OrchestratorError) as raised:
                go(Gate(), Mac(), **{"takeover": "true", **over})
            self.assertEqual(raised.exception.reason, "invalid_argument")

    def test_an_unproven_window_or_a_refused_takeover_delivers_nothing(self):
        held = {"state": "held_by_other", "ticket": "LIFE-987", "holder": OLD}
        gate = Gate(claim=held)
        out, _ = go(gate, Mac(found={"refused": "none_live"}), takeover="true")
        self.assertEqual((out["delivered"], out["answer"]), (False, "refused claim_unproven"))
        self.assertEqual(gate.ops(), [])
        for reply in ({"ok": True, "data": {"state": "not_permitted"}}, {"ok": False, "reason": "act_as_disabled"}):
            gate = Gate(claim=held, act_reply=reply)
            out, _ = go(gate, Mac(), takeover="true", idempotency_key="idem-2")
            self.assertEqual(out["delivered"], False)
            self.assertTrue(out["answer"].startswith("refused claim_takeover_"))
            self.assertNotIn("agent_dispatch", gate.ops())

    def _stop_mac(self, started, old_row=True, state="delivered"):
        rows = [{"agent": "orca-cc1", "id": "4242", "screen": "idle", "ticket": "-", "surface": "orca"}]
        if old_row:
            rows.append(
                {"agent": "app-cc1", "id": "98493", "screen": "idle", "ticket": "LIFE-987", "surface": "claude-app"}
            )

        class StopMac(Mac):
            def holder(self, agent, window=None):
                return {"holder": OLD if agent == "app-cc1" else HOLDER}

            def start(self, *a, **k):
                started.append(a)
                return {"state": state, "surface": "claude-app", "id": "98493", "via": "socket", "confirmed": True}

        return StopMac(listed={"sessions": rows})

    def test_a_takeover_also_puts_a_stop_line_into_the_old_holders_live_window(self):
        started = []
        gate = Gate(claim={"state": "held_by_other", "ticket": "LIFE-987", "holder": OLD}, act=self.TAKEN)
        out, _ = go(gate, self._stop_mac(started), takeover="true")
        self.assertTrue(out["takeover"]["stop_delivered"])
        stop = [a for a in started if a[0] == "app-cc1"]
        self.assertEqual(len(stop), 1)
        self.assertEqual(
            (stop[0][1], stop[0][2], stop[0][4], stop[0][5]), ("LIFE-987", "idem-1-stop", "claude-app", "98493")
        )
        self.assertTrue(stop[0][3].startswith("STOP: LIFE-987 was taken over by orca-cc1 on Jim's order"))

    def test_no_live_old_window_or_a_refusal_says_stop_delivered_false_and_keeps_the_takeover(self):
        for mac in (
            self._stop_mac([], old_row=False),
            self._stop_mac([], state="refused"),
        ):
            gate = Gate(claim={"state": "held_by_other", "ticket": "LIFE-987", "holder": OLD}, act=self.TAKEN)
            out, _ = go(gate, mac, takeover="true")
            self.assertIs(out["takeover"]["stop_delivered"], False)
            self.assertEqual((out["claim"], out["takeover"]["stop_sent"]), ("taken_over", True))

    def test_a_takeover_with_no_proof_from_a_partial_list_changes_nothing(self):
        gate = Gate(claim={"state": "held_by_other", "ticket": "LIFE-987", "holder": OLD})
        out, _ = go(gate, Mac(listed={"sessions": LIVE["sessions"], "partial": True}), takeover="true")
        self.assertEqual(out["answer"], "refused claim_takeover_unproven_list_partial")
        self.assertEqual(gate.ops(), ["agent_claim"])


if __name__ == "__main__":
    unittest.main()
