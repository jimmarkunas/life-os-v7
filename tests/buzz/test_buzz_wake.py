"""Wake on an addressed Buzz message: the holder window, the named idle window, the refusals and the limits. Synthetic only."""

import unittest
import tempfile
from pathlib import Path

from lifeos.platform.buzz import buzz_wake as bw
from lifeos.platform.buzz import buzz_events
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
    def peer_store(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        store = buzz_events.Store(Path(folder.name) / "events.json")
        store.peer_register(
            "LOS8-17-test",
            {
                "state": "waiting",
                "case": "LOS8-17",
                "community": "buzz-production",
                "channel": "chan",
                "origin": "orca-cx1",
                "origin_client": "mac-codex",
                "origin_window": "origin-id",
                "origin_pubkey": "origin-pk",
                "target": "orca-cc1",
                "target_client": "claude-code",
                "target_pubkey": "target-pk",
                "target_window": "target-id",
                "completion_tags": ["turn1"],
                "continuation_key": "peer-return-stable",
            },
        )
        return store

    def peer_event(self, **extra):
        return {
            "id": "peer-event-1",
            "sender": "claude-code",
            "community": "buzz-production",
            "channel": "chan",
            "type": "completion",
            "case": "LOS8-17",
            "key": "turn1",
            "source_window": "orca-cc1",
            "source_key": "target-pk",
            "recipient": "origin-pk",
            "recipient_window": "orca-cx1",
            **extra,
        }

    @staticmethod
    def live_peers(wake):
        class Sessions:
            def sessions(self):
                return {
                    "sessions": [
                        {"agent": "orca-cx1", "id": "origin-id", "project": "life-os-v8", "screen": "idle"},
                        {"agent": "orca-cc1", "id": "target-id", "project": "life-os-v8", "screen": "idle"},
                    ]
                }

        wake.mac = lambda: Sessions()

    def test_authenticated_peer_completion_queues_one_exact_correlated_return(self):
        store = self.peer_store()
        wake, calls, _, _, _ = make({"agents": []}, store=store)
        self.live_peers(wake)
        wake.emit(self.peer_event())
        wake.emit(self.peer_event())
        sent = [args for op, args in calls if op == "agent_dispatch"]
        self.assertEqual(len(sent), 1)
        self.assertEqual(
            (sent[0]["agent"], sent[0]["window"], sent[0]["ticket"], sent[0]["idempotency_key"]),
            ("orca-cx1", "origin-id", "LOS8-17", "peer-return-stable"),
        )
        self.assertEqual(store.data["peer"]["LOS8-17-test"]["state"], "delivered")

    def test_peer_completion_requires_exact_case_sender_key_and_recipient(self):
        for changed in (
            {"case": "LOS8-18"},
            {"source_window": "orca-cc2"},
            {"source_key": "other-pk"},
            {"sender": "codex"},
            {"recipient": "other-pk"},
            {"recipient_window": "orca-cx2"},
            {"key": "other"},
            {"type": "progress"},
        ):
            store = self.peer_store()
            self.assertIsNone(store.peer_queue(self.peer_event(**changed)), changed)
            self.assertEqual(store.data["peer"]["LOS8-17-test"]["state"], "waiting")

    def test_queued_peer_return_survives_restart_and_reuses_its_idempotency_key(self):
        store = self.peer_store()
        self.assertIsNotNone(store.peer_queue(self.peer_event()))
        calls = []
        wake, _, _, _, _ = make({"agents": []}, store=store)
        self.live_peers(wake)
        wake.run = lambda op, args: calls.append((op, args)) or {"state": "started", "delivered": True}
        wake.recover()
        wake.recover()
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][1]["idempotency_key"], "peer-return-stable")
        self.assertEqual(store.data["peer"]["LOS8-17-test"]["state"], "delivered")

    def test_restart_reconciles_an_accepted_completion_missed_by_the_local_hook(self):
        store = self.peer_store()
        event = {
            "id": "peer-event-1",
            "pubkey": "target-pk",
            "tags": [
                ["k", "turn1"],
                ["c", "LOS8-17"],
                ["h", "chan"],
                ["t", "completion"],
                ["p", "origin-pk"],
                ["w", "orca-cx1"],
            ],
        }

        class Relay:
            recipients = {("buzz-production", "orca-cc1"): "target-pk", ("buzz-production", "orca-cx1"): "origin-pk"}

            def _query(self, community, query):
                self.query = (community, query)
                return [event]

        relay = Relay()
        wake, calls, _, _, _ = make({"agents": []}, store=store)
        self.live_peers(wake)
        wake.relays = {"claude-code": relay}
        wake.recover()
        self.assertEqual(len([1 for op, _ in calls if op == "agent_dispatch"]), 1)
        self.assertEqual(store.data["peer"]["LOS8-17-test"]["state"], "delivered")

    def test_a_message_reaches_the_only_live_window_of_the_program_and_only_that_one(self):
        rows = [
            {"agent": "app-cc2", "online": True, "window": "w2", "state": "working", "ticket": "LIFE-1270"},
            {"agent": "orca-cx1", "online": True, "window": "w1", "state": "idle", "ticket": "LIFE-5"},
        ]
        wake, calls, _, _, _ = make({"task": {}, "agents": rows})
        wake.emit(EVENT)
        sent = [a for op, a in calls if op == "agent_dispatch"]
        self.assertEqual(len(sent), 1)
        self.assertEqual((sent[0]["agent"], sent[0]["window"], sent[0]["ticket"]), ("app-cc2", "w2", "LIFE-1270"))
        self.assertIn("e" * 16, sent[0]["text"])
        self.assertNotIn("please look", sent[0]["text"])  # the event text is never relayed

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
        self.assertEqual(
            replies[0][3], "refused:ambiguous; live windows: app-cc1 (-), vsc-cc1 (-). Address one by name."
        )
        self.assertEqual(replies[0][4:7], (None, None, "LIFE-1270"))

    def test_a_named_window_gets_the_message_even_while_it_is_working(self):
        wake, calls, _, _, _ = make({"task": {}, "agents": agents(("app-cc2", "w2", "working"))})
        wake.emit({**EVENT, "text": "app-cc2"})
        self.assertEqual([op for op, _ in calls], ["agent_status", "agent_dispatch"])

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
            wake.emit(
                {**EVENT, "id": f"{i:016x}", "text": f"please look {i}"}
            )  # distinct requests; identical repeats are deduped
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


ENVELOPE = (
    "please check the receipts\n"
    "Context: LIFE-1149, buzz:" + "c" * 16 + "\n"
    "Expected: a table of the receipts\n"
    "Receipt: one completion on this case citing the event"
)


class WakeCitationTests(unittest.TestCase):
    def test_a_wake_dispatch_has_no_citation_generation_helper(self):
        self.assertFalse(hasattr(bw, "_cited"))


class HandoffEnvelopeTests(unittest.TestCase):
    ROWS = [{"agent": "app-cc2", "online": True, "window": "w2", "state": "idle", "ticket": "LIFE-1270"}]

    def event(self, ident, text=ENVELOPE, **kw):
        return {**EVENT, "id": ident * 16, "text": text, **kw}

    def test_envelope_pointers_are_validated_and_relayed_but_free_text_never_is(self):
        H = bw
        self.assertEqual(H.parse_envelope(ENVELOPE)["context"], ["LIFE-1149", "buzz:" + "c" * 16])
        for bad in ("no envelope", ENVELOPE.replace("LIFE-1149", "http://evil"), ENVELOPE.replace("Receipt:", "Rcpt:")):
            self.assertIsNone(H.parse_envelope(bad))
        wake, calls, _, _, _ = make({"task": {}, "agents": self.ROWS})
        wake.emit(self.event("1"))
        text = [a for op, a in calls if op == "agent_dispatch"][0]["text"]
        self.assertIn("LIFE-1149, buzz:" + "c" * 16, text)
        self.assertNotIn("a table of the receipts", text)

    def test_a_repeated_handoff_makes_no_second_dispatch_and_one_escalation(self):
        wake, calls, audits, replies, _ = make({"task": {}, "agents": self.ROWS})
        for i in "123":  # three different events, one handoff
            wake.emit(self.event(i))
        self.assertEqual(sum(1 for op, _ in calls if op == "agent_dispatch"), 1)
        self.assertEqual([r[5] for r in replies], ["blocker"])
        self.assertEqual(sum(1 for a in audits if a["outcome"] == "duplicate"), 2)

    def test_a_different_request_on_the_same_case_is_not_a_repeat(self):
        wake, calls, _, _, _ = make({"task": {}, "agents": self.ROWS})
        wake.emit(self.event("1"))
        wake.emit(self.event("2", ENVELOPE.replace("a table", "a list")))
        self.assertEqual(sum(1 for op, _ in calls if op == "agent_dispatch"), 2)

    def test_an_ambiguous_target_escalates_once_however_often_it_is_repeated(self):
        rows = self.ROWS + [{"agent": "orca-cc1", "online": True, "window": "w1", "state": "idle", "ticket": "LIFE-5"}]
        wake, calls, _, replies, _ = make({"task": {}, "agents": rows})
        for i in "123":
            wake.emit(self.event(i))
        self.assertEqual(sum(1 for op, _ in calls if op == "agent_dispatch"), 0)
        self.assertEqual(len(replies), 1)

    def test_an_unauthorized_sender_or_other_channel_is_refused_audited_and_not_woken(self):
        wake, calls, audits, replies, _ = make({"task": {}, "agents": self.ROWS})
        wake.emit(self.event("1", sender="stranger"))
        wake.emit(self.event("2", channel="other-tenant-chan"))
        self.assertEqual(calls, [])
        self.assertEqual(replies, [])
        self.assertEqual([a["reason"] for a in audits], ["unauthorized_sender_or_channel"] * 2)
