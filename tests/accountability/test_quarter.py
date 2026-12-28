"""Quarter preparation: what goes into a draft, what is missing, and that only an approved, unchanged draft is written."""

import json
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path

from lifeos.accountability import promotion, quarter, quarter_due
from lifeos.platform import alert_registry

TODAY = date(2026, 12, 27)


def issue(key, parent, done=False, resolution="Done", kind="Task"):
    return {
        "key": key,
        "fields": {
            "summary": "synthetic",
            "parent": {"key": parent},
            "labels": [],
            "resolution": {"name": resolution} if done else None,
            "issuetype": {"name": kind},
            "status": {"statusCategory": {"key": "done" if done else "new"}},
        },
    }


class Jira:
    """Synthetic: two JFM Career Epics, one MEJ Epic, open, finished, cancelled and bug children."""

    def __init__(self, epics=("JFM-1", "JFM-2", "MEJ-1")):
        self.epics = epics
        self.rows = [
            issue("JFM-10", "JFM-1"),
            issue("JFM-11", "JFM-1", done=True),
            issue("JFM-12", "JFM-1", done=True, resolution="Won't Do"),
            issue("JFM-13", "JFM-1", kind="Bug"),
            issue("MEJ-10", "MEJ-1"),
        ]

    def get(self, path, params):
        jql = params["jql"]
        if jql.startswith("issuetype = Epic"):
            found = self.epics if "goals-2027-q1" in jql else ()
            return {"issues": [{"key": k, "fields": {"summary": "Career Q1 2027"}} for k in found], "isLast": True}
        wanted = jql.split("(", 1)[1].split(")", 1)[0].split(",")
        field = "key" if jql.startswith("key in") else "parent"
        rows = [r for r in self.rows if (r["key"] if field == "key" else r["fields"]["parent"]["key"]) in wanted]
        return {"issues": rows, "isLast": True}


class Quarter(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "membership.json"
        self.path.write_text(json.dumps({"schema_version": 2, "quarters": {}}))

    def test_a_draft_leaves_out_finished_cancelled_and_other_types(self):
        found = quarter.draft(Jira(), 2027, 1, "JFM", TODAY)
        self.assertEqual(list(found["tasks"]), ["JFM-10"])
        self.assertEqual(sorted(found["left_out"]), ["JFM-11", "JFM-12", "JFM-13"])

    def test_check_names_each_gap_and_sends_one_item_per_set_of_gaps(self):
        sent = []
        code = quarter.main(
            ["check", "--live", "--manifest", str(self.path)],
            jira=Jira(),
            today=TODAY,
            deliver=lambda item, environ: sent.append(item) or {"ok": True},
        )
        self.assertEqual((code, len(sent)), (2, 1))
        for words in ("two Epics for one lane", "JFM-2", "none for 2027-q1", "no approved list for 2026-q4"):
            self.assertIn(words, sent[0]["details"])
        result = quarter.check(Jira(), 2027, 1, TODAY, json.loads(self.path.read_text()))
        self.assertEqual(quarter.inbox_item(result)["key"], sent[0]["key"])

    def test_only_the_approved_unchanged_draft_is_written_and_only_once(self):
        found = quarter.draft(Jira(), 2027, 1, "MEJ", TODAY)
        approval = "SYNTHETIC approval"
        for digest, words in (("0" * 12, approval), (found["digest"], "  ")):
            with self.assertRaises(quarter.QuarterError):
                quarter.load(Jira(), found, digest, words, TODAY, self.path)
        later = Jira()
        later.rows[-1] = issue("MEJ-10", "MEJ-1", done=True, resolution="Won't Do")
        with self.assertRaises(quarter.QuarterError):  # Jira changed after the draft
            quarter.load(later, found, found["digest"], approval, TODAY, self.path)
        self.assertEqual(json.loads(self.path.read_text())["quarters"], {})
        self.assertEqual(quarter.load(Jira(), found, found["digest"], approval, TODAY, self.path)["tasks"], 1)
        row = json.loads(self.path.read_text())["quarters"]["2027-q1"]["boards"]["MEJ"]
        self.assertEqual((row["approval_ref"], row["tasks"]["MEJ-10"]["effective"]), (approval, "2027-01-06"))
        with self.assertRaises(quarter.QuarterError):
            quarter.load(Jira(), found, found["digest"], approval, TODAY, self.path)
        with self.assertRaises(quarter.QuarterError):  # not finished yet
            quarter.figures(Jira(), 2027, 1, "MEJ", TODAY, self.path)
        published = quarter.figures(Jira(), 2027, 1, "MEJ", date(2027, 4, 7), self.path)
        self.assertEqual(published["figures"], {"MEJ-1": [0, 1]})
        with self.assertRaises(quarter.QuarterError):  # published figures are never edited
            quarter.figures(Jira(), 2027, 1, "MEJ", date(2027, 4, 7), self.path)

    def test_loaded_lists_explain_what_they_left_out_and_read_as_ready(self):
        baseline = {"approved": True, "baseline_id": "SYNTHETIC", "approval_ref": "SYNTHETIC"}
        boards = {}
        for board, key in (("JFM", "JFM-10"), ("MEJ", "MEJ-10")):
            goal = key[:-1]
            row = {"parent": goal, "goal": goal, "reason": "s", "approval": "s", "effective": "2026-10-07"}
            boards[board] = dict(baseline, tasks={key: row})
        self.path.write_text(json.dumps({"schema_version": 2, "quarters": {"2026-q4": {"boards": boards}}}))
        jira = Jira(epics=("JFM-1", "MEJ-1"))
        for board in ("JFM", "MEJ"):
            found = quarter.draft(jira, 2027, 1, board, TODAY)
            quarter.load(jira, found, found["digest"], "SYNTHETIC approval", TODAY, self.path)
        manifest = json.loads(self.path.read_text())
        left = manifest["quarters"]["2027-q1"]["boards"]["JFM"]["explanations"]
        self.assertEqual(sorted(left), ["JFM-11", "JFM-12", "JFM-13"])
        self.assertEqual(
            promotion.reconcile([{"key": k, "explanation": v} for k, v in left.items()])["unexplained"], []
        )
        result = quarter.check(jira, 2027, 1, TODAY, manifest)
        self.assertTrue(result["ready"], result)
        self.assertIn("publish the 2026-q4 figures", result["boards"]["JFM"]["later"][0])

    def test_the_daily_job_alerts_only_in_the_window_and_only_counts_reach_the_log(self):
        sent = []
        alert = lambda subject, details, key, once: sent.append((key, once))  # noqa: E731
        outside = datetime(2026, 12, 29, 9, tzinfo=promotion.CENTRAL)
        inside = datetime(2026, 12, 30, 9, tzinfo=promotion.CENTRAL)
        self.assertIsNone(quarter_due.run(outside, True, alert, Jira()))
        self.assertEqual(sorted(quarter_due.run(inside, False, alert, Jira())), ["gaps", "quarter", "ready"])
        self.assertEqual(sent, [])
        self.assertFalse(quarter_due.run(inside, True, alert, Jira())["ready"])
        self.assertEqual(sent, [(quarter_due.ALERT_KEY, True)])
        self.assertEqual(quarter_due.run(inside, True, alert, None)["status"], "error")
        self.assertIsNotNone(alert_registry.lookup(quarter_due.ALERT_KEY))

    def test_every_quarter_has_its_week_and_the_promotion_moves_on(self):
        self.assertEqual(quarter.due_for_check(date(2026, 12, 30)), (2027, 1))
        self.assertEqual(quarter.due_for_check(date(2027, 1, 6)), (2027, 1))
        self.assertEqual(quarter.due_for_check(date(2027, 3, 31)), (2027, 2))
        self.assertIsNone(quarter.due_for_check(date(2026, 12, 29)))
        self.assertIsNone(quarter.due_for_check(date(2027, 1, 7)))
        self.assertEqual(promotion.target(TODAY), (2027, 1))
        self.assertEqual(promotion.target(date(2027, 4, 7)), (2027, 2))


if __name__ == "__main__":
    unittest.main()
