"""What reaches the Job Ledger: the lane policies admit it, a second publish run reads no Apply URLs and changes nothing,
the read-back fails a page not as sent, Fit sync stops after three Notion errors, and a tick joins a step never reached."""

import contextlib
import io
import unittest
import uuid
from datetime import date, datetime, timedelta
from unittest import mock

from lifeos.jobs import fit_sync, lanes, publish, readback, store, tick
from lifeos.jobs.identity import aggregator_twin, url_key
from lifeos.jobs.lanes import EXCLUDE, POLICIES, POSITIVE, Facts, qualify
from lifeos.jobs.tick import Step
from lifeos.platform import ledger_claim
from tests.lean import Db, Ledger, clock, example, make, no_sleep, props, rows

UNTOLD = ("calls", "target")
NOON = "2026-12-02 13:00:00"
TODAY, SW, GATE = date(2026, 10, 1), {"Skilled Worker": POSITIVE}, {"V7_FIT_GATE": "true"}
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

    def test_a_hard_exclusion_beats_the_keep_list_and_a_contradicted_remote_place_is_excluded_with_its_words(self):
        today, place = date(2026, 10, 4), ("Product Designer (Platform)", "London · office · United Kingdom", "x")
        facts = lanes.facts_for(80, *place, None, None, today, route="Scale-up:POSITIVE", first_party=True, kept=True)
        self.assertEqual(lanes.decide("Scale-Up", facts, today, exclusion="clinical")[0].status, EXCLUDE)
        text = ("Remote - US", "Technical Program Manager", "You must work onsite at our Chicago office.")
        mode, words = lanes.work_mode_evidence(*text)
        facts = Facts(fit=80, market="US", work_mode=mode, work_evidence=words, posted=TODAY - timedelta(days=1))
        decision = qualify(POLICIES["US Remote"], facts, TODAY)
        self.assertEqual(
            (decision.status, decision.reason), (EXCLUDE, 'not remote: onsite required ("must work onsite")')
        )
        self.assertEqual(lanes.detect_work_mode("Remote - US", "", "Great team. #LI-Hybrid"), "hybrid")

    def test_a_second_publish_run_reads_no_ledger_urls_and_changes_nothing(self):
        on_ledger = "https://careers.example.com/jobs/director-ta"
        self.notion.page("old", source="ledger", **props(**{"Apply URL": ("url", on_ledger), "Stable Job Key": "k0"}))
        for url in (on_ledger, "https://careers.example.com/jobs/other"):
            self.job(url, status="DUPLICATE", unresolved_reason="in_ledger")
        state = lambda: {r["id"]: r["status"] for r in self.db.rows("v7_jobs")}  # noqa: E731
        scans = lambda: [b for _, path, b in self.notion.log if path.endswith("/query") and "filter" not in (b or {})]  # noqa: E731
        first = publish.run(0, True, GATE)
        self.assertEqual((first["seeded"], first["released"], state()), (1, 1, {1: "DUPLICATE", 2: "READY"}))
        seen, urls = len(scans()), self.db.rows("v7_ledger_urls")
        again = publish.run(0, True, GATE)
        self.assertEqual((again["seeded"], again.get("released", 0)), (0, 0))
        self.assertEqual((len(scans()), self.db.rows("v7_ledger_urls")), (seen, urls))
        changed = [entry for entry in self.notion.writes() if not entry[1].endswith("/query")]
        self.assertEqual((state(), changed), ({1: "DUPLICATE", 2: "READY"}, []))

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

    def test_a_refused_fit_sync_write_fails_unless_the_page_is_in_the_trash_and_errors_stop_after_three(self):
        def case(name, pages, page, code, failed, gone, state, writes, marked):
            self.setUp()
            for n in range(1, pages + 1):
                self.job(status="PUBLISHED", notion_page_id=f"p{n}")
                if page:  # else Notion cannot read the page at all
                    self.notion.pages[self.notion.page(f"p{n}")].update(page)
            self.notion.fail = {"/pages/": code}
            counts = fit_sync.run(self.notion, True, gated=True)
            got = (counts["failed"], counts["synced"], counts.get("page_gone"), counts.get("failed_page"))
            self.assertEqual((*got, counts.get("failed_why")), (failed, 0, gone, state, code if failed else None))
            self.assertEqual(len([w for w in self.notion.writes() if w[1].startswith("/pages/")]), writes)
            synced = {r["fit_synced_at"] is not None for r in self.db.rows("v7_jobs")}
            self.assertEqual(synced, {marked})  # a gone page is marked, so it is not asked again

        cases = (
            ("errors stop after three", 5, {"in_trash": False}, "NOTION_HTTP_500", 3, None, "open", 3, False),
            ("in the trash", 1, {"in_trash": True}, "NOTION_HTTP_400", 0, 1, None, 1, True),
            ("unreadable", 1, None, "NOTION_HTTP_400", 1, None, "unreadable", 1, False),
        )
        rows(self, cases, case)

    def test_a_scored_legacy_row_with_an_empty_role_is_filled_from_the_job_title(self):
        key = f"{self.job(status='PUBLISHED', notion_page_id='p1', title='Credit Product Manager'):064d}"
        self.notion.page("p1", source="ledger", **props(**{"Stable Job Key": key, "Role": None}))
        counts = fit_sync.backfill_roles(self.notion, True)
        self.assertEqual((counts["role_due"], counts["role_filled"], counts["role_failed"]), (1, 1, 0))
        role = self.notion.pages["p1"]["properties"]["Role"]["rich_text"][0]["text"]["content"]
        self.assertEqual(role, "Credit Product Manager")
        patched = [sorted(body["properties"]) for verb, _, body in self.notion.writes() if verb == "PATCH"]
        self.assertEqual(patched, [["Role"]])

    def test_an_until_step_that_is_never_reached_is_still_joined_at_the_end_of_the_run(self):
        plan = (Step("slow", 20, group="A", early=True, until="gone"), Step("quick", 20, group="A"), Step("last", 20))
        stages = {name: (lambda limit, live: 0) for name in ("slow", "quick", "last")}
        concurrency = {"caps": {"linkedin": 1, "tinyfish": 1, "ats": 8}, "parallel": 4}
        with no_sleep(tick), contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            result = tick.tick(False, plan=plan, stages=stages, concurrency=concurrency)
        self.assertEqual(result, {"slow": "ok", "quick": "ok", "last": "ok"})
