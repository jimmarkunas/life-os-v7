"""`expire-holds`: a worthwhile job on HOLD gets one recovery retry (day 6, the one-off releases), a week on HOLD
ends it EXCLUDED_UNRESOLVED, and a retired source's open jobs end with a reason that names the retirement.
"""

import contextlib
import io
import json
import unittest
from datetime import datetime, timedelta
from unittest import mock

from lifeos import run
from lifeos.jobs import alerts as jobs_alerts, hold, store
from lifeos.platform import limits
from tests.lean import Db, clock, make

NOW = datetime(2026, 10, 10, 12, 0)
LINK = "https://boards.example.com/acme/jobs/4711"


class Hold(unittest.TestCase):
    def setUp(self):
        self.db = Db()
        self.addCleanup(self.db.raw.close)

    def job(self, job_id, now=NOW, days_held=6.2, reason="no_match_title", status="HOLD", source="jobright", **over):
        first = now - timedelta(days=8)
        self.db.insert(
            "v7_jobs",
            **make(
                "jobs_row",
                **{
                    "id": job_id,
                    "dedupe_key": f"k{job_id}",
                    "status": status,
                    "title": "Product Manager",
                    "source": source,
                    "source_url": f"https://aggregator.example.com/j/{job_id}",
                    "unresolved_reason": reason,
                    "lane": "Newsletter",
                    "first_seen": first,
                    "last_seen": first,
                    "updated_at": now - timedelta(days=days_held),
                    "resolve_attempts": limits.RESOLVE_MAX_ATTEMPTS,
                    **over,
                },
            ),
        )

    def row(self, job_id, *columns):
        found = self.db.rows("v7_jobs", "id=?", job_id)[0]
        return tuple(found[c] for c in columns or ("status", "unresolved_reason", "final_apply_url"))

    def go(self, now=NOW, live=True):
        with (
            mock.patch.object(store, "connect", lambda: self.db),
            mock.patch.object(store, "ensure_schema", lambda c: None),
        ):
            return hold.run(0, live, now=now)

    def test_recovery_is_bounded_per_run(self):
        for job_id in range(1, hold.RECOVER_PER_RUN + 6):
            self.job(job_id)
        self.assertEqual([self.go()["recovered"], self.go()["recovered"]], [hold.RECOVER_PER_RUN, 5])

    def test_a_hold_that_needs_the_reader_waits_for_the_reset_and_any_other_goes_early(self):
        early = hold.EARLY_AT + timedelta(minutes=15)  # between the early release and the reader's reset
        self.job(1, early, days_held=1, reason="jd_thin", final_apply_url=LINK)
        self.job(2, early, days_held=1, reason="link_mismatch")  # a wrong link: no reader helps it
        first = self.go(early)
        self.assertEqual((first["released"], self.row(1)[1], self.row(2)[1]), (1, "jd_thin", "recovery_retry"))
        self.assertEqual(self.go(hold.RELEASE_AT + timedelta(minutes=1))["released"], 1)
        self.assertEqual(self.row(1)[1], "recovery_retry")

    def test_a_link_mismatch_hold_gets_one_retry_and_a_linkedin_row_takes_its_own_posting(self):
        now, view = hold.MISMATCH_AT + timedelta(hours=1), "https://www.linkedin.com/jobs/view/4300000001"
        mismatch = {"now": now, "days_held": 1, "reason": "link_mismatch"}
        self.job(
            1,
            **mismatch,
            source="linkedin-alerts",
            source_url="https://www.linkedin.com/comm/jobs/view/4300000001/?trackingId=x",
        )
        self.job(2, **mismatch)
        self.job(3, **mismatch, source="linkedin-alerts", source_url="https://www.linkedin.com/jobs/view/4300000003")
        self.job(
            9,
            now,
            days_held=1,
            status="PUBLISHED",
            reason=None,
            final_apply_url="https://www.linkedin.com/jobs/view/4300000003",
        )
        self.job(4, **mismatch, source="discover")  # nothing can retry it: left for the seven-day rule
        self.job(5, now, days_held=1, reason="jd_thin")  # another reason: untouched
        self.job(6, now, days_held=0.01, reason="link_mismatch")  # held after the release time: the normal rules
        self.job(7, **mismatch, recovered_at=now - timedelta(days=2))  # already had its retry
        dry, out, again = self.go(now, live=False), self.go(now), self.go(now + timedelta(minutes=20))
        self.assertEqual((dry["mismatch_candidates"], dry["mismatch_released"]), (2, 0))
        self.assertEqual((out["mismatch_candidates"], out["mismatch_released"], again["mismatch_released"]), (2, 2, 0))
        self.assertEqual(self.row(1) + self.row(1, "apply_kind"), ("RESOLVED", "recovery_retry", view, "aggregator"))
        self.assertEqual(self.row(2), ("NEW", "recovery_retry", None))
        for job_id in (1, 2):
            attempts, recovered = self.row(job_id, "resolve_attempts", "recovered_at")
            self.assertEqual((attempts, recovered is not None), (limits.RESOLVE_MAX_ATTEMPTS - 1, True))
        held = [self.row(i, "status", "unresolved_reason") for i in (3, 4, 5, 6)]
        self.assertEqual(held, [("HOLD", "link_mismatch")] * 2 + [("HOLD", "jd_thin"), ("HOLD", "link_mismatch")])
        self.assertEqual(self.row(7)[0], "EXCLUDED_UNRESOLVED")  # its earlier retry failed: the usual rule ends it

    def test_the_production_entry_points_recover_exclude_and_alert_over_the_real_store(self):
        """`python -m lifeos.run expire-holds --live` twice, a failed attempt between, then the alerts stage."""
        self.job(1)

        def stage(now):
            out = io.StringIO()
            with (
                mock.patch.object(store, "connect", lambda: self.db),
                mock.patch.object(store, "ensure_schema", lambda c: None),
                clock(now, store),
                contextlib.redirect_stdout(out),
            ):
                self.assertEqual(run.main(["expire-holds", "--live"]), 0)
            for private in ("Acme", "Product Manager", "example.com"):  # counts only
                self.assertNotIn(private, out.getvalue())
            return json.loads(out.getvalue().split(":", 1)[1])

        self.assertEqual((stage(NOW)["recovered"], self.row(1)[0]), (1, "NEW"))
        self.db.raw.execute("UPDATE v7_jobs SET status='HOLD', updated_at=? WHERE id=1", (NOW + timedelta(hours=1),))
        later = NOW + timedelta(hours=2)
        counts = stage(later)
        self.assertEqual((counts["recovered"], counts["excluded"]), (0, 1))
        with (
            mock.patch.object(store, "connect", lambda: self.db),
            mock.patch.object(store, "ensure_schema", lambda c: None),
            mock.patch.object(jobs_alerts.credentials, "expiries", return_value={}),
        ):
            jobs_alerts.run(0, True, environ={"NTFY_TOPIC": "t"}, now=later, send=lambda *a: True)
        opened = sorted(r["alert_key"] for r in self.db.rows("v7_alerts", "status='OPEN'"))
        self.assertEqual(opened, ["quiet_24h", "unresolved_terminal"])

    def test_live_ends_only_the_retired_sources_open_jobs_with_the_specific_reason(self):
        for job_id, status, source in (
            (1, "NEW", "lensa"),
            (2, "HOLD", "lensa"),
            (3, "RESOLVED", "lensa"),
            (4, "NEW", "jobright"),
            (5, "NEW", "web:openjobs"),
            (6, "HOLD", "web:openjobs"),
            (7, "RESOLVED", "web:openjobs"),
        ):
            self.job(job_id, days_held=1, status=status, source=source, reason=None)
        self.assertEqual(self.go()["retired"], {"source_retired_lensa": 2, "source_retired_openjobs": 2})
        lensa, openjobs = (
            ("EXCLUDED_UNRESOLVED", "source_retired_lensa"),
            ("EXCLUDED_UNRESOLVED", "source_retired_openjobs"),
        )
        got = [self.row(i, "status", "unresolved_reason") for i in range(1, 8)]
        self.assertEqual(got, [lensa, lensa, ("RESOLVED", None), ("NEW", None), openjobs, openjobs, ("RESOLVED", None)])
        self.assertEqual(self.go()["retired"], {"source_retired_lensa": 0, "source_retired_openjobs": 0})
