"""(synthetic): the web Claude Code slot claims and releases for its own session only, and a window's Concord id must be of its own program."""

import hashlib
import unittest

from lifeos.edge.concord import gateway as G
from lifeos.platform import orchestrator as O
from tests.platform.test_orchestrator import state
from tests.platform.test_orchestrator_act import Gate, Mac

SESSION = "-".join(
    ("0a1b2c3d", "4e5f", "4a6b", "8c7d", "9e0f1a2b3c4d")
)  # a made-up session id, built so the public-repo guard sees no id
OTHER = "-".join(("ffffffff", "4e5f", "4a6b", "8c7d", "9e0f1a2b3c4d"))
HOLDER = "claude-code:" + hashlib.sha256(SESSION.encode()).hexdigest()[:8]
OTHER_HOLDER = "claude-code:" + hashlib.sha256(OTHER.encode()).hexdigest()[:8]


class WebGate(Gate):
    """Answers agent_act and agent_status/agent_release from a table of who holds what."""

    def __init__(self, held=None):
        super().__init__()
        self.held = dict(held or {})

    def __call__(self, op, client, args):
        self.calls.append((op, client, args))
        if op == "agent_act":
            self.held[args["ticket"]] = args["holder"]
            return {
                "ok": True,
                "data": {"state": "claimed", "ticket": args["ticket"], "holder": args["holder"], "version": 3},
            }
        if op == "agent_status":
            who = self.held.get(args["ticket"])
            return {"ok": True, "data": {"task": {"holder": who, "version": 3} if who else {}}}
        if op == "agent_release":
            self.held.pop(args["ticket"], None)
            return {"ok": True, "data": {"state": "released", "ticket": args["ticket"]}}
        return {"ok": True, "data": {}}


def web(op, gate, session=SESSION, ticket="LIFE-1232", client="claude-code-web", st=None):
    st = st or state(gate)
    return O.run(op, {"ticket": ticket, "session": session, "_client": client}, st), st


class WebSlot(unittest.TestCase):
    def test_the_web_credential_claims_for_its_own_session_id_and_never_takes_over(self):
        gate = WebGate()
        out, _ = web("agent_web_claim", gate)
        self.assertEqual((out["state"], out["window"], out["holder"]), ("claimed", "web-cc1", HOLDER))
        op, client, frame = gate.calls[-1]
        self.assertEqual((op, client), ("agent_act", "claude-code-web"))
        self.assertEqual(frame["holder"], HOLDER)
        self.assertNotIn("takeover", frame)

    def test_a_second_web_session_is_refused_while_the_first_still_holds_a_claim_and_free_after_it_lets_go(self):
        gate = WebGate()
        _, st = web("agent_web_claim", gate)
        again, _ = web("agent_web_claim", gate, session=OTHER, ticket="LIFE-9", st=st)
        self.assertEqual((again["state"], again["held_by"]), ("web_slot_held", HOLDER))
        self.assertNotIn(
            ("LIFE-9", OTHER_HOLDER),
            [(c[2].get("ticket"), c[2].get("holder")) for c in gate.calls if c[0] == "agent_act"],
        )
        gone, _ = web("agent_web_release", gate, st=st)
        self.assertEqual(gone["state"], "released")
        free, _ = web("agent_web_claim", gate, session=OTHER, ticket="LIFE-9", st=st)
        self.assertEqual(free["state"], "claimed")

    def test_a_claim_the_first_session_no_longer_holds_does_not_block_the_slot(self):
        gate = WebGate()
        _, st = web("agent_web_claim", gate)
        gate.held.clear()  # Concord says nobody holds it any more
        free, _ = web("agent_web_claim", gate, session=OTHER, ticket="LIFE-9", st=st)
        self.assertEqual(free["state"], "claimed")

    def test_release_frees_only_a_claim_that_session_holds(self):
        gate = WebGate({"LIFE-1232": OTHER_HOLDER})
        out, _ = web("agent_web_release", gate)
        self.assertEqual(out["state"], "holder_mismatch")
        self.assertNotIn("agent_release", [c[0] for c in gate.calls])

    def test_only_the_web_credential_may_use_the_web_operations_and_it_may_use_nothing_else(self):
        for client in ("claude", "mac-claude-code", "codex", "oracle-claude-code", "chatgpt"):
            with self.assertRaises(O.OrchestratorError) as seen:
                web("agent_web_claim", WebGate(), client=client)
            self.assertEqual(seen.exception.reason, "client_not_allowed", client)
        for op in ("agent_dispatch", "agent_status", "agent_sessions", "agent_cancel", "agent_rename"):
            with self.assertRaises(O.OrchestratorError) as seen:
                O.run(op, {"_client": "claude-code-web", "agent": "orca-cc1"}, state(WebGate()))
            self.assertEqual(seen.exception.reason, "client_not_allowed", op)

    def test_a_bad_ticket_or_session_is_refused_and_nothing_is_asked_of_concord(self):
        for ticket, session in (("x", SESSION), ("LIFE-1", "short"), ("LIFE-1", SESSION.upper()), ("LIFE-1", "")):
            gate = WebGate()
            with self.assertRaises(O.OrchestratorError):
                web("agent_web_claim", gate, session=session, ticket=ticket)
            self.assertEqual(gate.calls, [])


class GatewayWeb(unittest.TestCase):
    def frame(self, op, **args):
        import json

        return (json.dumps({"op": op, "client": "claude-code-web", "args": args}) + "\n").encode()

    def test_the_web_client_may_only_claim_release_and_read_one_ticket_for_a_claude_code_id(self):
        ok = (
            self.frame("agent_act", ticket="LIFE-1", holder=HOLDER, key="k"),
            self.frame("agent_release", ticket="LIFE-1", holder=HOLDER, expected_version=3, confirmed_gone=True),
            self.frame("agent_status", ticket="LIFE-1"),
        )
        for raw in ok:
            self.assertEqual(G.parse_request(raw)[1], "claude-code-web")
        bad = (
            self.frame("agent_status"),
            self.frame("agent_act", ticket="LIFE-1", holder=HOLDER, key="k", takeover=True),
            self.frame("agent_act", ticket="LIFE-1", holder="codex:0a1b2c3d", key="k"),
            self.frame("agent_act", ticket="LIFE-1", holder="web-cc1", key="k"),
            self.frame("agent_dispatch", agent="orca-cc1", ticket="LIFE-1", text="t", idempotency_key="k"),
            self.frame("agent_claim", ticket="LIFE-1", holder=HOLDER),
            self.frame("agent_messages"),
            self.frame("agent_sweep"),
            self.frame("agent_recover", ticket="LIFE-1", to_agent="orca-cc1", expected_version=2),
        )
        for raw in bad:
            with self.assertRaises(G.Refuse, msg=raw) as seen:
                G.parse_request(raw)
            self.assertEqual(seen.exception.reason, "bad_request")

    def test_the_web_client_is_never_a_takeover_client(self):
        self.assertNotIn("claude-code-web", G.TAKEOVER_CLIENTS)
        self.assertIn("claude-code-web", G.CLIENTS)


class ProgramMatch(unittest.TestCase):
    def test_a_codex_window_holds_a_codex_id_and_a_claude_window_a_claude_code_id(self):
        self.assertTrue(O._kind_matches("vsc-cx1", "codex:a3f40470"))
        self.assertTrue(O._kind_matches("app-cc2", "claude-code:0600a342"))
        for agent, holder in (("vsc-cx1", "claude-code:0600a342"), ("app-cc2", "codex:a3f40470"), ("vsc-cx1", "codex")):
            self.assertFalse(O._kind_matches(agent, holder), (agent, holder))

    def test_a_mismatched_or_generic_holder_is_never_claimed_for(self):
        for holder in ("claude-code:0600a342", "codex"):
            gate = Gate()
            st = state(
                gate,
                mac=Mac(
                    found={"holder": holder}, listed={"sessions": [{"agent": "vsc-cx1", "id": "5", "screen": "idle"}]}
                ),
            )
            out = O._act("vsc-cx1", "LIFE-1", "k", {}, st, "claude", gate)
            self.assertEqual(out, {"state": "unproven_holder_mismatch"})
            self.assertNotIn("agent_act", gate.ops())


if __name__ == "__main__":
    unittest.main()
