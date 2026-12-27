"""Enrich: read the final page of each RESOLVED job for its description, posting date, place and liveness, and write
the outcome to the Jobs store.
"""

import datetime as dt
import json
import unittest
from unittest import mock

from lifeos.jobs import ats_detail, enrich, lanes, store
from lifeos.platform import limits
from tests.lean import Db, Http, clock, example, rows

PAGES = example("enrich_pages")
TITLE, DESC, UID = PAGES["title"], PAGES["description"], "00000000-0000-0000-0000-000000001035"
EMPLOYER, POSTING = "https://careers.example.com/jobs/senior-data-engineer-1234567", PAGES["posting"]
GH_API, A, B = PAGES["greenhouse_api"], "https://a.example.com/j/1", "https://b.example.com/j/2"


def page(name, role=TITLE):
    return PAGES[name].replace("{role}", role).replace("{description}", DESC)


def posting(posted, **extra):
    ld = json.dumps({"@type": "JobPosting", "title": TITLE, "datePosted": posted, "description": DESC, **extra})
    return f"<html><title>{TITLE}</title><script type='application/ld+json'>{ld}</script><body>x</body></html>"


class Enrich(unittest.TestCase):
    """The pages come from the web stand-in, the browser fetch is recorded, the store is the real schema."""

    def setUp(self):
        self.db, self.http, self.browser = Db().serve(self, store), Http(), []
        for target in (enrich, ats_detail):
            self.enterContext(mock.patch.object(target, "fetch", self.http.fetch))
        browse = lambda urls, **kw: (self.browser.extend(urls), ({}, []))[1]  # noqa: E731
        self.enterContext(mock.patch.object(enrich.tinyfish, "fetch_many", browse))

    def got(self, job_id, *columns):
        return tuple(self.db.rows("v7_jobs", "id=?", job_id)[0][c] for c in columns)

    def test_read_page_decides_from_the_page_or_from_the_boards_own_api(self):
        proof, lever = {"lane": "Scale-Up", "proof": "unproven"}, f"api.lever.co/v0/postings/acme/{UID}"
        gh = {GH_API: {"title": TITLE, "content": DESC, "first_published": "2026-10-22"}}
        gh["acme.example"] = PAGES["greenhouse_shell"] + "<p>all roles</p>" * 500

        def check(case, url, routes, kwargs, outcome, api=None, asked=False):
            self.http.routes, self.http.asked = routes, []
            with clock("2026-10-22T12:00", store):
                got = enrich.read_page(url, TITLE, **kwargs)
            self.assertEqual(got["outcome"], outcome)
            self.assertEqual(any(api in u for u in self.http.asked) if api else asked, asked)
            for part in PAGES["lever_parts"] if api == lever else ():
                self.assertIn(part, got["description"]["full_text"])

        heading, ambiguous = {"example": page("heading_page")}, "https://x.example/careers"
        rows(
            self,
            [
                ("an old posting is stale", A, {"example": posting("2020-01-01")}, {}, "stale"),
                ("a heading naming the role is proof", ambiguous, heading, {**proof, "first_party": True}, "ready"),
                ("another role's heading does not", ambiguous, {"example": page("heading_page", "Office Manager")},
                 {**proof, "first_party": True}, "mismatch"),
                ("no employer provenance, no proof", ambiguous, heading, {**proof, "first_party": False}, "mismatch"),
                ("a lever job is read whole", f"https://jobs.lever.co/acme/{UID}", {lever: PAGES["lever_job"]}, {},
                 "ready", lever, True),
                ("a greenhouse embed reads its api", "https://acme.example/job-openings/?gh_jid=4567", gh,
                 {"first_party": True}, "ready", GH_API, True),
                ("a page naming no job reads no api", "https://acme.example/jobs/", gh, {"first_party": True},
                 "mismatch", GH_API, False),
            ],
            check,
        )  # fmt: skip
        board = lambda case, kind, url, want: self.assertEqual(enrich.board_job_url(tuple(kind), url), want)  # noqa: E731
        rows(self, map(tuple, PAGES["board_urls"]), board)

    def test_the_stage_writes_each_outcome_and_spends_the_browser_once(self):
        linkedin = {"linkedin.com": page("guest_fragment"), "careers.example.com": page("sign_in_page")}
        places, today = PAGES["locations"], store.now().date().isoformat()
        located = {f"careers{n}.example.com": posting(today, jobLocation=p) for n, (p, _) in enumerate(places.values())}
        lk = {"source": "linkedin-search", "source_url": POSTING}
        own, other = {**lk, "apply_kind": "aggregator", "source": "linkedin-alerts"}, dict(linkedin)
        other["linkedin.com"] = page("guest_fragment", "Warehouse Associate")
        tried, cols = enrich.TRIED_REASON, ("status", "final_apply_url", "apply_kind", "resolve_attempts")
        cols += ("unresolved_reason",)
        one = lambda *values: [dict(zip(cols, values, strict=False))]  # noqa: E731

        def check(case, jobs, routes, run, counts, want, browser=(), asked=None, runs=1):
            self.db, self.browser[:] = Db().serve(self, store), []
            self.http.routes, self.http.asked = routes, []
            for url, over in jobs:
                over = {"status": "RESOLVED", "title": TITLE, "source": "jobright", "lane": "US Remote", **over}
                self.db.job(final_apply_url=url, **{"apply_kind": "ats", **over})
            for _ in range(runs):
                got = enrich.run(10, *run)
            self.assertEqual({k: got[k] for k in counts}, counts)
            for job_id, values in enumerate(want, 1):
                self.assertEqual(self.got(job_id, *values), tuple(values.values()))
            self.assertEqual(self.browser, self.browser if browser is None else list(browser))
            if asked:
                self.assertTrue(asked(self.http.asked), self.http.asked)

        rows(
            self,
            [
                ("an empty page gets one browser fetch", [(A, {}), (B, {"unresolved_reason": tried})],
                 {"example": page("short_page")}, (True,), {"fallback_attempted": 1},
                 [{"unresolved_reason": tried}] * 2, [A]),
                ("a page that raises is blocked, the batch runs on", [(A, {}), (B, {})],
                 {"a.example.com": ValueError()}, (False,), {"outcome": {"blocked": 1, "closed": 1}}, [], None, lambda urls: len(urls) == 2),
                ("the drain skips the browser", [(A, {}), (B, {})], {"a.example.com": (403, "")}, (True, True),
                 {"left_for_hourly": 1},
                 [{"status": "RESOLVED", "enrich_attempts": 0, "unresolved_reason": None}, {"status": "CLOSED"}]),
                ("the posting's place is written", [(f"https://careers{n}.example.com/j/{n}", {"location_text": None})
                 for n in range(3)], located, (True,), {}, [{"location_text": t} for _, t in places.values()]),
                ("an employer link that fails switches to its posting", [(EMPLOYER, lk)], linkedin, (True,),
                 {"linkedin_page": 1}, one("RESOLVED", POSTING, "aggregator", 0, None)),
                ("a row on its own posting keeps today's path", [(POSTING, own)], other,
                 (True,), {"linkedin_page": 0}, one("NEW", None, None, 1, "link_mismatch")),
                ("the posting then proves the role", [(EMPLOYER, lk)], linkedin, (True,), {},
                 one("READY", POSTING, "aggregator"), (), lambda urls: urls[-1].startswith(PAGES["guest_api"]), 2),
            ],
            check,
        )  # fmt: skip

    def test_a_mismatch_hold_on_an_employer_board_is_read_again_in_exactly_one_hour_a_day(self):
        url, now, top = "https://careers.example.com/careers/product-manager", store.now(), limits.RESOLVE_MAX_ATTEMPTS
        reasons, cols = ["link_mismatch", "jd_listing", "jd_template"], ("status", "final_apply_url", "link_proof")
        cols += ("resolve_attempts", "unresolved_reason")
        hours = {self.db.job(source="web:acme", source_url=url, updated_at=now): [] for _ in reasons}
        for hour in range(24):
            self.db.raw.create_function("UTC_TIMESTAMP", 0, lambda hour=hour: f"2026-11-01 {hour:02d}:30:00")
            for job_id, reason in zip(hours, reasons, strict=True):  # held again, just now, with every retry spent
                self.db.raw.execute(
                    "UPDATE v7_jobs SET status='HOLD', unresolved_reason=?, final_apply_url=NULL, link_proof=NULL,"
                    " resolve_attempts=? WHERE id=?",
                    (reason, top, job_id),
                )
            enrich.relink_first_party(self.db.cursor(), now)
            for job_id, found in hours.items():
                got = self.got(job_id, *cols)
                if got[0] == "RESOLVED":
                    found.append(hour)
                    self.assertEqual(got, ("RESOLVED", url, "unproven", top - 1, None))
        self.assertEqual([len(found) for found in hours.values()], [1, 1, 1])

    def test_the_earliest_employer_date_is_kept_and_decides_the_lane(self):
        description = {"full_text": "t" * 300, "summary": "s", "fingerprint": "f"}
        description |= dict.fromkeys(("responsibilities", "requirements", "qualifications"), "")
        facts = ("Program Manager", "Remote, US", "A fully remote role in the United States.", "$150,000 - $170,000")

        def check(case, read, want, decision):
            self.db = Db().serve(self, store)
            self.db.job(status="RESOLVED", posted_date="2026-10-05", posted_source="employer", posted_age_days=40)
            result = {"outcome": "ready", "description": description, "source_kind": "jsonld", "posted": read}
            with clock("2026-10-11T12:00", store):
                enrich.save(self.db, 1, result | {"final_url": "https://example.com/j/1"})
            got = self.got(1, "status", "posted_date", "posted_source", "posted_age_days")
            self.assertEqual(got, ("READY", *want))
            lane = lanes.facts_for(85, *facts, got[1], dt.datetime(2026, 10, 10))
            self.assertEqual(lanes.decide_all("US Remote", lane, dt.date(2026, 10, 11))[0].status, decision)

        rows(
            self,
            [
                ("an earlier date replaces a later one", dt.date(2026, 9, 20), (dt.date(2026, 9, 20), "employer", 21),
                 "EXCLUDE"),
                ("the same date again changes nothing", dt.date(2026, 10, 5), (dt.date(2026, 10, 5), "employer", 6),
                 "ADMIT"),
            ],
            check,
        )  # fmt: skip
