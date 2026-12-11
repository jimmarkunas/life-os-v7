"""A calendar Meeting's two source-backed pointers (its Granola record and its accepted transcript page), exact matches only; fabricated rows, no real name or id."""

from datetime import datetime, timezone
import unittest

from lifeos.platform.graph import graph_life_live as live
from lifeos.platform.graph.graph_life_sources import life_records
from lifeos.platform.graph.graph_sources import SourceError
from tests.platform.test_graph_life_notes import ledger_row
from tests.platform.test_graph_life_sources import event

TODAY = "2026-12-05"
NOW = datetime(2026, 12, 5, 18, 0, tzinfo=timezone.utc)
LEDGER = [
    ledger_row("row-1", "Acme Robotics", "Director of Product", "KEY1"),
    ledger_row("row-2", "Globex", "VP", "KEY2"),
]
TITLE = "Follow up sync with Acme Robotics opportunity"
START = "2026-10-13T12:30:00-05:00"
EVENT = event("evt-1", TITLE, START)
NOTES = [{"job": "KEY1", "people": [], "rounds": [{"day": "2026-10-13", "page": "page-transcript-1"}]}]
GRANOLA = [{"id": "00000000-0000-4000-8000-000000000001", "start": START, "title": TITLE}]


def build(events=(EVENT,), notes=NOTES, granola=GRANOLA):
    excluded = {}
    nodes, edges = life_records(LEDGER, [], list(events), TODAY, excluded, notes, granola)
    return nodes, edges, excluded


def links(edges):
    return {
        (e["src"], e["dst"], e["basis"])
        for e in edges
        if e["type"] == "DOCUMENTED_IN" and e["src"].startswith("Meeting:")
    }


class Links(unittest.TestCase):
    def test_an_exact_match_links_the_transcript_page_and_the_granola_record_and_nothing_else(self):
        nodes, edges, excluded = build()
        meeting = next(n for n in nodes if n["kind"] == "Meeting")
        mine = {(d, b) for s, d, b in links(edges) if s == f"Meeting:{meeting['meet']}"}
        self.assertEqual({b for _, b in mine}, {"inferred", "confirmed"})
        confirmed = sorted(d for d, b in mine if b == "confirmed")
        self.assertEqual(len(confirmed), 2)
        self.assertTrue(
            confirmed[0].startswith("SourceRef:granola:") and confirmed[1].startswith("SourceRef:notion:transcript-")
        )
        self.assertEqual(sum(1 for e in edges if e["type"] == "ATTENDED"), 0)  # Granola and the round give no person
        self.assertEqual(
            {n["kind"] for n in nodes} - {"Company", "Role", "Page", "Goal", "Meeting", "SourceRef"}, set()
        )
        self.assertEqual((excluded["links_granola_unmatched"], excluded["links_transcript_unmatched"]), (0, 0))

    def test_no_link_unless_every_condition_matches(self):
        cases = {
            "title differs": dict(granola=[{**GRANOLA[0], "title": TITLE + " extra"}]),
            "start differs": dict(granola=[{**GRANOLA[0], "start": "2026-10-13T12:31:00-05:00"}]),
            "round on another day": dict(notes=[{**NOTES[0], "rounds": [{"day": "2026-10-14", "page": "p"}]}]),
            "round of another company": dict(notes=[{**NOTES[0], "job": "KEY2"}]),
            "round with an unknown job key": dict(notes=[{**NOTES[0], "job": "NOPE"}]),
        }
        for label, change in cases.items():
            nodes, edges, _ = build(**change)
            confirmed = {d for _, d, b in links(edges) if b == "confirmed"}
            self.assertEqual(len(confirmed), 1, label)
            if label.startswith(("title", "start")):
                self.assertTrue(all("transcript-" in d for d in confirmed), label)
            else:
                self.assertTrue(all("granola:" in d for d in confirmed), label)

    def test_two_events_that_both_match_leave_no_link_and_are_counted(self):
        other = event("evt-2", TITLE, START)
        _, edges, excluded = build(events=(EVENT, other))
        self.assertEqual({d for _, d, b in links(edges) if b == "confirmed"}, set())
        self.assertEqual((excluded["links_granola_ambiguous"], excluded["links_transcript_ambiguous"]), (1, 1))

    def test_a_round_or_record_that_is_gone_leaves_no_link_and_a_replay_is_identical(self):
        first = build()
        self.assertEqual(first, build())
        _, edges, _ = build(notes=[{**NOTES[0], "rounds": []}], granola=[])
        self.assertEqual({d for _, d, b in links(edges) if b == "confirmed"}, set())

    def test_a_malformed_round_or_granola_record_stops_the_read(self):
        for change in (
            dict(notes=[{**NOTES[0], "rounds": [{"day": "tomorrow", "page": "p"}]}]),
            dict(notes=[{**NOTES[0], "rounds": [{"day": "2026-10-13"}]}]),
            dict(granola=[{"id": "x"}]),
        ):
            with self.assertRaises(SourceError):
                build(**change)

    def test_no_title_or_id_is_in_the_output(self):
        nodes, edges, _ = build()
        text = repr(
            ([{k: v for k, v in n.items() if k != "name"} for n in nodes], edges)
        )  # a readable name lives only in `name`
        for secret in (TITLE, "page-transcript-1", GRANOLA[0]["id"], "evt-1"):
            self.assertNotIn(secret, text)
        self.assertIn(TITLE, {n.get("name") for n in nodes})


class Reads(unittest.TestCase):
    def reader(self, granola=None, calls=None):
        def read(operation, arguments):
            calls.append((operation, arguments))
            if operation == "calendar_events":
                day = arguments["time_min"][:10]
                found = [EVENT] if day in ("2026-10-13", "2026-10-14") else []
                if day == "2026-10-14":
                    found = [event("next-day", "Acme Robotics later", "2026-10-14T09:00:00-05:00")]
                return {"data": {"results": found, "has_more": False}}
            if granola is None:
                return {"ok": False, "error": "no_grant"}
            return {"data": {"meetings": GRANOLA if arguments["from_date"] == "2026-10-13" else [], "count": 1}}

        return read

    def load(self, notes=NOTES, granola=True):
        calls, excluded = [], {}
        rows = lambda source, body: {"results": LEDGER if source == "l" else [], "has_more": False}  # noqa: E731
        nodes, edges = live.live_life_records(
            rows, "l", "", self.reader(True if granola else None, calls), TODAY, NOW, excluded, lambda: notes
        )
        return nodes, edges, excluded, calls

    def test_an_old_round_reads_only_its_own_day_and_one_granola_search_and_links_both(self):
        nodes, edges, excluded, calls = self.load()
        extra = [
            c for c in calls if c[0] == "calendar_events" and c[1]["time_min"][:10] in ("2026-10-13", "2026-10-14")
        ]
        self.assertEqual(len(extra), 2)  # two UTC days for the one local day
        self.assertEqual(
            [c[1] for c in calls if c[0] == "granola_search"],
            [{"from_date": "2026-10-13", "to_date": "2026-10-13", "limit": 25}],
        )
        self.assertEqual(len([n for n in nodes if n["kind"] == "Meeting"]), 1)  # the next-day event is not kept
        self.assertEqual(len({d for _, d, b in links(edges) if b == "confirmed"}), 2)
        self.assertEqual((excluded["life_round_days_outside_window"], excluded["life_granola_unavailable"]), (1, 0))

    def test_the_ledger_rows_own_rounds_link_the_meeting_without_the_hiring_pipeline_page(self):
        calls, excluded = [], {}
        rows = lambda source, body: {"results": LEDGER if source == "l" else [], "has_more": False}  # noqa: E731
        nodes, edges = live.live_life_records(
            rows, "l", "", self.reader(True, calls), TODAY, NOW, excluded, None, lambda ledger: NOTES
        )
        self.assertEqual(len({d for _, d, b in links(edges) if b == "confirmed"}), 2)
        self.assertEqual(len([n for n in nodes if n["kind"] == "Meeting"]), 1)

    def test_a_gateway_with_no_granola_grant_still_links_the_transcript_and_is_counted(self):
        _, edges, excluded, _ = self.load(granola=False)
        self.assertEqual(
            [d for _, d, b in links(edges) if b == "confirmed"],
            [d for _, d, b in links(edges) if b == "confirmed" and "transcript-" in d],
        )
        self.assertEqual(excluded["life_granola_unavailable"], 1)

    def test_a_round_inside_the_window_is_not_read_again_and_no_round_means_no_extra_read(self):
        _, _, excluded, calls = self.load(notes=[{**NOTES[0], "rounds": [{"day": "2026-12-01", "page": "p"}]}])
        self.assertEqual(excluded["life_round_days_outside_window"], 0)
        self.assertEqual(len([c for c in calls if c[0] == "calendar_events"]), live.DAYS_BACK + live.DAYS_AHEAD)
        _, _, _, calls = self.load(notes=[{"job": "KEY1", "people": [], "rounds": []}])
        self.assertEqual([c for c in calls if c[0] == "granola_search"], [])


if __name__ == "__main__":
    unittest.main()
