"""The cloud Fit and the Fit stage over the real Jobs store: tick, backlog batch, stored answers, promotion, meter."""

import copy
import io
import json
import threading
import unittest
from collections import Counter
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from datetime import date, datetime
from types import SimpleNamespace
from unittest import mock

from lifeos.jobs import audit, store, tick
from lifeos.jobs.fit import backlog, cloud, edge, stage
from lifeos.jobs.fit.profile import Profile
from tests.jobs.lean.test_fit_edge import RECEIPT, Oracle, body, laid, refusal
from tests.lean import Db, Ledger, Notion, example, make, rows

T, EX = datetime(2026, 10, 18, 22, 0, 0), example("fit_examples")
PROFILE, PROFILE_JSON, POSTING = Profile(EX["profile"]), json.dumps(EX["profile"]), EX["posting"]
_C = {t: {r[1] for r in Db().raw.execute(f"PRAGMA table_info(v7_{t})")} for t in ("jobs", "job_descriptions", "job_fit")}  # fmt: skip
COLUMNS = {f"v7_{t}": _C[t] - _C["jobs"] for t in ("job_descriptions", "job_fit")}
SHADOW = {"V7_CLOUD_FIT": "shadow", "V7_CLOUD_FIT_PROFILE_REF": "0123456789abcdef", "IMESSAGE_ALERTS_HOST": "o.example"}
CANARY, MAX = {**SHADOW, "V7_CLOUD_FIT": "canary", "V7_FIT_GATE": "true"}, "V7_CLOUD_FIT_BACKLOG_MAX"
BATCH = {**SHADOW, "V7_CLOUD_FIT": "off", "V7_FIT_GATE": "true", MAX: "10", "FIT_PROFILE_JSON": PROFILE_JSON}
FRESH = {"model_version": stage.MODEL_VERSION, "profile_hash": stage.fit_tag(PROFILE.hash, False)}
KEPT = (
    "status",
    "unresolved_reason",
    "score",
    "decision",
    "confidence",
    "admission",
    "admission_reason",
    "line",
    "exclusion",
    "cloud_status",
    "cloud_reason",
    "cloud_model",
    "cloud_run_id",
)
SAME = (
    "remaining_before",
    "cloud_tokens_input",
    "cloud_tokens_output",
    "cloud_tokens_total",
    "profile",
    "semantic",
    "backlog_requested",
    "backlog_budget_s",
    "backlog_ceiling",
    "backlog_calls_allowed",
)
PAGE, NOT_AUTHORIZED = "00000000-0000-0000-0000-000000000008", {"cloud_fit": "DEGRADED(BACKLOG_NOT_AUTHORIZED)"}


def metered(used):
    return {**EX["meter"], "windows": [{**EX["meter"]["windows"][0], "used": used}, EX["meter"]["windows"][1]]}


class Store(unittest.TestCase):
    def setUp(self):
        self.db, self.oracle = Db().serve(self, store), Oracle()
        self.enterContext(mock.patch.object(stage, "_now", return_value=T))
        self.enterContext(redirect_stdout(io.StringIO())), self.enterContext(redirect_stderr(io.StringIO()))
        self.enterContext(mock.patch.object(edge, "exchange", lambda *a, **k: self.oracle(*a, **k)))
        self.enterContext(mock.patch.object(backlog.ledger, "verify", return_value=backlog.ledger.OK))
        self.held = self.enterContext(mock.patch.object(backlog.guard, "protection", return_value=None))
        self.enterContext(mock.patch.object(backlog.edge, "limits", return_value={}))

    def job(self, text=POSTING, page=None, fit=True, **over):
        part = {t: {k: over.pop(k) for k in list(over) if k in cols} for t, cols in COLUMNS.items()}
        job_id = self.db.job(**{**EX["job"], "notion_page_id": page, **over})
        if text is not None:
            described = make("store_description_row", job_id=job_id, full_text=text, **part["v7_job_descriptions"])
            self.db.insert("v7_job_descriptions", **described)
        if fit:
            self.db.insert("v7_job_fit", **make("store_fit_row", job_id=job_id, **part["v7_job_fit"]))

    def fit(self, job_id):
        return {**self.db.rows("v7_jobs", "id=?", job_id)[0], **self.db.rows("v7_job_fit", "job_id=?", job_id)[0]}

    def outcome(self, counts, want):
        statuses = [r["cloud_status"] for r in self.db.rows("v7_job_fit", "1=1 ORDER BY job_id")]
        got = {**counts, "frames": len(self.oracle.frames), "statuses": statuses}
        self.assertEqual({k: got[k] for k in want}, want)

    def batch(self, limit, answer=None, environ=BATCH, live=True):
        self.oracle = Oracle(answer)
        return backlog.run(limit, live, {k: v for k, v in environ.items() if v is not None}, client=Ledger())

    def kept(self):
        fits = {r["job_id"]: r for r in self.db.rows("v7_job_fit")}
        return [{c: {**job, **fits.get(job["id"], {})}.get(c) for c in KEPT} for job in self.db.rows("v7_jobs")]

    def ran(self, how, jobs, environ={}, answers={}, live=True, held=None, target="ok", spent=0):
        """One run over `jobs` (numbered in their titles), Oracle answering job n with `answers[n]` (or "*") changes.
        -> the counts that are not nought and what changed in each job."""
        self.held.return_value, notion = held, Ledger()
        for n, job in enumerate(jobs, 1):
            job = {**(FRESH if job.pop("fresh", False) else {}), **job}
            self.job(**{"title": f"Program Manager {n}", "score": 91 - n, **job})
            if job.get("page"):
                notion.page(job["page"], source="ledger")

        def answer(frame):
            n = body(frame)["request"]["title"].split()[-1]
            changes = answers.get(n, answers.get("*", {}))
            return laid(make("oracle_fit_reply"), copy.deepcopy(changes))

        before = self.kept()
        self.oracle, env = Oracle(answer), {"FIT_PROFILE_JSON": PROFILE_JSON, **environ}
        if how == "tick":
            counts = cloud.run({**CANARY, **environ}, live, -spent, PROFILE, clock=lambda: 0, promote=lambda *a: True)
        elif how == "batch":
            with mock.patch.object(backlog.ledger, "verify", return_value=target):
                counts = backlog.run(99, live, {**BATCH, MAX: "99", **environ}, client=notion)
        else:
            counts = stage.run(20, live, env)
        some = lambda c: {k: some(v) if isinstance(v, dict) else v for k, v in c.items() if v and k not in SAME}  # noqa: E731
        return [some(counts), [{k: v for k, v in job.items() if v != old[k]} for old, job in zip(before, self.kept())]]

    def tallied(self, results):
        """What the log counts for these scored jobs, each given by what differs from a plain Go."""
        plain = {"decision": "Go", "exclusion": None, "score": 80, "pre_functional": None, "confidence": "high"}
        plain |= {"shadow_changes": 0, "shadow_flip": False, "shadow_sims": ()}
        counts = Counter(lane_admit=0)
        admit = SimpleNamespace(status="ADMIT")
        stage.tally(counts, [(1, "f", SimpleNamespace(**{**plain, **r}), admit, None, None, None) for r in results])
        return {k: v for k, v in counts.items() if v and k not in ("go", "lane_admit")}

    def test_the_log_counts_each_kind_of_score_at_its_limits(self):
        case = lambda name, results, want: self.assertEqual(self.tallied(results), want)  # noqa: E731
        rows(self, example("fit_examples", "tallies"), case)

    def test_each_run_leaves_every_job_as_its_answer_and_the_rules_say_at_every_limit(self):
        def case(name, *given):
            self.setUp()
            self.assertEqual(self.ran(*given[:-1]), given[-1])

        if type(self) is Store:
            rows(self, example("fit_examples", "runs"), case)


class Tick(Store):
    def test_one_call_a_tick_past_skips_and_no_failure_reaches_the_visible_fit(self):
        def check(label, mode, environ, answer, want, url=None):
            self.setUp()
            self.oracle = Oracle(answer)
            if mode == "shadow":  # three unsendable oldest jobs, then two good ones
                self.job(final_apply_url="https://www.dice.com/job-detail/abc", source="dice")
                self.job(title="Senior Technical Program Manager London")
                self.job(text="Short."), self.job(), self.job()
                return self.outcome(cloud.run(environ, True, None, PROFILE, send=self.oracle), want)
            self.job(**({"final_apply_url": url} if url else {}))
            counts, row = stage.run(10, True, {"FIT_PROFILE_JSON": PROFILE_JSON, **environ}), self.fit(1)
            self.assertEqual((counts["cloud_promoted"], (row["line"] or "").startswith("Cloud Fit")), (0, False))
            self.assertTrue(row["cloud_status"] != "CANARY" and row["score"] != 90)  # the static scorer's Fit
            self.outcome(counts, want)

        skipped = {"cloud_skipped": 0, "cloud_skip_reasons": {}, "statuses": [None] * 5}
        refused = {"cloud_fit": "DEGRADED(FIT_EDGE_REFUSED_DAILY_LIMIT)", "cloud_calls": 1, "cloud_skipped": 3}
        refused |= {"frames": 1, "statuses": ["SKIPPED"] * 3 + [None, None]}
        table = [
            ("refused after skips", "shadow", SHADOW, lambda f: refusal("DAILY_LIMIT"), refused),
            ("off", "shadow", {}, None, skipped),
            ("no brief", "shadow", {**SHADOW, "V7_CLOUD_FIT_PROFILE_REF": ""}, None, skipped),
            ("zero per run", "shadow", {**SHADOW, "V7_CLOUD_FIT_PER_RUN": "0"}, None, skipped),
            ("refusal", "canary", CANARY, lambda f: refusal("DAILY_LIMIT"), {}),
            ("purge failed", "canary", CANARY, lambda f: {"fixture": "REAL", "receipt": {**RECEIPT, "purge": "failed"}}, {}),
            ("receipt mismatch", "canary", CANARY, lambda f: {"receipt": {**RECEIPT, "fallback": True}}, {}),
            ("wrong hash", "canary", CANARY, lambda f: {"request_hash": "0" * 64}, {}),
            ("unusable judgment", "canary", CANARY, lambda f: {"judgment_raw": "not json"}, {}),
            ("no reply", "canary", CANARY, lambda f: b"", {}),
            ("no brief", "canary", {**CANARY, "V7_CLOUD_FIT_PROFILE_REF": ""}, None, {}),
            ("no Oracle host", "canary", {**CANARY, "IMESSAGE_ALERTS_HOST": ""}, None, {}),
            ("audit rejects it", "canary", CANARY, None, {"cloud_calls": 0, "frames": 0, "statuses": ["SKIPPED"]}, "https://boards.greenhouse.io/acme/jobs/search?q=program+manager"),
        ]  # fmt: skip
        rows(self, table, check)

    def test_a_failed_fit_stage_does_not_stop_publish_or_the_rest_of_the_tick(self):
        ran = []
        stages = {s.name: (lambda limit, live, name=s.name: ran.append(name) or int(name == "fit")) for s in tick.PLAN}
        finalize = mock.Mock(main=lambda argv: ran.append("finalize") or 0)
        with mock.patch.object(tick.importlib, "import_module", return_value=finalize):
            outcome = tick.tick(True, stages=stages)
        self.assertEqual(outcome["fit"], "failed")
        names = ("audit", "publish", "expire-holds", "finalize")
        self.assertEqual({n: (n in ran, outcome[n]) for n in names}, {n: (True, "ok") for n in names})


class Batch(Store):
    def test_the_batch_asks_only_within_jims_ceiling_its_budget_and_a_named_target(self):
        def check(label, environ, limit, jobs, answer, want, live=True):
            self.setUp()
            for i, over in enumerate(jobs, 1):
                self.job(title=f"Program Manager {i}", score=90 - i, **over)
            self.outcome(self.batch(limit, answer, {**BATCH, **environ}, live), want)

        refused, target = {**NOT_AUTHORIZED, "failed": 1, "frames": 0}, {"V7_CLOUD_FIT_BACKLOG_PAGE": PAGE}
        usage = {**RECEIPT["usage"], "reasoning_tokens": "corrupt"}
        halted = {"cloud_fit": "DEGRADED(USAGE_UNAVAILABLE)", "frames": 1, "cloud_tokens_total": 0}
        title_only = {"status": "PUBLISHED", "page": PAGE, "source_kind": "title_only"}
        excluded = {**title_only, "exclusion": "private"}
        table = [
            ("empty ceiling", {MAX: ""}, 5, [{}], None, refused),
            ("ceiling not a number", {MAX: "ten"}, 5, [{}], None, refused),
            ("ceiling unset", {MAX: None}, 5, [{}], None, refused),
            ("no limit", {}, 0, [{}], None, refused),
            ("bounded by the ceiling", {MAX: "2"}, 50, [{}] * 5, None, {"backlog_calls_allowed": 2, "cloud_calls": 2, "frames": 2}),
            ("capped at 600", {MAX: "999"}, 10**6, [{}], None, {"backlog_calls_allowed": 600}, False),
            ("no time for one call", {"V7_CLOUD_FIT_BACKLOG_BUDGET": "1"}, 5, [{}], None, {"cloud_fit": "DEGRADED(STAGE_BUDGET)", "cloud_calls": 0, "failed": 1}),
            ("a malformed reasoning count halts", {}, 5, [{}, {}], lambda f: {"receipt": {**RECEIPT, "usage": usage}}, {**halted, "statuses": ["CANARY", None]}),
            ("target: title only", target, 5, [title_only], None, {"cloud_calls": 0, "backlog_target_reason": "SOURCE_TITLE_ONLY"}),
            ("target: excluded", target, 5, [excluded], None, {"cloud_calls": 0, "backlog_target_reason": "EXCLUDED"}),
            ("target: admission", target, 5, [{**excluded, "admission": "EXCLUDE"}], None, {"cloud_calls": 0, "backlog_target_reason": "ADMISSION_EXCLUDE"}),
            ("target: status", target, 5, [{**excluded, "admission": "EXCLUDE", "status": "CLOSED"}], None, {"cloud_calls": 0, "backlog_target_reason": "STATUS_CLOSED"}),
        ]  # fmt: skip
        rows(self, table, check)
        self.assertEqual(cloud.BACKLOG_SCAN_MAX, 3000)  # enough candidates to fill Jim's ceiling
        self.assertEqual(cloud.target_reason([("PUBLISHED", "ADMIT", 1, 0, None, "ats_api")] * 2), "AMBIGUOUS")
        self.assertEqual(cloud.target_reason([("PUBLISHED", None, 1, 1, None, None)]), "NOT_SCORED")

    def test_the_size_stop_degrades_even_when_a_parallel_lane_was_judged(self):
        """Job k answers once k-1 oversize answers are recorded: job 4 (judged) is in flight at the stop."""
        for i in range(1, 9):
            self.job(title=f"Program Manager {i}", score=90 - i)
        recorded, turn = [0], threading.Condition()

        @contextmanager
        def connect(*args, **kwargs):
            yield self.db
            with turn:
                recorded[0] = len(self.db.rows("v7_job_fit", "cloud_reason=?", "FIT_EDGE_OVERSIZE"))
                turn.notify_all()

        def answer(frame):
            k = int(body(frame)["request"]["title"].split()[-1])
            with turn:
                turn.wait_for(lambda: recorded[0] >= min(k, 4) - 1, timeout=5)  # a guard: never reached
            return {} if k == 4 else {"status": "OVERSIZE", "judgment_raw": None}

        with mock.patch.object(store, "connect", connect):
            counts = self.batch(10, answer, {**BATCH, "V7_CLOUD_FIT_PARALLEL": "2"})
        want = {"cloud_fit": "DEGRADED(FIT_EDGE_ALL_TOO_LARGE)", "failed": 1, "frames": 4, "cloud_ok": 1}
        self.outcome(counts, {**want, "cloud_promoted": 1})

    def test_a_page_a_human_may_be_pursuing_keeps_its_page_after_a_cloud_exclusion(self):
        self.job(title="Program Manager 1", status="PUBLISHED", page="page-1")
        low = json.dumps({"score": 41, "rationale": "Thin delivery ownership.", "confidence": "high"})
        self.batch(5, lambda f: {"judgment_raw": low})
        notion, self.held.return_value = Notion(), "saturn_decision"
        with mock.patch.object(audit.notion_adapter, "Client", return_value=notion):
            counts = audit.run(100, True, environ={"V7_FIT_GATE": "true"})
        row = self.fit(1)
        self.assertEqual((counts["protected"], notion.writes()), ({"saturn_decision": 1}, []))
        self.assertEqual((row["admission"], row["status"], row["notion_page_id"]), ("EXCLUDE", "PUBLISHED", "page-1"))


class Passes(Store):
    def test_stored_cloud_answers_are_applied_once(self):
        def check(label, case):
            self.setUp()
            self.job(**case["row"])
            args = () if case["pass"] == "reask_kept" else (PROFILE, T.date(), True, {"gated": 0, "revived": 0}, None)
            for want in case["runs"]:
                with self.db.cursor() as cursor:
                    got = getattr(stage, case["pass"])(cursor, *args)
                self.assertEqual(list(got) if isinstance(got, tuple) else got, want)
                self.assertEqual({k: self.fit(1)[k] for k in case["want"]}, case["want"])

        rows(self, EX["stored_answers"].items(), check)

    def test_only_kept_and_title_watch_jobs_are_promoted_from_resolved(self):
        url, rev, su, done = EX["job"]["final_apply_url"], "Revolut Ltd", "web:su-revolut-ltd", "RESOLVED"
        table = [
            (rev, "Product Designer (Platform)", su, url, POSTING, None, done, None),
            (rev, "Software Engineer", su, url, POSTING, None, done, None),
            ("Otto Car", "Anything", "web:titlewatch:su-otto", url, POSTING, None, done, None),
            ("Other", "Product Designer (Platform)", "lensa", url, POSTING, None, done, None),
            (rev, "Operations Manager (Revenue)", su, None, None, None, done, None),
            (rev, "Partnerships Manager (Lifestyle)", su, url, POSTING, "p6", done, None),
            (rev, "Operations Manager (Revenue)", su, url, None, None, "READY", None),
            ("Sixfold", "Product Manager", "discover", url, POSTING, None, done, "listing"),  # a listing lead
            ("Sixfold", "Product Manager", "discover", url, POSTING, None, done, None),  # a real employer link
        ]
        for company, title, source, link, text, page, status, proof in table:
            kept = {"company": company, "title": title, "source": source, "status": status, "link_proof": proof}
            self.job(text, page, final_apply_url=link, admission="REVIEW", **kept)
        with self.db.cursor() as cursor:
            out = stage.promote_kept(cursor)
        self.assertEqual([r["id"] for r in self.db.rows("v7_jobs", "status='READY'")], [1, 3, 7, 8])
        self.assertEqual((out["promoted"], out["kept_resolved"], out["no_link"], out["has_page"]), (3, 5, 1, 1))

    def test_score_rows_is_pure_a_missing_profile_is_a_noop_and_fit_only_scores_just_the_named_companies(self):
        row = (1, "Technical Program Manager", "Beta", POSTING, "fp")
        job_id, _, fit, admit, *_ = stage.score_rows([row], PROFILE, date(2026, 10, 1))[0]
        self.assertEqual((job_id, fit.decision, admit.status, admit.reason), (1, "Go", "ADMIT", "remote assumed"))
        self.assertEqual(stage.run(10, False, environ={})["profile"], "missing")
        self.job(company="Revolut Ltd", fit=False), self.job(fit=False)
        self.assertEqual(stage.run(10, True, {"FIT_PROFILE_JSON": PROFILE_JSON, "FIT_ONLY": "revolut"})["picked"], 1)
        self.assertEqual([r["job_id"] for r in self.db.rows("v7_job_fit")], [1])

    def test_only_labels_and_numbers_are_kept_anything_off_contract_is_none_and_a_reset_starts_a_segment(self):
        raw = {**metered(12), "account": "someone", "plan": "plus"}
        raw["windows"][0]["profile"] = "openai:meter"
        self.assertEqual(edge.quota_reading(raw), metered(12))
        windows, five = metered(1)["windows"], {"label": "5h", "used": 1, "reset_at": "x"}
        table = [
            None,
            {},
            {"stop": 0, "windows": windows},
            {"stop": 50, "windows": []},
            {"stop": "50", "windows": windows},
        ]
        table += [{"stop": 50, "windows": [{**five, **bad}]} for bad in ({"used": 101}, {"used": "1"}, {"label": ""})]
        rows(self, [(str(bad), bad) for bad in table], lambda label, bad: self.assertIsNone(edge.quota_reading(bad)))
        segment = cloud.quota_summary([metered(40), metered(45), metered(1), metered(3)])["windows"]["5h"]
        self.assertEqual((segment["basis_calls"], segment["per_call_percent"], segment["calls_left"]), (2, 3.5, 13))
        self.assertIsNone(cloud.quota_summary([None, None]))
