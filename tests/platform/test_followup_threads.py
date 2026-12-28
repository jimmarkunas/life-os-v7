import unittest
from datetime import datetime, timezone

from lifeos.platform.followup_threads import describe_thread, person_in, switched_on


class FollowupThreadsTests(unittest.TestCase):
    def test_thread_read_contains_governed_projection_and_ct_freshness(self):
        result = describe_thread(
            {
                "thread_id": "a" * 64,
                "klass": "owed",
                "owner": "jim",
                "state": "needs_action",
                "effective_checkpoint": "2026-12-15T19:00:00Z",
                "source_refs": ["https://example.com/source"],
                "resolution": "open",
            },
            datetime(2026, 12, 16, 1, 2, tzinfo=timezone.utc),
        )

        self.assertEqual(
            result,
            {
                "id": "a" * 64,
                "class": "owed",
                "direction": "owed_by_jim",
                "owner": "jim",
                "next_move": "act",
                "checkpoint_due": "2026-12-15T19:00:00Z",
                "state": "needs_action",
                "source_refs": ["https://example.com/source"],
                "freshness_ct": "12/15 · 7:02 PM CT",
            },
        )

    def test_a_commitment_names_its_person_as_a_guess_and_says_how_sure_the_date_is(self):
        thread = {
            "thread_id": "c" * 64,
            "klass": "waiting",
            "owner": "external",
            "state": "waiting",
            "effective_checkpoint": "2027-01-04T18:00:00Z",
            "source_refs": ["https://example.com/source"],
            "outcome": "Sam: the signed form",
            "checkpoint_basis": "source",
            "overridden": False,
        }
        when = datetime(2026, 12, 16, 1, 2, tzinfo=timezone.utc)
        read = describe_thread(thread, when)
        self.assertEqual(
            [read[k] for k in ("direction", "person", "person_basis", "date_basis")],
            ["owed_to_jim", "Sam", "guess", "source"],
        )
        self.assertEqual(
            (read["words"], read["due"], read["seen"]), ("Sam: the signed form", "2027-01-04T18:00:00Z", "unknown")
        )
        words = [
            "the deck to Alex",
            "with Robin about the plan",
            "Sam the signed form",
            "Review the budget",
            "approval",
        ]
        self.assertEqual([person_in(w) for w in words], ["Alex", "Robin", "Sam", None, None])
        unknown = describe_thread({**thread, "outcome": "approval", "effective_checkpoint": ""}, when)
        self.assertEqual(
            (unknown["person"], unknown["person_basis"], unknown["date_basis"]), (None, "unknown", "unknown")
        )
        self.assertFalse(switched_on({}))

    def test_a_commitment_row_carries_the_day_it_was_seen_the_owner_when_jim_owes_and_a_review_label(self):
        thread = {
            "thread_id": "f" * 64,
            "klass": "owed",
            "owner": "jim",
            "state": "review",
            "effective_checkpoint": "",
            "source_refs": ["https://example.com/source"],
            "outcome": "book the venue",
            "checkpoint_basis": "",
            "first_seen": "2026-12-19T02:30:00Z",  # an evening meeting in Central time
            "overridden": False,
        }
        read = describe_thread(thread, datetime(2026, 12, 28, tzinfo=timezone.utc))
        self.assertEqual(
            [read[k] for k in ("person", "person_basis", "words", "seen", "due", "confirmed")],
            ["Jim", "owner", "book the venue", "2026-12-18", "unknown", "not confirmed by Jim"],
        )
        email = describe_thread(
            {**thread, "outcome": "Email Pat Sample: plan detail", "state": "needs_action"}, datetime(2026, 12, 28)
        )
        self.assertEqual((email["person"], email["person_basis"]), ("Pat Sample", "guess"))  # owed to Pat, not Jim
        self.assertEqual(
            [
                person_in(w)
                for w in (
                    "Send resume to Pat",
                    "Call Dana about the lease",
                    "Meet with Robin Hale",
                    "Email the team: notes",
                )
            ],
            ["Pat", "Dana", "Robin Hale", None],
        )
        named = describe_thread(
            {**thread, "outcome": "the deck to Alex", "state": "needs_action"}, datetime(2026, 12, 28)
        )
        self.assertEqual((named["person"], named["person_basis"]), ("Alex", "guess"))
        self.assertNotIn("confirmed", named)
        held = describe_thread({**thread, "outcome": "the Bytalos deck"}, datetime(2026, 12, 28))
        self.assertEqual((held["person"], held["words"], held["words_left_out"]), (None, None, True))
        self.assertNotIn("Bytalos", str(held))

    def test_a_mail_prefix_or_words_the_graph_leaves_out_name_nobody(self):
        self.assertEqual([person_in(w) for w in ("Re: the budget", "Fwd: plan", "Fw: plan", "Subject: x")], [None] * 4)
        thread = {
            "thread_id": "d" * 64,
            "klass": "waiting",
            "owner": "external",
            "state": "waiting",
            "source_refs": ["https://example.com/source"],
            "outcome": "Sam: TGP invoice",
        }
        read = describe_thread(thread, datetime(2026, 12, 16, tzinfo=timezone.utc))
        self.assertEqual((read["person"], read["person_basis"]), (None, "unknown"))

    def test_a_personal_thread_that_names_bytalos_names_nobody(self):
        thread = {
            "thread_id": "e" * 64,
            "klass": "waiting",
            "owner": "external",
            "state": "waiting",
            "source_refs": ["https://example.com/source"],
            "outcome": "Sam: the Bytalos deck",
        }
        read = describe_thread(thread, datetime(2026, 12, 16, tzinfo=timezone.utc))
        self.assertEqual((read["person"], read["person_basis"]), (None, "unknown"))

    def test_ambiguous_owner_requires_review(self):
        result = describe_thread(
            {
                "thread_id": "b" * 64,
                "klass": "waiting",
                "owner": "ambiguous",
                "state": "review",
                "effective_checkpoint": "",
                "source_refs": ["https://example.com/source"],
                "resolution": "open",
            },
            datetime(2026, 12, 16, 1, 2, tzinfo=timezone.utc),
        )
        self.assertEqual(result["direction"], "ambiguous")
        self.assertEqual(result["next_move"], "review")
        self.assertIsNone(result["checkpoint_due"])


if __name__ == "__main__":
    unittest.main()
