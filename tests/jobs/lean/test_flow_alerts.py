"""The Jobs alerts: detect, gather, the daily evidence, the live stage that pushes each alert once and records
delivery, and `alerts-state`, the read-only diagnostic and per-message trace (counts and codes only)."""

import datetime as dt
import hashlib
import json
import os
import unittest
from types import SimpleNamespace
from unittest import mock

from lifeos.jobs import alerts as jobs_alerts, alertstate, daily, store
from lifeos.platform import alerts
from tests.lean import Db, Rows, example, make, rows

NOW, TRACE = dt.datetime(2026, 10, 25, 12, 0), example("alerts")
QUIET = {"published_24h": 5, "sources_failing": 0, "stuck_jobs": 0}
TOKEN = {"timer_token": {"label": "Timer token", "expires": "2026-10-31", "renew": "renew it"}}


def day(back):
    return (NOW.date() - dt.timedelta(days=back)).isoformat()


def ref(message):
    return hashlib.sha256(message.encode()).hexdigest()


class Alerts(unittest.TestCase):
    def setUp(self):
        self.db, self.pushed = Db().serve(self, store), []

    def raised(self, counts):
        """The alerts these counts raise; the daily counts are given by how many days ago they are."""
        past = {name: {day(int(back)): n for back, n in days.items()} for name, days in counts.pop("daily", {}).items()}
        due = {"timer_token": {**TOKEN["timer_token"], "expires": day(-counts.pop("expires", 99))}}
        found = jobs_alerts.detect({**QUIET, **counts, "daily": past}, NOW, due)
        return [f"{a.key} {a.severity}: {a.detail or a.title}" for a in found]

    def stored(self, jobs, sources=()):
        """What the stage counts, and what the diagnostic says is stuck, for jobs given with hours since each date."""
        for over in jobs:
            for name in ("first_seen", "updated_at"):
                over[name] = NOW - dt.timedelta(hours=over.get(name, 1))
            self.db.job(**over)
        for name, failures, status, reason in sources:
            row = {"source_id": name, "kind": "ats", "due_at": NOW, "failures": failures}
            self.db.insert("v7_sources", **row, last_status=status, last_reason=reason)
        self.db.dates = True
        jobs_alerts.snapshot_hold(self.db, NOW)
        got = jobs_alerts.gather(self.db, NOW)
        frozen = SimpleNamespace(**vars(dt) | {"datetime": SimpleNamespace(now=lambda zone: NOW.replace(tzinfo=zone))})
        with mock.patch.object(alertstate, "dt", frozen):
            state = alertstate.run(0, False)
        recent = {name: [row["last24h"], row["per_day"]] for name, row in state["sources"].items()}
        return [{k: v for k, v in got.items() if v}, state["stuck"], recent]

    def body(self, *texts):
        """The counts the diagnostic gives for a page body, one block per list of texts."""
        blocks = [
            {"type": "p", "p": {"rich_text": [{"text": {"content": t * n}} for t, n in items]}} for items in texts
        ]
        got = alertstate.body_shape(blocks)
        third = got.pop("child2") or {}
        return [{k: v for k, v in part.items() if v} for part in (got, third)]

    def traced(self, *jobs):
        """What one message's trace says of each of its jobs: [source, the job's own values or null when gone]."""
        self.db.raw.create_function("SHA2", 2, lambda value, bits: ref(str(value)))
        for n, (source, over) in enumerate(jobs, 1):
            job = None if over is None else self.db.job(**over)
            link = {"job_id": job or 99, "source": source, "source_url_hash": str(n), "gmail_message_id": "m"}
            self.db.insert("v7_job_sources", **link, seen_at=NOW)
        got = alertstate.trace(ref("m"), NOW)["message_trace"]
        return [[list(v.values())[1:] for v in got["vacancies"]], got["terminal"], got["blockers"]]

    def counted(self, stage, counts):
        """What one stage's counts add to today's evidence."""
        return daily.deltas(stage, counts)

    def test_each_limit_raises_its_alert_and_each_job_is_counted_for_what_it_is(self):
        def case(name, act, given, want):
            self.setUp()
            self.assertEqual(json.loads(json.dumps(getattr(self, act)(*given))), want)

        rows(self, example("alerts", "limits"), case)

    def test_each_condition_raises_its_own_alert_with_a_stable_key_and_severity(self):
        failing = {"board_reads": {day(0): 200}, "board_failed": {day(0): 80}, "search_calls": {day(0): 30}}
        failing |= {"search_failed": {day(0): 15}, "hold_touched_24h": {day(0): 0}}
        failing["hold_total"] = {day(2): 30, day(1): 36, day(0): 44}
        stopped = {"stopped_sources": [("lensa", 41.2), ("jobright", 9.0)]}
        yields = {"yield_72h": {"web:gh": {"HOLD": 30}}, "yield_7d": {"discover": {"HOLD": 40, "PUBLISHED": 1}}}

        def check(case, counts, expected, severity, now=NOW, words=""):
            found = jobs_alerts.detect({**QUIET, **counts}, now, TOKEN if words else None)
            self.assertEqual(sorted(a.key for a in found), expected)
            self.assertEqual({a.severity for a in found} | {severity}, {severity})
            self.assertTrue(all(words in (a.title if now != NOW else a.detail) for a in found if words))

        rows(
            self,
            [
                ("nothing published", {"published_24h": 0}, ["quiet_24h"], alerts.INFO),
                ("sources failing", {"sources_failing": 2}, ["sources_failing"], alerts.INFO),
                ("24 stuck is under the line", {"stuck_jobs": 24}, [], alerts.INFO),
                ("25 stuck", {"stuck_jobs": 25}, ["stuck_jobs"], alerts.INFO),
                ("stopped sources page once each", stopped, ["source_stopped_jobright", "source_stopped_lensa"], alerts.PAGE),
                ("stuck early and low yield", yields, ["source_stuck_web_gh", "source_yield_discover"], alerts.INFO),
                ("daily evidence", {"daily": failing}, ["board_reads_failing", "hold_not_retried", "hold_rising",
                 "search_failing"], alerts.INFO),
                ("eight days before expiry", {}, ["expiry_soon_timer_token"], alerts.INFO, dt.datetime(2026, 10, 23), "8 day"),
                ("seven days before", {}, ["expiry_timer_token"], alerts.PAGE, dt.datetime(2026, 10, 24), "7 day"),
                ("two days after", {}, ["expiry_timer_token"], alerts.PAGE, dt.datetime(2026, 11, 2), "expired"),
            ],
            check,
        )  # fmt: skip
        lensa = [a for a in jobs_alerts.detect({**QUIET, **stopped}, NOW) if a.key.endswith("lensa")]
        self.assertIn("41.2 a day", lensa[0].detail)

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

    def test_gather_flags_only_a_busy_source_that_went_quiet(self):
        """3+ a day over the 14 days before the last 24 hours and none since, unless read fine or retired."""
        for source, recent, base in TRACE["gather"]:  # web:braze's board was read in full; lensa, openjobs retired
            for hours in [2] * recent + [48] * base:
                self.db.job(source=source, first_seen=NOW - dt.timedelta(hours=hours))
        for _ in range(70):  # busy only before the baseline: not counted
            self.db.job(source="old-board", first_seen=NOW - dt.timedelta(days=20))
        self.db.insert("v7_sources", source_id="braze", kind="ats", due_at=NOW, last_complete_at=NOW)
        self.db.insert("v7_feed", feed_id="examplefeed", applied_at=NOW, status="OK")

        def check(case, feed_status, expected):
            self.db.raw.execute("UPDATE v7_feed SET status=?", (feed_status,))
            self.assertEqual(jobs_alerts.gather(self.db, NOW)["stopped_sources"], expected)

        stopped = [("dice", 3.0), ("web:figma", 5.0)]
        rows(self, [("a feed read fine is idle", "OK", stopped), ("a degraded feed pages", "FAILED",
             sorted(stopped + [("web:examplefeed", 5.0)]))], check)  # fmt: skip

    def test_two_stage_runs_add_up_in_one_row_per_name_and_day(self):
        at = dt.datetime(2026, 10, 26, 3, 0, tzinfo=dt.timezone.utc)  # 10 PM on the 25th in Central time
        counts = {"complete": 100, "failed": 10, "failed_why": {"not_found": 4}}
        self.assertEqual(daily.record("boards", counts, store.connect, at), {"board_reads": 110, "board_failed": 6})
        daily.record("boards-backfill", {"complete": 50, "failed": 0, "failed_why": {}}, store.connect, at)
        got = {(r["name"], r["value"]) for r in self.db.rows("v7_daily_counts", "day=?", "2026-10-25")}
        self.assertEqual(got, {("board_reads", 160), ("board_failed", 6)})

    def test_a_failed_push_is_retried_next_run_and_a_delivered_one_is_never_repeated(self):
        for back, reads in ((1, 200), (0, 100)):  # half the board reads of two days failed
            for name, n in (("board_reads", reads), ("board_failed", reads // 2)):
                self.db.insert("v7_daily_counts", day=NOW.date() - dt.timedelta(days=back), name=name, value=n)
        listed = {"timer_token": {**TOKEN["timer_token"], "expires": "2026-10-28"}}
        self.enterContext(mock.patch.object(jobs_alerts.credentials, "expiries", return_value=listed))

        def run(refuse="\0"):
            def send(topic, title, body, severity):
                self.pushed.append((topic, title))
                return refuse not in title

            got = jobs_alerts.run(0, True, environ={"NTFY_TOPIC": "t"}, now=NOW, send=send)
            return got, {r["alert_key"]: bool(r["last_notified"]) for r in self.db.rows("v7_alerts", "status='OPEN'")}

        first, notified = run(refuse="Board reads")
        self.assertEqual((first["sent"], first["failed"], first["opened"], len(self.pushed)), (2, 1, 3, 3))
        self.assertEqual((first["monitors"]["board_reads_failing"], {t for t, _ in self.pushed}), (0.5, {"t"}))
        self.assertEqual(notified, {"board_reads_failing": False, "expiry_timer_token": True, "quiet_24h": True})
        self.pushed.clear()
        second, notified = run()
        self.assertEqual((second["opened"], second["sent"], second["failed"]), (0, 1, 0))
        self.assertEqual([title for _, title in self.pushed], ["Still open: Board reads failing"])
        self.assertEqual(set(notified.values()), {True})
        hold = self.db.rows("v7_daily_counts", "name='hold_total'")
        self.assertEqual([(r["day"], r["value"]) for r in hold], [(NOW.date(), 0)])  # the pile is snapshotted

    def test_the_diagnostic_only_reads_and_gives_counts_codes_and_page_bodies(self):
        old, newer = NOW - dt.timedelta(hours=50), NOW - dt.timedelta(hours=30)
        canned = [("READY", 1, 0, "none", None, 3, old), ("READY", 1, 0, "none", None, 2, newer)]
        db = Rows({"FROM v7_jobs": canned + [("RESOLVED", 0, 0, "none", "no_job_id 12", 4, old)]})
        want = {"READY|link=1|page=0|fit=none|none": [5, 50], "RESOLVED|link=0|page=0|fit=none|no_job_id N": [4, 50]}
        self.assertEqual(alertstate.stuck(db, NOW), want)
        self.assertTrue(all(sql.startswith("SELECT") for sql, _ in db.sql))  # it only reads
        for summary, full in ((None, "A plain description line"), ("Short summary", "ignored")):
            job = self.db.job(status="READY")
            self.db.insert(
                "v7_job_descriptions", **make("store_description_row", job_id=job, full_text=full, summary=summary)
            )
            self.db.insert("v7_job_fit", **make("store_fit_row", job_id=job))
        self.db.raw.execute("PRAGMA query_only = ON")  # the engine itself refuses any write from here on
        got = alertstate.publish_bodies(self.db.cursor())
        self.db.raw.execute("PRAGMA query_only = OFF")
        self.assertEqual([body["blocks"] for body in got], [3, 3])  # marker, heading, one paragraph each

    def test_the_message_trace_carries_counts_only_and_replaces_the_report_when_selected(self):
        self.db.raw.create_function("SHA2", 2, lambda value, bits: ref(str(value)))
        for message, vacancies in TRACE["messages"].items():
            for status, reason, page, verified in vacancies:
                n = self.db.jobs + 1
                job = {"status": status, "unresolved_reason": reason, "notion_page_id": page, **TRACE["job"]}
                job["verified_at"] = job["first_seen"] if verified else None
                self.db.job(**job, source_url=f"https://secret.example/{n}")
                self.db.insert("v7_job_sources", job_id=n, source="jobright", source_url_hash=f"hash{n}",
                               gmail_message_id=message, seen_at=NOW)  # fmt: skip
        a, b = TRACE["messages"]
        text = json.dumps(alertstate.trace(ref(a)))
        keys = [f"{n:064d}" for n in range(1, self.db.jobs + 1)]  # each job's Stable Job Key
        for private in TRACE["private"] + keys + [a, ref(a)]:
            self.assertNotIn(private, text)
        self.assertIn('"associations": 7', text)
        with mock.patch.dict(os.environ, {"ALERTS_MESSAGE_REF": f" {ref(b)} "}):
            got = alertstate.run(0, False)
        self.assertEqual((sorted(got), got["message_trace"]["associations"]), (["message_trace", "observed_at"], 2))
        with (
            mock.patch.dict(os.environ, {"ALERTS_MESSAGE_REF": ""}),
            mock.patch.object(store, "connect", side_effect=store.StoreError("STORE_CONFIG_MISSING:X")),
            self.assertRaises(store.StoreError),
        ):
            alertstate.run(0, False)  # no selector: the store report, which needs the store
