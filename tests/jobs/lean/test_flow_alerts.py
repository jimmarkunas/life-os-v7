"""The Jobs alerts: counts in, alerts out (detect), the counts read from the store (gather), the daily evidence, and
the live stage that pushes each alert once and records what was delivered.
"""

import datetime as dt
import unittest
from unittest import mock

from lifeos.jobs import alerts as jobs_alerts, daily
from lifeos.platform import alerts
from tests.lean import Db, make, rows

NOW = dt.datetime(2026, 10, 25, 12, 0)
QUIET = {"published_24h": 5, "sources_failing": 0, "stuck_jobs": 0}


def day(back):
    return (NOW.date() - dt.timedelta(days=back)).isoformat()


def keys(found):
    return sorted(a.key for a in found)


class Detect(unittest.TestCase):
    def test_each_condition_raises_its_own_alert_with_a_stable_key_and_severity(self):
        failing_days = {
            "board_reads": {day(0): 200},
            "board_failed": {day(0): 80},
            "search_calls": {day(0): 30},
            "search_failed": {day(0): 15},
            "hold_total": {day(2): 30, day(1): 36, day(0): 44},
            "hold_touched_24h": {day(0): 0},
        }

        def check(case, counts, expected, severity):
            found = jobs_alerts.detect({**QUIET, **counts}, NOW)
            self.assertEqual(keys(found), expected)
            self.assertTrue(all(a.severity == severity for a in found))

        stopped = [("lensa", 41.2), ("jobright", 9.0)]
        yields = {"yield_72h": {"web:gh": {"HOLD": 30}}, "yield_7d": {"discover": {"HOLD": 40, "PUBLISHED": 1}}}
        daily_keys = ["board_reads_failing", "hold_not_retried", "hold_rising", "search_failing"]
        rows(
            self,
            [
                ("nothing published", {"published_24h": 0}, ["quiet_24h"], alerts.INFO),
                ("sources failing", {"sources_failing": 2}, ["sources_failing"], alerts.INFO),
                ("24 stuck is under the line", {"stuck_jobs": 24}, [], alerts.INFO),
                ("25 stuck", {"stuck_jobs": 25}, ["stuck_jobs"], alerts.INFO),
                (
                    "stopped sources page once each",
                    {"stopped_sources": stopped},
                    [f"source_stopped_{n}" for n in ("jobright", "lensa")],
                    alerts.PAGE,
                ),
                ("stuck early and low yield", yields, ["source_stuck_web_gh", "source_yield_discover"], alerts.INFO),
                ("daily evidence", {"daily": failing_days}, daily_keys, alerts.INFO),
            ],
            check,
        )
        lensa = [a for a in jobs_alerts.detect({**QUIET, "stopped_sources": stopped}, NOW) if a.key.endswith("lensa")]
        self.assertIn("41.2 a day", lensa[0].detail)

    def test_a_credential_expiry_is_noticed_two_weeks_before_and_pages_from_a_week_before(self):
        listed = {"timer_token": {"label": "Timer token", "expires": "2026-10-31", "renew": "renew it"}}

        def check(case, now, key, severity, words):
            (found,) = jobs_alerts.detect(QUIET, now, listed)
            self.assertEqual((found.key, found.severity), (key, severity))
            self.assertIn(words, found.title)

        rows(
            self,
            [
                ("eight days before", dt.datetime(2026, 10, 23), "expiry_soon_timer_token", alerts.INFO, "8 day"),
                ("seven days before", dt.datetime(2026, 10, 24), "expiry_timer_token", alerts.PAGE, "7 day"),
                ("two days after", dt.datetime(2026, 11, 2), "expiry_timer_token", alerts.PAGE, "expired"),
            ],
            check,
        )

    def test_replaying_twelve_days_of_a_stuck_source_opens_its_alert_exactly_once(self):
        state, told, window = {}, [], []
        with mock.patch.object(jobs_alerts, "RETIRED_SOURCES", {}):
            for n, resolved in enumerate([0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0]):  # 2 of 108 left NEW in twelve days
                window = (window + [(resolved, 9 - resolved)])[-3:]
                held = {"RESOLVED": sum(r for r, _ in window), "HOLD": sum(s for _, s in window)}
                now = dt.datetime(2026, 10, 6, 12, 0) + dt.timedelta(days=n)
                plan = alerts.reconcile(jobs_alerts.detect({**QUIET, "yield_72h": {"lensa": held}}, now), state, now)
                told += [kind for kind, _ in plan.notify]
                state.update({a.key: {"severity": a.severity, "last_notified": now} for a in plan.opened})
                for alert in plan.kept:
                    if ("remind", alert) in plan.notify:
                        state[alert.key]["last_notified"] = now
                for key in plan.resolved:
                    state.pop(key)
        self.assertEqual((told.count("open"), told.count("resolved")), (1, 0))


class Gather(unittest.TestCase):
    """A source that normally brings 3+ jobs a day (over the 14 days before the last 24 hours) and brought none has
    stopped, unless its board or feed was read fine or it is retired.
    """

    def store(self, feed_status):
        db = Db()
        self.addCleanup(db.raw.close)
        n = 0
        for source, recent, base in (
            ("dice", 0, 42),  # 3.0 a day: stopped
            ("jobright", 1, 70),  # still delivering
            ("quiet-board", 0, 41),  # 2.9 a day: never busy enough
            ("web:braze", 0, 70),  # its board was read in full in the window
            ("web:figma", 0, 70),  # 5.0 a day: stopped
            ("web:examplefeed", 0, 70),  # a feed
            ("lensa", 0, 70),  # retired
            ("web:openjobs", 0, 70),  # retired
        ):
            for hours in [2] * recent + [48] * base:
                n += 1
                seen = NOW - dt.timedelta(hours=hours)
                db.insert("v7_jobs", **make("jobs_row", dedupe_key=f"k{n}", source=source, first_seen=seen))
        for n in range(70):  # busy only before the baseline: not counted
            db.insert(
                "v7_jobs",
                **make("jobs_row", dedupe_key=f"old{n}", source="old-board", first_seen=NOW - dt.timedelta(days=20)),
            )
        db.insert("v7_sources", source_id="braze", kind="ats", due_at=NOW, last_complete_at=NOW - dt.timedelta(hours=1))
        db.insert("v7_feed", feed_id="examplefeed", applied_at=NOW, status=feed_status)
        return db

    def test_only_a_busy_source_that_went_quiet_is_flagged(self):
        def check(case, feed_status, expected):
            self.assertEqual(jobs_alerts.gather(self.store(feed_status), NOW)["stopped_sources"], expected)

        stopped = [("dice", 3.0), ("web:figma", 5.0)]
        rows(
            self,
            [
                ("a feed read without error is idle", "OK", stopped),
                ("a degraded feed still pages", "FAILED", sorted(stopped + [("web:examplefeed", 5.0)])),
            ],
            check,
        )


class LiveStage(unittest.TestCase):
    """`alerts-open --live`: snapshot the HOLD pile, read the counts, push each new alert once, record delivery."""

    def setUp(self):
        self.db = Db()
        self.addCleanup(self.db.raw.close)
        for back, reads in ((1, 200), (0, 100)):  # half the board reads of two days failed
            for name, n in (("board_reads", reads), ("board_failed", reads // 2)):
                self.db.insert("v7_daily_counts", day=NOW.date() - dt.timedelta(days=back), name=name, value=n)
        self.pushed = []

    def run_stage(self, refuse=""):
        def send(topic, title, body, severity):
            self.pushed.append((topic, title))
            return not (refuse and refuse in title)

        listed = {"timer_token": {"label": "Timer token", "expires": "2026-10-28", "renew": "renew it"}}
        with (
            mock.patch.object(jobs_alerts.store, "connect", self.db.connect),
            mock.patch.object(jobs_alerts.store, "ensure_schema", lambda c: None),
            mock.patch.object(jobs_alerts.credentials, "expiries", return_value=listed),
        ):
            return jobs_alerts.run(0, True, environ={"NTFY_TOPIC": "t"}, now=NOW, send=send)

    def notified(self):
        return {r["alert_key"]: r["last_notified"] is not None for r in self.db.rows("v7_alerts", "status='OPEN'")}

    def test_a_failed_push_is_retried_next_run_and_a_delivered_one_is_never_repeated(self):
        first = self.run_stage(refuse="Board reads")
        self.assertEqual((first["sent"], first["failed"], first["opened"], len(self.pushed)), (2, 1, 3, 3))
        self.assertEqual(first["monitors"]["board_reads_failing"], 0.5)
        self.assertEqual(self.notified(), {"board_reads_failing": False, "expiry_timer_token": True, "quiet_24h": True})
        self.assertEqual({topic for topic, _ in self.pushed}, {"t"})
        self.pushed.clear()
        second = self.run_stage()
        self.assertEqual((second["opened"], second["sent"], second["failed"]), (0, 1, 0))
        self.assertEqual([title for _, title in self.pushed], ["Still open: Board reads failing"])
        self.assertTrue(all(self.notified().values()))
        hold = self.db.rows("v7_daily_counts", "name='hold_total'")
        self.assertEqual([(r["day"], r["value"]) for r in hold], [(NOW.date(), 0)])  # the pile is snapshotted


class DailyEvidence(unittest.TestCase):
    def test_two_stage_runs_add_up_in_one_row_per_name_and_day(self):
        db = Db()
        self.addCleanup(db.raw.close)
        at = dt.datetime(2026, 10, 26, 3, 0, tzinfo=dt.timezone.utc)  # 10 PM on the 25th in Central time
        connect = lambda: db  # noqa: E731
        counts = {"complete": 100, "failed": 10, "failed_why": {"not_found": 4}}
        self.assertEqual(daily.record("boards", counts, connect, at), {"board_reads": 110, "board_failed": 6})
        daily.record("boards-backfill", {"complete": 50, "failed": 0, "failed_why": {}}, connect, at)
        got = {(r["name"], r["value"]) for r in db.rows("v7_daily_counts", "day=?", "2026-10-25")}
        self.assertEqual(got, {("board_reads", 160), ("board_failed", 6)})
