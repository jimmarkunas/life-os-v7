"""Enrich: read the final page of each RESOLVED job for its description, posting date, place and liveness, and write
the outcome to the Jobs store.
"""

import datetime as dt
import json
import unittest
from contextlib import ExitStack, contextmanager
from unittest import mock

from lifeos.jobs import ats_detail, enrich, lanes, store
from lifeos.platform import limits
from tests.lean import Db, Http, clock, example, make, rows

PAGES = example("enrich_pages")
TITLE, DESC = PAGES["title"], PAGES["description"]
EMPLOYER = "https://careers.example.com/jobs/senior-data-engineer-1234567"
POSTING = "https://www.linkedin.com/jobs/view/4443205698"
GUEST_API = "https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/4443205698"


def page(name, role=TITLE):
    return PAGES[name].replace("{role}", role).replace("{description}", DESC)


def posting(posted, **extra):
    ld = json.dumps({"@type": "JobPosting", "title": TITLE, "datePosted": posted, "description": DESC, **extra})
    return f"<html><head><title>{TITLE}</title><script type='application/ld+json'>{ld}</script></head><body>x</body></html>"


def today():
    return store.now().date().isoformat()


class ReadPage(unittest.TestCase):
    def read(self, routes, url, **kwargs):
        http = Http(routes)
        with mock.patch.object(enrich, "fetch", http.fetch), mock.patch.object(ats_detail, "fetch", http.fetch):
            return enrich.read_page(url, TITLE, **kwargs), http.asked

    def test_the_page_decides_the_outcome(self):
        ambiguous, proof = "https://x.example/careers", {"lane": "Scale-Up", "proof": "unproven"}

        def check(case, url, html, kwargs, expected):
            self.assertEqual(self.read({"example": html}, url, **kwargs)[0]["outcome"], expected)

        rows(
            self,
            [
                ("an old posting is stale", "https://careers.example.com/j/1", posting("2020-01-01"), {}, "stale"),
                (
                    "a heading naming the role proves an ambiguous employer link",
                    ambiguous,
                    page("heading_page"),
                    {**proof, "first_party": True},
                    "ready",
                ),
                (
                    "a heading naming another role does not",
                    ambiguous,
                    page("heading_page", "Office Manager"),
                    {**proof, "first_party": True},
                    "mismatch",
                ),
                (
                    "without employer provenance a heading is no proof",
                    ambiguous,
                    page("heading_page"),
                    {**proof, "first_party": False},
                    "mismatch",
                ),
            ],
            check,
        )

    def test_a_lever_job_is_read_whole_from_the_board_api_not_just_its_opening(self):
        url = "https://jobs.lever.co/acme/00000000-0000-0000-0000-000000001035"
        with clock("2026-10-22T12:00", store):
            got, _ = self.read(
                {"api.lever.co/v0/postings/acme/00000000-0000-0000-0000-000000001035": PAGES["lever_job"]}, url
            )
        self.assertEqual(got["outcome"], "ready")
        for part in (
            "We build data tools",
            "What you will do",
            "Own the pipelines",
            "Requirements",
            "Five years",
            "Benefits",
        ):
            self.assertIn(part, got["description"]["full_text"])

    def test_a_greenhouse_embed_page_is_read_from_the_boards_own_api(self):
        shell = PAGES["greenhouse_shell"] + "<p>all roles</p>" * 500
        api = "boards-api.greenhouse.io/v1/boards/acme/jobs/4567"
        routes = {api: {"title": TITLE, "content": DESC, "first_published": today()}, "acme.example": shell}
        got, asked = self.read(routes, "https://acme.example/job-openings/?gh_jid=4567", first_party=True)
        self.assertEqual((got["outcome"], any(api in url for url in asked)), ("ready", True))
        _, asked = self.read(routes, "https://acme.example/jobs/", first_party=True)  # names no job: no API read
        self.assertFalse(any(api in url for url in asked))

    def test_board_urls_by_kind(self):
        uid = "00000000-0000-0000-0000-000000001035"
        rows(
            self,
            [
                (
                    "greenhouse job id",
                    ("greenhouse", "acme"),
                    "https://acme.example/jobs?gh_jid=4567123",
                    "https://boards.greenhouse.io/acme/jobs/4567123",
                ),
                (
                    "greenhouse id in the path",
                    ("greenhouse", "acme"),
                    "https://acme.example/careers/position/7654321/",
                    "https://boards.greenhouse.io/acme/jobs/7654321",
                ),
                (
                    "greenhouse without an id",
                    ("greenhouse", "acme"),
                    "https://acme.example/careers/data-engineer",
                    None,
                ),
                (
                    "lever",
                    ("lever", "acme"),
                    f"https://acme.example/jobs/{uid}/apply",
                    f"https://jobs.lever.co/acme/{uid}",
                ),
                (
                    "ashby",
                    ("ashby", "acme"),
                    f"https://acme.example/careers?ashby_jid={uid}",
                    f"https://jobs.ashbyhq.com/acme/{uid}",
                ),
            ],
            lambda case, board, url, expected: self.assertEqual(enrich.board_job_url(board, url), expected),
        )


class Stage(unittest.TestCase):
    """`enrich` over the real store: the pages come from the web stand-in, the browser fetch is recorded."""

    def setUp(self):
        self.db, self.browser = Db(), []
        self.addCleanup(self.db.raw.close)

    def job(self, job_id, url, source="jobright", **over):
        row = dict(id=job_id, dedupe_key=f"k{job_id}", status="RESOLVED", title=TITLE, source=source, lane="US Remote")
        self.db.insert("v7_jobs", **make("jobs_row", **{**row, "final_apply_url": url, "apply_kind": "ats", **over}))

    def row(self, job_id, *columns):
        found = self.db.rows("v7_jobs", "id=?", job_id)[0]
        return tuple(found[c] for c in columns)

    @contextmanager
    def web(self, routes):
        http = Http(routes)
        browser = lambda urls, **kw: (self.browser.extend(urls), ({}, []))[1]  # noqa: E731
        with ExitStack() as stack:
            for target, name, value in (
                (store, "connect", lambda: self.db),
                (store, "ensure_schema", lambda c: None),
                (enrich, "fetch", http.fetch),
                (ats_detail, "fetch", http.fetch),
                (enrich.tinyfish, "fetch_many", browser),
            ):
                stack.enter_context(mock.patch.object(target, name, value))
            yield http

    def test_an_empty_page_gets_one_browser_fetch_then_is_marked_and_never_sent_again(self):
        self.job(1, "https://a.example/j/1")
        self.job(2, "https://b.example/j/2", unresolved_reason=enrich.TRIED_REASON)
        with self.web({"example": page("short_page")}):
            counts = enrich.run(10, True)
        self.assertEqual((self.browser, counts["fallback_attempted"]), (["https://a.example/j/1"], 1))
        self.assertEqual([self.row(i, "unresolved_reason")[0] for i in (1, 2)], [enrich.TRIED_REASON] * 2)

    def test_a_page_that_raises_is_blocked_and_the_rest_of_the_batch_still_runs(self):
        self.job(1, "https://a.example.com/jobs/111111")
        self.job(2, "https://b.example.com/jobs/222222")
        with self.web({"a.example.com": ValueError("boom")}) as http:
            counts = enrich.run(10, False)
        self.assertEqual((len(http.asked), counts["outcome"]), (2, {"blocked": 1, "closed": 1}))

    def test_the_drain_skips_the_browser_and_saves_only_what_it_read(self):
        self.job(1, "https://a.example.com/jobs/111111")
        self.job(2, "https://b.example.com/jobs/222222")
        with self.web({"a.example.com": (403, "")}):
            counts = enrich.run(10, True, drain=True)
        self.assertEqual((counts["left_for_hourly"], self.browser), (1, []))
        self.assertEqual(self.row(1, "status", "enrich_attempts", "unresolved_reason"), ("RESOLVED", 0, None))
        self.assertEqual(self.row(2, "status"), ("CLOSED",))

    def test_the_posting_location_is_written_to_the_job(self):
        places = PAGES["locations"]
        for n in range(1, len(places) + 1):
            self.job(n, f"https://careers{n}.example.com/j/{n}", location_text=None)
        routes = {
            f"careers{n}.example.com": posting(today(), jobLocation=where)
            for n, (where, _) in enumerate(places.values(), 1)
        }
        with self.web(routes):
            enrich.run(10, True)
        self.assertEqual([self.row(n, "location_text")[0] for n in range(1, 4)], [text for _, text in places.values()])

    def test_a_linkedin_row_whose_employer_link_fails_the_match_takes_its_own_posting_which_then_proves_the_role(self):
        def check(case, source, url, kind, role, switched, after):
            self.setUp()
            self.job(1, url, source=source, source_url=POSTING, apply_kind=kind)
            with self.web({"linkedin.com": page("guest_fragment", role), "careers.example.com": page("sign_in_page")}):
                self.assertEqual(enrich.run(10, True)["linkedin_page"], switched)
            self.assertEqual(
                self.row(1, "status", "final_apply_url", "apply_kind", "resolve_attempts", "unresolved_reason"), after
            )

        rows(
            self,
            [
                (
                    "an employer link switches",
                    "linkedin-search",
                    EMPLOYER,
                    "ats",
                    TITLE,
                    1,
                    ("RESOLVED", POSTING, "aggregator", 0, None),
                ),
                (
                    "a row already on its posting keeps today's path",
                    "linkedin-alerts",
                    POSTING,
                    "aggregator",
                    "Warehouse Associate",
                    0,
                    ("NEW", None, None, 1, "link_mismatch"),
                ),
            ],
            check,
        )
        self.setUp()
        self.job(1, EMPLOYER, source="linkedin-search", source_url=POSTING)
        with self.web({"linkedin.com": page("guest_fragment"), "careers.example.com": page("sign_in_page")}) as http:
            enrich.run(10, True)
            enrich.run(10, True)
        self.assertEqual(self.row(1, "status", "final_apply_url", "apply_kind"), ("READY", POSTING, "aggregator"))
        self.assertTrue(http.asked[-1].startswith(GUEST_API))


class FirstPartyRelink(unittest.TestCase):
    def test_a_mismatch_hold_on_an_employer_board_is_read_again_in_exactly_one_hour_a_day(self):
        db = Db()
        self.addCleanup(db.raw.close)
        url, now = "https://careers.example.com/careers/product-manager", store.now()
        reasons = {11: "link_mismatch", 12: "jd_listing", 13: "jd_template"}
        for job_id in reasons:
            db.insert(
                "v7_jobs",
                **make(
                    "jobs_row", id=job_id, dedupe_key=f"k{job_id}", source="web:acme", source_url=url, updated_at=now
                ),
            )
        hours = {job_id: [] for job_id in reasons}
        for hour in range(24):
            db.raw.create_function("UTC_TIMESTAMP", 0, lambda hour=hour: f"2026-11-01 {hour:02d}:30:00")
            for job_id, reason in reasons.items():  # held again, just now, with every retry spent
                db.raw.execute(
                    "UPDATE v7_jobs SET status='HOLD', unresolved_reason=?, final_apply_url=NULL, link_proof=NULL, resolve_attempts=? WHERE id=?",
                    (reason, limits.RESOLVE_MAX_ATTEMPTS, job_id),
                )
            enrich.relink_first_party(db.cursor(), now)
            for job_id in reasons:
                got = self.row(db, job_id)
                if got[0] == "RESOLVED":
                    hours[job_id].append(hour)
                    self.assertEqual(got, ("RESOLVED", url, "unproven", limits.RESOLVE_MAX_ATTEMPTS - 1, None))
        self.assertEqual({job_id: len(found) for job_id, found in hours.items()}, {11: 1, 12: 1, 13: 1})

    @staticmethod
    def row(db, job_id):
        found = db.rows("v7_jobs", "id=?", job_id)[0]
        return tuple(
            found[c] for c in ("status", "final_apply_url", "link_proof", "resolve_attempts", "unresolved_reason")
        )


class PostedDateAuthority(unittest.TestCase):
    """The accepted Posting Date: between two employer reads the earliest wins; the lanes judge age by it."""

    def test_the_stored_date_follows_the_rule_and_decides_the_lane(self):
        description = {
            "full_text": "t" * 300,
            "summary": "s",
            "responsibilities": "",
            "requirements": "",
            "qualifications": "",
            "fingerprint": "f",
        }

        def check(case, stored, read, expected, decision):
            db = Db()
            self.addCleanup(db.raw.close)
            db.insert(
                "v7_jobs",
                **make(
                    "jobs_row",
                    id=7,
                    status="RESOLVED",
                    posted_date=stored,
                    posted_source="employer",
                    posted_age_days=40,
                ),
            )
            result = {
                "outcome": "ready",
                "description": description,
                "source_kind": "jsonld",
                "posted": read,
                "final_url": "https://example.com/j/1",
            }
            with clock("2026-10-11T12:00", store):
                enrich.save(db, 7, result)
            got = db.rows("v7_jobs", "id=7")[0]
            self.assertEqual(
                (got["status"], got["posted_date"], got["posted_source"], got["posted_age_days"]), ("READY", *expected)
            )
            facts = lanes.facts_for(
                85,
                "Program Manager",
                "Remote, US",
                "A fully remote role in the United States.",
                "$150,000 - $170,000",
                got["posted_date"],
                dt.datetime(2026, 10, 10),
            )
            self.assertEqual(lanes.decide_all("US Remote", facts, dt.date(2026, 10, 11))[0].status, decision)

        rows(
            self,
            [
                (
                    "an earlier employer date replaces a later one",
                    "2026-10-05",
                    dt.date(2026, 9, 20),
                    (dt.date(2026, 9, 20), "employer", 21),
                    "EXCLUDE",
                ),
                (
                    "the same date read again changes nothing",
                    "2026-10-05",
                    dt.date(2026, 10, 5),
                    (dt.date(2026, 10, 5), "employer", 6),
                    "ADMIT",
                ),
            ],
            check,
        )
