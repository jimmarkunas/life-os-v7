"""(synthetic): typed weekly counts reconcile additively with newly found activities."""

import unittest
from datetime import date, datetime, timedelta, timezone

from lifeos.megibow import classify as C, reconcile as R, weekly
from lifeos.megibow.windows import CHI

WEEK = date(2026, 11, 2)
T0 = datetime(2026, 11, 4, 12, 0, tzinfo=CHI)
OUT = C.OUTREACH


def row(typed, activity=OUT):
    return {
        "stored": None,
        "over": {a: (typed if a == activity else None) for a in C.ACTIVITIES},
        "source": "Typed",
        "id": "x",
        "revision": "row-rev-1",
    }


def keys(*names, at=T0):
    return {n: at for n in names}


def step(typed, found, states, now, cutover=date(2026, 10, 5)):
    extra, changed, review = R.run({WEEK: row(typed)}, {(WEEK, OUT): found}, states, now, cutover)
    states = {**states, **changed}
    return extra.get(WEEK, {}).get(OUT, 0), states, sum(n for _, _, n in review)


class Additive(unittest.TestCase):
    def test_typed_two_plus_two_distinct_new_activities_is_four(self):
        extra, states, _ = step(2, {}, {}, T0)
        later = T0 + timedelta(hours=2)
        extra, states, _ = step(2, keys("a", "b", at=later - timedelta(minutes=5)), states, later)
        self.assertEqual(extra, 2)
        shown, _ = weekly.shown(WEEK, date(2026, 11, 9), row(2), None, {OUT: extra})
        self.assertEqual(shown[OUT], 4)

    def test_replaying_the_same_evidence_leaves_four_and_one_more_makes_five(self):
        _, states, _ = step(2, {}, {}, T0)
        later = T0 + timedelta(hours=2)
        found = keys("a", "b", at=later)
        for _ in range(3):
            extra, states, _ = step(2, found, states, later)
        self.assertEqual(extra, 2)
        extra, states, _ = step(2, {**found, "c": later}, states, later + timedelta(hours=1))
        self.assertEqual(extra, 3)

    def test_added_activities_survive_leaving_the_evidence_window(self):
        _, states, _ = step(2, {}, {}, T0)
        later = T0 + timedelta(hours=2)
        _, states, _ = step(2, keys("a", "b", at=later), states, later)
        extra, _, _ = step(2, {}, states, later + timedelta(days=90))
        self.assertEqual(extra, 2)

    def test_first_sight_with_existing_detections_is_ambiguous_not_added(self):
        extra, states, review = step(3, keys("a", "b"), {}, T0)
        self.assertEqual((extra, review), (0, 2))
        extra, states, review = step(3, keys("a", "b"), states, T0 + timedelta(hours=1))
        self.assertEqual((extra, review), (0, 2))  # a replay never settles it

    def test_a_correction_rebaselines_and_clears_the_review(self):
        _, states, _ = step(3, keys("a", "b"), {}, T0)
        extra, states, review = step(5, keys("a", "b"), states, T0 + timedelta(hours=1))
        self.assertEqual((extra, review), (0, 2))

    def test_explicit_resolution_acknowledges_current_ambiguous_keys_once(self):
        found = keys("a", "b")
        _, states, review = step(3, found, {}, T0)
        self.assertEqual(review, 2)
        resolved_row = row(3)
        resolved_row["resolve"] = True
        extra, changed, review_items = R.run(
            {WEEK: resolved_row}, {(WEEK, OUT): found}, states, T0 + timedelta(hours=1), date(2026, 10, 5)
        )
        states = {**states, **changed}
        self.assertEqual((extra, review_items), ({}, []))
        replay, _, replay_review = R.run(
            {WEEK: row(3)}, {(WEEK, OUT): found}, states, T0 + timedelta(hours=2), date(2026, 10, 5)
        )
        self.assertEqual((replay, replay_review), ({}, []))

    def test_replayed_confirmation_does_not_resolve_new_backfilled_evidence(self):
        _, states, _ = step(3, keys("a", "b"), {}, T0)
        resolved = row(3)
        resolved["resolve"] = True
        resolved["revision"] = "confirmation-rev-2"
        _, changed, review = R.run(
            {WEEK: resolved}, {(WEEK, OUT): keys("a", "b")}, states, T0 + timedelta(hours=1), date(2026, 10, 5)
        )
        self.assertEqual(review, [])
        states.update(changed)

        retry = row(3)
        retry["resolve"] = True
        retry["revision"] = "confirmation-rev-2"
        found = keys("a", "b") | keys("backfilled", at=T0 - timedelta(days=1))
        extra, changed, review = R.run(
            {WEEK: retry}, {(WEEK, OUT): found}, states, T0 + timedelta(hours=2), date(2026, 10, 5)
        )
        self.assertEqual(extra, {})
        self.assertEqual(review, [(WEEK, OUT, 1)])

    def test_confirmation_with_a_changed_manual_input_revision_fails_closed(self):
        _, states, _ = step(3, keys("a", "b"), {}, T0)
        resolved = row(3)
        resolved["resolve"] = True
        resolved["revision"] = "confirmation-rev-2"
        _, changed, _ = R.run(
            {WEEK: resolved}, {(WEEK, OUT): keys("a", "b")}, states, T0 + timedelta(hours=1), date(2026, 10, 5)
        )
        states.update(changed)

        corrected = row(4)
        corrected["resolve"] = True
        corrected["revision"] = "confirmation-rev-3"
        with self.assertRaisesRegex(Exception, "MEGIBOW_RECON_RESOLUTION_STALE"):
            R.run(
                {WEEK: corrected},
                {(WEEK, OUT): keys("a", "b")},
                states,
                T0 + timedelta(hours=2),
                date(2026, 10, 5),
            )
        cleared = row(None)
        cleared["resolve"] = True
        cleared["revision"] = "confirmation-rev-4"
        with self.assertRaisesRegex(Exception, "MEGIBOW_RECON_RESOLUTION_STALE"):
            R.run(
                {WEEK: cleared},
                {(WEEK, OUT): keys("a", "b")},
                states,
                T0 + timedelta(hours=2),
                date(2026, 10, 5),
            )

    def test_unchecked_control_discards_old_confirmation_for_a_later_explicit_review(self):
        _, states, _ = step(3, keys("a", "b"), {}, T0)
        resolved = row(3)
        resolved["resolve"] = True
        resolved["revision"] = "confirmation-rev-2"
        _, changed, _ = R.run(
            {WEEK: resolved}, {(WEEK, OUT): keys("a", "b")}, states, T0 + timedelta(hours=1), date(2026, 10, 5)
        )
        states.update(changed)
        _, changed, _ = R.run(
            {WEEK: row(3)},
            {(WEEK, OUT): keys("a", "b", "later", at=T0 - timedelta(days=1))},
            states,
            T0 + timedelta(hours=2),
            date(2026, 10, 5),
        )
        states.update(changed)
        confirmed_again = row(3)
        confirmed_again["resolve"] = True
        confirmed_again["revision"] = "confirmation-rev-4"
        extra, changed, review = R.run(
            {WEEK: confirmed_again},
            {(WEEK, OUT): keys("a", "b", "later", at=T0 - timedelta(days=1))},
            states,
            T0 + timedelta(hours=3),
            date(2026, 10, 5),
        )
        self.assertEqual((extra, review), ({}, []))

    def test_manual_count_correction_does_not_silently_rebaseline_ambiguous_evidence(self):
        _, states, _ = step(2, {}, {}, T0)
        later = T0 + timedelta(hours=2)
        _, states, _ = step(2, keys("a", "b", at=later), states, later)
        extra, states, review = step(3, keys("a", "b", at=later), states, later + timedelta(hours=1))
        self.assertEqual((extra, review), (0, 2))

    def test_backfilled_evidence_older_than_the_typed_value_is_review_not_total(self):
        _, states, _ = step(2, {}, {}, T0)
        later = T0 + timedelta(hours=2)
        extra, _, review = step(2, keys("late", at=T0 - timedelta(days=1)), states, later)
        self.assertEqual((extra, review), (0, 1))

    def test_typed_zero_is_a_number_and_blank_is_not(self):
        _, states, _ = step(0, {}, {}, T0)
        later = T0 + timedelta(hours=2)
        extra, _, _ = step(0, keys("a", at=later), states, later)
        self.assertEqual(extra, 1)
        self.assertEqual(weekly.shown(WEEK, date(2026, 11, 9), row(0), None, {OUT: 1})[0][OUT], 1)
        extra, _, _ = R.run({WEEK: row(None)}, {(WEEK, OUT): keys("a", at=later)}, {}, later, date(2026, 10, 5))
        self.assertEqual(extra, {})

    def test_clearing_the_typed_value_then_retyping_starts_again(self):
        _, states, _ = step(2, {}, {}, T0)
        _, states, _ = step(None, {}, states, T0 + timedelta(hours=1))
        self.assertIsNone(next(iter(states.values()))["manual"])
        extra, _, review = step(2, keys("a"), states, T0 + timedelta(hours=2))
        self.assertEqual((extra, review), (0, 1))

    def test_imported_history_before_the_cutover_stays_as_typed(self):
        extra, changed, review = R.run({WEEK: row(2)}, {(WEEK, OUT): keys("a")}, {}, T0, date(2026, 11, 9))
        self.assertEqual((extra, changed, review), ({}, {}, []))

    def test_timezones_do_not_change_the_order(self):
        _, states, _ = step(2, {}, {}, T0)
        utc = (T0 + timedelta(minutes=30)).astimezone(timezone.utc)
        extra, _, _ = step(2, {"a": utc}, states, T0 + timedelta(hours=1))
        self.assertEqual(extra, 1)


class Summary(unittest.TestCase):
    def test_the_all_time_row_is_never_an_input_and_is_kept_in_step(self):
        class Client:
            def __init__(self):
                self.rows, self.calls = [], []

            def call(self, method, path, body=None):
                return {"properties": {n: {"type": t} for n, t in weekly.FIELDS.items()}}

            def query_data_source(self, source_id, body):
                return {"results": self.rows, "has_more": False}

            def call_once(self, method, path, body=None):
                self.calls.append("create")
                self.rows.append({"id": "s", "properties": body["properties"]})

            def update_page_properties(self, page_id, props):
                self.calls.append("update")
                self.rows[0]["properties"].update(props)

        client = Client()
        lifetime = {a: 3 for a in C.ACTIVITIES}
        weeks, _ = weekly.read(client, "db")
        self.assertEqual(weekly.sync_summary(client, "db", weeks, lifetime, True), "created")
        weeks, ignored = weekly.read(client, "db")
        self.assertEqual((dict(weeks), ignored), ({}, 0))  # excluded from aggregation, not "ignored"
        self.assertEqual(weekly.sync_summary(client, "db", weeks, lifetime, True), "same")
        self.assertEqual(weekly.sync_summary(client, "db", weeks, {a: 4 for a in C.ACTIVITIES}, True), "updated")
        self.assertEqual(client.calls, ["create", "update"])
        self.assertEqual(weekly.sync_summary(client, "db", weeks, {a: 9 for a in C.ACTIVITIES}, False), "same")


if __name__ == "__main__":
    unittest.main()
