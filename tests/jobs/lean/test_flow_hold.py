"""`expire-holds`: a worthwhile job on HOLD gets one recovery retry (day 6, the one-off releases), a week on HOLD
ends it EXCLUDED_UNRESOLVED, and a retired source's open jobs end with a reason that names the retirement.
"""

import io
import json
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta
from unittest import mock

from lifeos import run
from lifeos.jobs import alerts as jobs_alerts
from lifeos.jobs import hold, holds, store
from lifeos.platform import limits
from tests.lean import Db, clock, example, rows

NOW, TOP = datetime(2026, 10, 10, 12, 0), limits.RESOLVE_MAX_ATTEMPTS


class Hold(unittest.TestCase):
    def setUp(self):
        self.db = Db().serve(self, store)

    def job(self, now=NOW, days_held=6.2, reason="no_match_title", **over):
        first, url = now - timedelta(days=8), f"https://aggregator.example.com/j/{self.db.jobs + 1}"
        base = {"status": "HOLD", "title": "Product Manager", "source": "jobright", "lane": "Newsletter"}
        held = {"updated_at": now - timedelta(days=days_held), "resolve_attempts": TOP, "unresolved_reason": reason}
        self.db.job(**base | held | {"source_url": url} | over, first_seen=first, last_seen=first)

    def row(self, job_id, *columns):
        found = self.db.rows("v7_jobs", "id=?", job_id)[0]
        return tuple(found[c] for c in columns or ("status", "unresolved_reason", "final_apply_url"))

    def go(self, now=NOW, live=True):
        return hold.run(0, live, now=now)

    def held(self, jobs, at=NOW.isoformat(), live=True):
        """What the hold run counts and each job's status, reason and link after it. A job says how many `days` it is
        held, how many days ago it was `posted`, and what else it carries."""
        self.setUp()
        now = datetime.fromisoformat(at)
        for job in jobs:
            days, posted = job.pop("days", 6.2), job.pop("posted", None)
            dated = {} if posted is None else {"posted_date": (now - timedelta(days=posted)).date()}
            tried = {"recovered_at": now - timedelta(hours=job.pop("tried"))} if "tried" in job else {}
            self.job(now, days, job.pop("reason", "no_match_title"), **dated, **tried, **job)
        known = lambda v: {k: known(x) for k, x in v.items() if x} if isinstance(v, dict) else v  # noqa: E731
        return [known(self.go(now, live)), [self.row(i + 1) for i in range(len(jobs))]]

    def waiting(self, jobs):
        """The Scale-Up hold report: one job [status, reason, days since its last change, has an employer link]."""
        self.setUp()
        for status, reason, days, linked in jobs:
            link = {"final_apply_url": "https://x.example.com/jobs/1"} if linked else {}
            self.job(days_held=days, reason=reason, status=status, source="web:su-x", **link)
        with mock.patch.object(holds.enrich, "_now", lambda: NOW):
            return holds.run(0, False)

    def test_a_hold_is_retried_released_or_ended_at_its_day_and_hour(self):
        def case(name, helper, args, want):
            self.assertEqual(json.loads(json.dumps(getattr(self, helper)(*args))), want)

        rows(self, example("store_cases", "held"), case)

    def test_the_production_entry_points_recover_exclude_and_alert_over_the_real_store(self):
        """`python -m lifeos.run expire-holds --live` twice, a failed attempt between, then the alerts stage."""
        self.job()

        def stage(now):
            with clock(now, store), redirect_stdout(io.StringIO()) as out:
                self.assertEqual(run.main(["expire-holds", "--live"]), 0)
            for private in ("Acme", "Product Manager", "example.com"):  # counts only
                self.assertNotIn(private, out.getvalue())
            return json.loads(out.getvalue().split(":", 1)[1])

        self.assertEqual((stage(NOW)["recovered"], self.row(1)[0]), (1, "NEW"))
        self.db.raw.execute("UPDATE v7_jobs SET status='HOLD', updated_at=? WHERE id=1", (NOW + timedelta(hours=1),))
        later = NOW + timedelta(hours=2)
        self.assertEqual(list(map(stage(later).get, ("recovered", "excluded"))), [0, 1])
        with mock.patch.object(jobs_alerts.credentials, "expiries", return_value={}):
            jobs_alerts.run(0, True, environ={"NTFY_TOPIC": "t"}, now=later, send=lambda *a: True)
        opened = sorted(r["alert_key"] for r in self.db.rows("v7_alerts", "status='OPEN'"))
        self.assertEqual(opened, ["quiet_24h", "unresolved_terminal"])
