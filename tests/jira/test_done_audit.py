"""(synthetic, no network): a ticket moved to Done outside closeout is held to the closure check, commented once and reopened"""

import unittest

from lifeos.jira import done_audit

HELD = "## Requirements covered\nREQ-1\nDelivers: complete\n"


def doc(text):
    return {"type": "doc", "content": [{"type": "paragraph", "content": [{"type": "text", "text": text}]}]}


class FakeJira:
    def __init__(self, tickets, back=True):
        self.t, self.back, self.writes = tickets, back, []

    def get(self, path, params=None):
        if path == "/rest/api/3/search/jql":
            issues = [
                {
                    "key": k,
                    "fields": {
                        "status": {"name": v["status"]},
                        "labels": v.get("labels", []),
                        "description": v.get("description", ""),
                    },
                }
                for k, v in self.t.items()
            ]
            return {"issues": issues, "isLast": True}
        key = path.split("/")[5]
        v = self.t[key]
        if path.endswith("/changelog"):
            item = {"field": "status", "fromString": v.get("from", "Human UAT"), "toString": "Done"}
            return {"total": 1, "values": [{"created": "2026-12-05T01:00:00.000-0600", "items": [item]}]}
        if path.endswith("/comment"):
            return {"comments": [{"body": doc(c)} for c in reversed(v.get("comments", []))]}
        if path.endswith("/transitions"):
            return {"transitions": [{"id": "31", "to": {"name": v.get("from", "Human UAT")}}] if self.back else []}
        return {"fields": {"status": {"name": v["status"]}}}

    def post(self, path, payload, retry=False):
        key, what = path.split("/")[5], path.rsplit("/", 1)[-1]
        self.writes.append((key, what))
        if what == "comment":
            self.t[key].setdefault("comments", []).append(
                "\n".join(p["content"][0]["text"] for p in payload["body"]["content"])
            )
        else:
            self.t[key]["status"] = self.t[key].get("from", "Human UAT")
        return {}


def ticket(**more):
    return {"status": "Done", "description": HELD, **more}


class DoneAudit(unittest.TestCase):
    def test_a_hand_closed_requirement_ticket_without_live_proof_is_commented_and_reopened_to_where_it_came_from(self):
        jira = FakeJira({"LIFE-1300": ticket(comments=["merged and tests pass"])})
        counts = done_audit.audit(jira, True, max_reopen=5)
        self.assertEqual((counts["checked"], counts["reopened"]), (1, 1))
        self.assertEqual(jira.writes, [("LIFE-1300", "comment"), ("LIFE-1300", "transitions")])
        self.assertEqual(jira.t["LIFE-1300"]["status"], "Human UAT")
        self.assertIn("synthetic_proof_only", jira.t["LIFE-1300"]["comments"][-1])
        self.assertIn("— LIFE OS done audit (LIFE-1140)", jira.t["LIFE-1300"]["comments"][-1])

    def test_a_repeat_run_writes_nothing_because_the_comment_carries_the_move_time(self):
        jira = FakeJira({"LIFE-1300": ticket()})
        done_audit.audit(jira, True, max_reopen=5)
        jira.t["LIFE-1300"]["status"] = "Done"  # closed again by hand with no proof: the marker is for the old move
        jira.writes.clear()
        counts = done_audit.audit(jira, True, max_reopen=5)
        self.assertEqual((jira.writes, counts["clean"]), ([], 1))

    def test_a_dry_run_names_the_ticket_and_writes_nothing(self):
        jira = FakeJira({"LIFE-1300": ticket()})
        counts = done_audit.audit(jira, False)
        self.assertEqual((counts["held"], counts["reopened"], jira.writes), (1, 0, []))

    def test_a_ticket_with_a_live_measured_comment_is_left_alone(self):
        jira = FakeJira(
            {"LIFE-1300": ticket(comments=["first live run 47479327824: wrote 0, unchanged 21 in production"])}
        )
        counts = done_audit.audit(jira, True, max_reopen=5)
        self.assertEqual((counts["clean"], jira.writes), (1, []))

    def test_research_and_old_tickets_and_uat_checks_are_exempt(self):
        jira = FakeJira(
            {
                "LIFE-1301": ticket(labels=["research"]),
                "LIFE-900": {"status": "Done", "description": "plain old ticket"},
                "LIFE-1302": {"status": "Done", "description": "UAT", "labels": ["uat"]},
            }
        )
        self.assertEqual((done_audit.audit(jira, True, max_reopen=5)["clean"], jira.writes), (3, []))

    def test_no_way_back_is_a_comment_only_and_says_so(self):
        jira = FakeJira({"LIFE-1300": ticket()}, back=False)
        counts = done_audit.audit(jira, True, max_reopen=5)
        self.assertEqual((counts["commented"], jira.writes), (1, [("LIFE-1300", "comment")]))
        self.assertIn("no way back found", jira.t["LIFE-1300"]["comments"][-1])

    def test_at_most_five_are_reopened_in_one_run_and_the_rest_wait(self):
        jira = FakeJira({f"LIFE-{1300 + n}": ticket() for n in range(7)})
        counts = done_audit.audit(jira, True, max_reopen=5)
        self.assertEqual((counts["reopened"], counts["deferred"]), (5, 2))
        self.assertEqual(done_audit.MAX_REOPEN, 0)  # held until the owner approves the first live list

    def test_the_stage_is_registered_and_the_window_is_in_the_query(self):
        from lifeos import run  # noqa: PLC0415

        self.assertEqual(run.STAGES["jira-done-audit"].target, ("lifeos.jira.done_audit", "run"))
        self.assertIn("status CHANGED TO Done AFTER -3h", done_audit.JQL)


if __name__ == "__main__":
    unittest.main()
