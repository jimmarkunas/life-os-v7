"""The cloud Fit and the Fit stage over the real Jobs store: tick, backlog batch, stored answers, promotion, meter."""

import copy
import io
import json
import unittest
from collections import Counter
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime
from types import SimpleNamespace
from unittest import mock

from lifeos.jobs import audit, store
from lifeos.jobs.fit import backlog, cloud, edge, stage
from lifeos.jobs.fit.profile import Profile
from tests.jobs.lean.test_fit_edge import RECEIPT, laid
from tests.lean import Db, Ledger, Notion, Oracle, example, make, rows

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


class Jobs(unittest.TestCase):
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
            n = Oracle.body(frame)["request"]["title"].split()[-1]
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


class Store(Jobs):
    def test_the_log_counts_each_kind_of_score_at_its_limits(self):
        case = lambda name, results, want: self.assertEqual(self.tallied(results), want)  # noqa: E731
        rows(self, example("fit_examples", "tallies"), case)

    def test_each_run_leaves_every_job_as_its_answer_and_the_rules_say_at_every_limit(self):
        def case(name, *given):
            self.setUp()
            self.assertEqual(self.ran(*given[:-1]), given[-1])

        if type(self) is Store:
            rows(self, example("fit_examples", "runs"), case)


class Batch(Jobs):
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
            ("target: status", target, 5, [{**excluded, "admission": "EXCLUDE", "status": "CLOSED"}], None, {"cloud_calls": 0, "backlog_target_reason": "STATUS_CLOSED"})
        ]  # fmt: skip
        rows(self, table, check)
        self.assertEqual(cloud.BACKLOG_SCAN_MAX, 3000)  # enough candidates to fill Jim's ceiling
        self.assertEqual(cloud.target_reason([("PUBLISHED", "ADMIT", 1, 0, None, "ats_api")] * 2), "AMBIGUOUS")
        self.assertEqual(cloud.target_reason([("PUBLISHED", None, 1, 1, None, None)]), "NOT_SCORED")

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
