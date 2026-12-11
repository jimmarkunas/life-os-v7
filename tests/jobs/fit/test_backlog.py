"""the Cloud Fit backlog batch."""

import json
import threading
import time
from unittest import mock
from tests import wftext  # noqa: E402

from lifeos.jobs import fit_sync, publish
from lifeos.jobs.fit import backlog, cloud, edge, stage
from tests.jobs.fit.test_cloud import Base, GOOD, PROFILE, T
from tests.jobs.fit.test_edge import RECEIPT, Endpoint, refusal, reply

USAGE = {
    "input_tokens": 1389,
    "cached_input_tokens": 0,
    "cache_write_tokens": 0,
    "output_tokens": 69,
    "reasoning_tokens": "unavailable",
    "total_tokens": 1458,
}
ENV = {
    "V7_CLOUD_FIT_PROFILE_REF": "0123456789abcdef",
    "IMESSAGE_ALERTS_HOST": "oracle.example",
    "V7_FIT_GATE": "true",
    "V7_CLOUD_FIT_BACKLOG_MAX": "10",
    "V7_CLOUD_FIT": "off",
}


def measured(data, score=90, **kw):
    return reply(
        data,
        receipt={**RECEIPT, "usage": USAGE},
        judgment_raw=json.dumps({"score": score, "rationale": "Aligned on delivery ownership.", "confidence": "high"}),
        **kw,
    )


_EVALUATED = {}


def _memo_evaluate(real):
    """`score.evaluate` is a pure function of its arguments and a batch run scores every job (about 30 ms each): the
    tests that run the same jobs through.
    """

    def evaluate(title, company, text, profile, today, semantic=None):
        key = (title, company, text, id(profile), today, id(semantic))
        if key not in _EVALUATED:
            _EVALUATED[key] = real(title, company, text, profile, today, semantic)
        return _EVALUATED[key]

    return evaluate


class Batch(Base):
    def batch(self, limit, endpoint, environ=ENV, ledger=None, live=True):
        with (
            mock.patch.object(cloud, "evaluate", _memo_evaluate(cloud.evaluate)),
            mock.patch.object(stage.store, "connect", return_value=self.db),
            mock.patch.object(stage.fit_profile, "load", return_value=PROFILE),
            mock.patch.object(stage.sponsors, "load", return_value=None),
            mock.patch.object(edge, "exchange", endpoint),
            mock.patch.object(backlog.ledger, "verify", return_value=backlog.ledger.OK),
            mock.patch.object(backlog.edge, "limits", side_effect=self.report),
            mock.patch.object(
                backlog.guard,
                "protection",
                side_effect=ledger or (lambda client, page_id, company, title, opportunities=(): None),
            ),
        ):
            self.client = mock.Mock()
            return backlog.run(limit, live, environ, client=self.client)

    reported = None

    def report(self, host, backlog=None, **kw):
        """the batch's backlog report to Oracle, recorded instead of sent"""
        if getattr(self, "report_fails", None):
            raise edge.EdgeError(self.report_fails)
        self.reported = (host, backlog)
        return {}

    def asked(self, endpoint):
        return [json.loads(f.split(b"\n", 1)[1])["request"]["title"] for f in endpoint.sent]

    def titled(self, job_id, title, score=80, admission="ADMIT", **kw):
        self.job(job_id, admission=admission, **kw)
        self.db.raw.execute("UPDATE v7_jobs SET title=? WHERE id=?", (title, job_id))
        self.db.raw.execute("UPDATE v7_job_fit SET score=? WHERE job_id=?", (score, job_id))

    def status(self, job_id):
        return self.row(job_id, ("cloud_status",))[0]

    def audit(self, protection=None):
        """The production gated precision audit over the same store: only Notion (the page trash) and the guard's page
        read are fakes.
        """
        from lifeos.jobs import audit

        client = mock.Mock()
        with (
            mock.patch.object(audit.store, "connect", return_value=self.db),
            mock.patch.object(audit.store, "ensure_schema"),
            mock.patch.object(audit.notion_adapter, "Client", return_value=client),
            mock.patch.object(audit.ledger, "verify", return_value=audit.ledger.OK),
            mock.patch.object(
                audit.guard,
                "protection",
                side_effect=protection or (lambda client, page_id, company, title, opportunities=(): None),
            ),
        ):
            counts = audit.run(100, True, environ={"V7_FIT_GATE": "true"})
        return counts, [
            c.args[1]
            for c in client.call.call_args_list
            if c.args[:1] == ("PATCH",) and c.args[2] == {"in_trash": True}
        ]


class _BudgetIsALimitNotAFailure(Batch):
    """(first scheduled batch, run 39356515961): 19 of 20 calls fit the 480 s budget and the run was marked failed."""

    def test_reaching_the_budget_after_calls_is_ok_and_the_rest_wait(self):
        for i in (1, 2, 3):
            self.titled(i, f"Program Manager {i}", score=90 - i)
        endpoint = Endpoint(measured)
        with mock.patch.object(cloud, "remaining", side_effect=[1000, 1000, 0]):
            counts = self.batch(5, endpoint)
        self.assertEqual(
            (counts["cloud_fit"], counts["cloud_calls"], counts["cloud_budget_reached"], counts["failed"]),
            ("OK", 2, 1, 0),
        )
        self.assertEqual(self.status(3), None)  # unasked, unclaimed: the next run takes it

    def test_no_time_for_even_one_call_is_still_a_shortfall(self):
        self.titled(1, "Program Manager 1")
        with mock.patch.object(cloud, "remaining", return_value=0):
            counts = self.batch(5, Endpoint(measured))
        self.assertEqual(
            (counts["cloud_fit"], counts["cloud_calls"], counts["failed"]), ("DEGRADED(STAGE_BUDGET)", 0, 1)
        )


class _BoundedBatch(Batch):
    def test_several_distinct_jobs_in_one_batch_most_useful_first_each_once_and_measured(self):
        self.titled(1, "Program Manager A", score=75)
        self.titled(2, "Program Manager B", score=88)
        self.titled(3, "Program Manager C", score=95, admission="REVIEW")
        self.titled(4, "Program Manager D", score=92)
        self.titled(5, "Program Manager E", score=70)
        endpoint = Endpoint(measured)
        counts = self.batch(3, endpoint)
        self.assertEqual(
            self.asked(endpoint), ["Program Manager D", "Program Manager B", "Program Manager A"]
        )  # Admit before Review, higher static Fit first
        self.assertEqual(
            (counts["cloud_fit"], counts["cloud_calls"], counts["cloud_ok"], counts["cloud_promoted"]), ("OK", 3, 3, 3)
        )
        self.assertEqual(
            (
                counts["cloud_tokens_input"],
                counts["cloud_tokens_output"],
                counts["cloud_tokens_total"],
                counts["cloud_usage_unavailable"],
            ),
            (4167, 207, 4374, 0),
        )
        self.assertEqual(counts["remaining_before"]["unpublished_admit"], 4)
        self.assertEqual(
            counts["remaining_after"],
            {"unpublished_admit": 1, "unpublished_review": 1, "published_admit": 0, "published_review": 0},
        )
        self.assertEqual([self.status(i) for i in (1, 2, 3, 4, 5)], ["CANARY", "CANARY", None, "CANARY", None])
        again = Endpoint(measured)
        self.batch(10, again)
        self.assertEqual(sorted(self.asked(again)), ["Program Manager C", "Program Manager E"])

    def test_nothing_is_asked_without_jims_ceiling_and_the_request_is_bounded_by_it(self):
        self.titled(1, "Program Manager A")
        for env in (
            {**ENV, "V7_CLOUD_FIT_BACKLOG_MAX": ""},
            {**ENV, "V7_CLOUD_FIT_BACKLOG_MAX": "ten"},
            {k: v for k, v in ENV.items() if k != "V7_CLOUD_FIT_BACKLOG_MAX"},
        ):
            endpoint = Endpoint(measured)
            counts = self.batch(5, endpoint, environ=env)
            self.assertEqual(
                (counts["cloud_fit"], counts["failed"], endpoint.sent), ("DEGRADED(BACKLOG_NOT_AUTHORIZED)", 1, [])
            )
        for i in range(2, 6):
            self.titled(i, f"Program Manager {i}")
        endpoint = Endpoint(measured)
        counts = self.batch(50, endpoint, environ={**ENV, "V7_CLOUD_FIT_BACKLOG_MAX": "2"})
        self.assertEqual((counts["backlog_calls_allowed"], counts["cloud_calls"], len(endpoint.sent)), (2, 2, 2))
        self.assertEqual(self.batch(0, Endpoint(measured))["cloud_fit"], "DEGRADED(BACKLOG_NOT_AUTHORIZED)")
        capped = self.batch(10**6, Endpoint(measured), environ={**ENV, "V7_CLOUD_FIT_BACKLOG_MAX": "999"}, live=False)
        self.assertEqual(capped["backlog_calls_allowed"], cloud.BACKLOG_CALLS_MAX)
        self.assertEqual(
            (cloud.BACKLOG_CALLS_MAX, cloud.BACKLOG_SCAN_MAX), (600, 3000)
        )  # Jim's ceiling, and enough candidates to fill it

    def test_a_dry_run_counts_the_backlog_and_asks_nothing(self):
        self.titled(1, "Program Manager A")
        endpoint = Endpoint(measured)
        counts = self.batch(5, endpoint, live=False)
        self.assertEqual(
            (counts["cloud_fit"], counts["remaining_before"]["unpublished_admit"], endpoint.sent), ("dry_run", 1, [])
        )


class _Concurrency(Batch):
    def test_a_second_worker_never_asks_a_claimed_job_and_oracles_busy_releases_its_own_claim(self):
        self.titled(1, "Program Manager A", score=90)
        self.titled(2, "Program Manager B", score=85)
        second = {}

        def first_worker(data):
            if not second:
                inner = Endpoint(lambda d: refusal(d, status="BUSY"))
                second["counts"] = self.batch(5, inner)
                second["asked"] = self.asked(inner)
            return measured(data)

        endpoint = Endpoint(first_worker)
        self.batch(1, endpoint)
        self.assertEqual(self.asked(endpoint), ["Program Manager A"])
        self.assertEqual(second["asked"], ["Program Manager B"])  # never the claimed job 1
        self.assertEqual((second["counts"]["cloud_fit"], second["counts"]["cloud_ok"]), ("DEGRADED(FIT_EDGE_BUSY)", 0))
        self.assertEqual((self.status(1), self.status(2)), ("CANARY", None))
        later = Endpoint(measured)
        self.batch(5, later)
        self.assertEqual(self.asked(later), ["Program Manager B"])

    def test_two_workers_that_picked_the_same_job_ask_it_once(self):
        self.titled(1, "Program Manager A", status="PUBLISHED", page="page-1")
        self.titled(2, "Program Manager B", score=70)

        def other_worker_claims_first(client, page_id, company, title, opportunities=()):
            self.db.raw.execute(
                "UPDATE v7_job_fit SET cloud_status='CLAIMED', cloud_run_id='claim:other' WHERE job_id=1 AND cloud_status IS NULL"
            )
            return None  # both picked job 1

        endpoint = Endpoint(measured)
        counts = self.batch(5, endpoint, ledger=other_worker_claims_first)
        self.assertEqual((self.asked(endpoint), counts["cloud_claim_lost"]), (["Program Manager B"], 1))
        self.assertEqual(
            self.row(1, ("cloud_status", "cloud_run_id")), ("CLAIMED", "claim:other")
        )  # untouched: the other worker owns it

    def test_a_lost_claim_is_never_asked_and_a_lost_write_is_a_named_conflict(self):
        self.titled(1, "Program Manager A")
        self.db.raw.execute("UPDATE v7_job_fit SET cloud_status='CLAIMED', cloud_run_id='claim:other' WHERE job_id=1")
        endpoint = Endpoint(measured)
        counts = self.batch(5, endpoint)
        self.assertEqual((endpoint.sent, counts["cloud_calls"]), ([], 0))
        self.setUp()
        self.titled(1, "Program Manager A")

        def stolen(data):
            self.db.raw.execute("UPDATE v7_job_fit SET cloud_run_id='claim:other' WHERE job_id=1")
            return measured(data)

        counts = self.batch(5, Endpoint(stolen))
        self.assertEqual(
            (counts["cloud_fit"], counts["cloud_ok"], counts["cloud_promoted"]),
            ("DEGRADED(CANARY_WRITE_CONFLICT)", 0, 0),
        )
        self.assertEqual(self.row(1, ("score", "cloud_status")), (80, "CLAIMED"))  # nothing visible changed


class _Interruption(Batch):
    def test_an_interrupted_batch_keeps_every_finished_answer_and_never_repeats_a_call(self):
        for i, title in enumerate(("A", "B", "C", "D"), start=1):
            self.titled(i, f"Program Manager {title}", score=90 - i)
        calls = []

        def crashes_on_third(data):
            calls.append(data)
            if len(calls) == 3:
                raise RuntimeError("runner killed mid-call")  # not an Oracle answer: the process dies here
            return measured(data)

        with self.assertRaises(RuntimeError):
            self.batch(4, Endpoint(crashes_on_third))
        self.assertEqual(
            [self.status(i) for i in (1, 2, 3, 4)], ["CANARY", "CANARY", "CLAIMED", None]
        )  # two answers kept
        resumed = Endpoint(measured)
        counts = self.batch(4, resumed)
        self.assertEqual(self.asked(resumed), ["Program Manager D"])
        self.assertEqual(counts["cloud_promoted"], 1)

    def test_a_daily_limit_or_quota_refusal_stops_the_batch_keeps_finished_work_and_requeues_the_refused_job(self):
        for i in (1, 2, 3):
            self.titled(i, f"Program Manager {i}", score=90 - i)
        seen = []

        def limit_after_one(data):
            seen.append(data)
            return measured(data) if len(seen) == 1 else refusal(data, "DAILY_LIMIT")

        counts = self.batch(3, Endpoint(limit_after_one))
        self.assertEqual(
            (counts["cloud_fit"], counts["cloud_ok"], counts["cloud_calls"], len(seen)),
            ("DEGRADED(FIT_EDGE_REFUSED_DAILY_LIMIT)", 1, 2, 2),
        )
        self.assertEqual([self.status(i) for i in (1, 2, 3)], ["CANARY", None, None])
        self.assertEqual(counts["failed"], 1)

    def test_a_timeout_is_recorded_and_never_retried(self):
        self.titled(1, "Program Manager A")
        self.titled(2, "Program Manager B", score=70)
        endpoint = Endpoint(lambda data: reply(data, status="TIMEOUT", judgment_raw=None))
        counts = self.batch(5, endpoint)
        self.assertEqual(
            (counts["cloud_fit"], len(endpoint.sent), self.status(1), self.status(2)),
            ("DEGRADED(FIT_EDGE_TIMEOUT)", 1, "DEGRADED", None),
        )

    def test_missing_token_counts_stop_the_batch_after_keeping_that_answer(self):
        self.titled(1, "Program Manager A")
        self.titled(2, "Program Manager B", score=70)
        endpoint = Endpoint(
            lambda data: reply(data, receipt={**RECEIPT, "usage": "unavailable"})
        )  # an upgraded OpenClaw without the pass-through
        counts = self.batch(5, endpoint)
        self.assertEqual(
            (counts["cloud_fit"], len(endpoint.sent), counts["cloud_promoted"], counts["cloud_usage_unavailable"]),
            ("DEGRADED(USAGE_UNAVAILABLE)", 1, 1, 1),
        )
        self.assertEqual((self.status(1), self.status(2)), ("CANARY", None))


class _HeldAnswersAreApplied(Batch):
    """The jobs the hold kept private (cloud_status HELD) get Jim's decision from their stored answer: no second model
    call, the same promotion.
    """

    def held(self, job_id, score=41, page="page-1"):
        self.titled(job_id, f"Program Manager {job_id}", status="PUBLISHED", page=page)
        self.db.raw.execute(
            "UPDATE v7_job_fit SET cloud_status='HELD', cloud_reason='PUBLISHED_WOULD_EXCLUDE', cloud_score=?, cloud_confidence='high',"
            " cloud_rationale='Thin delivery ownership.', cloud_model='gpt-6-luna' WHERE job_id=?",
            (score, job_id),
        )

    def release(self):
        counts = {"gated": 0, "revived": 0}
        with mock.patch.object(stage.store, "connect", return_value=self.db):
            with self.db.cursor() as cursor:
                return stage.release_held(cursor, PROFILE, T.date(), True, counts, None)

    def test_each_held_answer_is_promoted_once_and_the_audit_then_removes_the_page(self):
        self.held(1)
        self.held(2, page="page-2")
        self.assertEqual(self.release(), (2, 0))
        for job_id in (1, 2):
            score, line, admission, status, reason = self.row(
                job_id, ("score", "line", "admission", "cloud_status", "cloud_reason")
            )
            self.assertEqual((score, admission, status, reason), (41, "EXCLUDE", "CANARY", None))
            self.assertEqual(line, "Cloud Fit 41% (gpt-6-luna): Thin delivery ownership.")
        self.assertEqual(self.release(), (0, 0))  # nothing HELD is left: a no-op every later tick
        self.assertEqual(sorted(self.audit()[1]), ["/pages/page-1", "/pages/page-2"])

    def test_a_held_answer_that_cannot_be_promoted_stays_a_named_failure_and_is_never_held_or_asked_again(self):
        self.held(1)
        self.db.raw.execute("DELETE FROM v7_job_descriptions WHERE job_id=1")
        self.assertEqual(self.release(), (0, 1))
        self.assertEqual(
            self.row(1, ("cloud_status", "cloud_reason", "admission")), ("DEGRADED", cloud.PROMOTION_FAILED, "ADMIT")
        )
        self.assertEqual(self.release(), (0, 0))

    def test_the_fit_stage_applies_the_holds_only_when_live_and_gated(self):
        self.held(1)
        env = {**ENV, "V7_CLOUD_FIT": "off"}
        with self.fit_stage():
            self.assertNotIn("cloud_held_released", stage.run(10, False, env))
            self.assertNotIn("cloud_held_released", stage.run(10, True, {**env, "V7_FIT_GATE": "false"}))
            self.assertEqual(self.row(1, ("cloud_status",)), ("HELD",))
            counts = stage.run(10, True, env)
        self.assertEqual((counts["cloud_held_released"], counts["cloud_held_failed"], counts["failed"]), (1, 0, 0))
        self.assertEqual(self.row(1, ("cloud_status", "admission")), ("CANARY", "EXCLUDE"))


class _KeepListRolesAreAskedAgainWithTheNewBrief(Batch):
    """The Oracle brief changed at stage.BRIEF_CHANGED_AT: a keep-list role the cloud answered before that goes back to
    'never asked'
    """

    def answered(
        self, job_id, title, company="Revolut Ltd", at="2026-10-20 12:00:00", status="PUBLISHED", admission="REVIEW"
    ):
        self.titled(
            job_id,
            title,
            status=status,
            admission=admission,
            cloud_status="CANARY",
            page=f"page-{job_id}" if status == "PUBLISHED" else None,
        )
        self.db.raw.execute("UPDATE v7_jobs SET company=? WHERE id=?", (company, job_id))
        self.db.raw.execute(
            "UPDATE v7_job_fit SET cloud_at=?, cloud_score=68, cloud_run_id='old' WHERE job_id=?", (at, job_id)
        )

    def clear(self):
        with mock.patch.object(stage.store, "connect", return_value=self.db):
            with self.db.cursor() as cursor:
                return stage.reask_kept(cursor)

    def test_a_keep_list_role_answered_before_the_new_brief_is_cleared_and_keeps_its_score_until_the_new_answer(self):
        self.answered(1, "Product Owner (Technical)")
        self.assertEqual(self.clear(), 1)
        self.assertEqual(self.row(1, ("cloud_status", "cloud_run_id", "cloud_score")), (None, None, 68))
        self.assertEqual(self.clear(), 0)  # cleared once

    def test_a_keep_list_role_admitted_over_a_static_exclusion_is_asked_again_and_the_stored_exclusion_stops_hiding_it(
        self,
    ):
        """Credit Manager (Product): the cloud answered under the old brief, the static financial-risk exclusion is still
        stored, and both the re-ask and the.
        """
        self.answered(1, "Credit Manager (Product)", admission="ADMIT")
        self.db.raw.execute(
            "UPDATE v7_job_fit SET exclusion='financial risk / fincrime / treasury / audit domain role' WHERE job_id=1"
        )
        self.assertEqual(self.clear(), 1)
        self.assertEqual(self.row(1, ("cloud_status", "cloud_score", "exclusion")), (None, 68, None))
        self.answered(2, "Technology Manager", admission="REVIEW")
        self.db.raw.execute("UPDATE v7_job_fit SET exclusion='some other exclusion' WHERE job_id=2")
        self.assertEqual(self.clear(), 0)
        self.assertEqual(self.row(2, ("cloud_status", "exclusion")), ("CANARY", "some other exclusion"))

    def test_nothing_else_is_cleared(self):
        self.answered(1, "Product Owner (Crypto)")  # not on the keep list
        self.answered(2, "Product Owner (Technical)", company="Acme Ltd")  # another company
        self.answered(3, "Product Owner (Technical)", at="2026-10-21 06:00:00")  # already answered with the new brief
        self.answered(
            4, "Product Owner (Technical)", status="EXCLUDED_FIT", admission="EXCLUDE"
        )  # not a candidate for the backlog anyway
        self.assertEqual(self.clear(), 0)
        for job_id in (1, 2, 3, 4):
            self.assertEqual(self.row(job_id, ("cloud_status",)), ("CANARY",))

    def test_the_fit_stage_does_it_only_when_live_and_gated(self):
        self.answered(1, "Product Owner (Technical)")
        env = {**ENV, "V7_CLOUD_FIT": "off"}
        with self.fit_stage():
            self.assertNotIn("kept_reasked", stage.run(10, False, env))
            self.assertNotIn("kept_reasked", stage.run(10, True, {**env, "V7_FIT_GATE": "false"}))
            self.assertEqual(self.row(1, ("cloud_status",)), ("CANARY",))
            counts = stage.run(10, True, env)
        self.assertEqual(counts["kept_reasked"], 1)
        self.assertEqual(self.row(1, ("cloud_status",)), (None,))


def metered(used_5h, used_week=1, stop=50):
    return {
        "stop": stop,
        "windows": [
            {"label": "5h", "used": used_5h, "reset_at": "2026-10-20T07:12:19+00:00"},
            {"label": "Week", "used": used_week, "reset_at": "2026-10-24T21:26:54+00:00"},
        ],
    }


class _AccountAllowance(Batch):
    """Oracle reads the account's own allowance before each call and refuses QUOTA_RESERVE at Jim's 50 % stop."""

    def test_the_reserve_is_a_clean_stop_the_refused_job_waits_and_the_estimate_is_logged(self):
        for i in (1, 2, 3, 4):
            self.titled(i, f"Program Manager {i}", score=90 - i)
        used = iter((47, 48, 49))

        def answer(data):
            u = next(used, None)
            return (
                measured(data, quota=metered(u))
                if u is not None
                else reply(
                    data, status="REFUSED", reason="QUOTA_RESERVE", judgment_raw=None, receipt=None, quota=metered(50)
                )
            )

        counts = self.batch(10, Endpoint(answer))
        self.assertEqual(
            (counts["cloud_fit"], counts["failed"], counts["cloud_quota_reserve"], counts["cloud_promoted"]),
            ("OK", 0, 1, 3),
        )
        self.assertEqual(
            [self.status(i) for i in (1, 2, 3, 4)], ["CANARY", "CANARY", "CANARY", None]
        )  # released, asked after the reset
        five = counts["cloud_quota"]["windows"]["5h"]
        self.assertEqual(
            (five["used_first"], five["used_last"], five["estimate"], five["per_call_percent"], five["calls_left"]),
            (47, 50, "ESTIMATED", 1.0, 0),
        )
        self.assertEqual(five["resets"], "Oct 20 02:12 AM CDT")  # Central time, the way Jim reads it
        week = counts["cloud_quota"]["windows"]["Week"]
        self.assertEqual(
            (week["estimate"], week["per_call_below"], week["calls_left_at_least"]), ("BELOW_RESOLUTION", 0.3333, 147)
        )

    def test_no_policy_or_an_unreadable_meter_is_a_named_failure_and_nothing_is_lost(self):
        for reason in ("QUOTA_UNCONFIGURED", "METER_UNAVAILABLE"):
            self.setUp()
            self.titled(1, "Program Manager 1")
            counts = self.batch(5, Endpoint(lambda data, reason=reason: refusal(data, reason)))
            self.assertEqual(
                (counts["cloud_fit"], counts["failed"], self.status(1)),
                (f"DEGRADED(FIT_EDGE_REFUSED_{reason})", 1, None),
            )
            self.assertNotIn("cloud_quota", counts)

    def test_a_run_without_meter_readings_reports_no_estimate(self):
        self.titled(1, "Program Manager 1")
        self.assertNotIn(
            "cloud_quota", self.batch(5, Endpoint(measured))
        )  # an Oracle without the meter: nothing invented


class _QuotaReading(Batch):
    def test_only_labels_and_numbers_are_kept_and_anything_off_contract_is_none(self):
        raw = {**metered(12), "account": "someone", "plan": "plus"}
        raw["windows"][0]["profile"] = "openai:meter"
        self.assertEqual(edge.quota_reading(raw), metered(12))
        for bad in (
            None,
            {},
            {"stop": 0, "windows": metered(1)["windows"]},
            {"stop": 50, "windows": []},
            {"stop": "50", "windows": metered(1)["windows"]},
            {"stop": 50, "windows": [{"label": "5h", "used": 101, "reset_at": "x"}]},
            {"stop": 50, "windows": [{"label": "5h", "used": "1", "reset_at": "x"}]},
            {"stop": 50, "windows": [{"label": "", "used": 1, "reset_at": "x"}]},
        ):
            self.assertIsNone(edge.quota_reading(bad), bad)

    def test_a_reset_between_readings_starts_a_new_segment(self):
        summary = cloud.quota_summary([metered(40), metered(45), metered(1), metered(3)])
        five = summary["windows"]["5h"]
        self.assertEqual((five["basis_calls"], five["per_call_percent"], five["calls_left"]), (2, 3.5, 13))
        self.assertIsNone(cloud.quota_summary([None, None]))


class _ReceiptFieldIsNamed(Batch):
    def test_a_rejected_receipt_names_its_field_so_a_stop_is_never_a_guess(self):
        """The fixed field name is now counted."""
        self.titled(1, "Program Manager A")
        counts = self.batch(
            5,
            Endpoint(
                lambda data: reply(
                    data,
                    receipt={**RECEIPT, "usage": USAGE, "run_finished": False},
                    judgment_raw=json.dumps({"score": 90, "rationale": "x", "confidence": "high"}),
                )
            ),
        )
        self.assertEqual(
            (counts["cloud_fit"], counts["cloud_receipt_fields"]),
            ("DEGRADED(FIT_EDGE_RECEIPT_REJECTED)", {"RUN_FINISHED": 1}),
        )


class _BacklogIsReportedToOracle(Batch):
    """the AI Capacity card's proposed-usage line needs the backlog count, which only V7's store knows"""

    def test_a_live_batch_reports_what_is_left_and_a_dry_run_reports_nothing(self):
        for i in (1, 2, 3):
            self.titled(i, f"Program Manager {i}", score=90 - i)
        counts = self.batch(1, Endpoint(measured))
        self.assertEqual(self.reported, ("oracle.example", sum(counts["remaining_after"].values())))
        self.assertEqual(counts["backlog_reported"], 2)
        self.reported = None
        self.batch(1, Endpoint(measured), live=False)
        self.assertIsNone(self.reported)

    def test_a_failed_report_never_fails_the_batch(self):
        self.titled(1, "Program Manager 1")
        self.report_fails = "FIT_EDGE_NO_REPLY"
        counts = self.batch(1, Endpoint(measured))
        self.assertEqual(
            (counts["cloud_fit"], counts["failed"], counts["backlog_report"]), ("OK", 0, "FIT_EDGE_NO_REPLY")
        )


class _LapsedSignIn(Batch):
    """Oracle now refuses such a call AUTH_UNAVAILABLE (no model answered): the job goes back to the queue, the batch
    stops, and the failure is named.
    """

    def test_a_lapsed_sign_in_puts_the_job_back_and_stops_the_batch_by_name(self):
        for i in (1, 2, 3):
            self.titled(i, f"Program Manager {i}", score=90 - i)
        seen = []

        def lapsed_after_one(data):
            seen.append(data)
            return measured(data) if len(seen) == 1 else refusal(data, "AUTH_UNAVAILABLE")

        counts = self.batch(3, Endpoint(lapsed_after_one))
        self.assertEqual(
            (counts["cloud_fit"], counts["failed"], counts["cloud_promoted"], len(seen)),
            ("DEGRADED(FIT_EDGE_REFUSED_AUTH_UNAVAILABLE)", 1, 1, 2),
        )
        self.assertEqual([self.status(i) for i in (1, 2, 3)], ["CANARY", None, None])


class _ConnectFailed(Batch):
    """a request that never reached Oracle used no model: the job goes back to the queue and the batch stops by name,
    never recording it as a model call.
    """

    def test_a_connect_failure_releases_the_job_and_names_the_stop(self):
        for i in (1, 2):
            self.titled(i, f"Program Manager {i}", score=90 - i)
        calls = []

        def endpoint(host, data, **kw):
            calls.append(data)
            if len(calls) == 2:
                raise edge.EdgeError("FIT_EDGE_CONNECT_FAILED")
            return measured(data)

        counts = self.batch(5, endpoint)
        self.assertEqual(
            (counts["cloud_fit"], counts["cloud_failed"], counts["cloud_promoted"]),
            ("DEGRADED(FIT_EDGE_CONNECT_FAILED)", 0, 1),
        )
        self.assertEqual([self.status(i) for i in (1, 2)], ["CANARY", None])


class _ScaleUpCallsFromJim(Batch):
    def excluded_cloud(
        self, job_id, source="web:su-example-ltd", at="2026-10-20 12:00:00", status="EXCLUDED_FIT", page=None
    ):
        self.titled(job_id, f"Program Manager {job_id}", status=status, admission="EXCLUDE", cloud_status="CANARY")
        self.db.raw.execute(
            "UPDATE v7_jobs SET source=?, notion_page_id=?, unresolved_reason='lane_exclude' WHERE id=?",
            (source, page, job_id),
        )
        self.db.raw.execute(
            "UPDATE v7_job_fit SET cloud_at=?, cloud_score=40, cloud_run_id='old' WHERE job_id=?", (at, job_id)
        )

    def reopen(self, limit=300):
        with mock.patch.object(stage.store, "connect", return_value=self.db):
            with self.db.cursor() as cursor:
                return stage.reopen_scale_up(cursor, limit)

    def test_only_scale_up_roles_the_cloud_excluded_before_the_new_brief_are_reopened_and_each_only_once(self):
        self.excluded_cloud(1)
        self.excluded_cloud(2, source="web:greenhouse-acme")  # another lane
        self.excluded_cloud(3, at="2026-10-21 06:00:00")  # already answered with the new brief
        self.excluded_cloud(4, page="page-4")  # it has a page: never touched here
        self.assertEqual(self.reopen(), 1)
        self.assertEqual([self.status(i) for i in (1, 2, 3, 4)], [None, "CANARY", "CANARY", "CANARY"])
        self.assertEqual(self.reopen(), 0)

    def test_a_run_clears_at_most_the_batch_limit(self):
        for i in range(1, 6):
            self.excluded_cloud(i)
        self.assertEqual(self.reopen(limit=2), 2)
        self.assertEqual(self.reopen(limit=2), 2)
        self.assertEqual(self.reopen(limit=2), 1)

    def retire(self):
        with mock.patch.object(stage.store, "connect", return_value=self.db):
            with self.db.cursor() as cursor:
                return stage.retire_stuck(cursor)

    def stuck(self, job_id, source, status="NEW", reason="audit_url_root", page=None):
        self.titled(job_id, f"Role {job_id}", status=status)
        self.db.raw.execute(
            "UPDATE v7_jobs SET source=?, unresolved_reason=?, notion_page_id=? WHERE id=?",
            (source, reason, page, job_id),
        )

    def test_roles_stuck_at_new_on_the_two_boards_are_retired_and_nothing_else(self):
        self.stuck(1, "web:su-prepaid-financial-services-lim")
        self.stuck(2, "web:su-futuristic-technologies-ltd", reason="audit_url_listing_url")
        self.stuck(3, "web:su-other-ltd")  # another board
        self.stuck(4, "web:su-prepaid-financial-services-lim", reason="jd_thin")  # not a link failure
        self.stuck(5, "web:su-prepaid-financial-services-lim", status="PUBLISHED", page="page-5")
        self.assertEqual(self.retire(), 2)
        states = dict(self.db.raw.execute("SELECT id, status || '/' || unresolved_reason FROM v7_jobs").fetchall())
        self.assertEqual((states[1], states[2]), ("EXCLUDED_FIT/retired_by_jim", "EXCLUDED_FIT/retired_by_jim"))
        self.assertEqual([states[3], states[4]], ["NEW/audit_url_root", "NEW/jd_thin"])
        self.assertEqual(self.retire(), 0)

    def test_the_fit_stage_does_both_only_when_live_and_gated(self):
        self.excluded_cloud(1)
        self.stuck(2, "web:su-prepaid-financial-services-lim")
        env = {**ENV, "V7_CLOUD_FIT": "off"}
        with self.fit_stage():
            self.assertNotIn("jim_retired", stage.run(10, False, env))
            self.assertNotIn("jim_retired", stage.run(10, True, {**env, "V7_FIT_GATE": "false"}))
            counts = stage.run(10, True, env)
        self.assertEqual((counts["scale_up_reopened"], counts["jim_retired"]), (1, 1))
