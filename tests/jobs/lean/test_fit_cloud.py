"""The cloud Fit: one Oracle call a tick (shadow and canary through the Fit stage), the bounded backlog batch, the
meter reading, and a failed Fit stage that never stops the rest of the tick.
"""

import io
import threading
import unittest
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from unittest import mock

from lifeos.jobs import store, tick
from lifeos.jobs.fit import backlog, cloud, edge
from tests.jobs.lean.test_fit_edge import Oracle, body, refusal
from tests.jobs.lean.test_fit_stage import PROFILE, PROFILE_JSON, Store
from tests.lean import Notion, example, make, rows

REF, HOST = "0123456789abcdef", "oracle.example"
SHADOW = {"V7_CLOUD_FIT": "shadow", "V7_CLOUD_FIT_PROFILE_REF": REF, "IMESSAGE_ALERTS_HOST": HOST}
CANARY = {**SHADOW, "V7_CLOUD_FIT": "canary", "V7_FIT_GATE": "true"}
BATCH = {
    "V7_CLOUD_FIT_PROFILE_REF": REF,
    "IMESSAGE_ALERTS_HOST": HOST,
    "V7_FIT_GATE": "true",
    "V7_CLOUD_FIT_BACKLOG_MAX": "10",
    "V7_CLOUD_FIT": "off",
    "FIT_PROFILE_JSON": PROFILE_JSON,
}
RECEIPT = make("oracle_fit_reply")["receipt"]
OVERSIZE = {"status": "OVERSIZE", "judgment_raw": None}


def minute(n):
    return f"2026-10-18 22:{n:02d}:00"


class Tick(Store):
    def unsendable(self):
        self.job(1, final_apply_url="https://www.dice.com/job-detail/abc", source="dice")  # NOT_PUBLIC_POSTING
        self.job(2, first_seen=minute(1), title="Senior Technical Program Manager London")  # TITLE_LOCATION
        self.job(3, first_seen=minute(2), text="Short.")  # NO_SUBSTANTIVE_TEXT

    def statuses(self, *ids):
        return [self.fit(i)["cloud_status"] for i in ids]

    def shadow(self, environ, oracle):
        return cloud.run(environ, True, None, PROFILE, send=oracle)

    def canary(self, environ, oracle):
        with mock.patch.object(edge, "exchange", oracle):
            return self.stage_run(environ)

    def test_a_refusal_after_skips_keeps_the_skips_writes_nothing_for_the_asked_job_and_stops(self):
        self.unsendable()
        self.job(4, first_seen=minute(3))
        self.job(5, first_seen=minute(4))
        oracle = Oracle(lambda frame: refusal("DAILY_LIMIT"))
        counts = self.shadow(SHADOW, oracle)
        self.assertEqual(
            (counts["cloud_fit"], counts["cloud_calls"], counts["cloud_skipped"], len(oracle.frames)),
            ("DEGRADED(FIT_EDGE_REFUSED_DAILY_LIMIT)", 1, 3, 1),
        )
        self.assertEqual(self.statuses(1, 2, 3, 4, 5), ["SKIPPED", "SKIPPED", "SKIPPED", None, None])

    def test_off_and_unconfigured_runs_still_examine_nothing(self):
        self.unsendable()

        def check(label, environ):
            counts = self.shadow(environ, Oracle())
            self.assertEqual((counts["cloud_skipped"], counts["cloud_skip_reasons"]), (0, {}))
            self.assertEqual(self.statuses(1, 2, 3), [None, None, None])

        table = [("off", {}), ("no brief", {**SHADOW, "V7_CLOUD_FIT_PROFILE_REF": ""})]
        rows(self, table + [("zero per run", {**SHADOW, "V7_CLOUD_FIT_PER_RUN": "0"})], check)

    def test_no_failure_path_can_produce_a_visible_cloud_score(self):
        def check(label, environ, answer):
            self.setUp()
            self.job(1)
            counts = self.canary(environ, Oracle(answer))
            row = self.fit(1)
            self.assertEqual(counts["cloud_promoted"], 0)
            self.assertNotEqual(row["cloud_status"], "CANARY")
            self.assertFalse((row["line"] or "").startswith("Cloud Fit"))
            self.assertNotEqual(row["score"], 90)  # the visible Fit is the static scorer's

        rows(
            self,
            [
                ("refusal", CANARY, lambda frame: refusal("DAILY_LIMIT")),
                ("purge failed", CANARY, lambda frame: {"fixture": "REAL", "receipt": {**RECEIPT, "purge": "failed"}}),
                ("receipt mismatch", CANARY, lambda frame: {"receipt": {**RECEIPT, "fallback": True}}),
                ("wrong hash", CANARY, lambda frame: {"request_hash": "0" * 64}),
                ("unusable judgment", CANARY, lambda frame: {"judgment_raw": "not json"}),
                ("no reply", CANARY, lambda frame: b""),
                ("missing profile reference", {**CANARY, "V7_CLOUD_FIT_PROFILE_REF": ""}, None),
                ("missing Oracle host", {**CANARY, "IMESSAGE_ALERTS_HOST": ""}, None),
            ],
            check,
        )

    def test_a_rejected_candidate_is_never_asked_or_promoted(self):
        self.job(1, final_apply_url="https://boards.greenhouse.io/acme/jobs/search?q=program+manager")  # audit demotes
        oracle = Oracle()
        counts = self.canary(CANARY, oracle)
        self.assertEqual((counts["cloud_calls"], counts["cloud_promoted"], oracle.frames), (0, 0, []))
        self.assertEqual(self.fit(1)["cloud_status"], "SKIPPED")

    def test_a_failed_fit_stage_does_not_stop_publish_or_the_rest_of_the_tick(self):
        ran = []
        stages = {s.name: (lambda limit, live, name=s.name: ran.append(name) or int(name == "fit")) for s in tick.PLAN}
        finalize = mock.Mock(main=lambda argv: ran.append("finalize") or 0)
        quiet = redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO())
        with mock.patch.object(tick.importlib, "import_module", return_value=finalize), quiet[0], quiet[1]:
            outcome = tick.tick(True, stages=stages)
        self.assertEqual(outcome["fit"], "failed")
        for name in ("audit", "publish", "expire-holds", "finalize"):
            self.assertIn(name, ran)
            self.assertEqual(outcome[name], "ok")


class Batch(Store):
    def batch(self, limit, oracle, environ=BATCH, live=True):
        with (
            mock.patch.object(edge, "exchange", oracle),
            mock.patch.object(backlog.ledger, "verify", return_value=backlog.ledger.OK),
            mock.patch.object(backlog.guard, "protection", return_value=None),
            mock.patch.object(backlog.edge, "limits", return_value={}),
        ):
            return backlog.run(limit, live, environ, client=Notion())

    def jobs(self, *ids):
        for i in ids:
            self.job(i, title=f"Program Manager {i}", score=90 - i)

    def test_nothing_is_asked_without_jims_ceiling_and_the_request_is_bounded_by_it(self):
        self.jobs(1)

        def refused(label, environ, limit):
            oracle = Oracle()
            counts = self.batch(limit, oracle, environ)
            self.assertEqual(
                (counts["cloud_fit"], counts["failed"], oracle.frames), ("DEGRADED(BACKLOG_NOT_AUTHORIZED)", 1, [])
            )

        ceiling = "V7_CLOUD_FIT_BACKLOG_MAX"
        unset = {k: v for k, v in BATCH.items() if k != ceiling}
        table = [("empty", {**BATCH, ceiling: ""}, 5), ("not a number", {**BATCH, ceiling: "ten"}, 5)]
        rows(self, table + [("unset", unset, 5), ("no limit", BATCH, 0)], refused)
        self.jobs(2, 3, 4, 5)
        oracle = Oracle()
        counts = self.batch(50, oracle, {**BATCH, ceiling: "2"})
        self.assertEqual((counts["backlog_calls_allowed"], counts["cloud_calls"], len(oracle.frames)), (2, 2, 2))
        capped = self.batch(10**6, Oracle(), {**BATCH, ceiling: "999"}, live=False)
        self.assertEqual((capped["backlog_calls_allowed"], cloud.BACKLOG_SCAN_MAX), (600, 3000))  # Jim's ceiling

    def test_no_time_for_even_one_call_is_still_a_shortfall(self):
        self.jobs(1)
        counts = self.batch(5, Oracle(), {**BATCH, "V7_CLOUD_FIT_BACKLOG_BUDGET": "1"})
        self.assertEqual(
            (counts["cloud_fit"], counts["cloud_calls"], counts["failed"]), ("DEGRADED(STAGE_BUDGET)", 0, 1)
        )

    def test_a_malformed_reasoning_count_halts_the_batch_after_its_one_answer(self):
        self.jobs(1, 2)
        usage = {**RECEIPT["usage"], "reasoning_tokens": "corrupt"}
        oracle = Oracle(lambda frame: {"receipt": {**RECEIPT, "usage": usage}})
        counts = self.batch(5, oracle)
        self.assertEqual(
            (counts["cloud_fit"], len(oracle.frames), counts["cloud_tokens_total"]),
            ("DEGRADED(USAGE_UNAVAILABLE)", 1, 0),
        )
        self.assertIsNone(self.fit(2)["cloud_status"])  # the halt: job 2 never asked

    def test_the_size_stop_degrades_even_when_a_parallel_lane_was_judged(self):
        """Job k answers only once k-1 oversize answers are recorded, so job 4 (judged) is still in flight when the
        third oversize answer stops the batch.
        """
        self.jobs(*range(1, 9))
        recorded, turn = [0], threading.Condition()

        @contextmanager
        def connect(*args, **kwargs):
            with self.db.connect() as db:
                yield db
            with turn:
                recorded[0] = len(self.db.rows("v7_job_fit", "cloud_reason=?", "FIT_EDGE_OVERSIZE"))
                turn.notify_all()

        def answer(frame):
            k = int(body(frame)["request"]["title"].split()[-1])
            with turn:
                turn.wait_for(lambda: recorded[0] >= min(k, 4) - 1, timeout=5)  # a guard: never reached
            return {} if k == 4 else OVERSIZE

        oracle = Oracle(answer)
        with mock.patch.object(store, "connect", connect):
            counts = self.batch(10, oracle, {**BATCH, "V7_CLOUD_FIT_PARALLEL": "2"})
        self.assertEqual((counts["cloud_fit"], counts["failed"]), ("DEGRADED(FIT_EDGE_ALL_TOO_LARGE)", 1))
        self.assertEqual((len(oracle.frames), counts["cloud_ok"], counts["cloud_promoted"]), (4, 1, 1))


def metered(used_5h, used_week=1):
    meter = example("fit_examples", "meter")
    meter["windows"][0]["used"], meter["windows"][1]["used"] = used_5h, used_week
    return meter


class Meter(unittest.TestCase):
    def test_only_labels_and_numbers_are_kept_and_anything_off_contract_is_none(self):
        raw = {**metered(12), "account": "someone", "plan": "plus"}
        raw["windows"][0]["profile"] = "openai:meter"
        self.assertEqual(edge.quota_reading(raw), metered(12))
        windows = metered(1)["windows"]
        table = [("none", None), ("empty", {}), ("stop zero", {"stop": 0, "windows": windows})]
        table += [("no windows", {"stop": 50, "windows": []}), ("stop text", {"stop": "50", "windows": windows})]
        for label, window in (("over 100", {"used": 101}), ("used text", {"used": "1"}), ("no label", {"label": ""})):
            table.append((label, {"stop": 50, "windows": [{"label": "5h", "used": 1, "reset_at": "x", **window}]}))
        rows(self, table, lambda label, bad: self.assertIsNone(edge.quota_reading(bad)))

    def test_a_reset_between_readings_starts_a_new_segment(self):
        five = cloud.quota_summary([metered(40), metered(45), metered(1), metered(3)])["windows"]["5h"]
        self.assertEqual((five["basis_calls"], five["per_call_percent"], five["calls_left"]), (2, 3.5, 13))
        self.assertIsNone(cloud.quota_summary([None, None]))
