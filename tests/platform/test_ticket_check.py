"""Each refusal and each allowed case of the ticket check once, and the three places that ask it."""

import json
import unittest

from lifeos.platform import orchestrator
from lifeos.platform.jira import jira_ticket, ticket_check as tc
from tests.platform.test_orchestrator import state

PARTS = {"components": ["a"], "fix_versions": ["b"], "parent": "LOS8-1"}
APPROVED = 'Approval: Jim, a chat, today: "Do it."\n'
BECAUSE = "New ticket because: independent result. It ships on its own.\n"
SHARED = "New ticket because: separate owner at the same time. APP-CC1 and VSC-CC1 both build it.\n"


def row(number, kind="Epic", summary="Clean data", category="indeterminate", **more):
    return {"key": f"LOS8-{number}", "type": kind, "summary": summary, "category": category, **more}


BOARD = {"complete": True, "tickets": [row(1), row(2, "Task", "Rules (steps 61 to 63)", "done", parent="LOS8-1")]}


def task(summary="Show the money page", description=APPROVED + BECAUSE, **more):
    return {"type": "Task", "summary": summary, "description": description, **PARTS, **more}


class Check(unittest.TestCase):
    def test_each_refusal_and_each_allowed_case(self):
        full = {"complete": True, "tickets": [row(1), row(5, summary="Money"), row(6, summary="Second brain")]}
        cases = (
            ("ticket_no_inventory", task(), None),
            ("ticket_no_inventory", task(), {"complete": False, "tickets": []}),
            ("ticket_bad_proposal", {"type": "Story", "summary": "x"}, BOARD),
            ("ticket_duplicate", task("Step 62: keep one home"), BOARD),
            ("ticket_duplicate", task("Rules steps 61 to 63"), BOARD),
            ("ticket_epic_limit", {"type": "Epic", "summary": "Fourth"}, full),
            ("ticket_ok", {"type": "Epic", "summary": "Second"}, BOARD),
            ("ticket_no_parent", task(parent=None), BOARD),
            ("ticket_component", task(components=["a", "c"]), BOARD),
            ("ticket_version", task(fix_versions=[]), BOARD),
            ("ticket_no_approval", task(description=BECAUSE), BOARD),
            ("ticket_no_reason", task(description=APPROVED), BOARD),
            ("ticket_one_step", task("Step 70: add a page"), BOARD),
            ("ticket_one_step", task("Review the money page"), BOARD),
            ("ticket_ok", task(), BOARD),
            ("ticket_ok", task("Test the money page", APPROVED + SHARED), BOARD),
            ("ticket_one_owner", task(type="Sub-task", parent="LOS8-2", description=BECAUSE, category="done"), BOARD),
            ("ticket_ok", task(type="Sub-task", parent="LOS8-2", description=SHARED, category="done"), BOARD),
            ("ticket_no_evidence", task(type="Bug", description=BECAUSE), BOARD),
            ("ticket_ok", task("Step 62 job fails", "**Evidence:** run log", type="Bug"), BOARD),
        )
        for code, proposed, board in cases:
            with self.subTest(code=code, title=proposed["summary"]):
                self.assertEqual(tc.check(proposed, board)["code"], code)
        self.assertEqual(tc.check(task("Step 63"), BOARD)["reuse"], "LOS8-2")
        near = tc.check(
            task("Show the money page now"), {"complete": True, "tickets": [row(1), row(3, "Task", "Show money page")]}
        )
        self.assertEqual((near["allow"], near["similar"]), (True, ["LOS8-3"]))


def issue(number, kind, summary, created, parent=None, description=""):
    body = {"type": "paragraph", "content": [{"type": "text", "text": description}]}
    status = {"name": "In Progress", "statusCategory": {"key": "indeterminate"}}
    fields = {"issuetype": {"name": kind}, "summary": summary, "created": created, "status": status}
    return {"key": f"LOS8-{number}", "fields": {**fields, "parent": {"key": parent}, "description": body}}


ISSUES = [
    issue(1, "Epic", "Clean data", "2026-12-01T10:00:00.000-0600"),
    issue(2, "Task", "Old one", "2026-12-01T10:00:00.000-0600"),
    issue(3, "Task", "New one", "2027-01-02T10:00:00.000-0600", "LOS8-1"),
]


def jira(path, params):
    return {"issues": ISSUES, "isLast": True}


def down(path, params):
    raise tc.JiraError("JIRA_UNREACHABLE")


class Places(unittest.TestCase):
    def dispatch(self, get, ticket):
        st = {**state(), "ticket_check": lambda key: tc.admit(get, key)}
        args = {"agent": "claude", "ticket": ticket, "text": "go", "idempotency_key": "k", "mode": "check"}
        return orchestrator.run("agent_dispatch", {**args, "_client": "claude-chat"}, st)

    def test_the_gate_refuses_a_new_ticket_that_fails_and_passes_old_or_unreadable_ones(self):
        with self.assertRaises(orchestrator.OrchestratorError) as caught:
            self.dispatch(jira, "LOS8-3")
        self.assertEqual(
            (caught.exception.reason, caught.exception.detail["code"]), ("ticket_check_failed", "ticket_component")
        )
        self.assertEqual(self.dispatch(jira, "LOS8-2")["state"], "checked")
        self.assertEqual(self.dispatch(down, "LOS8-3")["state"], "checked")

    def test_the_daily_list_and_the_gateway_answer(self):
        self.assertEqual((tc.sweep(jira), tc.sweep(down)), ({"LOS8-3": "ticket_component"}, "unavailable"))
        ask = {"proposed": json.dumps({"type": "Task", "summary": "Old one"})}
        self.assertEqual(jira_ticket.run("jira_ticket", ask, {"check_get": jira})["reuse"], "LOS8-2")
        self.assertEqual(jira_ticket.run("jira_ticket", ask, {"check_get": down})["code"], "ticket_no_inventory")
        for bad in ({"proposed": "x"}, {**ask, "ticket": "LOS8-2"}, {}):
            with self.assertRaisesRegex(jira_ticket.TicketError, "invalid_argument"):
                jira_ticket.run("jira_ticket", bad, {"check_get": jira})


if __name__ == "__main__":
    unittest.main()
