"""Alert link -> final apply link: Dice redirects, what each job page shows, and how the stage writes each outcome."""

import asyncio
import contextlib
import io
import itertools
import json
import unittest
import urllib.error
import urllib.request
from types import SimpleNamespace
from unittest import mock

from lifeos.jobs import store
from lifeos.jobs.resolve import stage
from lifeos.jobs.resolve.aggregators import dice, jobright, li_apply
from lifeos.platform import limits
from tests.kit.http import http_error
from tests.lean import Db, Http, example, no_sleep, rows

T1 = "https://elinks.dice.com/a/sc/example-one"
JOB = "https://www.dice.com/job-detail/EXAMPLE123"
PAGE = example("resolve_web")


def moved(to):
    return http_error(urllib.request.Request(T1), 302, headers={"Location": to})


class Dice(unittest.TestCase):
    def web(self, routes):
        web = Http(routes)
        self.enterContext(mock.patch.object(dice.http, "_OPENER", SimpleNamespace(open=web.urlopen)))
        return web, self.enterContext(no_sleep(dice))

    def test_a_run_is_capped_and_stops_at_the_short_dice_deadline(self):
        db, clock = Db().serve(self, store), (stage.BATCH_ROWS, stage.DEADLINE_MINUTES, itertools.count(0, 90).__next__)
        for _ in range(limits.DICE_PER_RUN + 5):
            db.job()
        self.web({"elinks": (429, "")})
        self.enterContext(mock.patch.object(stage.run_rows, "__defaults__", clock))  # each look is 90 seconds later
        # 15 of 20 picked, in batches of 5: the 3-minute deadline has passed before the second batch
        want = {"picked": 15, "resolved": 0, "closed": 0, "duplicate": 0, "pending": 5, "rate_limited": 1}
        self.assertEqual(dice.run(10000, True), want)
        self.assertLessEqual(limits.DICE_DEADLINE_MINUTES, 3)  # Dice is low value: never a long job


class Pages(unittest.TestCase):
    def test_each_page_gives_only_this_jobs_employer_link(self):
        def link(data):
            text = json.dumps({"props": {"pageProps": {"dataSource": data}}}) if isinstance(data, dict) else data
            return jobright.job_result_link(text)

        table = [(case, link(data), want) for case, data, want in PAGE["jobright_pages"]]
        table += [
            (case, list(jobright.outcome_for(url, popup)), w) for case, url, popup, w in PAGE["jobright_landings"]
        ]
        table += [(case, list(li_apply.read(body)), want) for case, body, want in PAGE["linkedin_pages"]]
        auth = asyncio.run(jobright.resolve_many([JOB], {}))
        table += [("no credentials never launch a browser", auth, [{"outcome": "auth_unavailable"}])]
        rows(self, table, lambda case, got, want: self.assertEqual(got, want))


class ApplyResult(unittest.TestCase):
    def saved(self, result, taken=None, attempts=0, live=True, source="dice"):
        """One job through a resolve run whose resolver gives `result`: the counts, the job after it, the rows shown."""
        db, shown = Db().serve(self, store), []
        db.job(source=source, resolve_attempts=attempts)
        if taken:
            db.job(status="RESOLVED", final_apply_url=taken)
        resolver = lambda batch: shown.extend(len(row) for row in batch) or [dict(result)]  # noqa: E731
        with contextlib.redirect_stdout(io.StringIO()):
            counts = stage.run_rows(source, 5, live, resolver)
        row = db.rows("v7_jobs")[0]
        columns = ("status", "unresolved_reason", "resolve_attempts", "final_apply_url", "apply_kind", "link_proof")
        return [{k: v for k, v in counts.items() if v}, [row[c] for c in columns], shown]

    def followed(self, url, status=200, body="", to=None):
        """What one Dice alert link gives when it leads to `to`, which answers `status` and `body`."""
        web = Http({to: (status, body), "": moved(to)} if to else {"": (status, body)})
        with mock.patch.object(dice.http, "_OPENER", SimpleNamespace(open=web.urlopen)):
            return dice.resolve(url)

    def shown(self, body):
        return li_apply.read(body)

    def test_a_link_is_taken_refused_or_tried_again_by_what_it_leads_to(self):
        def case(name, helper, args, want):
            self.assertEqual(json.loads(json.dumps(getattr(self, helper)(*args))), want)

        rows(self, PAGE["links"], case)
