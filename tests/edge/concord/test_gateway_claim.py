"""(synthetic): the server takes, updates and releases the claim for a verified window, so no window needs its own Concord connection."""

import unittest

from lifeos.edge.concord import gateway as G
from tests.edge.concord.test_gateway import WORKSPACE, FakeConcord, request

HOLDER = "claude-code:0600a342"


class World:
    """A tiny Concord: one task, the calls made on it, and the answers a real Concord would give."""

    def __init__(self, owner="", version=3, liveness="archived", human="Jim", registered=True):
        self.owner, self.version, self.liveness, self.human = owner, version, liveness, human
        self.calls, self.registered = [], registered

    def inspect(self, a):
        if a.get("task_id"):
            if not self.owner and not self.version:
                return "ERROR"
            task = {"taskId": a["task_id"], "owner": self.human, "version": self.version}
            if self.owner:
                task["agentId"] = self.owner
            return {"task": task, "owner_liveness": self.liveness, "pending_handoff": None}
        if a.get("agent_id") and not self.registered:
            return "ERROR"
        return WORKSPACE

    def start(self, a):
        self.calls.append(("start_work", a))
        if not a["task_id"].startswith(G.STANDING_TASK):
            self.owner, self.version = a["agent_id"], self.version + 1
        return {"ok": True}

    def transfer(self, a):
        self.calls.append(("transfer_work", a))
        if a["action"] == "reassign":
            self.owner, self.version = "", self.version + 1
            self.assigned = a["to_agent_id"]
        elif a["action"] == "accept":
            self.owner, self.version = a["agent_id"], self.version + 1
        elif a["action"] == "release":
            self.owner, self.version = "", self.version + 1
        return {"ok": True}

    def update(self, a):
        self.calls.append(("update_work", a))
        return {"ok": True}

    def finish(self, a):
        self.calls.append(("finish_work", a))
        self.version += 1
        return {"ok": True}

    def tools(self):
        return {
            "inspect_work": self.inspect,
            "start_work": self.start,
            "transfer_work": self.transfer,
            "update_work": self.update,
            "finish_work": self.finish,
        }

    def ask(self, op, **args):
        FakeConcord.tools = self.tools()
        return G.answer(request(op, **args), popen=FakeConcord)

    def names(self):
        return [name for name, _ in self.calls]


class Claim(unittest.TestCase):
    def test_a_free_ticket_is_claimed_for_the_verified_window_as_owner_jim_and_read_back(self):
        world = World(owner="", version=0)
        reply = world.ask("agent_claim", ticket="LIFE-1232", holder=HOLDER)
        self.assertEqual(reply["data"]["state"], "claimed")
        self.assertEqual(reply["data"]["holder"], HOLDER)
        starts = [a for n, a in world.calls if n == "start_work"]
        self.assertEqual([a["task_id"] for a in starts], [f"{G.STANDING_TASK}/{HOLDER}", "LIFE-1232"])
        self.assertTrue(all(a["agent_id"] == HOLDER and a["owner"] == "Jim" for a in starts))
        self.assertTrue(all(a["kind"] == "claude-code" for a in starts))

    def test_a_codex_window_is_registered_as_codex(self):
        world = World(owner="", version=0)
        world.ask("agent_claim", ticket="LIFE-1232", holder="vsc-cx1")
        self.assertEqual({a["kind"] for n, a in world.calls if n == "start_work"}, {"codex"})

    def test_a_repeat_changes_nothing(self):
        world = World(owner=HOLDER, version=4)
        reply = world.ask("agent_claim", ticket="LIFE-1232", holder=HOLDER)
        self.assertEqual(reply["data"]["state"], "already_held")
        self.assertEqual(world.calls, [])

    def test_a_live_idle_or_away_holder_is_never_taken_from_and_is_named(self):
        for liveness in ("live", "idle", "active", "away"):
            world = World(owner="codex:66bdc69d", version=12, liveness=liveness)
            reply = world.ask("agent_claim", ticket="LIFE-1184", holder=HOLDER)
            self.assertEqual(reply["data"]["state"], "held_by_other", liveness)
            self.assertEqual(reply["data"]["holder"], "codex:66bdc69d")
            self.assertEqual(world.calls, [], liveness)

    def test_an_archived_jim_owned_claim_is_recovered_with_the_guards_and_accepted_for_the_window(self):
        world = World(owner="codex:66bdc69d", version=12, liveness="archived")
        reply = world.ask("agent_claim", ticket="LIFE-1184", holder=HOLDER)
        self.assertEqual(reply["data"]["state"], "claimed")
        transfers = [a for n, a in world.calls if n == "transfer_work"]
        self.assertEqual([t["action"] for t in transfers], ["reassign", "accept"])
        self.assertEqual(transfers[0]["expected_version"], 12)
        self.assertEqual(transfers[1]["agent_id"], HOLDER)

    def test_an_archived_claim_with_another_human_owner_is_not_taken(self):
        world = World(owner="codex:66bdc69d", version=12, liveness="archived", human="Someone")
        reply = world.ask("agent_claim", ticket="LIFE-1184", holder=HOLDER)
        self.assertEqual(reply["data"]["state"], "ownerless")
        self.assertNotIn("transfer_work", world.names())

    def test_generic_or_malformed_holders_and_tickets_are_refused_before_concord(self):
        for holder in ("codex", "claude-code", "claude", "orchestrator", "me", "app-cc0", "codex:XYZ"):
            self.assertEqual(
                G.answer(request("agent_claim", ticket="LIFE-1", holder=holder), popen=FakeConcord)["reason"],
                "bad_request",
                holder,
            )
        for ticket in ("1232", "LIFE-", "life-1232", "LIFE-1232 "):
            self.assertEqual(
                G.answer(request("agent_claim", ticket=ticket, holder=HOLDER), popen=FakeConcord)["reason"],
                "bad_request",
                ticket,
            )

    def test_a_claim_concord_does_not_show_afterwards_is_never_called_claimed(self):
        world = World(owner="", version=0)
        world.start = lambda a: (
            world.calls.append(("start_work", a)) or {"ok": True}
        )  # Concord took the call but holds nothing
        reply = world.ask("agent_claim", ticket="LIFE-1232", holder=HOLDER)
        self.assertEqual(reply["data"]["state"], "claim_unconfirmed")


class Note(unittest.TestCase):
    def test_only_the_holder_can_have_progress_or_a_blocker_recorded(self):
        world = World(owner=HOLDER, version=4)
        reply = world.ask("agent_note", ticket="LIFE-1232", holder=HOLDER, kind="blocker", text="stuck on X")
        self.assertEqual(reply["data"]["state"], "noted")
        call = [a for n, a in world.calls if n == "update_work"][0]
        self.assertEqual((call["agent_id"], call["kind"], call["task_id"]), (HOLDER, "blocker", "LIFE-1232"))
        other = World(owner="orca-cc1", version=4)
        self.assertEqual(
            other.ask("agent_note", ticket="LIFE-1232", holder=HOLDER, kind="progress", text="x")["data"]["state"],
            "not_holder",
        )
        self.assertEqual(other.calls, [])

    def test_only_progress_and_blocker_kinds_are_accepted(self):
        for kind in ("decision", "finding", "", None):
            self.assertEqual(
                G.answer(request("agent_note", ticket="LIFE-1", holder=HOLDER, kind=kind, text="t"), popen=FakeConcord)[
                    "reason"
                ],
                "bad_request",
            )


class Finish(unittest.TestCase):
    def test_a_completion_finishes_then_releases_the_holders_own_claim(self):
        world = World(owner=HOLDER, version=4)
        reply = world.ask("agent_finish", ticket="LIFE-1232", holder=HOLDER, outcome="review_ready", text="done")
        self.assertEqual(reply["data"]["state"], "released")
        self.assertEqual(world.names(), ["finish_work", "transfer_work"])
        self.assertEqual(world.owner, "")

    def test_a_finish_for_a_ticket_the_window_does_not_hold_changes_nothing(self):
        world = World(owner="orca-cc1", version=4)
        reply = world.ask("agent_finish", ticket="LIFE-1232", holder=HOLDER, outcome="handoff", text="x")
        self.assertEqual(reply["data"]["state"], "not_holder")
        self.assertEqual(world.calls, [])

    def test_a_release_concord_did_not_do_is_said_plainly(self):
        world = World(owner=HOLDER, version=4)
        world.transfer = lambda a: world.calls.append(("transfer_work", a)) or {"ok": True}  # accepted, nothing changed
        reply = world.ask("agent_finish", ticket="LIFE-1232", holder=HOLDER, outcome="review_ready", text="done")
        self.assertEqual(reply["data"]["state"], "finished_not_released")


if __name__ == "__main__":
    unittest.main()
