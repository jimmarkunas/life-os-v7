"""(synthetic): the act-as grant Jim approved on Dec 8 2026: the gateway claims for the one window it is told, as that window's own Concord id, only with the grant file, and a takeover is the chats' alone."""

import json
import os
import tempfile
import unittest

from lifeos.edge.concord import gateway as G
from tests.edge.concord.test_gateway import WORKSPACE, FakeConcord, request

WINDOW = "claude-code:0600a342"
OLD = "codex:66bdc69d"


class Store:
    """A tiny stateful Concord: one task, the session that made each call, and every write."""

    def __init__(self, owner="", version=4, liveness="live", pending=None, refuse_force=False):
        self.owner, self.version, self.liveness, self.pending = owner, version, liveness, pending
        self.refuse_force, self.assigned, self.writes, self.who = refuse_force, None, [], ""

    def inspect(self, a):
        if not a.get("task_id"):
            return WORKSPACE
        task = {
            "taskId": a["task_id"],
            "owner": "Jim",
            "version": self.version,
            "title": "T",
            "expectedFiles": ["a.py"],
        }
        if self.owner:
            task["agentId"] = self.owner
        return {"task": task, "owner_liveness": self.liveness, "pending_handoff": self.pending}

    def start(self, a):
        if self.owner and self.owner != self.who:
            return "ERROR"
        self.writes.append((self.who, "start_work", a))
        self.owner, self.version = self.who, self.version + 2
        return {"ok": True}

    def transfer(self, a):
        action = a["action"]
        if action == "reassign":
            if self.refuse_force or not a.get("force"):
                return "ERROR"
            self.assigned, self.version = a["to_agent_id"], self.version + 1
        elif action == "accept":
            self.owner, self.assigned, self.version = self.who, None, self.version + 1
        elif action == "release":
            self.owner, self.version = "", self.version + 1
        self.writes.append((self.who, "transfer_work:" + action, a))
        return {"ok": True}

    def update(self, a):
        self.writes.append((self.who, "update_work", a))
        return {"ok": True}

    def run(self, op="agent_act", client="claude", grant=True, **args):
        FakeConcord.tools = {
            "inspect_work": self.inspect,
            "start_work": self.start,
            "transfer_work": self.transfer,
            "update_work": self.update,
        }
        store = self

        class Session(FakeConcord):
            def receive(self, message):
                store.who = (self.env or {}).get("CONCORD_AGENT_ID", "")
                super().receive(message)

        path = None
        if grant:
            handle = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False)
            handle.write(json.dumps(grant if isinstance(grant, dict) else G.GRANT_FIELDS))
            handle.close()
            path = handle.name
        try:
            return G.answer(request(op, client, **args), popen=Session, grant=path or "/nonexistent/grant.json")
        finally:
            if path:
                os.unlink(path)

    def writers(self):
        return [(who, what) for who, what, _ in self.writes]


class Grant(unittest.TestCase):
    def test_without_the_grant_file_nothing_is_written_and_the_answer_is_disabled(self):
        store = Store(owner="")
        reply = store.run(grant=False, ticket="LIFE-1", holder=WINDOW, key="k1")
        self.assertEqual(reply, {"ok": False, "reason": "act_as_disabled"})
        self.assertEqual(store.writes, [])

    def test_a_widened_or_damaged_grant_is_no_grant(self):
        for grant in (
            {**G.GRANT_FIELDS, "ops": ["claim", "update", "release", "delete"]},
            {**G.GRANT_FIELDS, "owner": "Matt"},
            {},
        ):
            store = Store(owner="")
            reply = store.run(grant=grant, ticket="LIFE-1", holder=WINDOW, key="k1")
            self.assertEqual(reply["reason"], "act_as_disabled")
            self.assertEqual(store.writes, [])

    def test_only_a_sessions_own_id_is_acted_for(self):
        for holder in ("orchestrator-claude", "claude-code", "orca-cc1", "app-cc2", "codex:XYZ", "claude:0600a342"):
            reply = Store().run(ticket="LIFE-1", holder=holder, key="k")
            self.assertEqual(reply["reason"], "bad_request", holder)


class Claim(unittest.TestCase):
    def test_a_free_ticket_is_claimed_by_the_window_itself_and_both_identities_are_recorded(self):
        store = Store(owner="")
        reply = store.run(ticket="LIFE-1", holder=WINDOW, key="dispatch-1")
        self.assertEqual((reply["data"]["state"], reply["data"]["holder"]), ("claimed", WINDOW))
        self.assertEqual(store.owner, WINDOW)
        who, what, args = store.writes[0]
        self.assertEqual(
            (who, what, args["owner"], args["kind"], args["expected_files"]),
            (WINDOW, "start_work", "Jim", "claude-code", ["a.py"]),
        )
        who, what, args = store.writes[1]
        self.assertEqual((who, what), (WINDOW, "update_work"))
        self.assertIn("orchestrator-claude", args["content"])
        self.assertIn(WINDOW, args["content"])
        self.assertIn("dispatch-1", args["content"])

    def test_a_ticket_the_window_already_holds_is_left_alone(self):
        store = Store(owner=WINDOW)
        reply = store.run(ticket="LIFE-1", holder=WINDOW, key="k")
        self.assertEqual(reply["data"]["state"], "already_held")
        self.assertEqual(store.writes, [])

    def test_a_ticket_another_window_holds_is_refused_and_nothing_changes(self):
        for liveness in ("live", "idle", "away", "archived"):
            store = Store(owner=OLD, liveness=liveness)
            reply = store.run(ticket="LIFE-1", holder=WINDOW, key="k")
            self.assertEqual((reply["data"]["state"], reply["data"]["holder"]), ("held_by_other", OLD), liveness)
            self.assertEqual(store.writes, [], liveness)

    def test_a_leftover_claim_of_the_gateway_itself_is_freed_then_claimed_for_the_window(self):
        store = Store(owner="orchestrator-claude")
        reply = store.run(ticket="LIFE-1", holder=WINDOW, key="k")
        self.assertEqual(reply["data"]["state"], "claimed")
        self.assertEqual(store.owner, WINDOW)


class Takeover(unittest.TestCase):
    def test_a_chat_takes_a_live_claim_the_old_holder_is_told_to_stop_and_everything_is_recorded(self):
        store = Store(owner=OLD, version=7, liveness="live")
        reply = store.run(ticket="LIFE-1", holder=WINDOW, key="tk-1", takeover=True)["data"]
        self.assertEqual(
            (reply["state"], reply["from"], reply["from_version"], reply["holder"]), ("taken_over", OLD, 7, WINDOW)
        )
        self.assertEqual(store.owner, WINDOW)
        steps = store.writers()
        self.assertEqual(
            [what for _, what in steps],
            [
                "transfer_work:reassign",
                "transfer_work:accept",
                "transfer_work:release",
                "start_work",
                "update_work",
                "update_work",
            ],
        )
        self.assertEqual(steps[3][0], WINDOW)  # the claim is the window's own
        note = store.writes[4][2]["content"]
        for part in ("owner-directed takeover", OLD, "version 7", WINDOW, "orchestrator-claude", "tk-1"):
            self.assertIn(part, note)
        who, _, stop = store.writes[5]
        self.assertEqual((who, stop["operation"], stop["to_agent_id"]), ("orchestrator-claude", "prompt", OLD))
        self.assertIn("STOP", stop["content"])
        self.assertTrue(reply["stop_sent"])

    def test_codex_takes_a_claim_like_the_chats(self):
        store = Store(owner=OLD)
        reply = store.run(client="codex", ticket="LIFE-1", holder=WINDOW, key="k", takeover=True)["data"]
        self.assertEqual(reply["state"], "taken_over")
        self.assertTrue(reply["stop_sent"])

    def test_the_claude_code_credential_can_never_take_a_claim(self):
        for client in ("claude-code",):
            store = Store(owner=OLD)
            reply = store.run(client=client, ticket="LIFE-1", holder=WINDOW, key="k", takeover=True)
            self.assertEqual(reply["reason"], "takeover_not_allowed", client)
            self.assertEqual((store.owner, store.writes), (OLD, []))

    def test_a_takeover_is_refused_when_concord_refuses_the_force_and_the_old_holder_keeps_its_claim(self):
        store = Store(owner=OLD, refuse_force=True)
        reply = store.run(ticket="LIFE-1", holder=WINDOW, key="k", takeover=True)["data"]
        self.assertEqual(reply["state"], "not_permitted")
        self.assertEqual((store.owner, store.writes), (OLD, []))

    def test_a_pending_handoff_or_an_ownerless_task_is_never_taken(self):
        store = Store(owner=OLD, pending={"id": 1})
        self.assertEqual(
            store.run(ticket="LIFE-1", holder=WINDOW, key="k", takeover=True)["data"]["state"], "pending_handoff"
        )
        self.assertEqual((store.owner, store.writes), (OLD, []))

    def test_handing_back_is_the_same_takeover_in_reverse(self):
        store = Store(owner=OLD, version=7)
        store.run(ticket="LIFE-1", holder=WINDOW, key="a", takeover=True)
        back = store.run(ticket="LIFE-1", holder=OLD, key="b", takeover=True)["data"]
        self.assertEqual((back["state"], back["from"], back["holder"]), ("taken_over", WINDOW, OLD))
        self.assertEqual(store.owner, OLD)


if __name__ == "__main__":
    unittest.main()
