"""(synthetic): the `followup` stage and the Inbox's read of its payload."""

import unittest
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from unittest import mock

from lifeos.inbox import followup, followup_stage as S
from lifeos.inbox.followup_store import FollowupStore, FollowupStoreError
from lifeos.platform import followup_readers as R
from tests.kit.mysqlite import MySQLite

UTC = timezone.utc
T0 = datetime(2026, 11, 16, 20, 0, tzinfo=UTC)
ACCOUNT = "jim@example.com"
BASE = "https://example.test"


def make_store():
    shared = MySQLite()

    @contextmanager
    def connect():
        yield shared

    store = FollowupStore(connect)
    store.ensure_schema()
    return store, shared


def mail(row_id, at, subject="quote"):
    return {"id": row_id, "link": f"{BASE}/mail/{row_id}", "at": at, "subject": subject}


def promise(item):
    if item["source"] != "gmail":
        return None
    return {
        "kind": "promise",
        "outcome_key": "Send the signed quote",
        "owner": "jim",
        "who": "vendor",
        "title": item["title"],
        "checkpoint": "2026-11-20T15:00:00Z",
        "checkpoint_source": "source",
    }


class Rig:
    """One wiring over one store, with fixtures for every part and a record of what was published and audited."""

    def __init__(self, scopes=None, sources_=("gmail", "jira"), rows=None, classify=promise, captures=None, store=None):
        self.store, self.db = store or make_store()
        self.rows = rows if rows is not None else {"gmail": [mail("m1", "2026-11-16T18:00:00+00:00")], "jira": []}
        self.calls, self.published, self.receipts = [], [], []
        self.now = T0
        scopes = scopes or (S.Scope("personal", ACCOUNT, sources_),)
        grants = tuple(
            R.Grant(s, sc.workspace, sc.account, f"cred-{s}", T0 + timedelta(days=30))
            for sc in scopes
            for s in sc.sources
        )
        self.wiring = S.Wiring(
            self.store,
            scopes,
            grants,
            {s: self._fetch(s) for s in ("gmail", "jira", "calendar", "todoist", "asana")},
            self._audit,
            self.published.append,
            clock=lambda: self.now,
            classify=classify,
            captures=captures or (lambda w, a: []),
            jira_base=BASE,
        )

    def _fetch(self, source):
        def fetch(credential_ref, since):
            self.calls.append(source)
            rows = self.rows.get(source)
            if isinstance(rows, Exception):
                raise rows
            return list(rows or [])

        return fetch

    def _audit(self, receipt):
        self.receipts.append(receipt)

    def run(self, live=True, at=None):
        if at:
            self.now = at
        return S.run(0, live, self.wiring)


class Stage(unittest.TestCase):
    def test_without_production_wiring_the_stage_is_a_no_op(self):
        off = {"FOLLOWUP_WIRING": "off"}
        self.assertIsNone(S.production_wiring(off))
        with mock.patch.dict("os.environ", off):
            counts = S.run(0, True)
        self.assertEqual((counts["unwired"], counts["scopes"], counts["published"], counts["written"]), (1, 0, 0, 0))

    def test_the_source_log_lines_are_fixed_words_only(self):
        lines = S.source_lines(
            "personal",
            [
                {"source": "gmail", "status": "degraded", "reason": "DENY_EXPIRED"},
                {"source": "jira", "status": "ok", "reason": "jim@example.com at 10 Main St"},
                {"source": "todoist"},
            ],
        )
        self.assertEqual(lines[0], "followup-source personal gmail degraded DENY_EXPIRED")
        self.assertEqual(lines[2], "followup-source personal todoist - -")
        for line in lines:
            self.assertRegex(line, r"^followup-source [A-Za-z0-9_]+ [A-Za-z0-9_-]+ [A-Za-z0-9_-]+ [A-Za-z0-9_-]+$")

    def test_a_source_line_shows_rows_read_and_both_checkpoints_in_central_time(self):
        lines = S.source_lines(
            "personal",
            [
                {
                    "source": "gmail",
                    "status": "ok",
                    "reason": "ok",
                    "items": 500,
                    "last_accepted": "2026-12-02T03:14:00+00:00",
                    "next_checkpoint": "2026-12-04T15:02:00+00:00",
                },
                {"source": "calendar", "status": "refused", "reason": "no_grant", "items": 0},
            ],
        )
        self.assertEqual(
            lines,
            [
                "followup-source personal gmail ok ok items=500 since=12/1_9:14_PM_CT next=12/4_9:02_AM_CT",
                "followup-source personal calendar refused no_grant items=0 since=none next=none",
            ],
        )

    def test_a_dry_run_computes_everything_and_writes_nothing(self):
        rig = Rig()
        counts = rig.run(live=False)
        self.assertEqual((counts["threads"], counts["written"], counts["published"]), (1, 0, 0))
        self.assertEqual(
            (rig.published, rig.db.count("v7_followup_threads"), rig.store.cursor_for("personal", ACCOUNT, "gmail")),
            ([], 0, None),
        )

    def test_a_live_run_stores_the_thread_publishes_one_payload_and_advances_the_cursor_after_the_write(self):
        rig = Rig()
        counts = rig.run()
        self.assertEqual((counts["written"], counts["published"], counts["sources_ok"]), (1, 1, 2))
        (payload,) = rig.published
        self.assertEqual(
            (payload["component"], payload["state"], payload["workspace"], payload["account"]),
            ("followup", "PASS", "personal", ACCOUNT),
        )
        self.assertEqual(payload["generated_at"], T0.isoformat())
        self.assertEqual(rig.store.cursor_for("personal", ACCOUNT, "gmail")["cursor"], "2026-11-16T18:00:00+00:00")
        (thread,) = rig.store.threads("personal", ACCOUNT)
        self.assertEqual(
            (thread["klass"], thread["owner"], thread["state"], thread["checkpoint_basis"]),
            ("owed", "jim", "upcoming", "source"),
        )

    def test_a_second_run_creates_no_duplicate_thread(self):
        rig = Rig()
        rig.run()
        before = rig.store.threads("personal", ACCOUNT)
        counts = rig.run(at=T0 + timedelta(hours=1))
        self.assertEqual((counts["written"], counts["unchanged"]), (0, 1))
        self.assertEqual(rig.store.threads("personal", ACCOUNT), before)  # not even a timestamp or version moved
        self.assertEqual(rig.db.count("v7_followup_threads"), 1)

    def test_a_stored_thread_becomes_due_by_time_alone(self):
        rig = Rig()
        rig.run()
        counts = rig.run(at=datetime(2026, 11, 21, 12, 0, tzinfo=UTC))
        (thread,) = rig.store.threads("personal", ACCOUNT)
        self.assertEqual((counts["written"], thread["state"], thread["version"]), (1, "needs_action", 2))
        self.assertEqual(rig.published[-1]["state"], "PASS")

    def test_a_failed_source_keeps_the_last_accepted_state_and_never_advances(self):
        rig = Rig()
        rig.run()
        cursor = rig.store.cursor_for("personal", ACCOUNT, "gmail")
        rig.rows["gmail"] = RuntimeError("canary-secret-text")
        with mock.patch("builtins.print") as output:
            counts = rig.run(at=T0 + timedelta(hours=1))
        payload = rig.published[-1]
        self.assertEqual((payload["state"], counts["sources_degraded"]), ("DEGRADED", 1))
        self.assertTrue(
            any("followup-source personal gmail degraded fetch_failed" in c.args[0] for c in output.call_args_list)
        )
        self.assertEqual(
            rig.store.cursor_for("personal", ACCOUNT, "gmail"), cursor
        )  # the failed source's cursor did not move
        self.assertNotIn("canary", repr(payload))  # an exception text never leaves

    def test_every_source_failing_still_publishes_a_degraded_payload_and_keeps_the_threads(self):
        rig = Rig()
        rig.run()
        rig.rows = {"gmail": RuntimeError("x"), "jira": RuntimeError("y")}
        rig.run(at=T0 + timedelta(hours=1))
        payload = rig.published[-1]
        self.assertEqual((payload["state"], len(rig.store.threads("personal", ACCOUNT))), ("DEGRADED", 1))
        self.assertEqual(rig.db.count("v7_followup_threads"), 1)

    def test_tgp_is_never_read_and_asana_never_degrades_or_reads(self):
        rig = Rig(scopes=(S.Scope("personal", ACCOUNT, ("gmail", "asana")), S.Scope("tgp", "tgp-acct", ("gmail",))))
        counts = rig.run()
        self.assertEqual((counts["refused"], counts["scopes"], counts["published"]), (1, 1, 1))
        self.assertEqual(rig.calls, ["gmail"])  # one Gmail read for Personal
        self.assertEqual(rig.published[0]["state"], "PASS")
        self.assertEqual({r["tenant"] for r in rig.receipts}, {"personal"})

    def test_personal_and_bytalos_stay_separate_and_one_failing_scope_does_not_stop_the_other(self):
        rig = Rig(
            scopes=(S.Scope("personal", ACCOUNT, ("gmail",)), S.Scope("bytalos", "bytalos@example.com", ("gmail",)))
        )

        def audit(receipt):
            if receipt["tenant"] == "bytalos":
                raise OSError("audit log unavailable")
            rig.receipts.append(receipt)

        rig.wiring = S.Wiring(**{**rig.wiring.__dict__, "audit": audit})
        counts = rig.run()
        self.assertEqual((counts["scopes"], counts["published"], counts.get("item_failed")), (1, 1, 1))
        self.assertEqual([p["workspace"] for p in rig.published], ["personal"])
        self.assertEqual(rig.store.threads("bytalos", "bytalos@example.com"), [])

    def test_proof_the_outcome_ended_closes_the_thread_and_the_same_evidence_never_reopens_it(self):
        rig = Rig()
        rig.run()
        rig.rows["gmail"] = [mail("m2", "2026-11-17T09:00:00+00:00", "done")]

        def ended(item):
            return {
                "kind": "outcome_ended",
                "outcome_key": "Send the signed quote",
                "owner": "jim",
                "who": "vendor",
                "title": "done",
            }

        rig.wiring = S.Wiring(**{**rig.wiring.__dict__, "classify": ended})
        counts = rig.run(at=T0 + timedelta(days=1))
        self.assertEqual(counts["closed"], 1)
        self.assertEqual([t["resolution"] for t in rig.store.threads("personal", ACCOUNT)], ["closed"])
        self.assertEqual(rig.published[-1]["state"], "PASS")
        rig.wiring = S.Wiring(**{**rig.wiring.__dict__, "classify": promise})
        rig.run(at=T0 + timedelta(days=2))
        self.assertEqual([t["resolution"] for t in rig.store.threads("personal", ACCOUNT)], ["closed"])

    def test_deltas_alone_never_create_a_loop(self):
        rig = Rig(classify=S.observe)
        counts = rig.run()
        self.assertEqual((counts["threads"], counts["written"]), (0, 0))
        self.assertEqual(rig.store.threads("personal", ACCOUNT), [])

    def test_a_store_that_cannot_write_gives_a_degraded_payload_with_a_fixed_code(self):
        rig = Rig()

        class Broken:
            def __init__(self, inner):
                self.inner = inner

            def accept(self, *args, **kwargs):
                raise FollowupStoreError("FOLLOWUP_STORE_UNAVAILABLE")

            def __getattr__(self, name):
                return getattr(self.inner, name)

        rig.wiring = S.Wiring(**{**rig.wiring.__dict__, "store": Broken(rig.store)})
        rig.run()
        (payload,) = rig.published
        self.assertEqual(payload["state"], "DEGRADED")

    def test_the_stage_is_registered_and_nothing_here_can_write_to_a_source(self):
        from lifeos import run

        self.assertEqual(run.STAGES["followup"].target, ("lifeos.inbox.followup_stage", "run"))
        with open(S.__file__) as one, open(followup.__file__) as two:
            text = one.read() + two.read()
        for word in ("requests", "urllib", "socket", "subprocess", "os.environ"):
            self.assertNotIn(f"import {word}", text)


class Projection(unittest.TestCase):
    def test_the_projection_reports_each_threads_state_for_the_payload(self):
        evidence = [
            {
                "kind": "promise",
                "outcome_key": "a",
                "workspace": "personal",
                "owner": "jim",
                "who": "v",
                "title": "A",
                "link": f"{BASE}/a",
                "checkpoint": "2026-11-20T15:00:00Z",
                "checkpoint_source": "source",
                "observed_at": "2026-11-16T12:00:00+00:00",
            },
            {
                "kind": "waiting_on",
                "outcome_key": "b",
                "workspace": "personal",
                "owner": "external",
                "who": "v",
                "title": "B",
                "link": f"{BASE}/b",
                "checkpoint": "2026-11-20T15:00:00Z",
                "checkpoint_source": "source",
                "observed_at": "2026-11-16T12:00:00+00:00",
            },
        ]
        result = followup.project(evidence, T0)
        self.assertEqual(result.states, {"a": "upcoming", "b": "waiting_aging"})


class SeenDay(unittest.TestCase):
    def test_a_row_carries_the_earliest_day_its_evidence_was_seen(self):
        def ev(link, observed):
            return {"kind": "promise", "link": link, "owner": "jim", "checkpoint": None, "observed_at": observed}

        group = [ev(f"{BASE}/2", "2026-11-12T09:00:00-06:00"), ev(f"{BASE}/1", "2026-11-10T19:30:00-06:00")]
        self.assertEqual(S._row("k", group, "needs_action_today")["seen_at"], "2026-11-11T01:30:00Z")
        self.assertNotIn("seen_at", S._row("k", [ev(f"{BASE}/1", "")], "needs_action_today"))


if __name__ == "__main__":
    unittest.main()
