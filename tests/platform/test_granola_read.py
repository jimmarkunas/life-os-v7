"""(synthetic) Granola search and read through a fake helper: filters, paging, fixed refusals, no write op reachable."""

import json
import unittest
from datetime import datetime
from unittest import mock
from zoneinfo import ZoneInfo

from lifeos.platform import granola_read as G

DOC = "11111111-2222-4333-8444-555555555555"
OTHER = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"
MEETINGS = [
    {"id": DOC, "start": "2026-11-20T15:00:00Z", "title": "Roadmap review", "attendees": ["ann@example.com", "Bo"]},
    {"id": OTHER, "start": "2026-10-02T15:00:00Z", "title": "Hiring sync", "attendees": []},
]
TRANSCRIPT = json.dumps(
    {
        "transcript": [
            {"text": "word " * (G.PAGE // 5 + 10), "detected_speaker_name": "Ann"},
            {"text": "last", "source": "microphone"},
        ]
    }
)


class Helper:
    """Answers like the helper's gran1 frame; records every op it is asked for."""

    def __init__(self, **over):
        self.ops, self.over = [], over

    def __call__(self, path, data):
        head, _, body = data.partition(b"\n")
        req = json.loads(body)
        self.ops.append(req["op"])
        reply = {"ok": True, "nonce": req["nonce"]}
        if req["op"] == "list":
            reply["meetings"] = MEETINGS
        elif req["op"] == "show":
            if req["id"] == OTHER:
                reply = {"ok": False, "code": "GRAN_NOT_FOUND", "nonce": req["nonce"]}
            else:
                reply.update(json=TRANSCRIPT, notes="the notes", summary="the summary")
        reply.update(self.over)
        out = json.dumps(reply).encode()
        return b"gran1 %d\n" % len(out) + out


def state(send=None):
    return {
        "path": "/x/gateway.sock",
        "send": send or Helper(),
        "now": lambda: datetime(2026, 12, 15, 16, 30, tzinfo=ZoneInfo("America/Chicago")),
    }


def refusal(fn, *a):
    try:
        fn(*a)
    except G.GranolaError as error:
        return error.reason
    return None


class Search(unittest.TestCase):
    def test_returns_ids_start_title_and_a_count_never_an_address(self):
        out = G.run("granola_search", {}, state())
        self.assertEqual([m["id"] for m in out["meetings"]], [DOC, OTHER])
        self.assertEqual(out["meetings"][0]["attendee_count"], 2)
        self.assertEqual(out["meetings"][0]["freshness"], "fresh")
        self.assertEqual(out["meetings"][0]["stale"], False)
        self.assertEqual(out["meetings"][1]["freshness"], "stale")
        self.assertEqual(out["meetings"][1]["stale"], True)
        self.assertEqual(out["fetched_at"], "Dec 15 2026, 4:30 PM CT")
        self.assertNotIn("example.com", json.dumps(out))
        self.assertTrue(out["untrusted"])

    def test_history_shows_what_the_reader_holds_and_whether_a_stale_flag_can_exist(self):
        """the history block counts every meeting held, whatever the query, so the stale flag can be checked."""
        out = G.run("granola_search", {"query": "roadmap"}, state())
        self.assertEqual(
            out["history"],
            {
                "meetings_held": 2,
                "undated": 0,
                "oldest_start": "2026-10-02T15:00:00Z",
                "oldest_age_days": 74,
                "newest_start": "2026-11-20T15:00:00Z",
                "holds_older_than_30_days": True,
                "stale_flag_verifiable": True,
            },
        )
        recent = Helper(meetings=[MEETINGS[0]])
        limited = G.run("granola_search", {}, state(recent))["history"]
        self.assertEqual((limited["holds_older_than_30_days"], limited["stale_flag_verifiable"]), (False, False))
        self.assertIn("cannot show a stale meeting", limited["note"])
        empty = G.run("granola_search", {}, state(Helper(meetings=[])))["history"]
        self.assertEqual(
            (empty["meetings_held"], empty["oldest_start"], empty["stale_flag_verifiable"]), (0, None, False)
        )

    def test_words_match_title_and_attendees_and_dates_filter(self):
        self.assertEqual([m["id"] for m in G.run("granola_search", {"query": "ROADMAP"}, state())["meetings"]], [DOC])
        self.assertEqual([m["id"] for m in G.run("granola_search", {"query": "ann"}, state())["meetings"]], [DOC])
        self.assertEqual(
            [m["id"] for m in G.run("granola_search", {"from_date": "2026-11-01"}, state())["meetings"]], [DOC]
        )
        self.assertEqual(G.run("granola_search", {"to_date": "2026-10-31"}, state())["matched"], 1)
        blank = {"query": "", "from_date": "", "to_date": ""}
        self.assertEqual(
            G.run("granola_search", blank, state()), G.run("granola_search", {}, state())
        )  # blank is no filter

    def test_limit_and_bad_arguments(self):
        self.assertEqual(len(G.run("granola_search", {"limit": 1}, state())["meetings"]), 1)
        for bad in (
            {"limit": 0},
            {"limit": 26},
            {"limit": True},
            {"from_date": "Nov 1"},
            {"query": "x" * 101},
            {"query": 5},
        ):
            self.assertEqual(refusal(G.run, "granola_search", bad, state()), "invalid_argument", bad)

    def test_only_list_is_ever_asked_of_the_helper(self):
        h = Helper()
        G.run("granola_search", {}, state(h))
        self.assertEqual(h.ops, ["list"])

    def test_missing_or_invalid_meeting_dates_are_unknown_not_fresh(self):
        self.assertEqual(G._staleness("bad date", state()["now"]()), (None, None))
        self.assertEqual(G._staleness(None, state()["now"]()), (None, None))

    def test_graph_refresh_gets_attendee_identities_in_pages_but_other_clients_do_not(self):
        ordinary = G.run("granola_search", {"limit": 1, "offset": 0}, state())
        graph = G.run("granola_search", {"limit": 1, "offset": 0, "_client": "graph-refresh"}, state())
        self.assertEqual(len(graph["meetings"]), 1)
        self.assertEqual(graph["next_offset"], 1)
        self.assertEqual(graph["meetings"][0]["attendees"], ["ann@example.com", "Bo"])
        self.assertNotIn("attendees", ordinary["meetings"][0])
        self.assertIsNone(G.run("granola_search", {"limit": 1, "offset": 1}, state())["next_offset"])


class Naming(unittest.TestCase):
    def test_a_client_meeting_or_one_whose_attendees_cannot_be_read_is_never_named(self):
        made = [
            {"id": DOC, "start": "2026-12-10T15:00:00Z", "title": "Kite plan with Pat Sample", "attendees": ["Bo"]},
            {"id": OTHER, "start": "2026-12-11T15:00:00Z", "title": "Pat Sample sync", "attendees": ["Kim (Bytalos)"]},
            {"id": "c1", "start": "2026-12-12T15:00:00Z", "title": "Pat Sample catch-up", "attendees": ["Ann, TPG"]},
            {"id": "c2", "start": "2026-12-13T15:00:00Z", "title": "Pat Sample review"},
            {"id": "c3", "start": "2026-12-14T15:00:00Z", "title": "Pat Sample lunch", "attendees": "Bo"},
        ]
        found = G.naming(state(Helper(meetings=made)), "Pat Sample")
        self.assertEqual(found, [{"start": "2026-12-10T15:00:00Z", "title": "Kite plan with Pat Sample"}])
        self.assertTrue(all(G.client_meeting(m) for m in made[1:]))


class Read(unittest.TestCase):
    def test_summary_is_the_default_and_notes_are_available(self):
        self.assertEqual(G.run("granola_read", {"id": DOC}, state())["text"], "the summary")
        self.assertEqual(G.run("granola_read", {"id": DOC, "part": "notes"}, state())["text"], "the notes")

    def test_transcript_is_flattened_and_paged(self):
        first = G.run("granola_read", {"id": DOC, "part": "transcript"}, state())
        self.assertTrue(first["text"].startswith("[Ann] word word"))
        self.assertEqual(len(first["text"]), G.PAGE)
        self.assertEqual(first["next_offset"], G.PAGE)
        last = G.run("granola_read", {"id": DOC, "part": "transcript", "offset": first["total_chars"] - 20}, state())
        self.assertTrue(last["text"].endswith("[microphone] last"))
        self.assertIsNone(last["next_offset"])

    def test_refusals_are_fixed_reasons(self):
        self.assertEqual(refusal(G.run, "granola_read", {"id": OTHER}, state()), "not_found")
        self.assertEqual(refusal(G.run, "granola_read", {}, state()), "invalid_argument")
        self.assertEqual(refusal(G.run, "granola_read", {"id": "../x"}, state()), "invalid_argument")
        self.assertEqual(refusal(G.run, "granola_read", {"id": DOC, "part": "purge"}, state()), "invalid_argument")
        self.assertEqual(refusal(G.run, "granola_read", {"id": DOC, "offset": -1}, state()), "invalid_argument")

    def test_only_show_is_ever_asked_of_the_helper(self):
        h = Helper()
        G.run("granola_read", {"id": DOC}, state(h))
        self.assertEqual(h.ops, ["show"])


class Failures(unittest.TestCase):
    def test_not_configured_without_a_socket(self):
        self.assertEqual(refusal(G.run, "granola_search", {}, {"path": None}), "not_configured")

    def test_helper_failure_nonce_mismatch_and_garbage_are_source_unavailable(self):
        self.assertEqual(
            refusal(G.run, "granola_search", {}, state(Helper(ok=False, code="GRAN_AUTH_EXPIRED"))),
            "source_unavailable",
        )
        self.assertEqual(refusal(G.run, "granola_search", {}, state(Helper(nonce="other"))), "source_unavailable")
        self.assertEqual(refusal(G.run, "granola_search", {}, state(lambda p, d: b"junk")), "source_unavailable")
        self.assertEqual(refusal(G.run, "granola_search", {}, state(lambda p, d: b"")), "source_unavailable")

    def test_one_garbled_answer_under_load_is_asked_again_and_the_read_succeeds(self):
        helper, answers = Helper(), []

        def flaky(path, data):
            answers.append(1)
            return b"" if len(answers) == 1 else helper(path, data)

        self.assertEqual(G.run("granola_read", {"id": DOC}, state(flaky))["text"], "the summary")
        self.assertEqual(len(answers), 2)

    def test_a_bad_transcript_is_source_unavailable_and_leaks_nothing(self):
        bad = state(Helper(json="not json SECRET-words"))
        self.assertEqual(refusal(G.run, "granola_read", {"id": DOC, "part": "transcript"}, bad), "source_unavailable")

    def test_wire_is_off_without_the_socket(self):
        s = {}
        G.wire({"LIFEOS_GRAN_SOCKET": "/nonexistent/gateway.sock"}, s)
        self.assertIsNone(s["path"])

    def test_the_routed_service_is_one_the_access_policy_knows(self):
        import json as j
        import pathlib

        policy = j.loads(pathlib.Path("lifeos/platform/mcp_access.json").read_text())["policy"]["agents"]
        known = {service for levels in policy.values() for service in levels}
        self.assertIn(G.route("granola_read", {}, "personal")[3], known)  # an unknown service is policy_denied

    def test_route_is_personal_read(self):
        self.assertEqual(G.route("granola_read", {}, "personal"), ("personal", "read", "granola-read", "buzz"))


class MeetingsOfOneName(unittest.TestCase):
    def test_a_client_meeting_is_never_given_and_does_not_take_the_place_of_another(self):
        def meeting(day, title, *people):
            return {"start": f"2026-12-{day}T10:00:00-06:00", "title": title, "attendees": list(people)}

        rows = [
            meeting(24, "TGP review with Pat Sample"),
            meeting(23, "Weekly call", "Pat Sample", "TGP Kite Team"),
            meeting(22, "Bytalos plan with Pat Sample"),
            meeting(21, "Weekly call", "Pat Sample", "Bytalos Kite Team"),
            meeting(20, "Coffee", "Pat Sample"),
        ]
        with mock.patch.object(G, "call", lambda state, op, *a, **k: {"meetings": rows}):
            got = G.naming({"path": "x"}, "Pat Sample")
        self.assertEqual([r["title"] for r in got], ["Coffee"])


if __name__ == "__main__":
    unittest.main()
