"""Wake on an addressed Buzz message: the holder window, the named idle window, the refusals and the limits. Synthetic only."""

import unittest

from lifeos.platform import buzz_wake as bw
from lifeos.platform import orchestrator as O

PK_CODE, PK_CHAT = "aa" * 32, "bb" * 32
HOLDER = "claude-code:37da1b93"
EVENT = {
    "id": "e" * 16,
    "sender": "chatgpt",
    "community": "buzz-production",
    "channel": "chan",
    "type": "handoff_request",
    "case": "LIFE-1270",
    "recipient": PK_CODE,
    "text": "please look",
}


class Mac:
    def __init__(self, ids):
        self.ids = ids

    def holder(self, agent, window=None):
        return {"holder": self.ids.get(window)}


def make(status, ids=None, dispatch=None, **kw):
    calls, audits = [], []

    def run(op, args):
        calls.append((op, args))
        if op == "agent_status":
            return status
        return dispatch or {"state": "delivered", "delivered": True}

    pubkeys = {("claude-code", "buzz-production"): PK_CODE, ("chatgpt", "buzz-production"): PK_CHAT}
    wake = bw.Wake(
        ["claude-code"],
        ["chatgpt"],
        [("buzz-production", "chan")],
        pubkeys,
        run,
        audits.append,
        mac=lambda: Mac(ids or {}),
        spawn=lambda fn: fn(),
        **kw,
    )
    return wake, calls, audits


def agents(*rows):
    return [{"agent": n, "online": True, "window": w, "state": s} for n, w, s in rows]


class WakeTests(unittest.TestCase):
    def test_a_message_reaches_the_window_holding_the_claim_and_only_that_one(self):
        status = {
            "task": {"holder": HOLDER},
            "agents": agents(("app-cc2", "w2", "working"), ("orca-cc1", "w1", "idle")),
        }
        wake, calls, audits = make(status, {"w2": HOLDER, "w1": "claude-code:11111111"})
        wake.emit(EVENT)
        sent = [a for op, a in calls if op == "agent_dispatch"]
        self.assertEqual(len(sent), 1)
        self.assertEqual((sent[0]["agent"], sent[0]["window"], sent[0]["ticket"]), ("app-cc2", "w2", "LIFE-1270"))
        self.assertIn("e" * 16, sent[0]["text"])
        self.assertNotIn("please look", sent[0]["text"])  # the event text is never relayed
        self.assertEqual(audits[-1]["outcome"], "wake")

    def test_with_no_holder_the_one_idle_window_named_in_the_message_gets_it(self):
        status = {"task": {}, "agents": agents(("app-cc2", "w2", "idle"), ("orca-cc1", "w1", "idle"))}
        wake, calls, _ = make(status)
        wake.emit({**EVENT, "text": "APP-CC2 please take this"})
        self.assertEqual([a["agent"] for op, a in calls if op == "agent_dispatch"], ["app-cc2"])

    def test_no_holder_and_no_name_wakes_nobody(self):
        wake, calls, audits = make({"task": {}, "agents": agents(("app-cc2", "w2", "idle"))})
        wake.emit(EVENT)
        self.assertEqual([op for op, _ in calls], ["agent_status"])
        self.assertEqual(audits[-1]["outcome"], "no_target")

    def test_a_busy_named_window_or_a_holder_the_mac_cannot_prove_is_not_guessed(self):
        wake, calls, _ = make({"task": {}, "agents": agents(("app-cc2", "w2", "working"))})
        wake.emit({**EVENT, "text": "app-cc2"})
        self.assertEqual([op for op, _ in calls], ["agent_status"])
        wake, calls, _ = make({"task": {"holder": HOLDER}, "agents": agents(("app-cc2", "w2", "idle"))}, {})
        wake.emit(EVENT)
        self.assertEqual([op for op, _ in calls], ["agent_status"])

    def test_only_a_request_to_a_coding_client_with_a_case_from_a_listed_sender_wakes(self):
        status = {"task": {"holder": HOLDER}, "agents": agents(("app-cc2", "w2", "idle"))}
        for change in (
            {"recipient": PK_CHAT},
            {"recipient": None},
            {"case": None},
            {"case": "nope"},
            {"type": "completion"},
            {"type": "acknowledgment"},
            {"sender": "stranger"},
            {"sender": "claude-code"},
            {"channel": "other"},
        ):
            wake, calls, _ = make(status, {"w2": HOLDER})
            wake.emit({**EVENT, **change})
            self.assertEqual(calls, [], change)

    def test_one_event_wakes_once_and_a_burst_is_held_not_dropped_silently(self):
        status = {"task": {"holder": HOLDER}, "agents": agents(("app-cc2", "w2", "idle"))}
        wake, calls, audits = make(status, {"w2": HOLDER})
        wake.emit(EVENT)
        wake.emit(EVENT)
        self.assertEqual(sum(1 for op, _ in calls if op == "agent_dispatch"), 1)
        for i in range(bw.BURST_MAX + 2):
            wake.emit({**EVENT, "id": f"{i:016x}"})
        self.assertEqual(sum(1 for op, _ in calls if op == "agent_dispatch"), bw.BURST_MAX)
        self.assertEqual(audits[-1]["outcome"], "held")

    def test_a_refused_dispatch_is_audited_and_never_raises(self):
        wake, calls, audits = make(
            {"task": {"holder": HOLDER}, "agents": agents(("app-cc2", "w2", "idle"))}, {"w2": HOLDER}
        )

        def refuse(op, args):
            if op == "agent_dispatch":
                raise O.OrchestratorError("ticket_not_released")
            return {"task": {"holder": HOLDER}, "agents": agents(("app-cc2", "w2", "idle"))}

        wake.run = refuse
        wake.emit(EVENT)
        self.assertEqual((audits[-1]["outcome"], audits[-1]["reason"]), ("refused", "ticket_not_released"))

    def test_off_unless_enabled_and_a_bad_setting_disables_it(self):
        self.assertIsNone(bw.wire({}, {}, lambda k: k, {}, lambda r: None))
        seen = []
        self.assertIsNone(bw.wire({"BUZZ_WAKE": "on"}, {}, lambda k: k, {}, seen.append))
        self.assertEqual(seen[-1]["outcome"], "disabled")


if __name__ == "__main__":
    unittest.main()
