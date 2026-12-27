"""`alerts-state`: the read-only diagnostic of why alerts are open (counts and codes only), and with
ALERTS_MESSAGE_REF the per-vacancy trace of one Gmail message.
"""

import datetime as dt
import hashlib
import json
import os
import unittest
from unittest import mock

from lifeos.jobs import alertstate, store
from tests.lean import Db, Rows, example, make

NOW = dt.datetime(2026, 10, 25, 12, 0)
TRACE = example("alert_trace")


def ref(message):
    return hashlib.sha256(message.encode()).hexdigest()


class Diagnostic(unittest.TestCase):
    def test_stuck_jobs_are_grouped_by_state_with_only_counts_codes_and_the_oldest_hours(self):
        old, newer = NOW - dt.timedelta(hours=50), NOW - dt.timedelta(hours=30)
        db = Rows(
            {
                "FROM v7_jobs": [
                    ("READY", 1, 0, "none", None, 3, old),
                    ("READY", 1, 0, "none", None, 2, newer),
                    ("RESOLVED", 0, 0, "none", "no_job_id 12", 4, old),
                ]
            }
        )
        self.assertEqual(
            alertstate.stuck(db, NOW),
            {"READY|link=1|page=0|fit=none|none": [5, 50], "RESOLVED|link=0|page=0|fit=none|no_job_id N": [4, 50]},
        )
        self.assertTrue(all(sql.startswith("SELECT") for sql, _ in db.sql))  # it only reads

    def test_the_page_bodies_publish_would_send_fall_back_to_the_full_text_and_nothing_is_written(self):
        db = Db()
        self.addCleanup(db.raw.close)
        for job_id, summary, full in ((1, None, "A plain description line"), (2, "Short summary", "ignored")):
            db.insert("v7_jobs", **make("jobs_row", id=job_id, dedupe_key=f"k{job_id}", status="READY"))
            db.insert(
                "v7_job_descriptions",
                job_id=job_id,
                source_kind="jsonld",
                full_text=full,
                summary=summary,
                fingerprint="f",
                fetched_at=NOW,
            )
            db.insert(
                "v7_job_fit",
                job_id=job_id,
                decision="Go",
                line="l",
                confidence="high",
                model_version="6",
                profile_hash="p",
                jd_fingerprint="f",
                scored_at=NOW,
                admission="ADMIT",
            )
        db.raw.execute("PRAGMA query_only = ON")  # the engine itself refuses any write from here on
        got = alertstate.publish_bodies(db.cursor())
        db.raw.execute("PRAGMA query_only = OFF")
        self.assertEqual([body["blocks"] for body in got], [3, 3])  # marker, heading, one paragraph each


class MessageTrace(unittest.TestCase):
    def setUp(self):
        self.db = Db()
        self.addCleanup(self.db.raw.close)
        self.db.raw.create_function("SHA2", 2, lambda value, bits: ref(str(value)))
        n = 0
        for message, vacancies in (
            (TRACE["message_a"], TRACE["vacancies_a"]),
            (TRACE["message_b"], TRACE["vacancies_b"]),
        ):
            for status, reason, page, verified in vacancies:
                n += 1
                job = {
                    **TRACE["job"],
                    "id": n,
                    "dedupe_key": f"secretkey{n}",
                    "status": status,
                    "unresolved_reason": reason,
                }
                job.update(
                    source_url=f"https://secret.example/{n}",
                    notion_page_id=page,
                    verified_at=job["first_seen"] if verified else None,
                )
                self.db.insert("v7_jobs", **job)
                self.db.insert(
                    "v7_job_sources",
                    job_id=n,
                    source="jobright",
                    source_url_hash=f"hash{n}",
                    gmail_message_id=message,
                    seen_at=NOW,
                )

    def test_the_trace_carries_no_job_identity_message_id_or_selector(self):
        with mock.patch.object(store, "connect", lambda: self.db):
            text = json.dumps(alertstate.trace(ref(TRACE["message_a"])))
        for private in TRACE["private"] + [TRACE["message_a"], ref(TRACE["message_a"])]:
            self.assertNotIn(private, text)
        self.assertIn('"associations": 7', text)

    def test_the_stage_returns_only_the_trace_when_the_selector_is_set_and_the_old_report_otherwise(self):
        with (
            mock.patch.dict(os.environ, {"ALERTS_MESSAGE_REF": f" {ref(TRACE['message_b'])} "}),
            mock.patch.object(store, "connect", lambda: self.db),
        ):
            got = alertstate.run(0, False)
        self.assertEqual((sorted(got), got["message_trace"]["associations"]), (["message_trace", "observed_at"], 2))
        with (
            mock.patch.dict(os.environ, {"ALERTS_MESSAGE_REF": ""}),
            mock.patch.object(store, "connect", side_effect=store.StoreError("STORE_CONFIG_MISSING:X")),
            self.assertRaises(store.StoreError),
        ):
            alertstate.run(0, False)  # no selector: the store report, which needs the store
