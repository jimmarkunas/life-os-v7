"""wiring: the daily reconcile stage, the rollover boundary with automation on, the live writers' gate, the contract
check and throwaway verification.
"""

import unittest
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from unittest.mock import patch
from zoneinfo import ZoneInfo

from lifeos import run as entry
from lifeos.accountability import promotion_call
from lifeos.jira import card, reconcile as rc, reconcile_stage as stage, recurrence, rollover, writers as jw
from lifeos.platform.jira.jira import JiraError

TZ = ZoneInfo("America/Chicago")
OFF = {"JIRA_BOARDS": "JFM:5"}
ON = {"JIRA_BOARDS": "JFM:5", "MEJ_SPRINT_AUTOMATION": "on"}
VERIFIED = {**ON, "JIRA_WRITERS_VERIFIED": "yes"}


def at(y, m, d, h=9, mi=0):
    return datetime(y, m, d, h, mi, tzinfo=TZ)


def monday(y, m, d):
    return date(y, m, d)


def sprint_row(sid, project, week, state):
    start, end = rc.week_bounds(week, TZ)
    return {
        "id": sid,
        "name": rc.iso_name(project, week),
        "state": state,
        "startDate": start.isoformat(),
        "endDate": end.isoformat(),
    }


def issue(
    key,
    type_="Task",
    status="To Do",
    category="new",
    priority="Medium",
    labels=(),
    sprint_id=None,
    links=(),
    due=None,
    parent=None,
):
    return {
        "key": key,
        "fields": {
            "issuetype": {"name": type_, "subtask": type_ == "Sub-task"},
            "status": {"name": status, "statusCategory": {"key": category}},
            "priority": {"name": priority},
            "labels": list(labels),
            "issuelinks": list(links),
            "sprint": {"id": sprint_id} if sprint_id else None,
            "duedate": due,
            "summary": f"s {key}",
            "description": None,
            "parent": {"key": parent} if parent else None,
            "subtasks": [],
            "assignee": None,
        },
    }


class World:
    """A tiny Jira board: sprints, issues (their sprint in fields.sprint), a backlog, and a log of every mutating call."""

    def __init__(self, sprints, issues):
        self.sprints_by_id = {s["id"]: dict(s) for s in sprints}
        self.issues = {i["key"]: i for i in issues}
        self.log, self.next = [], 900

    def board(self, board_id):
        return {"type": "scrum"}

    def sprints(self, board_id, state):
        return [dict(s) for s in self.sprints_by_id.values() if s["state"] == state]

    def sprint(self, sprint_id):
        return dict(self.sprints_by_id[sprint_id])

    def _in(self, sprint_id):
        return [i for i in self.issues.values() if ((i["fields"].get("sprint") or {}).get("id")) == sprint_id]

    def sprint_issues(self, sprint_id, jql, fields):
        rows = self._in(sprint_id)
        if "!= Done" in jql:
            rows = [i for i in rows if i["fields"]["status"]["statusCategory"]["key"] != "done"]
        if "labels = recurring" in jql:
            rows = [i for i in rows if "recurring" in i["fields"]["labels"]]
        return [dict(i) for i in rows]

    def board_issues(self, board_id, jql, fields):
        rows = list(self.issues.values())
        if "labels = recurring" in jql:
            rows = [i for i in rows if "recurring" in i["fields"]["labels"]]
        if "statusCategory = Done" in jql:
            rows = [i for i in rows if i["fields"]["status"]["statusCategory"]["key"] == "done"]
        return [dict(i) for i in rows]

    def backlog_issues(self, board_id, jql, fields):
        return [
            {"key": k}
            for k, i in self.issues.items()
            if not i["fields"].get("sprint") and i["fields"]["status"]["statusCategory"]["key"] != "done"
        ]

    def move_issues(self, sprint_id, keys):
        self.log.append(("move", sprint_id, tuple(keys)))
        for key in keys:
            self.issues[key]["fields"]["sprint"] = {"id": sprint_id}

    def set_sprint_state(self, sprint_id, state):
        self.log.append(("state", sprint_id, state))
        self.sprints_by_id[sprint_id]["state"] = state

    def writers(self):
        def create_sprint(board_id, name, start, end):
            self.next += 1
            self.sprints_by_id[self.next] = {
                "id": self.next,
                "name": name,
                "state": "future",
                "startDate": start.isoformat(),
                "endDate": end.isoformat(),
            }
            self.log.append(("create_sprint", name))
            return {"id": self.next}

        def rename_sprint(sprint_id, name):
            self.sprints_by_id[sprint_id]["name"] = name
            self.log.append(("rename", name))

        def to_backlog(keys):
            self.log.append(("backlog", tuple(keys)))
            for key in keys:
                self.issues[key]["fields"]["sprint"] = None

        def create_clone(root, fields, sprint_id=None, origin=None):
            self.next += 1
            key = f"JFM-{self.next}"
            made = issue(
                key,
                labels=fields["labels"],
                sprint_id=sprint_id,
                links=[{"type": {"name": "Cloners"}, "outwardIssue": {"key": origin or root}}],
                due=fields["duedate"],
            )
            made["fields"]["summary"] = fields["summary"]
            self.issues[key] = made
            self.log.append(("clone", origin or root, sprint_id))
            return key

        def close_done(key, run_id):
            f = self.issues[key]["fields"]
            f["labels"] = f["labels"] + ["auto-closed"]
            f["status"] = {"name": "Done", "statusCategory": {"key": "done"}}
            self.log.append(("close", key, run_id))

        def sync_fields(key, drift):
            self.log.append(("sync", key))

        return rc.Writers(
            create_sprint=create_sprint,
            rename_sprint=rename_sprint,
            move_to_backlog=to_backlog,
            create_clone=create_clone,
            close_done=close_done,
            sync_fields=sync_fields,
        )


def boundary_world():
    old = sprint_row(1, "JFM", monday(2026, 11, 23), "active")
    issues = [
        issue("JFM-1", status="In Progress", category="indeterminate", priority="Low", sprint_id=1),
        issue("JFM-2", priority="Low", sprint_id=1),
        issue("JFM-3", priority="High", sprint_id=1),
        issue("JFM-4", labels=["recurring"], due="2026-11-30", sprint_id=1),
        issue("JFM-5", status="Done", category="done", sprint_id=1),
    ]
    return World([old], issues)


class _Boundary(unittest.TestCase):
    NOW = at(2026, 11, 30, 0, 5)

    def automation(self, world):
        return {"writers": world.writers(), "run_id": "run-7", "roster": None}

    def test_the_boundary_names_the_next_sprint_short_applies_the_rule_clones_once_and_closes_the_original_done(self):
        world = boundary_world()
        out = rollover.run(
            1,
            True,
            environ=ON,
            client=world,
            now=self.NOW,
            sleep=lambda s: None,
            auto=True,
            automation=self.automation(world),
        )
        self.assertEqual(
            (out["created"], out["carried"], out["backlogged"], out["cloned"], out["recurring_closed"]), (1, 2, 1, 1, 1)
        )
        self.assertEqual({s["name"] for s in world.sprints_by_id.values()}, {"JFM W48 2026", "JFM W49 2026"})
        new = [s for s in world.sprints_by_id.values() if s["name"] == "JFM W49 2026"][0]
        self.assertEqual((world.sprints_by_id[1]["state"], new["state"]), ("closed", "active"))
        in_new = sorted(i["key"] for i in world._in(new["id"]))
        self.assertEqual(in_new[:2], ["JFM-1", "JFM-3"])
        self.assertEqual(len(in_new), 3)  # the two carried issues and exactly one clone
        original = world.issues["JFM-4"]["fields"]
        self.assertEqual(
            (original["status"]["statusCategory"]["key"], "auto-closed" in original["labels"]), ("done", True)
        )
        self.assertIn(("close", "JFM-4", "run-7"), world.log)
        self.assertFalse(world.issues["JFM-2"]["fields"]["sprint"])  # backlog, not carried

    def test_a_crash_before_the_close_plans_from_the_actual_state_and_never_clones_twice(self):
        world = boundary_world()
        world.set_sprint_state(1, "active")
        auto = self.automation(world)
        rollover.run(1, True, environ=ON, client=world, now=self.NOW, sleep=lambda s: None, auto=True, automation=auto)
        clones = [e for e in world.log if e[0] == "clone"]
        self.assertEqual(len(clones), 1)

    def test_unverified_writers_fail_closed_before_any_write(self):
        world = boundary_world()
        with self.assertRaises(JiraError) as error:
            rollover.run(
                1,
                True,
                environ=ON,
                client=world,
                now=self.NOW,
                sleep=lambda s: None,
                auto=True,
                automation={"writers": rc.Writers(), "run_id": "r", "roster": None},
            )
        self.assertIn("JIRA_RECONCILE_WRITER_UNVERIFIED", str(error.exception))
        self.assertEqual([e for e in world.log if e[0] in ("create_sprint", "backlog", "clone", "close", "state")], [])

    def test_dry_run_reports_counts_and_writes_nothing(self):
        world = boundary_world()
        out = rollover.run(
            1,
            False,
            environ=ON,
            client=world,
            now=self.NOW,
            sleep=lambda s: None,
            auto=True,
            automation=self.automation(world),
        )
        self.assertEqual(
            (out["would_carry"], out["would_backlog"], out["would_clone"], out["would_close_recurring"]), (2, 1, 1, 1)
        )
        self.assertEqual(world.log, [])

    def test_the_switch_off_never_builds_writers_or_changes_the_path(self):
        with patch("lifeos.jira.writers.live_writers", side_effect=AssertionError("built writers")):
            self.assertFalse(rc.enabled(OFF))
            self.assertTrue(rc.enabled(ON))
        world = boundary_world()
        with patch("lifeos.jira.rollover.run_project", return_value={"not_due": 1}) as project:
            rollover.run(1, False, environ=OFF, client=world, now=self.NOW, auto=True)
        self.assertEqual(len(project.call_args.args), 9)  # exactly the pre- call shape, no `automation`


class FakeCursor:
    def __init__(self, db):
        self.db, self.row = db, None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params=()):
        if sql.startswith("SELECT last_ok"):
            value = self.db.rows.get(params[0])
            self.row = (value["last_ok"],) if value else None
        elif sql.startswith("SELECT last_notified"):
            value = self.db.rows.get(params[0])
            self.row = (value["last_notified"],) if value and value.get("last_notified") else None
        elif sql.startswith("INSERT INTO v7_jira_rollover") and "VALUES (%s,%s,0,NULL)" in sql:
            self.db.rows[params[0]] = {"last_ok": params[1], "last_notified": None}
        elif sql.startswith("INSERT INTO v7_jira_rollover"):
            self.db.rows[params[0]] = {"last_ok": params[1], "last_notified": params[2]}

    def fetchone(self):
        return self.row


class FakeDb:
    def __init__(self):
        self.rows, self.snapshots = {}, {}

    def cursor(self):
        return FakeCursor(self)

    def connect(self):
        @contextmanager
        def go():
            yield self

        return go()


class _Stage(unittest.TestCase):
    def world(self):
        week = monday(2026, 11, 23)
        return World(
            [sprint_row(10, "JFM", week, "active")],
            [issue("R-1", labels=["recurring"], due="2026-11-23", sprint_id=10)],
        )

    def run_stage(self, live, env, db, world, pushes, now=at(2026, 11, 25, 9)):
        with patch(
            "lifeos.jira.reconcile_stage.save_summary",
            side_effect=lambda c, n, line, ok: db.snapshots.update({"line": line, "ok": ok}),
        ):
            return stage.run(
                5,
                live,
                environ=env,
                client=world,
                now=now,
                connect=db.connect,
                writers_=world.writers(),
                sleep=lambda s: None,
                push=lambda key, title, body, topic: pushes.append((key, title, body)) or True,
            )

    def test_off_by_default_nothing_is_built_or_read(self):
        with (
            patch("lifeos.platform.jira.jira.Jira.from_env", side_effect=AssertionError("built a client")),
            patch("lifeos.platform.db.connect", side_effect=AssertionError("opened the database")),
        ):
            self.assertEqual(stage.run(5, True, environ=OFF), {"enabled": 0})
        with patch.dict("os.environ", {}, clear=False):
            self.assertEqual(entry.STAGES["jira-reconcile-daily"](5, False), {"enabled": 0})

    def test_dry_run_plans_the_sprints_and_the_clone_and_writes_nothing(self):
        db, world, pushes = FakeDb(), self.world(), []
        out = self.run_stage(False, ON, db, world, pushes)
        self.assertEqual((out["ok"], out["failed"], out["would_create"], out["would_clone"]), (1, 0, 8, 1))
        self.assertEqual(world.log, [])
        self.assertIn("would add", out["summary"])
        self.assertEqual((db.rows, db.snapshots), ({}, {}))  # a dry run marks nothing and saves nothing
        self.assertNotIn("promotion", out)  # no hook given in this test

    def test_live_with_mock_writers_creates_the_four_sprints_and_the_clone_then_marks_the_day(self):
        db, world, pushes = FakeDb(), self.world(), []
        out = self.run_stage(True, ON, db, world, pushes)
        self.assertEqual((out["created"], out["cloned"], out["failed"]), (8, 1, 0))
        self.assertEqual(len([e for e in world.log if e[0] == "clone"]), 1)
        self.assertTrue(db.snapshots["ok"])
        self.assertIn("1 of 1 boards in order", db.snapshots["line"])
        again = self.run_stage(True, ON, db, world, pushes, now=at(2026, 11, 25, 15))
        self.assertEqual(again, {"enabled": 1, "not_due": 1})  # once per Chicago date

    def test_a_second_pass_on_the_next_day_creates_nothing_new(self):
        db, world, pushes = FakeDb(), self.world(), []
        self.run_stage(True, ON, db, world, pushes)
        before = len(world.log)
        out = self.run_stage(True, ON, db, world, pushes, now=at(2026, 11, 26, 9))
        self.assertEqual((out["created"], out["cloned"], out["renamed"]), (0, 0, 0))
        self.assertEqual(len(world.log), before)

    def test_unverified_live_writers_fail_closed_and_one_alert_per_code_per_day(self):
        db, world, pushes = FakeDb(), self.world(), []
        with patch(
            "lifeos.jira.reconcile_stage.save_summary",
            side_effect=lambda c, n, line, ok: db.snapshots.update({"line": line, "ok": ok}),
        ):
            for _ in range(2):
                with self.assertRaises(JiraError) as error:
                    stage.run(
                        5,
                        True,
                        environ=ON,
                        client=world,
                        now=at(2026, 11, 25, 9),
                        connect=db.connect,
                        sleep=lambda s: None,
                        push=lambda key, title, body, topic: pushes.append((key, title, body)) or True,
                    )
                self.assertIn("JIRA_RECONCILE_WRITER_UNVERIFIED", str(error.exception))
        self.assertEqual(len(pushes), 1)  # the same failure the same day pushes once
        self.assertEqual(pushes[0][0], "jira_reconcile_failed")
        self.assertFalse(db.snapshots["ok"])
        self.assertTrue(db.snapshots["line"].startswith("Jira sprints: DEGRADED"))
        self.assertEqual([e for e in world.log if e[0] in ("create_sprint", "clone")], [])

    def test_the_live_writers_exist_only_behind_the_verified_row(self):
        client = object()
        for env in (
            None,
            {},
            {"JIRA_WRITERS_VERIFIED": "no"},
            {"JIRA_WRITERS_VERIFIED": "true"},
            {"JIRA_WRITERS_VERIFIED": ""},
        ):
            with self.assertRaises(JiraError) as error:
                jw.live_writers(client, env).need("create_sprint")
            self.assertEqual(str(error.exception), "JIRA_RECONCILE_WRITER_UNVERIFIED")
        from tests.jira.test_wiring_matrix import Writers

        self.assertTrue(
            callable(jw.live_writers(Writers.Client(), {"JIRA_WRITERS_VERIFIED": " YES "}).need("create_clone"))
        )


class _Glue(unittest.TestCase):
    def test_the_registered_stage_hands_the_promotion_call_site_to_the_stage(self):
        with patch("lifeos.jira.reconcile_stage.run", return_value={"enabled": 0}) as run:
            entry.STAGES["jira-reconcile-daily"](5, True)
        self.assertIs(run.call_args.kwargs["after"], promotion_call.promotion)
        self.assertEqual(run.call_args.args, (5, True))


class _Counts(unittest.TestCase):
    def test_the_split_starts_at_activation_and_earlier_closures_count_only_in_the_total(self):
        def done(key, when, labels=()):
            made = issue(key, status="Done", category="done", labels=labels)
            made["fields"]["statuscategorychangedate"] = when.isoformat()
            return made

        issues = [
            done("A-1", at(2026, 11, 24, 10), ["auto-closed"]),
            done("A-2", at(2026, 11, 25, 16), ["auto-closed"]),
            done("A-3", at(2026, 11, 25, 17)),
            issue("A-4"),
        ]
        self.assertEqual(
            rc.closure_counts(issues), {"manual": None, "automatic": None, "cancelled": 0, "total": 3, "split": False}
        )
        self.assertEqual(
            rc.closure_counts(issues, at(2026, 11, 25, 14)),
            {"manual": 1, "automatic": 1, "cancelled": 0, "total": 3, "split": True},
        )
        self.assertEqual(rc.since({"MEJ_AUTOMATION_SINCE": "2026-11-25T14:00:00-06:00"}), at(2026, 11, 25, 14))
        for bad in (None, "", "yesterday", "2026-11-25T14:00:00"):
            self.assertIsNone(rc.since({"MEJ_AUTOMATION_SINCE": bad}))

    def test_the_summary_line_is_counts_only_and_shows_the_split_only_when_it_exists(self):
        total = {"ok": 2, "boards": 2, "created": 4, "renamed": 1, "cloned": 3, "closures_total": 6}
        self.assertEqual(
            recurrence.summary(total, True),
            "Jira sprints: 2 of 2 boards in order, 4 sprints added, 1 renamed, 3 recurring cloned · closed this week 6",
        )
        self.assertIn(
            "future sprints JFM 9 (over 8), MEJ 8",
            recurrence.summary({**total, "future_by_board": {"JFM": 9, "MEJ": 8}}, True),
        )
        self.assertIn(
            "(2 automatic, 4 manual)",
            recurrence.summary({**total, "closures_automatic": 2, "closures_manual": 4}, True),
        )


class _Line(unittest.TestCase):
    def test_the_card_line_is_the_summary_or_degraded(self):
        now = at(2026, 11, 25, 9)
        good = {
            "ok": True,
            "line": "Jira sprints: 2 of 2 boards in order",
            "taken_at": (now - timedelta(hours=1)).isoformat(),
        }
        self.assertEqual(card.reconcile_line(good, now), "Jira sprints: 2 of 2 boards in order")
        self.assertTrue(
            card.reconcile_line({**good, "taken_at": (now - timedelta(hours=40)).isoformat()}, now).startswith(
                "Jira sprints: DEGRADED"
            )
        )
        self.assertTrue(card.reconcile_line(None, now).startswith("Jira sprints: DEGRADED"))
        self.assertIn(
            "JIRA_X",
            card.reconcile_line(
                {"ok": False, "line": "Jira sprints: DEGRADED · JIRA_X", "taken_at": now.isoformat()}, now
            ),
        )


class _Promotion(unittest.TestCase):
    BOUNDARY = datetime(2027, 1, 6, 8, 5, tzinfo=TZ)

    class Stable:
        """A window whose first pass was recorded on the previous date."""

        def __init__(self, now):
            self.record = {"first": now - timedelta(days=1, minutes=5), "last": now - timedelta(days=1, minutes=5)}
            self.saved = []

        def load(self, key):
            return self.record

        def save(self, key, first, last):
            self.saved.append(key)

        def reset(self):
            self.record = None

    def call(self, env, now=None, readers=None, window=None):
        alerts, setter_calls = [], []
        when = now or self.BOUNDARY

        class Setter:
            pass

        with patch(
            "lifeos.accountability.official_setter.official_setter", return_value=lambda: setter_calls.append(1)
        ):
            out = promotion_call.promotion(
                env,
                when,
                True,
                lambda subject, details, key=None, once=False: alerts.append((key, once)),
                client=object(),
                stability=window if window is not None else self.Stable(when),
                client_factory=lambda env: object(),
                readers=readers,
            )
        return out, alerts, setter_calls

    def passing(self):
        board = {
            "frozen": ["A-1"],
            "counted": ["A-1"],
            "goals": {"A-1": ["G"]},
            "completions": {"A-1": {"source": "changelog", "date": "2026-12-01"}},
            "history": {"before": 1, "after": 1},
            "recurring": {"manual": 1, "auto": 1, "total": 2},
            "discrepancies": [],
        }
        return lambda: {"quarter": "2027-q1", "boards": {"JFM": board, "MEJ": board}}

    def test_the_kill_switch_off_does_nothing(self):
        out, alerts, setter = self.call({})
        self.assertEqual((out, alerts, setter), ({"status": "not_enabled"}, [], []))

    def test_a_pass_calls_the_setter_exactly_once_and_a_second_run_does_not(self):
        out, alerts, setter = self.call({"V2_PROMOTION": "on"}, readers=self.passing())
        self.assertEqual((out["status"], len(setter), alerts), ("promoted", 1, []))
        out, _, setter = self.call({"V2_PROMOTION": "on", "V2_OFFICIAL": "on"}, readers=self.passing())
        self.assertEqual((out["status"], setter), ("already_official", []))

    def test_before_the_boundary_nothing_happens(self):
        out, alerts, setter = self.call(
            {"V2_PROMOTION": "on"}, now=datetime(2027, 1, 5, 23, 0, tzinfo=TZ), readers=self.passing()
        )
        self.assertEqual((out["status"], alerts, setter), ("not_due", [], []))

    def test_a_first_pass_only_records_the_window_and_sets_nothing(self):
        class Fresh(self.Stable):
            def __init__(self):
                self.record, self.saved = None, []

        window = Fresh()
        out, alerts, setter = self.call({"V2_PROMOTION": "on"}, readers=self.passing(), window=window)
        self.assertEqual((out["status"], alerts, setter, len(window.saved)), ("stabilizing", [], [], 1))

    def test_the_shipped_empty_membership_keeps_legacy_and_sends_one_deduped_alert(self):
        out, alerts, setter = self.call({"V2_PROMOTION": "on"})
        self.assertEqual((out["status"], setter, alerts), ("kept_legacy", [], [("v2_promotion_failed", True)]))


class _Paging(unittest.TestCase):
    """Jira.pages follows startAt, total and isLast for the Agile issue and value endpoints and reports counts."""

    def client(self, total, size=50):
        from lifeos.platform.jira.jira import Jira

        client = Jira("https://example.invalid", "a@b", "t")
        client.seen = []

        def get(path, params=None):
            start = params["startAt"]
            client.seen.append(start)
            upto = min(total, start + min(size, params["maxResults"]))
            return {"issues": [{"key": f"K-{i}"} for i in range(start, upto)], "total": total, "startAt": start}

        client.get = get
        return client

    def test_a_backlog_of_hundreds_is_read_completely_even_when_the_server_caps_the_page(self):
        client = self.client(430, size=30)  # the server returns fewer than we ask
        meta = {}
        got = client.pages("/rest/agile/1.0/board/5/backlog", {}, "issues", meta)
        self.assertEqual(len(got), 430)
        self.assertEqual(meta, {"pages": 15, "items": 430, "total": 430, "complete": True})
        self.assertEqual(client.seen[:3], [0, 30, 60])


if __name__ == "__main__":
    unittest.main()
