"""The Fit stage over the real Jobs store: scoring rows, the FIT_ONLY filter, keep-list promotion and the passes that
apply stored cloud answers (held, keep-list re-ask, keep-list re-decide).

`Store` is the in-memory store with the stage clock at T; `job()` seeds one job from tests/lean/data/fit_job.json.
"""

import contextlib
import io
import json
import unittest
from datetime import date, datetime
from unittest import mock

from lifeos.jobs import store
from lifeos.jobs.fit import stage
from lifeos.jobs.fit.profile import Profile
from tests.lean import Db, example, make

T = datetime(2026, 10, 18, 22, 0, 0)
TODAY = date(2026, 10, 1)
POSTING = example("fit_examples", "posting")
PROFILE = Profile(example("fit_examples", "profile"))
PROFILE_JSON = json.dumps(example("fit_examples", "profile"))
TABLES = ("v7_jobs", "v7_job_descriptions", "v7_job_fit")


class Store(unittest.TestCase):
    def setUp(self):
        self.db = Db()
        self.addCleanup(self.db.raw.close)
        self.columns = {t: {r[1] for r in self.db.raw.execute(f"PRAGMA table_info({t})")} for t in TABLES}
        for patch in (
            mock.patch.object(store, "connect", self.db.connect),
            mock.patch.object(store, "ensure_schema"),
            mock.patch.object(stage, "_now", return_value=T),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def job(self, job_id, text=POSTING, page=None, fit=True, **over):
        """One job, its description (none when `text` is None) and its Fit row (none when `fit` is False); each
        override goes to the first table that has the column.
        """
        seed = make("fit_job")
        job, described, scored = seed["job"], seed["description"], seed["fit"]
        for key, value in {"notion_page_id": page, **over}.items():
            table = next(t for t in TABLES if key in self.columns[t])
            {"v7_jobs": job, "v7_job_descriptions": described, "v7_job_fit": scored}[table][key] = value
        seen = job["first_seen"]
        self.db.insert("v7_jobs", id=job_id, dedupe_key=f"k{job_id:03d}", last_seen=seen, updated_at=seen, **job)
        if text is not None:
            self.db.insert(
                "v7_job_descriptions",
                job_id=job_id,
                full_text=text,
                fingerprint=f"fp{job_id}",
                fetched_at=seen,
                **described,
            )
        if fit:
            self.db.insert("v7_job_fit", job_id=job_id, jd_fingerprint=f"fp{job_id}", scored_at=seen, **scored)

    def fit(self, job_id):
        return self.db.rows("v7_job_fit", "job_id=?", job_id)[0]

    def state(self, job_id):
        return self.db.rows("v7_jobs", "id=?", job_id)[0]["status"]

    def stage_run(self, environ, live=True):
        with contextlib.redirect_stdout(io.StringIO()):
            return stage.run(10, live, {"FIT_PROFILE_JSON": PROFILE_JSON, **environ})

    def pass_(self, name, *args):
        with self.db.cursor() as cursor:
            return getattr(stage, name)(cursor, *args)


class Scoring(Store):
    def test_score_rows_is_pure_and_missing_profile_is_a_noop(self):
        out = stage.score_rows([(1, "Technical Program Manager", "Beta", POSTING, "fp")], PROFILE, TODAY)
        self.assertEqual((out[0][0], out[0][2].decision), (1, "Go"))
        self.assertEqual((out[0][3].status, out[0][3].reason), ("ADMIT", "remote assumed"))  # no office requirement
        self.assertEqual(stage.run(10, False, environ={})["profile"], "missing")

    def test_fit_only_scores_just_the_named_companies(self):
        self.job(1, company="Revolut Ltd", fit=False)
        self.job(2, company="Acme", fit=False)
        counts = self.stage_run({"FIT_ONLY": "revolut"})
        self.assertEqual(counts["picked"], 1)
        self.assertEqual([r["job_id"] for r in self.db.rows("v7_job_fit")], [1])


class KeptPromotion(Store):
    def test_only_kept_and_title_watch_jobs_are_promoted_from_resolved(self):
        url, text = make("fit_job")["job"]["final_apply_url"], POSTING
        rev, su, done = "Revolut Ltd", "web:su-revolut-ltd", "RESOLVED"
        # id, company, title, source, link, description, page, status, link proof
        table = [
            (1, rev, "Product Designer (Platform)", su, url, text, None, done, None),
            (2, rev, "Software Engineer", su, url, text, None, done, None),
            (3, "Otto Car", "Anything", "web:titlewatch:su-otto", url, text, None, done, None),
            (4, "Other", "Product Designer (Platform)", "lensa", url, text, None, done, None),
            (5, rev, "Operations Manager (Revenue)", su, None, None, None, done, None),
            (6, rev, "Partnerships Manager (Lifestyle)", su, url, text, "p6", done, None),
            (7, rev, "Operations Manager (Revenue)", su, url, None, None, "READY", None),
            (8, "Sixfold", "Product Manager", "discover", url, text, None, done, "listing"),  # a listing lead
            (9, "Sixfold", "Product Manager", "discover", url, text, None, done, None),  # a real employer link
        ]
        for job_id, company, title, source, link, text, page, status, proof in table:
            kept = {"company": company, "title": title, "source": source, "status": status, "link_proof": proof}
            self.job(job_id, text, page, final_apply_url=link, admission="REVIEW", **kept)
        out = self.pass_("promote_kept")
        ready = [job_id for job_id, *_, status, _ in table if status == "RESOLVED" and self.state(job_id) == "READY"]
        self.assertEqual(ready, [1, 3, 8])
        self.assertEqual(self.state(7), "READY")
        self.assertEqual((out["promoted"], out["kept_resolved"], out["no_link"], out["has_page"]), (3, 5, 1, 1))


class StoredCloudAnswers(Store):
    """The passes that apply a stored cloud answer, on the rows in tests/lean/data/fit_examples.json."""

    ANSWERS = example("fit_examples", "stored_answers")
    COUNTS = {"gated": 0, "revived": 0}

    def test_a_held_answer_that_cannot_be_promoted_stays_a_named_failure_and_is_never_held_or_asked_again(self):
        self.job(1, None, "page-1", **self.ANSWERS["held"])  # its description is gone
        self.assertEqual(self.pass_("release_held", PROFILE, T.date(), True, dict(self.COUNTS), None), (0, 1))
        row = self.fit(1)
        failed = (row["cloud_status"], row["cloud_reason"], row["admission"])
        self.assertEqual(failed, ("DEGRADED", "CANARY_PROMOTION_FAILED", "ADMIT"))
        self.assertEqual(self.pass_("release_held", PROFILE, T.date(), True, dict(self.COUNTS), None), (0, 0))

    def test_a_keep_list_role_answered_before_the_new_brief_is_cleared_and_keeps_its_score_until_the_new_answer(self):
        self.job(1, page="page-1", **self.ANSWERS["kept_before_new_brief"])
        self.assertEqual(self.pass_("reask_kept"), 1)
        row = self.fit(1)
        self.assertEqual((row["cloud_status"], row["cloud_run_id"], row["cloud_score"]), (None, None, 68))
        self.assertEqual(self.pass_("reask_kept"), 0)  # cleared once

    def test_an_audit_excluded_role_that_the_policy_still_excludes_stays_excluded(self):
        self.job(1, **self.ANSWERS["kept_audit_excluded"])  # a Lagos office the lane policy still excludes
        self.pass_("repromote_kept", PROFILE, T.date(), True, dict(self.COUNTS), None)
        self.assertEqual((self.fit(1)["admission"], self.state(1)), ("EXCLUDE", "EXCLUDED_FIT"))
