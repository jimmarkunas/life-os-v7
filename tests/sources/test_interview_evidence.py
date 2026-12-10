"""Interview OS's normal path composes only verified evidence, fails each gap visibly and alone, and writes only on Jim's
switch.
"""

import contextlib
import io
import json
import re
import unittest
from unittest.mock import patch

from lifeos.interview import create, notion
from lifeos.jobs import ledger as jobs_ledger
from lifeos.platform.notion_adapter import NotionError
from lifeos.interview.models import Child, Ownership, Parent, Scan
from lifeos import run
from lifeos.platform.db import StoreError
from lifeos.platform.gmail import GmailError
from lifeos.run import STAGES
from lifeos.sources.interview import interview_evidence as ev
from tests.kit.shared import SqlLog
from tests.sources.support import event
from tests.sources.support import mail, outreach

URL = "https://example.test/thread/1"
OTHER = "https://example.test/thread/2"
ENV = {"NOTION_INTERVIEW_TOKEN": "synthetic", "HIRING_PIPELINE_PAGE_ID": "root"}
LIVE = {**ENV, "INTERVIEW_OS_WRITER": "v7"}  # the writer switch: a run is live only with it
ROW = {
    "page_id": "ledger-1",
    "company": "ExampleCo",
    "role": "Program Manager",
    "stable_job_key": "exampleco-r-1",
    "requisition": None,
}


class InterviewEvidenceCase(unittest.TestCase):
    def setUp(self):
        from tests.jobs.fakes_jobsdb import claim_store  # the Ledger creators claim in an in-memory store

        _claims, _stop = claim_store()
        self.addCleanup(_stop)


class Calendar:
    def __init__(self, *events):
        self.events = list(events)

    def list_events(self, start, end):
        return [e for e in self.events if e.get("status") != "cancelled"]

    def request(self, method, path, params=None):  # the deleted-inclusive read
        assert (method, path, params["showDeleted"]) == ("GET", "/events", "true")
        return {"items": list(self.events)}


def child(id="c1", date=None, who=None, ordinal=1):
    return Child(id, "p1", date, who, ordinal, True)


class Ledger:
    """The Interview token's Ledger client: a page read returns the Stable Job Key and Apply URL of the row asked for."""

    def __init__(self, key="exampleco-r-1", url="https://example.test/jobs/12345"):
        self.props = {
            "Stable Job Key": {"type": "rich_text", "rich_text": [{"plain_text": key}] if key else []},
            "Apply URL": {"type": "url", "url": url},
        }

    def call(self, method, path):
        return {"properties": self.props}


APPLIED = {
    "id": "ledger-1",
    "company": "ExampleCo",
    "role": "Program Manager",
    "applied_on": "2026-10-01",
    "decision": None,
}


NOTES_TOP = [{"id": "n", "type": "heading_2", "heading_2": {"rich_text": [{"plain_text": notion.JIM_NOTES}]}}]


class Writer:
    """The Jobs token's Ledger client: the target check, the key lookup, one create and its read-back."""

    source = "ledger-source"

    def __init__(self, held=0, lane=ev.LEAD_LANE, target=True, fail=False):
        self.held, self.lane, self.target, self.fail, self.created = held, lane, target, fail, []

    def call(self, method, path, body=None):
        if path == f"/data_sources/{self.source}":
            return {
                "properties": {n: {"type": k if self.target else "number"} for n, k in jobs_ledger.REQUIRED.items()}
            }
        if path.endswith("/query"):
            return {"results": [{"id": f"held-{n}"} for n in range(self.held)]}
        props = self.created[-1]
        return {
            "properties": {
                "Stable Job Key": props["Stable Job Key"]
                and {
                    "type": "rich_text",
                    "rich_text": [{"plain_text": props["Stable Job Key"]["rich_text"][0]["text"]["content"]}],
                },
                "Visible Lane": {"select": {"name": self.lane}},
            }
        }

    def create(self, props, blocks):
        if self.fail:
            raise NotionError("NOTION_NETWORK")
        self.created.append(props)
        return "new-page"


class Run:
    """`stage.run` is captured, never executed."""

    def __init__(
        self,
        parents=(("p1", "ExampleCo — Program Manager"),),
        facts=None,
        kids=None,
        rows=(ROW,),
        calendar=None,
        environ=ENV,
        live=True,
        roster=(),
        records=(),
        ledger=None,
        retired=(),
        writer=None,
        owner=Ownership.MACHINE,
        tops=(),
        legacy=None,
        complete=True,
        gmail=None,
        stage_counts=None,
        connect=None,
    ):
        self.connect = connect
        self.writer, self.owner, self.tops, self.legacy, self.complete, self.gmail = (
            writer,
            owner,
            list(tops),
            legacy or {},
            complete,
            gmail,
        )
        self.stage_counts = stage_counts or {"blocked": 0, "why": {}}
        self.roster, self.records, self.ledger = (
            roster if isinstance(roster, Exception) else list(roster),
            None if records is None else list(records),
            ledger or Ledger(),
        )
        self.parents = [Parent(i, t) for i, t in parents] + [
            Parent("r" + str(n), t, False) for n, t in enumerate(retired)
        ]
        self.facts = facts if facts is not None else {"p1": ("exampleco-r-1", URL)}
        self.kids = kids if kids is not None else {"p1": (child(),)}
        self.rows, self.calendar, self.environ, self.live = (
            rows,
            calendar if calendar is not None else Calendar(),
            environ,
            live,
        )

    def ledger_rows(self, company):
        if isinstance(self.rows, Exception):
            raise self.rows
        return list(self.rows)

    def __call__(self):
        captured = {}

        def fake_stage(limit, live, environ, client, evidence, context, roster=False):
            captured.update(evidence=list(evidence), live=live, context=context)
            return dict(self.stage_counts)

        with (
            patch.object(notion, "parent_scan", return_value=Scan(tuple(self.parents), True)),
            patch.object(notion, "ownership", return_value=self.owner),
            patch.object(notion, "children", return_value=self.tops),
            patch.object(ev, "facts", side_effect=lambda client, page_id, context: self.facts.get(page_id)),
            patch.object(ev, "legacy_facts", side_effect=lambda client, page_id, context: self.legacy.get(page_id)),
            patch.object(
                notion,
                "child_scan",
                side_effect=lambda client, page_id, context=None: Scan(self.kids.get(page_id, ()), self.complete),
            ),
            patch.object(
                ev.pipeline,
                "read_applied",
                **(
                    {"side_effect": self.roster}
                    if isinstance(self.roster, Exception)
                    else {"return_value": self.roster}
                ),
            ),
            patch.object(ev.stage, "run", side_effect=fake_stage),
            patch.object(ev, "network_contacts", side_effect=lambda client, evidence: (evidence, False)),
        ):  # E10 contacts have their own tests
            counts = ev.run(
                20,
                self.live,
                environ=self.environ,
                client=object(),
                calendar=self.calendar,
                ledger_rows=self.ledger_rows,
                ledger=self.ledger,
                records=self.records,
                writer=self.writer,
                gmail=self.gmail,
                connect=self.connect,
            )
        return counts, captured


class DailyCounts:
    """The private daily-counts table in memory: `connect` is the object, its own connection and cursor."""

    def __init__(self, down=False):
        self.rows, self.since, self.down = {}, None, down

    def __call__(self):
        if self.down:
            raise StoreError("STORE_DOWN")
        return self

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def cursor(self):
        return self

    def commit(self):
        pass

    def execute(self, sql, args=()):
        if sql.startswith("INSERT"):
            day, name, value = args
            self.rows[(day, name)] = value
        else:
            self.since = args[0]

    def fetchall(self):
        return [(day, name, value) for (day, name), value in self.rows.items() if day >= self.since]


class _OriginalOrdinal(unittest.TestCase):
    def test_only_an_explicit_single_round_number_counts(self):
        for title, want in (
            ("ExampleCo Interview 2", 2),
            ("Round 3 - ExampleCo", 3),
            ("ExampleCo 2nd interview", 2),
            ("ExampleCo interview", None),
            ("Interview 2 and Round 3", None),
            ("Interview 2026", None),
            ("", None),
            (None, None),
        ):
            self.assertEqual(ev.ordinal(title), want, title)


LIVE = {**ENV, "INTERVIEW_OS_WRITER": "v7", "INTERVIEW_LEADS": "on"}
REQ_TEXT, REQ_KEY = "Requisition 123456.", "recruiter-exampleco-123456"


POSTING = "https://boards.greenhouse.io/exampleco/jobs/1234567"


Cursor = SqlLog


NAMED = {**ENV, "INTERVIEW_TEST_COMPANIES": "Alpha, SH/FT"}


def counts_only(value, path="counts"):
    """Every leaf of a result is a number or a bool"""
    if isinstance(value, dict):
        for key, inner in value.items():
            assert isinstance(key, str) and re.fullmatch(r"[a-z0-9_]{1,40}", key), f"{path}: key {key!r}"
            counts_only(inner, f"{path}.{key}")
    elif not isinstance(value, (int, float, bool, type(None))):
        raise AssertionError(f"{path}: {type(value).__name__} is not a count")


if __name__ == "__main__":
    unittest.main()
