"""the cloud-Fit shadow."""

import contextlib
import datetime
import json
import unittest
from unittest import mock

from lifeos import run as lifeos_run
from lifeos.jobs.fit import cloud, edge, stage
from tests.jobs.fit.test_edge import Endpoint, refusal, reply
from tests.jobs.fit.test_fit import GOOD, PROFILE

T = datetime.datetime(2026, 10, 18, 22, 0, 0)
REF = "0123456789abcdef"
SHADOW = {"V7_CLOUD_FIT": "shadow", "V7_CLOUD_FIT_PROFILE_REF": REF, "IMESSAGE_ALERTS_HOST": "oracle.example"}
STATIC = (
    "score",
    "decision",
    "line",
    "why",
    "exclusion",
    "confidence",
    "model_version",
    "profile_hash",
    "jd_fingerprint",
    "admission",
    "admission_reason",
    "lane",
    "eligible",
)
CLOUD = (
    "cloud_status",
    "cloud_reason",
    "cloud_score",
    "cloud_confidence",
    "cloud_rationale",
    "cloud_request_hash",
    "cloud_model",
    "cloud_run_id",
    "cloud_jd_fingerprint",
    "cloud_at",
)


class Base(unittest.TestCase):
    def setUp(self):
        from tests.jobs.fakes_jobsdb import JobsDB

        self.db = JobsDB()
        self.addCleanup(self.db.raw.close)
        clock = mock.patch.object(stage, "_now", return_value=T)  # the fixtures are dated T
        clock.start()
        self.addCleanup(clock.stop)

    def job(
        self,
        job_id,
        status="READY",
        admission="ADMIT",
        page=None,
        exclusion=None,
        cloud_status=None,
        seen=T,
        text=GOOD,
        kind="ats_api",
        url="https://boards.greenhouse.io/acme/jobs/100",
        source="jobright",
    ):
        self.db.insert(
            "v7_jobs",
            id=job_id,
            dedupe_key=f"k{job_id:03d}",
            status=status,
            title="Technical Program Manager",
            company="Acme",
            first_seen=seen,
            last_seen=seen,
            updated_at=seen,
            lane="Newsletter",
            location_text="Remote - United States",
            notion_page_id=page,
            final_apply_url=url,
            source=source,
        )
        self.db.insert(
            "v7_job_descriptions",
            job_id=job_id,
            source_kind=kind,
            full_text=text,
            fingerprint=f"fp{job_id}",
            fetched_at=seen,
        )
        self.db.insert(
            "v7_job_fit",
            job_id=job_id,
            score=80,
            decision="Go",
            line="fits",
            confidence="high",
            model_version="6",
            profile_hash="p",
            jd_fingerprint=f"fp{job_id}",
            scored_at=seen,
            admission=admission,
            admission_reason=None,
            lane="US Remote",
            eligible="US Remote",
            exclusion=exclusion,
            cloud_status=cloud_status,
        )

    def fit_stage(self, *extra):
        """The Fit stage over this test's store with its profile and sponsor register stubbed"""
        stack = contextlib.ExitStack()
        for patch in (
            mock.patch.object(stage.store, "connect", return_value=self.db),
            mock.patch.object(stage.store, "ensure_schema"),
            mock.patch.object(stage.fit_profile, "load", return_value=PROFILE),
            mock.patch.object(stage.sponsors, "load", return_value=None),
            *extra,
        ):
            stack.enter_context(patch)
        return stack

    def row(self, job_id, columns):
        return self.db.raw.execute(f"SELECT {', '.join(columns)} FROM v7_job_fit WHERE job_id=?", (job_id,)).fetchone()

    def run_cloud(self, environ, send, live=True, clock=None, started=None):
        with mock.patch.object(cloud.store, "connect", return_value=self.db):
            return cloud.run(environ, live, started, PROFILE, send=send, **({"clock": clock} if clock else {}))


class _OffByDefault(Base):
    def test_unset_unknown_and_off_read_nothing_and_call_nothing(self):
        self.job(1)
        endpoint = Endpoint()
        for environ in (
            {},
            {"V7_CLOUD_FIT": "off"},
            {"V7_CLOUD_FIT": "yes"},
            {"V7_CLOUD_FIT": ""},
            {**SHADOW, "V7_CLOUD_FIT": "OFF"},
        ):
            with mock.patch.object(cloud.store, "connect", side_effect=AssertionError("off must not touch the store")):
                counts = cloud.run(environ, True, send=endpoint)
            self.assertEqual((counts["cloud_fit"], counts["cloud_calls"]), ("off", 0), environ)
        self.assertEqual(endpoint.sent, [])
        self.assertEqual(self.row(1, CLOUD), (None,) * len(CLOUD))

    def test_on_is_refused_and_canary_outside_the_fit_stage_asks_nothing(self):
        self.job(1)
        endpoint = Endpoint()
        self.assertEqual(
            self.run_cloud({**SHADOW, "V7_CLOUD_FIT": "on"}, endpoint)["cloud_fit"], "DEGRADED(MODE_NOT_AUTHORIZED)"
        )  # full on: a separate decision
        self.assertEqual(
            self.run_cloud({**SHADOW, "V7_CLOUD_FIT": "canary"}, endpoint)["cloud_fit"],
            "DEGRADED(CANARY_WITHOUT_PROMOTION)",
        )  # admission is the stage's
        self.assertEqual(endpoint.sent, [])

    def test_a_dry_run_and_missing_configuration_ask_nothing(self):
        self.job(1)
        endpoint = Endpoint()
        self.assertEqual(self.run_cloud(SHADOW, endpoint, live=False)["cloud_fit"], "dry_run")
        for environ, code in (
            ({**SHADOW, "V7_CLOUD_FIT_PROFILE_REF": ""}, "PROFILE_REF_UNCONFIGURED"),
            ({**SHADOW, "V7_CLOUD_FIT_PROFILE_REF": "Jim, 15 years"}, "PROFILE_REF_UNCONFIGURED"),
            ({**SHADOW, "IMESSAGE_ALERTS_HOST": ""}, "FIT_EDGE_NO_HOST"),
            ({**SHADOW, "V7_CLOUD_FIT_PER_RUN": "0"}, "PER_RUN_ZERO"),
        ):
            counts = self.run_cloud(environ, endpoint)
            self.assertEqual((counts["cloud_fit"], counts["cloud_calls"]), (f"DEGRADED({code})", 0))
        self.assertEqual(endpoint.sent, [])

    def test_the_fit_stage_composes_it_after_its_static_write_and_off_leaves_the_stage_counts_unchanged(self):
        self.job(1)
        self.db.raw.execute("DELETE FROM v7_job_fit")  # a new job: the stage scores it
        endpoint = Endpoint()
        with self.fit_stage(mock.patch.object(edge, "exchange", endpoint)):
            counts = stage.run(10, True, {})
        self.assertEqual((counts["picked"], counts["cloud_fit"], counts["cloud_calls"]), (1, "off", 0))
        self.assertEqual(endpoint.sent, [])
        self.assertIsNotNone(self.row(1, ("score",))[0])


class _Selection(Base):
    def test_only_new_eligible_unasked_records_are_asked_in_a_stable_order(self):
        self.job(1, status="PUBLISHED", page="page1")  # published: never, whatever changes on it later
        self.job(2, page="page2")  # has a Ledger page
        self.job(3, admission="EXCLUDE")
        self.job(4, exclusion="named employer")
        self.job(5, cloud_status="OK")  # already asked
        self.job(6, status="EXCLUDED_FIT")
        self.job(8, seen=T + datetime.timedelta(hours=1))
        self.job(7, status="RESOLVED", admission="REVIEW")
        self.job(9, kind="title_only")  # 10500: not a public employer / ATS posting
        self.job(10, kind="title_watch")
        asked = []
        for _ in range(4):  # one a tick, oldest first, then nothing left
            counts = self.run_cloud({**SHADOW, "V7_CLOUD_FIT_PER_RUN": "2"}, Endpoint())
            asked.append((counts["cloud_fit"], counts["cloud_calls"]))
        self.assertEqual(asked, [("OK", 1), ("OK", 1), ("OK", 0), ("OK", 0)])
        done = [
            r[0]
            for r in self.db.raw.execute(
                "SELECT job_id FROM v7_job_fit WHERE cloud_status IS NOT NULL AND job_id <> 5 ORDER BY job_id"
            )
        ]
        self.assertEqual(done, [7, 8])  # 7 (RESOLVED, first seen T) then 8

    def test_a_published_job_whose_description_changed_is_still_never_asked(self):
        self.job(1, status="PUBLISHED", page="page1")
        self.db.raw.execute("UPDATE v7_job_descriptions SET fingerprint='changed' WHERE job_id=1")
        self.db.raw.execute("UPDATE v7_job_fit SET jd_fingerprint='changed', profile_hash='new' WHERE job_id=1")
        endpoint = Endpoint()
        self.assertEqual(self.run_cloud(SHADOW, endpoint)["cloud_calls"], 0)
        self.assertEqual(endpoint.sent, [])

    def test_at_most_one_cloud_call_a_tick_whatever_the_variable_says(self):
        for i in range(1, 6):
            self.job(i)
        for value in (None, "1", "2", "50"):
            endpoint = Endpoint()
            self.assertEqual(
                self.run_cloud({**SHADOW, **({"V7_CLOUD_FIT_PER_RUN": value} if value else {})}, endpoint)[
                    "cloud_calls"
                ],
                1,
                value,
            )
            self.assertEqual(len(endpoint.sent), 1, value)
        self.assertEqual(cloud.MAX_PER_RUN, 1)
        self.assertEqual(
            (
                cloud.per_run({}),
                cloud.per_run({"V7_CLOUD_FIT_PER_RUN": "x"}),
                cloud.per_run({"V7_CLOUD_FIT_PER_RUN": "-3"}),
            ),
            (1, 0, 0),
        )  # an invalid explicit value fails closed


class _ScanPastSkips(Base):
    """(proof run 39202038517 picked one candidate, skipped it and made no call): skips cost no network, so a run
    examines up to SCAN candidates and asks.
    """

    def unsendable(self):
        self.job(1, url="https://www.dice.com/job-detail/abc", source="dice")  # NOT_PUBLIC_POSTING
        self.job(2, seen=T + datetime.timedelta(minutes=1))
        self.db.raw.execute(
            "UPDATE v7_jobs SET title=? WHERE id=2", ("Senior Technical Program Manager London",)
        )  # TITLE_LOCATION
        self.job(3, seen=T + datetime.timedelta(minutes=2), text="Short.")  # NO_SUBSTANTIVE_TEXT

    def test_unsendable_oldest_candidates_do_not_use_up_the_one_call(self):
        self.unsendable()
        self.job(4, seen=T + datetime.timedelta(minutes=3))
        self.job(5, seen=T + datetime.timedelta(minutes=4))
        endpoint = Endpoint()
        counts = self.run_cloud(SHADOW, endpoint)
        self.assertEqual(
            (
                counts["cloud_fit"],
                counts["cloud_calls"],
                counts["cloud_ok"],
                counts["cloud_skipped"],
                len(endpoint.sent),
            ),
            ("OK", 1, 1, 3, 1),
        )
        self.assertEqual(
            counts["cloud_skip_reasons"], {"NOT_PUBLIC_POSTING": 1, "TITLE_LOCATION": 1, "NO_SUBSTANTIVE_TEXT": 1}
        )
        self.assertEqual(
            [self.row(i, ("cloud_status", "cloud_reason")) for i in (1, 2, 3, 4)],
            [
                ("SKIPPED", "NOT_PUBLIC_POSTING"),
                ("SKIPPED", "TITLE_LOCATION"),
                ("SKIPPED", "NO_SUBSTANTIVE_TEXT"),
                ("OK", None),
            ],
        )
        self.assertEqual(self.row(5, CLOUD), (None,) * len(CLOUD))  # after the one call: never examined, never written
        again = Endpoint()
        self.assertEqual(
            (self.run_cloud(SHADOW, again)["cloud_calls"], len(again.sent)), (1, 1)
        )  # the next tick asks job 5, and only it
        self.assertEqual(self.row(5, ("cloud_status",))[0], "OK")

    def test_the_scan_is_bounded_and_resumes_on_the_next_run(self):
        for i in range(1, cloud.SCAN + 3):
            self.job(i, seen=T + datetime.timedelta(minutes=i), url="https://www.lensa.com/job/1", source="lensa")
        self.job(cloud.SCAN + 3, seen=T + datetime.timedelta(minutes=cloud.SCAN + 3))
        endpoint = Endpoint()
        first = self.run_cloud(SHADOW, endpoint)
        self.assertEqual(
            (first["cloud_calls"], first["cloud_skipped"], first["cloud_skip_reasons"], endpoint.sent),
            (0, cloud.SCAN, {"NOT_PUBLIC_POSTING": cloud.SCAN}, []),
        )
        second = self.run_cloud(SHADOW, endpoint)
        self.assertEqual((second["cloud_calls"], second["cloud_skipped"], len(endpoint.sent)), (1, 2, 1))
        self.assertEqual(self.row(cloud.SCAN + 3, ("cloud_status",))[0], "OK")

    def test_a_refusal_after_skips_keeps_the_skips_writes_nothing_for_the_asked_job_and_stops(self):
        self.unsendable()
        self.job(4, seen=T + datetime.timedelta(minutes=3))
        self.job(5, seen=T + datetime.timedelta(minutes=4))
        endpoint = Endpoint(lambda data: refusal(data, "DAILY_LIMIT"))
        counts = self.run_cloud(SHADOW, endpoint)
        self.assertEqual(
            (counts["cloud_fit"], counts["cloud_calls"], counts["cloud_skipped"], len(endpoint.sent)),
            ("DEGRADED(FIT_EDGE_REFUSED_DAILY_LIMIT)", 1, 3, 1),
        )
        self.assertEqual(
            [self.row(i, ("cloud_status",))[0] for i in (1, 2, 3, 4, 5)], ["SKIPPED", "SKIPPED", "SKIPPED", None, None]
        )

    def test_off_and_unconfigured_runs_still_examine_nothing(self):
        self.unsendable()
        for environ in ({}, {**SHADOW, "V7_CLOUD_FIT_PROFILE_REF": ""}, {**SHADOW, "V7_CLOUD_FIT_PER_RUN": "0"}):
            counts = self.run_cloud(environ, Endpoint())
            self.assertEqual((counts["cloud_skipped"], counts["cloud_skip_reasons"]), (0, {}))
        self.assertEqual([self.row(i, ("cloud_status",))[0] for i in (1, 2, 3)], [None, None, None])


class _AuditGuardBeforeEgress(Base):
    """(run 39219054103 spent its only call on a row the same tick's audit then demoted with audit_url_listing_url): the
    precision audit's own verdict.
    """

    BAD = (
        ("https://boards.greenhouse.io/acme/jobs/search?q=program+manager", "AUDIT_URL_LISTING_URL"),
        ("https://boards.greenhouse.io/", "AUDIT_URL_ROOT"),
        ("https://jobs.lever.co/acme/", "AUDIT_URL_NO_JOB_ID"),
    )

    def test_audit_failing_links_are_skipped_and_the_first_eligible_candidate_gets_the_one_call_and_persists(self):
        for i, (url, _) in enumerate(self.BAD, 1):
            self.job(i, seen=T + datetime.timedelta(minutes=i), url=url)
        self.job(4, seen=T + datetime.timedelta(minutes=4))
        self.job(5, seen=T + datetime.timedelta(minutes=5))
        endpoint = Endpoint()
        counts = self.run_cloud(SHADOW, endpoint)
        self.assertEqual(
            (
                counts["cloud_fit"],
                counts["cloud_calls"],
                counts["cloud_ok"],
                counts["cloud_skipped"],
                len(endpoint.sent),
            ),
            ("OK", 1, 1, 3, 1),
        )
        self.assertEqual(counts["cloud_skip_reasons"], {code: 1 for _, code in self.BAD})
        for i, (_, code) in enumerate(self.BAD, 1):
            self.assertEqual(self.row(i, ("cloud_status", "cloud_reason", "cloud_score")), ("SKIPPED", code, None))
        status, score, confidence, model, run_id, request_hash = self.row(
            4, ("cloud_status", "cloud_score", "cloud_confidence", "cloud_model", "cloud_run_id", "cloud_request_hash")
        )
        self.assertEqual(status, "OK")  # the valid Oracle result persists privately
        self.assertIsInstance(score, int)
        self.assertTrue(confidence and model and run_id and request_hash)
        self.assertEqual(self.row(5, CLOUD), (None,) * len(CLOUD))  # after the one call: untouched

    def test_the_verdict_is_exactly_the_audits_including_its_title_proof_exemption(self):
        from lifeos.jobs import audit

        for url, code in self.BAD:
            self.assertEqual(
                cloud.audit_problem(url, GOOD, None, "jobright", "Acme", "Technical Program Manager"), code
            )
            self.assertEqual(code, audit.judge(url, GOOD).upper())
        ambiguous = "https://jobs.lever.co/acme/"
        self.assertIsNone(audit.judge(ambiguous, GOOD, proven=True))
        self.assertIsNone(
            cloud.audit_problem(ambiguous, GOOD, "title", "jobright", "Acme", "Technical Program Manager")
        )
        self.job(1, url=ambiguous)
        self.db.raw.execute("UPDATE v7_jobs SET link_proof='title' WHERE id=1")
        endpoint = Endpoint()
        self.assertEqual(
            (self.run_cloud(SHADOW, endpoint)["cloud_ok"], len(endpoint.sent)), (1, 1)
        )  # so the shadow sends it too
        self.assertEqual(
            cloud.audit_problem(
                "https://boards.greenhouse.io/", GOOD, "title", "jobright", "Acme", "Technical Program Manager"
            ),
            "AUDIT_URL_ROOT",
        )  # a root never qualifies

    def test_an_audit_skip_writes_only_the_private_cloud_columns(self):
        self.job(1, url=self.BAD[0][0])
        before = self.row(1, STATIC)
        job_before = self.db.raw.execute(
            "SELECT status, final_apply_url, notion_page_id FROM v7_jobs WHERE id=1"
        ).fetchone()
        self.run_cloud(SHADOW, Endpoint())
        self.assertEqual(self.row(1, STATIC), before)  # static Fit and admission unchanged
        self.assertEqual(
            self.db.raw.execute("SELECT status, final_apply_url, notion_page_id FROM v7_jobs WHERE id=1").fetchone(),
            job_before,
        )


class _ShadowNeverChangesWhatIsVisible(Base):
    def test_the_static_fit_admission_and_job_row_are_untouched_and_the_answer_is_stored_privately(self):
        self.job(1)
        before_fit, before_job = self.row(1, STATIC), self.db.raw.execute("SELECT * FROM v7_jobs WHERE id=1").fetchone()
        endpoint = Endpoint()
        counts = self.run_cloud(SHADOW, endpoint)
        self.assertEqual((counts["cloud_fit"], counts["cloud_ok"]), ("OK", 1))
        self.assertEqual(self.row(1, STATIC), before_fit)
        self.assertEqual(self.db.raw.execute("SELECT * FROM v7_jobs WHERE id=1").fetchone(), before_job)
        status, reason, score, confidence, rationale, request_hash, model, run_id, fingerprint, at = self.row(1, CLOUD)
        self.assertEqual(
            (status, reason, score, confidence, model, run_id, fingerprint),
            ("OK", None, 90, "high", "gpt-6-luna", "run-1234567890", "fp1"),
        )
        self.assertTrue(rationale and at and len(request_hash) == 16)
        sent = json.loads(endpoint.sent[0].split(b"\n", 1)[1])["request"]
        self.assertEqual(sent["profile"], {"ref": REF})

    def test_the_counts_line_carries_no_identifier_or_model_text(self):
        self.job(1)
        counts = self.run_cloud(SHADOW, Endpoint())
        text = json.dumps(counts)
        for private in ("k001", "Aligned on delivery", "run-1234567890", REF, "oracle.example", "Acme"):
            self.assertNotIn(private, text)
        self.job(2, seen=T + datetime.timedelta(hours=1))
        failed = json.dumps(
            self.run_cloud(
                SHADOW,
                Endpoint(lambda data: reply(data, receipt={**json.loads(reply(data))["receipt"], "fallback": True})),
            )
        )
        self.assertIn("DEGRADED(FIT_EDGE_RECEIPT_REJECTED)", failed)
        for private in (
            "k002",
            "fallback",
            "Run delivery",
            "Technical Program Manager",
            "8+ years",
            REF,
        ):  # no field name, JD text, title or reference
            self.assertNotIn(private, failed)


class _FailuresAreVisiblyDegraded(Base):
    def test_a_refusal_writes_nothing_and_stops_further_calls(self):
        self.job(1)
        self.job(2)
        for reason in ("LIMIT_UNCONFIGURED", "DAILY_LIMIT", "REAL_DISABLED", "NOT_ALLOWLISTED", "PURGE_FAILED"):
            endpoint = Endpoint(lambda data, reason=reason: refusal(data, reason))
            counts = self.run_cloud(SHADOW, endpoint)
            self.assertEqual(
                (counts["cloud_fit"], counts["cloud_calls"], len(endpoint.sent)),
                (f"DEGRADED(FIT_EDGE_REFUSED_{reason})", 1, 1),
            )
            self.assertEqual([self.row(i, ("cloud_status",))[0] for i in (1, 2)], [None, None])

    def test_transport_and_receipt_failures_are_named_codes(self):
        self.job(1)
        cases = (
            (lambda data: b"", "FIT_EDGE_NO_REPLY"),
            (lambda data: reply(data, status="BUSY"), "FIT_EDGE_BUSY"),
            (lambda data: reply(data, request_hash="0" * 64), "FIT_EDGE_HASH_MISMATCH"),
            (
                lambda data: reply(data, receipt={**json.loads(reply(data))["receipt"], "fallback": True}),
                "FIT_EDGE_RECEIPT_REJECTED",
            ),
            (lambda data: reply(data, status="MODEL_DRIFT"), "FIT_EDGE_MODEL_DRIFT"),
        )
        for answer, code in cases:
            self.setUp()
            self.job(1)
            counts = self.run_cloud(SHADOW, Endpoint(answer))
            self.assertEqual(counts["cloud_fit"], f"DEGRADED({code})")
            # BUSY ran no model, so the claim is released and the job asked later
            self.assertEqual(
                self.row(1, ("cloud_status", "cloud_reason")),
                (None, None) if code == "FIT_EDGE_BUSY" else ("DEGRADED", code),
                code,
            )

    def test_an_unusable_judgment_is_recorded_on_its_job_never_as_a_score_and_the_next_tick_moves_on(self):
        self.job(1)
        self.job(2, seen=T + datetime.timedelta(hours=1))
        counts = self.run_cloud(SHADOW, Endpoint(lambda data: reply(data, judgment_raw="not json")))
        self.assertEqual(
            (counts["cloud_fit"], counts["cloud_calls"], counts["cloud_ok"]),
            ("DEGRADED(FIT_EDGE_JUDGMENT_REJECTED)", 1, 0),
        )
        self.assertEqual(
            self.row(1, ("cloud_status", "cloud_reason", "cloud_score")),
            ("DEGRADED", "FIT_EDGE_JUDGMENT_REJECTED", None),
        )
        self.assertEqual(self.run_cloud(SHADOW, Endpoint())["cloud_fit"], "OK")
        self.assertEqual(self.row(2, ("cloud_status",))[0], "OK")

    def test_nothing_substantive_to_send_is_skipped_without_a_call(self):
        self.job(1, text="Short.")
        endpoint = Endpoint()
        counts = self.run_cloud(SHADOW, endpoint)
        self.assertEqual((counts["cloud_skipped"], counts["cloud_calls"], endpoint.sent), (1, 0, []))
        self.assertEqual(self.row(1, ("cloud_status", "cloud_reason")), ("SKIPPED", "NO_SUBSTANTIVE_TEXT"))

    def test_a_call_starts_only_when_the_fit_stage_budget_can_hold_it(self):
        self.job(1)
        endpoint = Endpoint()
        counts = self.run_cloud(
            SHADOW, endpoint, clock=lambda: 1000.0, started=1000.0 - (cloud.STAGE_BUDGET - cloud.CALL_SECONDS) - 1
        )
        self.assertEqual((counts["cloud_fit"], counts["cloud_calls"], endpoint.sent), ("DEGRADED(STAGE_BUDGET)", 0, []))
        from lifeos.jobs import tick

        self.assertEqual(next(s.budget for s in tick.PLAN if s.name == "fit"), cloud.STAGE_BUDGET)
        self.assertLessEqual(cloud.MAX_PER_RUN * cloud.CALL_SECONDS, cloud.STAGE_BUDGET)

    def test_oracle_refusal_reasons_are_recognised(self):
        for reason in (
            "LIMIT_UNCONFIGURED",
            "DAILY_LIMIT",
            "REAL_DISABLED",
            "BRIEF_MISSING",
            "BRIEF_UNSAFE",
            "BRIEF_HASH_MISMATCH",
            "BRIEF_INVALID",
            "PROFILE_MISMATCH",
            "PURGE_FAILED",
        ):
            self.assertIn(reason, edge.REASONS)


class _CapsApplyToTheCloudScore(Base):
    def test_a_hard_family_title_is_capped_at_40_and_a_junior_title_at_the_junior_cap(self):
        from lifeos.jobs.fit.score import JUNIOR_CAP

        for title, cap in (("Senior Product Marketing Manager", 40), ("Program Analyst", JUNIOR_CAP)):
            self.setUp()
            self.job(1)
            self.db.raw.execute("UPDATE v7_jobs SET title=? WHERE id=1", (title,))
            self.assertEqual(self.run_cloud(SHADOW, Endpoint())["cloud_ok"], 1, title)  # the fake model answers 90
            self.assertEqual(self.row(1, ("cloud_score",))[0], cap, title)

    def test_without_the_stage_profile_nothing_is_asked(self):
        self.job(1)
        endpoint = Endpoint()
        with mock.patch.object(cloud.store, "connect", return_value=self.db):
            counts = cloud.run(SHADOW, True, send=endpoint)
        self.assertEqual((counts["cloud_fit"], endpoint.sent), ("DEGRADED(PROFILE_MISSING)", []))


class _EgressProvenance(Base):
    """10500 (TL review of #339): the description's reading method proves nothing about the site."""

    def test_the_same_reading_method_is_allowed_only_from_an_employer_or_its_ats(self):
        allowed = (
            ("https://boards.greenhouse.io/acme/jobs/1", "jobright"),
            ("https://acme.wd1.myworkdayjobs.com/en-US/careers/job/R1", "linkedin"),
            ("https://careers.acme.com/jobs/1", "web:acme"),
        )
        blocked = (
            ("https://www.dice.com/job-detail/abc", "dice"),
            ("https://www.linkedin.com/jobs/view/123", "linkedin"),
            ("https://jobright.ai/jobs/info/x", "jobright"),
            ("https://www.lensa.com/job/1", "lensa"),
            ("https://talentfirm-recruiting.com/jobs/1", "jobright"),
            ("https://careers.acme.com/jobs/1", "web:openjobs"),
            (None, "jobright"),
            ("", "jobright"),
        )
        for kind in ("jsonld", "page_text", "ats_list"):  # ats_list: the employer ATS board listing text
            for url, source in allowed:
                self.setUp()
                self.job(1, kind=kind, url=url, source=source)
                endpoint = Endpoint()
                self.assertEqual(self.run_cloud(SHADOW, endpoint)["cloud_ok"], 1, (kind, url, source))
                self.assertEqual(len(endpoint.sent), 1)
            for url, source in blocked:
                self.setUp()
                self.job(1, kind=kind, url=url, source=source)
                endpoint = Endpoint()
                counts = self.run_cloud(SHADOW, endpoint)
                self.assertEqual(
                    (counts["cloud_calls"], counts["cloud_skipped"], endpoint.sent), (0, 1, []), (kind, url, source)
                )
                self.assertEqual(self.row(1, ("cloud_status", "cloud_reason")), ("SKIPPED", "NOT_PUBLIC_POSTING"))


class _ContactDetailsNeverLeave(Base):
    """10500: a duties or requirements line with an email, phone, link or contact instruction is dropped before the frame
    is built.
    """

    TEXT = GOOD.replace(
        "• Strong communication skills\n",
        "• Strong communication skills\n• Questions? Email jane.doe@example.com or call +44 20 7946 0958\n"
        "• Apply via https://apply.example/xyz or reach out to the recruiter on linkedin.com/in/janedoe\n• Contact us at hiring@example.com with 8+ years of experience\n",
    )

    def test_the_sent_description_carries_no_contact_detail_and_keeps_the_role(self):
        self.assertNotEqual(self.TEXT, GOOD)
        self.job(1, text=self.TEXT)
        endpoint = Endpoint()
        self.assertEqual(self.run_cloud(SHADOW, endpoint)["cloud_ok"], 1)
        sent = json.loads(endpoint.sent[0].split(b"\n", 1)[1])["request"]
        body = json.dumps(sent).lower()
        for private in ("jane.doe", "@", "7946", "+44", "https://", "linkedin", "recruiter", "hiring@", "contact us"):
            self.assertNotIn(private, body, private)
        self.assertIn("program roadmap", sent["description"].lower())  # the role's own duties still go

    def test_a_title_with_a_contact_detail_sends_nothing(self):
        self.job(1)
        self.db.raw.execute(
            "UPDATE v7_jobs SET title=? WHERE id=1", ("Technical Program Manager - email jane@example.com",)
        )
        endpoint = Endpoint()
        counts = self.run_cloud(SHADOW, endpoint)
        self.assertEqual((counts["cloud_calls"], counts["cloud_skipped"], endpoint.sent), (0, 1, []))


class _TitlePlaceNeverLeaves(Base):
    def test_an_unseparated_place_in_the_title_is_skipped_with_no_network_call(self):
        self.job(1)
        self.db.raw.execute("UPDATE v7_jobs SET title=? WHERE id=1", ("Senior Technical Program Manager London",))
        endpoint = Endpoint()
        counts = self.run_cloud(SHADOW, endpoint)
        self.assertEqual((counts["cloud_calls"], counts["cloud_skipped"], endpoint.sent), (0, 1, []))
        self.assertEqual(self.row(1, ("cloud_status", "cloud_reason")), ("SKIPPED", "TITLE_LOCATION"))

    def test_a_clean_role_title_is_still_sent(self):
        self.job(1)
        self.db.raw.execute("UPDATE v7_jobs SET title=? WHERE id=1", ("Senior Technical Program Manager",))
        endpoint = Endpoint()
        self.assertEqual(self.run_cloud(SHADOW, endpoint)["cloud_ok"], 1)
        self.assertEqual(
            json.loads(endpoint.sent[0].split(b"\n", 1)[1])["request"]["title"], "Senior Technical Program Manager"
        )


class _DegradedIsAFailedFitStage(Base):
    """TL review of #339: an enabled shadow that fails makes the Fit stage fail through the existing run.PARTIAL_FAILURE
    exit
    """

    def stage_run(self, environ, endpoint):
        self.job(1)
        self.db.raw.execute("DELETE FROM v7_job_fit")
        with self.fit_stage(
            mock.patch.object(cloud.store, "connect", return_value=self.db),
            mock.patch.object(edge, "exchange", endpoint),
        ):
            return stage.run(10, True, environ)

    def test_off_leaves_the_fit_stage_green_and_a_shadow_refusal_fails_it(self):
        off = self.stage_run({}, Endpoint())
        self.assertEqual((off["cloud_fit"], off["failed"]), ("off", 0))
        self.setUp()
        refused = self.stage_run(SHADOW, Endpoint(lambda data: refusal(data, "DAILY_LIMIT")))
        self.assertEqual((refused["cloud_fit"], refused["failed"]), ("DEGRADED(FIT_EDGE_REFUSED_DAILY_LIMIT)", 1))
        self.assertEqual(self.row(1, ("decision", "cloud_status"))[1], None)  # the static Fit is stored
        self.assertIsNotNone(self.row(1, ("score",))[0])
        self.setUp()
        ok = self.stage_run(SHADOW, Endpoint())
        self.assertEqual((ok["cloud_fit"], ok["failed"]), ("OK", 0))
        for counts, code in ((off, 0), (refused, 1), (ok, 0)):
            with mock.patch.dict(lifeos_run.STAGES, {"fit": lambda limit, live, counts=counts: counts}):
                import contextlib, io

                with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as err:
                    self.assertEqual(lifeos_run.main(["fit"]), code)
            self.assertEqual(err.getvalue(), "FIT FAILED: FIT_CLOUD_DEGRADED\n" if code else "")


class _StaticWritePreservesCloudColumns(Base):
    def _static(self, job_id, score):
        values = dict(
            job_id=job_id,
            score=score,
            decision="Go",
            line="new line",
            why=None,
            exclusion=None,
            confidence="high",
            buckets="{}",
            trace="[]",
            model_version="6",
            profile_hash="p2",
            jd_fingerprint="fp-new",
            scored_at=T,
            shadow_score=None,
            shadow_changes=0,
            admission="ADMIT",
            admission_reason=None,
            work_mode="remote",
            lane="US Remote",
            eligible="US Remote",
        )
        return tuple(values[c] for c in stage._STATIC)

    def test_a_re_score_keeps_the_cloud_result_and_a_new_job_gets_a_row(self):
        self.job(1, cloud_status="OK")
        self.db.raw.execute("UPDATE v7_job_fit SET cloud_score=88, cloud_rationale='private' WHERE job_id=1")
        cursor = self.db.cursor()
        cursor.execute(stage.WRITE, self._static(1, 65))
        cursor.execute(stage.WRITE, self._static(2, 70))
        self.assertEqual(
            self.row(1, ("score", "line", "cloud_status", "cloud_score", "cloud_rationale")),
            (65, "new line", "OK", 88, "private"),
        )
        self.assertEqual(self.row(2, ("score", "cloud_status")), (70, None))

    def test_the_replaced_statement_was_the_hazard(self):
        """Negative control: the old REPLACE INTO deletes the row first, so the cloud columns it does not name are lost."""
        self.job(1, cloud_status="OK")
        old = (
            "REPLACE INTO v7_job_fit ("
            + ", ".join(stage._STATIC)
            + ") VALUES ("
            + ",".join(["%s"] * len(stage._STATIC))
            + ")"
        )
        self.db.cursor().execute(old, self._static(1, 65))
        self.assertIsNone(self.row(1, ("cloud_status",))[0])
        self.assertNotIn("\"REPLACE INTO", open(stage.__file__).read())  # no statement uses it any more
        self.assertTrue(stage.WRITE.startswith("INSERT INTO v7_job_fit"))

    def test_rejudge_marks_stale_and_keeps_the_cloud_result(self):
        self.job(1, admission="EXCLUDE", cloud_status="OK")
        self.assertEqual(stage.rejudge_excluded(self.db.cursor()), 1)
        self.assertEqual(self.row(1, ("model_version", "cloud_status")), ("0", "OK"))


class _StaticPublishingIsNeverSuppressed(unittest.TestCase):
    def test_a_failed_fit_stage_does_not_stop_publish_or_the_rest_of_the_tick(self):
        """an enabled shadow that fails makes `fit` exit 1"""
        from lifeos.jobs import tick

        ran = []
        stages = {
            s.name: (lambda limit, live, name=s.name: ran.append(name) or (1 if name == "fit" else 0))
            for s in tick.PLAN
        }
        finalize = mock.Mock(main=lambda argv: ran.append("finalize") or 0)
        with mock.patch.object(tick.importlib, "import_module", return_value=finalize):
            outcome = tick.tick(True, stages=stages)
        self.assertEqual(outcome["fit"], "failed")
        for name in ("audit", "publish", "expire-holds", "finalize"):
            self.assertIn(name, ran)
            self.assertEqual(outcome[name], "ok")
