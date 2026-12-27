"""What reaches the Job Ledger: the lane policies admit it, a second publish run reads no Apply URLs and changes nothing,
the read-back fails a page not as sent, Fit sync stops after three Notion errors, and a tick joins a step never reached."""

import unittest
import uuid
from datetime import date, datetime, timedelta
from unittest import mock

from lifeos.jobs import fit_sync, lanes, publish, readback, store
from lifeos.jobs.identity import aggregator_twin, url_key
from lifeos.jobs.lanes import POLICIES, POSITIVE, Facts, qualify
from lifeos.platform import ledger_claim
from tests.lean import Db, Ledger, clock, example, make, props, rows

UNTOLD = ("calls", "target")
NOON = "2026-12-02 13:00:00"
TODAY, SW = date(2026, 10, 1), {"Skilled Worker": POSITIVE}
UK = {"fit": 80, "market": "UK", "work_mode": "onsite", "geography": POSITIVE}


class Reaching(unittest.TestCase):
    def setUp(self):
        self.db, self.notion = Db().serve(self, store), Ledger()
        self.notion.calls = 0  # the client's call counter, which publish reports
        self.enterContext(mock.patch.object(publish, "Client", lambda environ: self.notion))

    def job(self, url="https://boards.example.com/a/1", **cols):
        """A job with a stored Fit score. -> its id."""
        self.db.insert("v7_job_fit", **make("store_fit_row", job_id=(job := self.db.job(final_apply_url=url, **cols))))
        return job

    def shown(self, page):
        """A Ledger page as the owner reads it: {property: plain value}."""
        many = lambda prop: [v["name"] for v in prop["multi_select"]] if "multi_select" in prop else None  # noqa: E731
        said = {n: many(p) or self.notion.value(page["id"], n) for n, p in page["properties"].items()}
        return {**said, "Stable Job Key": (said.get("Stable Job Key") or "").lstrip("0")}

    def published(self, jobs, held, gate="true"):
        """One live publish run over `jobs` with `held` Ledger pages. -> [each job's status, reason and page], what
        each new page says other than the usual page, the counts that are not nought."""
        self.enterContext(clock(NOON, store, ledger_claim))
        for job in jobs:
            fit, text = job.pop("fit", {}), job.pop("text", {})
            n = self.db.job(**{**example("store_cases", "ready"), "id": len(self.db.rows("v7_jobs")) + 1, **job})
            self.db.insert("v7_job_descriptions", **make("store_description_row", job_id=n, **text))
            if fit is not None:
                self.db.insert("v7_job_fit", **make("store_fit_row", job_id=n, **fit))
        for n, page in enumerate(held, 1):
            code = page.pop("fail", None)
            self.notion.fail.update(code or {})
            values = {k: tuple(v) if isinstance(v, list) else v for k, v in page.items()}
            if values:
                self.notion.page(f"held{n}", source="ledger", **props("Held", title_name="Job", **values))
        counts, usual = publish.run(60, True, {"V7_FIT_GATE": gate}), example("store_cases", "page")
        states = [
            [r["status"], r["unresolved_reason"], (r["notion_page_id"] or "").lstrip("0")]
            for r in self.db.rows("v7_jobs")
        ]
        pages = [self.shown(p) for p in self.notion.pages.values() if not p["id"].startswith("held")]
        diff = [{k: p.get(k) for k in {**usual, **p} if p.get(k) != usual.get(k)} for p in pages]
        some = lambda c: {k: some(v) if isinstance(v, dict) else v for k, v in c.items() if v and k not in UNTOLD}  # noqa: E731
        return [states, diff, some(counts)]

    def test_each_ready_job_becomes_one_ledger_page_with_what_is_known_or_is_held_back_with_its_reason(self):
        def case(name, *given):
            self.setUp()
            self.assertEqual(self.published(*given[:-1]), given[-1])

        rows(self, example("store_cases", "published"), case)

    def test_the_skilled_worker_policy(self):
        self.assertTrue((policy := POLICIES["Skilled Worker"]).enabled)

        def case(name, over, want):
            days = over.pop("days", 2)  # since it was posted; None: no posting date
            facts = Facts(**{**UK, "route": SW, "posted": days and TODAY - timedelta(days=days), **over})
            self.assertEqual(qualify(policy, facts, TODAY).status, want)

        rows(self, map(tuple, example("store_cases", "skilled_worker")), case)

    def test_each_stored_job_is_admitted_reviewed_or_excluded_in_its_lane_at_every_limit(self):
        def case(name, lane, over, want):
            job = {
                "fit": 80,
                "title": "Program Manager",
                "location": "Remote - US",
                "text": "",
                "pay": None,
                "days": 2,
                **over,
            }
            days, exclusion, text = job.pop("days"), job.pop("exclusion", None), job.pop("text")
            first = [job.pop(k) for k in ("fit", "title", "location")]
            first += [text and text.replace("*", "x " * 3000), job.pop("pay")]  # * is 6,000 characters of other text
            posted = None if days is None else TODAY - timedelta(days=days)
            decision, shown, eligible = lanes.decide_all(
                lane, lanes.facts_for(*first, posted, None, **job), TODAY, exclusion
            )
            self.assertEqual([decision.status, decision.reason, shown, eligible], want)

        rows(self, map(tuple, example("store_cases", "lanes")), case)  # fmt: skip

    def read_back(self, page, blocks, fit=80):
        """One published job whose Ledger page differs by `page` and holds `blocks`. -> why it fails, verified or not."""
        key, flags = f"{self.job(status='PUBLISHED', notion_page_id='p-1'):064d}", page.pop("flags", {})
        self.db.raw.execute("UPDATE v7_job_fit SET score=?", (fit,))
        sent = {"Stable Job Key": key, "Apply URL": "https://boards.example.com/a/1", "LIFE OS Fit": 80, **page}
        sent["Apply URL"], title = ("url", sent["Apply URL"]), sent.pop("title", "Product Manager")
        for twin in range(1 + sent.pop("twins", 0)):
            self.notion.page(f"p{twin + 1}", source="ledger", **props(title, title_name="Job", **sent))
        self.notion.pages["p1"].update(flags)
        for kind, text in blocks:
            self.notion.block("p1", kind, text.replace("KEY", key))
        counts = readback.run(self.notion, True)
        return [counts["why"], counts["verified"], self.db.rows("v7_jobs")[0]["verified_at"] is not None]

    def test_a_page_is_finished_only_when_the_ledger_holds_it_as_sent(self):
        def case(name, *given):
            self.setUp()
            self.assertEqual(self.read_back(*given[:-1]), given[-1])

        rows(self, example("store_cases", "read_back"), case)

    def synced(self, job, fit, gate=True):
        """One Fit sync of a published job. -> what its page then says."""
        n = self.db.job(status="PUBLISHED", notion_page_id="p1", **job)
        self.db.insert("v7_job_fit", **make("store_fit_row", job_id=n, **fit))
        self.notion.page("p1", source="ledger")
        fit_sync.run(self.notion, True, gate)
        return {k: v for k, v in self.shown(self.notion.pages["p1"]).items() if v}

    def order(self, limit, hour, *jobs):
        """The jobs (id, admission, fit, days since posted, days since found, source) one run publishes, in order."""
        found = lambda d: datetime(2026, 12, 2) - timedelta(days=d)  # noqa: E731
        when = lambda j: [*j[:3], None if j[3] is None else found(j[3]).date(), found(j[4]), *j[5:]]  # noqa: E731
        return publish.order([when(job) for job in jobs], limit, hour)

    def same(self, one, other, place=None, other_place=None):
        """Whether two links are one vacancy; and whether the first, on a job site, is a copy of the second."""
        one, other = ((link or "").replace("POSTING-ID", str(uuid.UUID(int=7))) for link in (one, other))
        return [url_key(one) == url_key(other), aggregator_twin(one, place, other, other_place, publish.AGGREGATOR)]

    def test_each_rule_about_a_job_gives_its_answer_at_every_limit(self):
        def case(name, rule, given, want):
            self.setUp()
            self.assertEqual(getattr(self, rule)(*given), want)

        rows(self, example("store_cases", "rules"), case)
