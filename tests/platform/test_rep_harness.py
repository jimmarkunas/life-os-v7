"""(synthetic): tools/rep_harness.py parses the gateway journal per client, judges a rep, and records reps one at a time."""

import importlib.util
import json
import os
import pathlib
import tempfile
import unittest
from datetime import datetime
from zoneinfo import ZoneInfo

PATH = pathlib.Path(__file__).resolve().parents[2] / "tools" / "rep_harness.py"
spec = importlib.util.spec_from_file_location("rep_harness", PATH)
H = importlib.util.module_from_spec(spec)
spec.loader.exec_module(H)

UTC = ZoneInfo("UTC")


def line(stamp, client, tool, outcome):
    doc = {"client": client, "tool": "buzz_read:" + tool, "outcome": outcome, "path": "first_class"}
    return f"{stamp} lifeos-edge-01 python3[1]: {json.dumps(doc)}"


JOURNAL = "\n".join(
    [
        line("2026-12-14T10:16:05+00:00", "chatgpt", "buzz_capabilities", "ok"),
        line("2026-12-14T10:16:20+00:00", "chatgpt", "ask_sources", "ok"),
        line("2026-12-14T10:16:21+00:00", "claude", "memory_recall", "ok"),
        line("2026-12-14T10:16:22+00:00", "chatgpt", "server/discover", "ok"),
        "2026-12-14T10:16:23+00:00 lifeos-edge-01 python3[1]: not json {",
    ]
)


class Parse(unittest.TestCase):
    def test_only_the_named_client_counts_and_times_are_central(self):
        rows = H.parse_journal(JOURNAL)
        self.assertEqual(
            [(r["tool"], r["outcome"]) for r in rows], [("buzz_capabilities", "ok"), ("ask_sources", "ok")]
        )
        self.assertEqual(H.clock(rows[0]["t"]), "4:16:05 AM")


class Judge(unittest.TestCase):
    rows = [{"tool": "ask_sources", "outcome": "ok"}]

    def test_pass_needs_expected_tool_ok_and_the_must_have_word(self):
        self.assertEqual(H.judge("A", "Ted is the Bytalos co-founder", self.rows)[0], "PASS")
        self.assertEqual(H.judge("A", "nobody I know", self.rows)[0], "FAIL")
        self.assertEqual(H.judge("A", "Ted", [{"tool": "memory_recall", "outcome": "ok"}])[0], "FAIL")
        self.assertEqual(H.judge("A", "Ted", [{"tool": "ask_sources", "outcome": "invalid_argument"}])[0], "FAIL")

    def test_no_answer_no_journal_or_a_platform_error_is_inconclusive_never_pass(self):
        self.assertEqual(H.judge("A", "", self.rows)[0], "INCONCLUSIVE")
        self.assertEqual(H.judge("A", "Ted", [])[0], "INCONCLUSIVE")
        self.assertEqual(H.judge("A", "Error in message stream", self.rows)[0], "INCONCLUSIVE")
        self.assertEqual(H.judge("A", "No response from ChatGPT. Check your connection.", self.rows)[0], "INCONCLUSIVE")


class Ledger(unittest.TestCase):
    def test_a_rep_is_started_then_finished_with_its_window_journal(self):
        with tempfile.TemporaryDirectory() as tmp:
            H.RUNS = tmp
            start = datetime(2026, 12, 14, 4, 16, 0, tzinfo=H.CENTRAL)
            end = datetime(2026, 12, 14, 4, 16, 40, tzinfo=H.CENTRAL)
            self.assertIn("Ted Davis", H.start_rep("r1", "A", 1, now=start))
            rec = H.finish_rep("r1", "A", 1, "Ted, Bytalos co-founder", fetch=lambda b, e: JOURNAL, now=end, settle=0)
            self.assertEqual((rec["start_ct"], rec["end_ct"], rec["result"]), ("4:16:00 AM", "4:16:40 AM", "PASS"))
            self.assertEqual(rec["journal"], ["4:16:05 AM buzz_capabilities ok", "4:16:20 AM ask_sources ok"])
            self.assertIn("A exact identity | 1 | 1 | 0 | 0", H.summary("r1"))
            self.assertTrue(os.path.exists(os.path.join(tmp, "r1.jsonl")))

    def test_ingest_gives_each_rep_only_its_own_window_of_one_journal_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            H.RUNS = tmp
            t0 = datetime(2026, 12, 14, 4, 16, 0, tzinfo=H.CENTRAL).timestamp() * 1000
            reps = [
                {"rep": 1, "start_ms": t0, "end_ms": t0 + 30000, "answer": "Ted at Bytalos"},
                {"rep": 2, "start_ms": t0 + 60000, "end_ms": t0 + 90000, "answer": "Ted at Bytalos"},
            ]
            first, second = H.ingest("r4", "A", reps, fetch=lambda b, e: JOURNAL, settle=0)
            self.assertEqual((first["result"], first["journal"][-1]), ("PASS", "4:16:20 AM ask_sources ok"))
            self.assertEqual((second["result"], second["journal"]), ("INCONCLUSIVE", []))

    def test_finishing_a_rep_that_never_started_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            H.RUNS = tmp
            with self.assertRaises(SystemExit):
                H.finish_rep("r2", "A", 1, "x", fetch=lambda b, e: "", settle=0)

    def test_reps_cycle_the_class_questions_and_run_in_order(self):
        self.assertEqual(H.question("A", 1), H.question("A", 5))
        with tempfile.TemporaryDirectory() as tmp:
            H.RUNS = tmp
            H.run_class("r3", "G", 2, "cat >/dev/null; echo 'Ted answer'", fetch=lambda b, e: JOURNAL, settle=0)
            reps = [r["rep"] for r in H.read_ledger("r3")]
            self.assertEqual(reps, [1, 2])


if __name__ == "__main__":
    unittest.main()
