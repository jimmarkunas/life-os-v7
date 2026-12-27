"""The UK sponsor register and its loader; the US Remote board pass through to the Ledger, and the audit that trashes
a second Ledger page for one vacancy only when identity is shown and nobody is pursuing it."""

import json
import unittest
from datetime import date, datetime, timedelta
from unittest import mock

from lifeos.jobs import audit, enrich, guard, publish, sponsors, store
from lifeos.jobs.fit import stage as fit_stage
from lifeos.jobs.lanes import NEGATIVE, POSITIVE, UNRESOLVED
from lifeos.sources.discovery import sponsor_register as reg
from lifeos.sources.web import boards, lister
from tests.lean import Db, Http, Ledger, example, props, rows

PAGE, NOW = example("resolve_web"), datetime(2026, 11, 12, 20, 0)
PUB = {"status": "PUBLISHED", "lane": "US Remote"}
TITLE, REQ = "Senior Technical Program Manager", "https://boards.greenhouse.io/acme/jobs/"
UNSET = {"Applied On": ("date", None), "Saturn Decision": ("select", None)}
TEXT = {"source_kind": "ats", "full_text": PAGE["pm_description"], "fingerprint": "f", "fetched_at": "2026-12-01"}


class Sponsors(unittest.TestCase):
    def test_an_employer_is_on_off_or_unresolved(self):
        register = sponsors.Register(reg.parse("\n".join(PAGE["sponsor_csv"]))[0])
        rows(
            self,
            [
                ("Zentaro", register, POSITIVE),
                ("Acme Widgets Inc", register, POSITIVE),
                ("Downgraded Co", register, NEGATIVE),  # not on the Skilled Worker, A-rated register
                ("Quillbrook Recruitment", register, UNRESOLVED),  # an intermediary
                ("", register, UNRESOLVED),
                ("Global Ltd", register, UNRESOLVED),  # a name that says nothing
                ("Ltd", register, UNRESOLVED),
                ("Zentaro", sponsors.Register([]), UNRESOLVED),  # no register loaded: Review, never NEGATIVE
            ],
            lambda company, register, want: self.assertEqual(register.state(company), want),
        )

    def test_write_mode_through_the_contract_replaces_the_table_and_reports_the_same_counts(self):
        def load(target):
            db, link = Db(dates=True).serve(self, reg.store), "https://assets.publishing.service.gov.uk/x/Worker.csv"
            db.insert("v7_sponsors", name_key="old sponsor", name="Old Sponsor Ltd", refreshed_at="2026-10-01 00:00:00")
            csv = [PAGE["sponsor_csv"][0], *(f"{name},Leeds,,Worker (A rating),Skilled Worker" for name in names)]
            web = Http({reg.PAGE: json.dumps({"details": {"attachments": [{"url": link}]}}), link: "\n".join(csv)})
            return target(40, True, now=NOW, fetcher=web.fetch, environ={}), db.rows("v7_sponsors")

        names = [f"Qx{i:05d}z Ltd" for i in range(reg.MIN_ROWS + 25)]
        counts, saved = load(reg.CONTRACT)
        self.assertEqual(counts, {"status": "OK", "sponsors": reg.MIN_ROWS + 25, "saved": True})
        self.assertEqual((sorted(r["name"] for r in saved), {r["refreshed_at"] for r in saved}), (names, {NOW}))
        self.assertEqual(counts, load(reg.run)[0])  # the old register is gone; the contract counts as run does


class UsRemote(unittest.TestCase):
    def setUp(self):
        self.db, self.ledger = Db().serve(self, store), Ledger()
        self.ledger.calls = 0  # publish reports the client's call count

    def test_an_irrelevant_profession_is_never_stored_and_never_published(self):
        jobs = [{**job, "posted": date.today() - timedelta(days=2)} for job in PAGE["us_remote_jobs"]]
        detail = {"title": TITLE, "content": example("fit_examples", "posting"), "absolute_url": REQ + "7001"}
        env = {"FIT_PROFILE_JSON": json.dumps(example("fit_examples", "profile")), "V7_FIT_GATE": "true"}
        self.enterContext(mock.patch.object(enrich, "fetch", Http({"jobs/7001": detail}).fetch))
        self.enterContext(mock.patch.object(enrich.tinyfish, "fetch_many", side_effect=AssertionError))  # no browser
        self.enterContext(mock.patch.object(publish, "Client", lambda environ: self.ledger))
        listing = lambda source: lister.Listing(lister.COMPLETE, jobs)  # noqa: E731
        board, now = PAGE["us_remote_board"], datetime.now()
        boards.backfill(40, True, now, lister_fn=listing, sources=[board], environ={"BOARDS_BACKFILL": "on"})
        boards.run(40, True, now, lister_fn=listing, sources=[board], environ={})
        enrich.run(50, True), fit_stage.run(100, True, env), publish.run(60, True, env)
        self.assertEqual([r["source_url"] for r in self.db.rows("v7_jobs")], [REQ + "7001"])  # the engineer is not
        self.assertEqual([p["properties"]["Apply URL"]["url"] for p in self.ledger.pages.values()], [REQ + "7001"])

    def test_the_audit_trashes_a_second_page_only_for_a_shown_identity_nobody_pursues(self):
        def check(case, copies, trashed, applied, duplicates, statuses):
            self.setUp()
            originals = [(REQ + n, "p" + n, False, "web:gh-acme", "Remote - US") for n in ("8001", "8002", "8003")]
            for url, page, pursued, src, at in originals + copies:  # three requisitions, one company and title
                job = self.db.job(source=src, final_apply_url=url, notion_page_id=page, location_text=at, **PUB)
                self.db.insert("v7_job_descriptions", job_id=job, **TEXT)
                self.ledger.page(page, source="ledger", **props(TITLE, title_name="Job", Applied=pursued, **UNSET))
            with mock.patch.object(audit.notion_adapter, "Client", lambda environ: self.ledger):
                counts = audit.run(500, True, {"V7_FIT_GATE": "true"})
            self.assertEqual([p for p, page in self.ledger.pages.items() if page["in_trash"]], trashed)
            got = (counts["protected"].get("applied", 0), counts["by_reason"].get("duplicate_page", 0))
            self.assertEqual(got, (applied, duplicates))
            for url, want in statuses.items():
                row = self.db.rows("v7_jobs", "final_apply_url=?", url)[0]
                self.assertEqual((row["status"], row["unresolved_reason"]), want)

        jid = "https://www.acme.example/careers?gh_jid=8002"
        src = "https://job-boards.greenhouse.io/acme/jobs/8002?gh_src=x"
        li = "https://www.linkedin.com/jobs/view/4455667788"  # same company and title, no vacancy id on this link
        same = [(jid, "dup0", False, "web:x", None), (src, "dup1", True, "web:x", None)]
        published = ("PUBLISHED", None)
        gone = {jid: ("DUPLICATE", "same_opening"), REQ + "8002": published}
        rows(
            self,
            [  # the pursued page stays; the first page is never the one that goes
                ("one vacancy twice", same, ["dup0"], 1, 2, gone),
                ("no vacancy id on one link", [(li, "li", False, "linkedin-alerts", None)], [], 0, 0, {li: published}),
            ],
            check,
        )
        unread = props(TITLE, title_name="Job", Applied=False, **{"Applied On": ("date", None)})  # no Saturn Decision
        self.ledger.page("blank", source="ledger", **unread)
        self.assertEqual(guard.protection(self.ledger, "blank", "Acme", TITLE), guard.UNREADABLE)
