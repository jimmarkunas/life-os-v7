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
    calls, audits, replies, watchers = [], [], [], []

    def run(op, args):
        calls.append((op, args))
        if op == "agent_status":
            return status
        return dispatch or {"state": "started", "delivered": True}

    pubkeys = {("claude-code", "buzz-production"): PK_CODE, ("chatgpt", "buzz-production"): PK_CHAT}

    def spawn(fn):
        fn()

    def watch(fn):
        watchers.append(fn)

    wake = bw.Wake(
        ["claude-code"],
        ["chatgpt"],
        [("buzz-production", "chan")],
        pubkeys,
        run,
        audits.append,
        mac=lambda: Mac(ids or {}),
        spawn=spawn,
        watch=watch,
        publish=lambda *args: replies.append(args),
        **kw,
    )
    return wake, calls, audits, replies, watchers


def agents(*rows):
    return [{"agent": n, "online": True, "window": w, "state": s} for n, w, s in rows]


class WakeTests(unittest.TestCase):
    def test_a_message_reaches_the_window_holding_the_claim_and_only_that_one(self):
        status = {
            "task": {"holder": HOLDER},
            "agents": agents(("app-cc2", "w2", "working"), ("orca-cc1", "w1", "idle")),
        }
        wake, calls, audits, _, _ = make(status, {"w2": HOLDER, "w1": "claude-code:11111111"})
        wake.emit(EVENT)
        sent = [a for op, a in calls if op == "agent_dispatch"]
        self.assertEqual(len(sent), 1)
        self.assertEqual((sent[0]["agent"], sent[0]["window"], sent[0]["ticket"]), ("app-cc2", "w2", "LIFE-1270"))
        self.assertIn("e" * 16, sent[0]["text"])
        self.assertNotIn("please look", sent[0]["text"])  # the event text is never relayed
        self.assertEqual(audits[-1]["outcome"], "wake")

    def test_with_no_holder_the_one_idle_window_named_in_the_message_gets_it(self):
        status = {"task": {}, "agents": agents(("app-cc2", "w2", "idle"), ("orca-cc1", "w1", "idle"))}
        wake, calls, _, _, _ = make(status)
        wake.emit({**EVENT, "text": "APP-CC2 please take this"})
        self.assertEqual([a["agent"] for op, a in calls if op == "agent_dispatch"], ["app-cc2"])

    def test_named_window_takes_precedence_over_a_different_claim_holder(self):
        status = {
            "task": {"holder": "codex:35508686"},
            "agents": agents(("vsc-cc1", "w1", "idle"), ("app-cc1", "w2", "idle")),
        }
        wake, calls, _, _, _ = make(status, {"w1": "claude-code:85373b09"})
        wake.emit({**EVENT, "text": "please vsc-cc1 acknowledge"})
        sent = [a for op, a in calls if op == "agent_dispatch"]
        self.assertEqual([(a["agent"], a["window"]) for a in sent], [("vsc-cc1", "w1")])

    def test_a_window_recipient_goes_to_exactly_that_window_even_when_the_text_names_another(self):
        status = {"task": {"holder": HOLDER}, "agents": agents(("vsc-cc1", "w1", "idle"), ("app-cc1", "w2", "idle"))}
        wake, calls, audits, _, _ = make(status, {"w2": HOLDER})
        wake.emit({**EVENT, "window": "app-cc1", "text": "vsc-cc1 is mentioned only in passing"})
        self.assertEqual([(a["agent"], a["window"]) for op, a in calls if op == "agent_dispatch"], [("app-cc1", "w2")])
        wake, calls, audits, replies, _ = make(status, {"w2": HOLDER})
        wake.emit({**EVENT, "window": "orca-cc9"})  # not live: refused, never another window
        self.assertEqual([op for op, _ in calls], ["agent_status"])
        self.assertEqual(audits[-1]["reason"], "ambiguous")

    def test_one_live_window_is_used_when_there_is_no_holder_or_name(self):
        wake, calls, audits, _, _ = make({"task": {}, "agents": agents(("app-cc2", "w2", "idle"))})
        wake.emit(EVENT)
        self.assertEqual([a["agent"] for op, a in calls if op == "agent_dispatch"], ["app-cc2"])

    def test_ambiguous_live_program_refuses_back_to_sender(self):
        wake, calls, audits, replies, _ = make(
            {"task": {}, "agents": agents(("app-cc1", "w1", "idle"), ("vsc-cc1", "w2", "idle"))}
        )
        wake.emit(EVENT)
        self.assertEqual([op for op, _ in calls], ["agent_status"])
        self.assertEqual((audits[-1]["outcome"], audits[-1]["reason"]), ("refused", "ambiguous"))
        self.assertEqual(replies[0][3:7], ("refused:ambiguous", None, None, "LIFE-1270"))

    def test_a_busy_named_window_or_a_holder_the_mac_cannot_prove_is_not_guessed(self):
        wake, calls, _, _, _ = make({"task": {}, "agents": agents(("app-cc2", "w2", "working"))})
        wake.emit({**EVENT, "text": "app-cc2"})
        self.assertEqual([op for op, _ in calls], ["agent_status", "agent_dispatch"])
        wake, calls, _, _, _ = make({"task": {"holder": HOLDER}, "agents": agents(("app-cc2", "w2", "idle"))}, {})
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
            wake, calls, _, _, _ = make(status, {"w2": HOLDER})
            wake.emit({**EVENT, **change})
            self.assertEqual(calls, [], change)

    def test_one_event_wakes_once_and_a_burst_is_held_not_dropped_silently(self):
        status = {"task": {"holder": HOLDER}, "agents": agents(("app-cc2", "w2", "idle"))}
        wake, calls, audits, _, _ = make(status, {"w2": HOLDER})
        wake.emit(EVENT)
        wake.emit(EVENT)
        self.assertEqual(sum(1 for op, _ in calls if op == "agent_dispatch"), 1)
        for i in range(bw.BURST_MAX + 2):
            wake.emit({**EVENT, "id": f"{i:016x}"})
        self.assertEqual(sum(1 for op, _ in calls if op == "agent_dispatch"), bw.BURST_MAX)
        self.assertEqual(audits[-1]["outcome"], "held")

    def test_a_refused_dispatch_is_audited_and_never_raises(self):
        wake, calls, audits, _, _ = make(
            {"task": {"holder": HOLDER}, "agents": agents(("app-cc2", "w2", "idle"))}, {"w2": HOLDER}
        )

        def refuse(op, args):
            if op == "agent_dispatch":
                raise O.OrchestratorError("ticket_not_released")
            return {"task": {"holder": HOLDER}, "agents": agents(("app-cc2", "w2", "idle"))}

        wake.run = refuse
        wake.emit(EVENT)
        self.assertEqual((audits[-1]["outcome"], audits[-1]["reason"]), ("refused", "ticket_not_released"))

    def test_handoff_ack_clears_waiter_and_timeout_posts_blocker(self):
        now = [0]
        sleep = lambda seconds: now.__setitem__(0, now[0] + seconds)
        status = {"task": {"holder": HOLDER}, "agents": agents(("app-cc2", "w2", "idle"))}
        wake, calls, audits, replies, watchers = make(status, {"w2": HOLDER}, clock=lambda: now[0], sleep=sleep)
        wake.emit(EVENT)
        self.assertEqual(len(watchers), 1)
        wake.emit(
            {
                "id": "ack",
                "sender": "claude-code",
                "community": "buzz-production",
                "channel": "chan",
                "type": "handoff_ack",
                "case": "LIFE-1270",
                "recipient": PK_CHAT,
                "reply_to": EVENT["id"],
                "text": "ack",
            }
        )
        watchers.pop()()
        self.assertEqual(audits[-1]["outcome"], "ack")
        self.assertEqual(len(replies), 0)

        wake2, calls2, audits2, replies2, watchers2 = make(status, {"w2": HOLDER}, clock=lambda: now[0], sleep=sleep)
        wake2.emit(EVENT)
        watchers2.pop()()
        self.assertEqual(audits2[-1]["outcome"], "blocker")
        self.assertEqual(replies2[0][3], "No handoff_ack from app-cc2 (w2) within 60 seconds.")

    def test_off_unless_enabled_and_a_bad_setting_disables_it(self):
        self.assertIsNone(bw.wire({}, {}, lambda k: k, {}, lambda r: None))
        seen = []
        self.assertIsNone(bw.wire({"BUZZ_WAKE": "on"}, {}, lambda k: k, {}, seen.append))
        self.assertEqual(seen[-1]["outcome"], "disabled")


if __name__ == "__main__":
    unittest.main()
