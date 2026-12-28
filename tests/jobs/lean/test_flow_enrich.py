"""Enrich: read the final page of each RESOLVED job for its description, posting date, place and liveness, and write
the outcome to the Jobs store.
"""

import datetime as dt
import json
import re
import unittest
from unittest import mock

from lifeos.jobs import ats_detail, enrich, store
from tests.lean import Db, Http, clock, example, rows

PAGES = example("enrich_pages")
TITLE, DESC, UID = PAGES["title"], PAGES["description"], "00000000-0000-0000-0000-000000001035"
EMPLOYER, POSTING = "https://careers.example.com/jobs/senior-data-engineer-1234567", PAGES["posting"]
PLAIN = re.sub("<[^>]+>", "", DESC).strip()
A, B = "https://a.example.com/j/1", "https://b.example.com/j/2"


def page(name, role=TITLE):
    return PAGES[name].replace("{role}", role).replace("{description}", DESC)


def posting(posted, **extra):
    ld = json.dumps({"@type": "JobPosting", "title": TITLE, "datePosted": posted, "description": DESC, **extra})
    return f"<html><title>{TITLE}</title><script type='application/ld+json'>{ld}</script><body>x</body></html>"


def fill(value):
    """Row text to page text: {D} is the description, {400} that many characters with a job word, {x400} without."""
    text = re.sub(r"\{(x?)(\d+)\}", lambda m: ("" if m[1] else "experience ").ljust(int(m[2]), "z"), value)
    return text.replace("{D}", PLAIN)


def answer(value):
    """A row's page: text, [status, text], {"ld": posting}, {"seq": one per call} or an API's own JSON."""
    if isinstance(value, dict) and "seq" in value:
        return [answer(one) for one in value["seq"]]
    if isinstance(value, dict) and "ld" in value:
        ld = json.dumps({"@type": "JobPosting", **value["ld"]})
        return fill(f"<title>x</title><script type='application/ld+json'>{ld}</script>{TITLE} " + "{D}")
    return (
        (value[0], fill(value[1]))
        if isinstance(value, list)
        else fill(value if isinstance(value, str) else json.dumps(value))
    )


class Enrich(unittest.TestCase):
    """The pages come from the web stand-in, the browser fetch is recorded, the store is the real schema."""

    def setUp(self):
        self.db, self.http, self.browser, self.found = Db().serve(self, store), Http(), [], {}
        for target in (enrich, ats_detail):
            self.enterContext(mock.patch.object(target, "fetch", self.http.fetch))
        browse = lambda urls, **kw: (self.browser.extend(urls), (self.found, []))[1]  # noqa: E731
        self.enterContext(mock.patch.object(enrich.tinyfish, "fetch_many", browse))

    def got(self, job_id, *columns):
        return tuple(self.db.rows("v7_jobs", "id=?", job_id)[0][c] for c in columns)

    def test_each_link_and_page_gives_its_outcome_at_every_limit(self):
        for reader in (enrich.impersonate, enrich.egress):  # a second look, as a browser or from an honest address
            self.enterContext(
                mock.patch.object(reader, "honest" if reader is enrich.egress else "fetch", self.http.fetch)
            )

        def check(case, url, routes, kwargs, want):
            self.http.routes = {part: answer(value) for part, value in routes.items()}
            with clock("2026-10-22T12:00", store):
                got = enrich.read_page(url, kwargs.pop("title", TITLE), **kwargs)
            got = {**got, **got.get("description", {}), "posted": got.get("posted") and str(got["posted"])}
            got["text"] = got.get("full_text")
            want = {k: fill(v) if isinstance(v, str) else v for k, v in want.items()}
            self.assertEqual({k: got.get(k) for k in want}, want)

        rows(self, map(tuple, PAGES["reads"]), check)

    def test_the_stage_writes_each_outcome_and_spends_the_browser_once(self):
        linkedin = {"linkedin.com": page("guest_fragment"), "careers.example.com": page("sign_in_page")}
        places, today = PAGES["locations"], store.now().date().isoformat()
        located = {f"careers{n}.example.com": posting(today, jobLocation=p) for n, (p, _) in enumerate(places.values())}
        lk = {"source": "linkedin-search", "source_url": POSTING}
        own, other = {**lk, "apply_kind": "aggregator", "source": "linkedin-alerts"}, dict(linkedin)
        other["linkedin.com"] = page("guest_fragment", "Warehouse Associate")
        cols = ("status", "final_apply_url", "apply_kind", "resolve_attempts")
        cols += ("unresolved_reason",)
        one = lambda *values: [dict(zip(cols, values, strict=False))]  # noqa: E731

        tried = enrich.TRIED_REASON
        ago = lambda days: (store.now().date() - dt.timedelta(days=days)).isoformat()  # noqa: E731
        own_board, uk = {"source": "web:acme", "source_url": EMPLOYER}, {"source": "web:acme", "lane": "Scale-Up"}
        lever, ashby = f"https://jobs.lever.co/acme/{UID}", "https://ashbyhq.com/acme/x-y-z1"
        workday, thin = "https://acme.wd5.myworkdayjobs.com", f"{TITLE} experience ".ljust(300, "z")
        info = {"title": "", "jobDescription": thin, "startDate": ago(20)}
        found = {f"{workday}/wday/cxs/acme/C/job/R/PM_R1": json.dumps({"jobPostingInfo": info})}
        found |= {
            EMPLOYER: posting(ago(20), description=thin),
            "https://z.example/a-b": page("sign_in_page").replace("Sign in |", "Data Engineer"),
        }
        found |= {"https://z.example/a-b-c": found["https://z.example/a-b"]}
        found = {url: {"text": text} for url, text in found.items()}
        template = posting(today, description=DESC + " %JOB_FIELD%" * 3)
        reasons = {"http_500": 4, tried: 1}
        reports = {
            "blocked_final": {
                "reasons": reasons,
                "families": {"linkedin": 2, "lever.co": 1, "ashbyhq.com": 1, "employer_site": 1},
                "by_source": {"none": 4, "page_text": 1},
            }
        }
        reports["mismatch"] = {"reasons": {"title": 1, "jd_template": 1}, "by_source": {"jobright": 1, "unknown": 1},
                               "families": {"employer_site": 2}, "repeat": 1}  # fmt: skip

        def check(case, jobs, routes, run, counts, want, browser=(), asked=None, runs=1, found=None):
            self.db, self.browser[:], self.found = Db().serve(self, store), [], found or {}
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
                ("the drain skips the browser", [(A, {}), (B, {}), (EMPLOYER, {})], {"a.example.com": (403, "")}, (True, True),
                 {"left_for_hourly": 1},
                 [{"status": "RESOLVED", "enrich_attempts": 0, "unresolved_reason": None}] + [{"status": "CLOSED"}] * 2),
                ("a dry run reports why and writes nothing", [(POSTING, {}), (POSTING.replace("www.", ""), {}), (lever, {}), (ashby, {}), (A, {}),
                 (B, {"unresolved_reason": "link_mismatch"}), (EMPLOYER, {"source": ""})],
                 {"a.example": page("short_page"), "b.example": page("heading_page", "Cook").replace("Careers", "Cook"), "careers.": template, "": (500, "")},
                 (False,), reports, [{"status": "RESOLVED", "unresolved_reason": None}], None),
                ("only a linkedin row without a page problem takes its own numbered posting", [(A, {**lk, "source": "lensa"}), (EMPLOYER, lk),
                 (B, {**lk, "source_url": "https://www.linkedin.com/jobs/"})], {"careers.": template, "": page("sign_in_page")}, (True,),
                 {"linkedin_page": 0}, [{"status": "NEW"}] * 3),
                ("the browser's page is judged by its lane, board and proof", [(f"{workday}/C/job/R/PM_R1", uk), (EMPLOYER, uk),
                 ("https://z.example/a-b", {"link_proof": "unproven"}), ("https://z.example/a-b-c", {"link_proof": "unproven"})], {"": (406, "")},
                 (True,), {"tinyfish_recovered": 4}, [{"status": s} for s in ("READY", "READY", "NEW", "READY")], None, None, 1, found),
                ("a bounced own-board job is put back, a stale one only when young", [(None, {**own_board, "status": "NEW", "unresolved_reason": "link_mismatch"}),
                 (A, {**own_board, "status": "EXCLUDED_STALE", "lane": "Newsletter", "posted_date": ago(20)}),
                 (B, {**own_board, "status": "EXCLUDED_STALE", "posted_date": ago(10)}),
                 (None, {**own_board, "source_url": "https://careers.b.example.com/", "status": "NEW", "unresolved_reason": "link_mismatch"})],
                 {"": posting(today)}, (True,), {"relinked": 2},
                 [{"status": "READY", "link_proof": None}, {"status": "EXCLUDED_STALE"}, {"status": "READY"}, {"status": "NEW"}]),
                ("the posting's place is written", [(f"https://careers{n}.example.com/j/{n}", {"location_text": None})
                 for n in range(3)], located, (True,), {}, [{"location_text": t} for _, t in places.values()]),
                ("an employer link that fails switches to its posting", [(EMPLOYER, lk)], linkedin, (True,),
                 {"linkedin_page": 1}, one("RESOLVED", POSTING, "aggregator", 0, None)),
                ("a row on its own posting keeps today's path", [(POSTING, own)], other,
                 (True,), {"linkedin_page": 0}, one("NEW", None, None, 1, "link_mismatch")),
                ("the posting then proves the role", [(EMPLOYER, lk)], linkedin, (True,), {},
                 one("READY", POSTING, "aggregator"), (), lambda urls: urls[-1].startswith(PAGES["guest_api"]), 2)
            ],
            check
        )  # fmt: skip
