"""(synthetic): `state` and `last_event` on every session Chat sees, and Concord's last record on a ticket."""

import unittest
from pathlib import Path

from lifeos.edge.concord import gateway as G
from lifeos.platform import agent_start as A
from lifeos.platform import orchestrator as O
from tests.edge.concord.test_gateway import FakeConcord, request
from tests.platform.test_agent_start import ENV, Ssh
from tests.platform.test_orchestrator import Gate, state

FINISH = {"ticket": "LIFE-1166", "status": "active", "kind": "finish", "at": "2026-11-30T23:12:00.000Z"}
BLOCKER = {**FINISH, "kind": "blocker"}


def row(ticket="LIFE-1166", screen="idle", agent="orca-cx1", ident="4242"):
    return f"{agent} {ticket} orca key-1 {ident} Nov 30, 05:12 PM CT" + (f" state={screen}" if screen else "")


def watched(screen, task, status=False):
    st = state(Gate(data={"agents": [], **({"task": task} if task else {})}))
    st["mac"] = A.make(ENV, run=Ssh({"list": (0, row(screen=screen)), "status": (0, row(screen=screen) + "\nline")}))
    if status:
        return O.run("agent_session_status", {"_client": "claude", "agent": "orca-cx1"}, st)
    return O.run("agent_sessions", {"_client": "claude"}, st)["sessions"][0]


class States(unittest.TestCase):
    def test_the_screen_decides_working_even_when_concord_last_said_finished(self):
        self.assertEqual(watched("working", FINISH)["state"], "working")

    def test_a_finish_or_a_blocker_on_the_ticket_is_finished_or_stopped_with_its_time_in_central(self):
        done = watched("idle", FINISH)
        self.assertEqual(
            (done["state"], done["last_event"]["kind"], done["last_event"]["at"]),
            ("finished", "finish", "Nov 30 2026, 5:12 PM CT"),
        )
        self.assertEqual(watched("idle", BLOCKER)["state"], "stopped")

    def test_a_summary_above_an_empty_prompt_is_finished_and_an_empty_prompt_alone_is_idle(self):
        self.assertEqual(watched("finished", None)["state"], "finished")
        idle = watched("idle", None)
        self.assertEqual(idle["state"], "idle")
        self.assertNotIn("last_event", idle)

    def test_a_tab_that_cannot_be_read_is_moved_unreadable_never_working(self):
        self.assertEqual(watched("unreadable", None)["state"], "moved_unreadable")

    def test_status_carries_the_same_state_and_a_session_that_is_gone_says_gone(self):
        out = watched("idle", FINISH, status=True)
        self.assertEqual((out["state"], out["live"], out["recent"]), ("finished", True, ["line"]))
        st = state(Gate())
        st["mac"] = A.make(ENV, run=Ssh({"status": (0, "none_live orca-cx1")}))
        self.assertEqual(O.run("agent_session_status", {"_client": "claude", "agent": "orca-cx1"}, st)["state"], "gone")

    def test_concord_being_down_only_removes_last_event(self):
        st = state(Gate(reply={"ok": False, "reason": "concord_missing"}))
        st["mac"] = A.make(ENV, run=Ssh({"list": (0, row(screen="idle"))}))
        out = O.run("agent_sessions", {"_client": "claude"}, st)["sessions"][0]
        self.assertEqual(out["state"], "idle")


class TaskEvent(unittest.TestCase):
    def go(self, ticket, tools):
        FakeConcord.tools = tools
        return G.answer(request("agent_status", ticket=ticket), popen=FakeConcord)

    def test_the_newest_record_on_the_ticket_is_the_last_event(self):
        task = {"taskId": "LIFE-1166", "status": "active", "updatedAt": "2026-11-30T20:00:00.000Z"}
        detail = {
            "task": task,
            "updates": [{"kind": "finding", "createdAt": "2026-11-30T21:00:00.000Z"}],
            "latest_handoff": {"createdAt": "2026-11-30T23:12:00.000Z"},
        }
        reply = self.go("LIFE-1166", {"inspect_work": lambda a: detail if a.get("task_id") else {"presence": []}})
        self.assertEqual(
            reply["data"]["task"],
            {"ticket": "LIFE-1166", "status": "active", "kind": "finish", "at": "2026-11-30T23:12:00.000Z"},
        )
        detail["updates"].append({"kind": "blocker", "createdAt": "2026-11-30T23:30:00.000Z"})
        reply = self.go("LIFE-1166", {"inspect_work": lambda a: detail if a.get("task_id") else {"presence": []}})
        self.assertEqual(reply["data"]["task"]["kind"], "blocker")

    def test_a_task_that_finish_work_has_completed_is_a_finish_even_when_its_own_record_is_older(self):
        detail = {
            "task": {"taskId": "LIFE-7", "status": "complete", "updatedAt": "2026-11-30T23:54:25.043Z"},
            "updates": [],
        }
        reply = self.go("LIFE-7", {"inspect_work": lambda a: detail if a.get("task_id") else {"presence": []}})
        self.assertEqual(reply["data"]["task"]["kind"], "finish")

    def test_an_unknown_ticket_has_no_event_and_a_bad_ticket_is_refused(self):
        reply = self.go("LIFE-9", {"inspect_work": lambda a: {} if a.get("task_id") else {"presence": []}})
        self.assertEqual(reply["data"]["task"]["kind"], "none")
        self.assertEqual(
            G.answer(request("agent_status", ticket="LIFE-1; ls"), popen=FakeConcord)["reason"], "bad_request"
        )


class StartText(unittest.TestCase):
    def test_every_dispatched_agent_is_told_to_post_its_completion_or_blocker_to_the_orca_room(self):
        text = Path("lifeos/edge/agent_start/mac/start-agent").read_text()
        self.assertEqual(
            text.count("post one completion or blocker to the Orca room with the ticket"), 2
        )  # a new window and a task given to a live one
