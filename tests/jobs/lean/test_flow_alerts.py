"""The Jobs alerts: detect, gather, the daily evidence, the live stage that pushes each alert once and records
delivery, and `alerts-state`, the read-only diagnostic and per-message trace (counts and codes only)."""

import datetime as dt
import hashlib
import json
import os
import unittest
from types import SimpleNamespace
from unittest import mock

from lifeos.jobs import alerts as jobs_alerts
from lifeos.jobs import alertstate, daily, store
from tests.lean import Db, example, make, rows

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

    def state(self):
        """The diagnostic's whole answer at NOW."""
        self.db.dates = True
        frozen = SimpleNamespace(**vars(dt) | {"datetime": SimpleNamespace(now=lambda zone: NOW.replace(tzinfo=zone))})
        with mock.patch.object(alertstate, "dt", frozen):
            return alertstate.run(0, False)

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
        state = self.state()
        recent = {name: [row["last24h"], row["per_day"]] for name, row in state["sources"].items()}
        return [{k: v for k, v in got.items() if v}, state["stuck"], recent]

    def clouded(self, *jobs):
        """What the diagnostic counts for scored jobs: [status, fit values, days since the cloud answer, has a text]."""
        for status, fit, days, text in jobs:
            job, at = self.db.job(status=status), NOW - dt.timedelta(days=days)
            self.db.insert("v7_job_fit", **make("store_fit_row", job_id=job, cloud_at=at, scored_at=at, **fit))
            if text:
                self.db.insert("v7_job_descriptions", **make("store_description_row", job_id=job))
        return self.state()["cloud_scores"]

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
