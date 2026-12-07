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
            {
                "ticket": "LIFE-1166",
                "holder": "",
                "version": None,
                "status": "active",
                "kind": "finish",
                "at": "2026-11-30T23:12:00.000Z",
            },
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
    def test_every_dispatched_agent_is_told_to_report_one_signed_buzz_completion_or_blocker(self):
        text = Path("lifeos/edge/agent_start/mac/start-agent").read_text()
        self.assertEqual(
            text.count("post exactly one signed Buzz completion (or blocker) with buzz_publish"), 2
        )  # a new window and a task given to a live one


VSC = "vsc-cc1 - vscode registered 77440 - state=idle last=Dec 01, 03:28 PM CT"
ORCA = "orca-cc1 LIFE-9 orca key-1 9548 - state=unreadable"
MOVED = "orca-cc2 LIFE-1180 orca key-9 3259 Dec 01, 03:33 PM CT state=working last=Dec 01, 03:37 PM CT"
CODEX = row(agent="orca-cx1", ticket="LIFE-1172", screen="finished", ident="62844")


class SelfStartedWindows(unittest.TestCase):
    """chat reads a window Jim started himself (or an Orca tab he moved) from its transcript, and agent_status lists every live window."""

    @staticmethod
    def asked(op, ssh, mac=True, **args):
        st = state(Gate(data={"agents": []}))
        st["mac"] = A.make(ENV, run=ssh) if mac else None
        return O.run(op, {"_client": "claude", **args}, st)

    def test_status_of_a_self_started_window_gives_its_lines_and_the_time_of_the_last_one(self):
        ssh = Ssh({"status": (0, VSC + "\nlast_line_at=Dec 01, 03:28 PM CT\nfirst\nsecond")})
        out = self.asked("agent_session_status", ssh, agent="vsc-cc1", window="77440")
        self.assertEqual(
            (out["state"], out["live"], out["readable"], out["last_line_at"], out["recent"]),
            ("idle", True, True, "Dec 01, 03:28 PM CT", ["first", "second"]),
        )
        self.assertEqual(ssh.calls[0][0][-1], "status vsc-cc1 77440")

    def test_a_window_whose_transcript_is_not_found_answers_transcript_not_found_with_its_id(self):
        ssh = Ssh({"status": (0, ORCA + "\ntranscript_not_found 9548")})
        out = self.asked("agent_session_status", ssh, agent="orca-cc1")
        self.assertEqual(
            (out["state"], out["window"], out["live"], out["readable"]), ("transcript_not_found", "9548", True, False)
        )
        self.assertNotIn("recent", out)

    def test_an_empty_transcript_is_an_empty_list_with_no_time_not_a_failure(self):
        out = self.asked("agent_session_status", Ssh({"status": (0, VSC + "\nlast_line_at=-")}), agent="vsc-cc1")
        self.assertEqual((out["recent"], out["last_line_at"], out["state"]), ([], "-", "idle"))

    def test_a_secret_like_line_refuses_the_whole_answer_with_output_has_secret(self):
        fake = "api_key: " + "x1" * 12
        ssh = Ssh({"status": (0, VSC + "\nlast_line_at=Dec 01, 03:28 PM CT\nfine\n" + fake)})
        with self.assertRaises(O.OrchestratorError) as raised:
            self.asked("agent_session_status", ssh, agent="vsc-cc1")
        self.assertEqual(raised.exception.reason, "output_has_secret")

    def test_a_window_that_exited_is_gone(self):
        out = self.asked("agent_session_status", Ssh({"status": (0, "none_live vsc-cc1")}), agent="vsc-cc1")
        self.assertEqual(out["state"], "gone")

    def test_sessions_say_readable_or_unreadable_truthfully(self):
        listed = self.asked("agent_sessions", Ssh({"list": (0, "\n".join((VSC, ORCA, MOVED, CODEX)))}))["sessions"]
        self.assertEqual(
            {r["agent"]: (r["state"], r["readable"]) for r in listed},
            {
                "vsc-cc1": ("idle", True),
                "orca-cc1": ("moved_unreadable", False),
                "orca-cc2": ("working", True),
                "orca-cx1": ("finished", True),
            },
        )
        self.assertEqual(listed[0]["last_line_at"], "Dec 01, 03:28 PM CT")

    def test_agent_status_lists_every_live_window_with_a_last_event_time(self):
        ssh = Ssh({"list": (0, "\n".join((VSC, ORCA, MOVED, CODEX)))})
        out = self.asked("agent_status", ssh)
        by = {a["agent"]: a for a in out["agents"]}
        self.assertEqual(sorted(by), ["orca-cc1", "orca-cc2", "orca-cx1", "vsc-cc1"])
        self.assertEqual(
            (by["vsc-cc1"]["online"], by["vsc-cc1"]["ticket"], by["vsc-cc1"]["surface"], by["vsc-cc1"]["window"]),
            (True, "-", "vscode", "77440"),
        )
        self.assertEqual(by["vsc-cc1"]["last_event"], {"kind": "last_line", "at": "Dec 01, 03:28 PM CT"})
        self.assertEqual((by["orca-cc1"]["state"], by["orca-cc1"]["readable"]), ("moved_unreadable", False))
        self.assertNotIn("last_event", by["orca-cc1"])
        self.assertNotIn("windows_error", out)
        self.assertEqual(
            ssh.calls[0][0][-1], "list"
        )  # the one live list agent_sessions reads, nothing else records liveness

    def test_a_ticket_event_from_concord_is_the_last_event_and_concords_own_rows_are_kept(self):
        st = state(Gate(data={"agents": [{"agent": "orca-cx1", "online": True}], "task": FINISH}))
        st["mac"] = A.make(ENV, run=Ssh({"list": (0, "\n".join((CODEX, MOVED)))}))
        out = O.run("agent_status", {"_client": "claude"}, st)
        self.assertEqual(
            {k: out["agents"][0][k] for k in ("agent", "online", "window", "state")},
            {"agent": "orca-cx1", "online": True, "window": "62844", "state": "finished"},
        )  # Concord's row for a name it lists is filled from the Mac's live list
        moved = out["agents"][1]
        self.assertEqual((moved["agent"], moved["last_event"]["kind"]), ("orca-cc2", "finish"))

    def test_a_window_concord_calls_offline_but_the_mac_has_live_is_one_live_row_with_its_state(self):
        # never `online: false` from Concord beside a live, readable window on the Mac
        line = "vsc-cx1 - vscode registered 75143 - state=idle last=Dec 02, 11:22 AM CT"
        st = state(
            Gate(data={"agents": [{"agent": "vsc-cx1", "id": "codex-1", "online": False, "claim": "", "last": ""}]})
        )
        st["mac"] = A.make(ENV, run=Ssh({"list": (0, line)}))
        rows = [a for a in O.run("agent_status", {"_client": "claude"}, st)["agents"] if a["agent"] == "vsc-cx1"]
        self.assertEqual(len(rows), 1)
        self.assertEqual(
            (rows[0]["online"], rows[0]["state"], rows[0]["readable"], rows[0]["window"], rows[0]["id"]),
            (True, "idle", True, "75143", "codex-1"),
        )
        self.assertEqual(rows[0]["last_event"], {"kind": "last_line", "at": "Dec 02, 11:22 AM CT"})
        listed = self.asked("agent_sessions", Ssh({"list": (0, line)}))["sessions"][0]
        self.assertEqual(
            (listed["state"], listed["readable"], listed["last_event"]["at"]), ("idle", True, "Dec 02, 11:22 AM CT")
        )

    def test_a_live_window_outside_orca_with_no_transcript_is_unreadable_not_moved(self):
        listed = self.asked(
            "agent_sessions", Ssh({"list": (0, "vsc-cx1 - vscode registered 75143 - state=unreadable")})
        )
        self.assertEqual((listed["sessions"][0]["state"], listed["sessions"][0]["readable"]), ("unreadable", False))

    def test_no_mac_or_a_failed_ask_is_windows_error_never_a_silent_empty_list(self):
        self.assertEqual(self.asked("agent_status", Ssh(), mac=False)["windows_error"], "mac_unavailable")
        failed = self.asked("agent_status", Ssh({"list": (255, "")}))
        self.assertEqual((failed["agents"], failed["windows_error"]), ([], "ssh_failed"))
        partial = self.asked("agent_status", Ssh({"list": (10, VSC)}))
        self.assertEqual((len(partial["agents"]), partial["windows_partial"]), (1, True))
