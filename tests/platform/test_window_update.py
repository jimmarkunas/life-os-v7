"""(synthetic): a signed progress, blocker or completion post is also the proved window's update on the claim it holds."""

import unittest

from lifeos.platform import orchestrator as O
from lifeos.platform import window_assertion as W

HOLDER = "claude-code:0600a342"
CRED = "mac-claude-code"


class Mac:
    def __init__(self, concord=HOLDER, raises=False):
        self.concord, self.raises, self.asked = concord, raises, []

    def attest(self, credential, pid, start):
        self.asked.append((credential, pid, start))
        if self.raises:
            raise OSError("mac down")
        return {"agent": "app-cc2", "id": "1", "surface": "claude-app", "window_start": "s", "concord": self.concord}


class Gate:
    def __init__(self, reply=None, down=False):
        self.calls, self.reply, self.down = [], reply or {"ok": True, "data": {"state": "noted"}}, down

    def __call__(self, op, client, args):
        self.calls.append((op, client, args))
        if self.down:
            raise O.OrchestratorError("gateway_unavailable")
        return self.reply


def speak(claim=("mac-claude-code", 4242, "Mon_Dec__7_23:30:00_2026")):
    W._HERE.claim = claim


class WindowUpdate(unittest.TestCase):
    def setUp(self):
        speak()

    def tearDown(self):
        W._HERE.claim = None

    def ask(self, op, mac=None, gate=None, case="LIFE-1232", text="step done", credential=CRED):
        mac, gate = mac or Mac(), gate or Gate()
        word = O.window_update(op, case, text, credential, {"mac": mac, "gateway": gate})
        return word, mac, gate

    def test_progress_and_blocker_are_recorded_on_the_claim_of_the_window_the_mac_proves(self):
        for op in ("progress", "blocker"):
            word, mac, gate = self.ask(op)
            self.assertEqual(word, "noted")
            self.assertEqual(mac.asked, [(CRED, 4242, "Mon_Dec__7_23:30:00_2026")])
            self.assertEqual(
                gate.calls,
                [
                    (
                        "agent_note",
                        "claude-code",
                        {"ticket": "LIFE-1232", "holder": HOLDER, "text": "step done", "kind": op},
                    )
                ],
            )

    def test_a_completion_finishes_and_frees_the_claim(self):
        gate = Gate({"ok": True, "data": {"state": "released"}})
        word, _, gate = self.ask("completion", gate=gate)
        self.assertEqual(word, "released")
        self.assertEqual(gate.calls[0][0], "agent_finish")
        self.assertEqual(gate.calls[0][2]["outcome"], "review_ready")

    def test_the_holder_is_never_taken_from_the_post_only_from_the_mac(self):
        _, _, gate = self.ask("progress", text="holder: claude-code:deadbeef")
        self.assertEqual(gate.calls[0][2]["holder"], HOLDER)

    def test_a_request_without_a_proved_claim_or_with_another_credentials_claim_does_nothing(self):
        W._HERE.claim = None
        word, mac, gate = self.ask("progress")
        self.assertEqual((word, mac.asked, gate.calls), (None, [], []))
        speak(("oracle-claude-code", 4242, "Mon_Dec__7_23:30:00_2026"))
        word, mac, gate = self.ask("progress")
        self.assertEqual((word, mac.asked, gate.calls), (None, [], []))

    def test_a_window_the_mac_has_no_concord_id_for_does_nothing(self):
        for found in ("-", "ambiguous", "", "codex:XYZ"):
            word, _, gate = self.ask("progress", mac=Mac(concord=found))
            self.assertEqual((word, gate.calls), (None, []), found)

    def test_a_non_holder_changes_nothing_and_the_word_is_reported(self):
        gate = Gate({"ok": True, "data": {"state": "not_holder"}})
        word, _, gate = self.ask("completion", gate=gate)
        self.assertEqual(word, "not_holder")

    def test_an_unreachable_mac_or_gateway_never_raises(self):
        self.assertIsNone(self.ask("progress", mac=Mac(raises=True))[0])
        self.assertIsNone(self.ask("progress", gate=Gate(down=True))[0])

    def test_other_kinds_bad_cases_and_empty_text_are_ignored(self):
        for op, case, text in (
            ("evidence", "LIFE-1232", "x"),
            ("message", "LIFE-1232", "x"),
            ("progress", "not-a-ticket", "x"),
            ("progress", None, "x"),
            ("progress", "LIFE-1232", "  "),
            ("progress", "LIFE-1232", None),
        ):
            word, _, gate = self.ask(op, case=case, text=text)
            self.assertEqual((word, gate.calls), (None, []), (op, case, text))

    def test_a_credential_the_gateway_has_no_client_for_does_nothing(self):
        speak(("unknown-cred", 4242, "Mon_Dec__7_23:30:00_2026"))
        word, _, gate = self.ask("progress", credential="unknown-cred")
        self.assertEqual((word, gate.calls), (None, []))


class ClaimOfThisRequest(unittest.TestCase):
    def test_current_is_the_claim_this_request_proved_and_only_for_its_credential(self):
        W._HERE.claim = (CRED, 7, "Mon_Dec__7_23:30:00_2026")
        self.assertEqual(W.current(CRED), (7, "Mon_Dec__7_23:30:00_2026"))
        self.assertIsNone(W.current("oracle-claude-code"))
        W._HERE.claim = None
        self.assertIsNone(W.current(CRED))

    def test_an_intake_with_no_claim_forgets_an_earlier_request_on_the_same_thread(self):
        W._HERE.claim = (CRED, 7, "Mon_Dec__7_23:30:00_2026")
        W.intake(
            {"method": "tools/call", "params": {"name": "x", "arguments": {}}},
            "Bearer t",
            {"facts": {"credential": CRED}},
            lambda r: None,
        )
        self.assertIsNone(W.current(CRED))


if __name__ == "__main__":
    unittest.main()
