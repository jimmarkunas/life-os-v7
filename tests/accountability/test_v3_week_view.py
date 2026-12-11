"""AC3: JFM and MEJ share one weekly view (grouped Sub-tasks, blocked and overdue backlog apart), OFF BY DEFAULT."""

import inspect
import unittest
from datetime import date, datetime
from zoneinfo import ZoneInfo

from lifeos.accountability import read, render, weekview
from lifeos.accountability import week as week_caller
from lifeos.jira.snapshot import project_snapshot
from lifeos.platform.jira.jira import JiraError

TODAY = date(2026, 11, 18)  # Wednesday
SITE = "https://example.invalid"


def issue(key, status="To Do", due=None, kind="Task", parent=None):
    fields = {
        "summary": f"Synthetic {key}",
        "status": {
            "name": status,
            "statusCategory": {
                "key": "done" if status == "Done" else "indeterminate" if status == "In Progress" else "new"
            },
        },
        "issuetype": {"name": kind, "subtask": kind == "Sub-task"},
        "duedate": due,
        "resolution": {"name": "Done"} if status == "Done" else None,
        "labels": [],
    }
    if parent:
        fields["parent"] = {"key": parent}
    return {"key": key, "fields": fields}


class Board:
    """A synthetic project: answers each of the view's queries from fixed lists."""

    def __init__(self, project, sprint, outside, done=(), future=(), sprints=None, commitments=None):
        self.project, self.sprint, self.outside, self.done, self.commitments, self.queries = (
            project,
            list(sprint),
            list(outside),
            list(done),
            list(commitments if commitments is not None else sprint),
            [],
        )
        self.future, self.sprints = list(future), dict(sprints or {})

    def get(self, path, params):
        if path.startswith("/rest/agile/1.0/issue/"):
            name = self.sprints.get(path.rsplit("/", 1)[1])
            return {"fields": {"sprint": {"name": name} if name else None}}
        jql = params["jql"]
        self.queries.append(jql)
        if "sprint in futureSprints()" in jql:
            rows = self.future
        elif "sprint in openSprints()" in jql and "statusCategory != Done" not in jql:
            rows = self.commitments
        elif "statusCategory = Done" in jql:
            rows = self.done
        elif "sprint not in openSprints()" in jql:
            rows = self.outside
        elif "sprint in openSprints()" in jql:
            rows = self.sprint
        else:
            raise AssertionError(f"Unexpected Jira query: {jql}")
        return {"issues": rows, "isLast": True}


def fixture(project):
    p = project
    sprint = [
        issue(f"{p}-1", "In Progress", "2026-11-20"),
        issue(f"{p}-2"),
        issue(f"{p}-3", "blocked"),
        issue(f"{p}-11", "To Do", None, "Sub-task", f"{p}-1"),
        issue(f"{p}-12", "In Progress", None, "Sub-task", f"{p}-1"),
        issue(f"{p}-13", "To Do", None, "Sub-task", f"{p}-99"),
    ]  # 99 is not an open sprint commitment
    outside = [
        issue(f"{p}-20", "To Do", "2026-11-10"),
        issue(f"{p}-21", "blocked", "2026-11-05"),
        issue(f"{p}-22", "blocked", None),
        issue(f"{p}-1", "In Progress", "2026-11-20"),
    ]
    committed = [*sprint, issue(f"{p}-4", "Done")]
    return Board(p, sprint, outside, [issue(f"{p}-30", "Done")], commitments=committed)


class WeekView(unittest.TestCase):
    def keys_of(self, rows):
        return [r["key"] for r in rows]

    def test_both_boards_get_the_same_sections_with_subtasks_under_their_parent(self):
        for project in ("JFM", "MEJ"):
            got = read.week(fixture(project), project, TODAY, v3_week_view=True)
            self.assertTrue(got["v3"])
            self.assertEqual(self.keys_of(got["open"]), [f"{project}-1", f"{project}-2", f"{project}-3"])
            self.assertEqual(
                {k: self.keys_of(v) for k, v in got["subtasks"].items()},
                {f"{project}-1": [f"{project}-11", f"{project}-12"]},
            )
            self.assertEqual(got["subtasks_elsewhere"], 1)
            self.assertEqual(self.keys_of(got["blocked"]), [f"{project}-21", f"{project}-22"])
            self.assertEqual(self.keys_of(got["overdue"]), [f"{project}-20"])
            self.assertEqual(self.keys_of(got["done"]), [f"{project}-30"])
            self.assertEqual(
                self.keys_of(got["committed"]), [f"{project}-1", f"{project}-2", f"{project}-3", f"{project}-4"]
            )

    def test_no_key_is_counted_twice(self):
        got = read.week(fixture("MEJ"), "MEJ", TODAY, v3_week_view=True)
        commitments = self.keys_of(got["open"])
        subs = [r["key"] for rows in got["subtasks"].values() for r in rows]
        sections = commitments + self.keys_of(got["blocked"]) + self.keys_of(got["overdue"]) + subs
        self.assertEqual(len(sections), len(set(sections)))
        self.assertNotIn(
            "MEJ-1", self.keys_of(got["blocked"]) + self.keys_of(got["overdue"])
        )  # outside list echoed a commitment: dropped
        for key in subs:
            self.assertNotIn(key, commitments)  # a Sub-task is never a commitment of its own

    def test_an_overdue_item_outside_the_sprint_never_also_counts_as_a_commitment(self):
        got = read.week(fixture("JFM"), "JFM", TODAY, v3_week_view=True)
        self.assertIn("JFM-20", self.keys_of(got["overdue"]))
        self.assertNotIn("JFM-20", self.keys_of(got["open"]))
        self.assertNotIn("JFM-20", self.keys_of(got["committed"]))
        _, lines = render.week_view(got, TODAY, SITE)
        self.assertEqual(sum(line.startswith("Overdue: JFM-20 ") for line in lines), 1)

    def test_rendered_view_groups_subtasks_and_keeps_separate_sections(self):
        got = read.week(fixture("MEJ"), "MEJ", TODAY, v3_week_view=True)
        parts, lines = render.week_view(got, TODAY, SITE)
        self.assertEqual(
            lines[0],
            "Sprint: 1/4 committed complete (25%) · 1 in progress · 1 to do · 1 blocked in sprint · "
            "0 other / unknown states · 2 overdue · 2 blocked outside sprint",  # MEJ-20 and the overdue blocked MEJ-21
        )
        self.assertIn("Overdue: MEJ-20", " ".join(lines))
        self.assertIn("Blocked in sprint: MEJ-3", " ".join(lines))
        self.assertIn("Blocked outside sprint: MEJ-21", " ".join(lines))
        self.assertFalse(any(line.startswith("Sprint commitments (") for line in lines))
        self.assertLessEqual(
            sum(line.startswith(("Overdue:", "Blocked in sprint:", "Blocked outside sprint:")) for line in lines), 3
        )
        self.assertTrue(any(p[0] == "Active sprint" and p[1] for p in parts))
        self.assertTrue(any(p[0] == "Overdue" and p[1] for p in parts))
        self.assertTrue(any(p[0] == "Blocked outside sprint" and p[1] for p in parts))

    def test_empty_boards_say_nothing_and_stay_inside_the_summary_limit(self):
        empty = read.week(Board("JFM", [], []), "JFM", TODAY, v3_week_view=True)
        _, lines = render.week_view(empty, TODAY, SITE)
        self.assertEqual(
            lines[0],
            "Sprint: 0/0 committed complete (unknown) · 0 in progress · 0 to do · 0 blocked in sprint · "
            "0 other / unknown states · 0 overdue · 0 blocked outside sprint",
        )
        big = Board("MEJ", [issue(f"MEJ-{n}", "To Do", "2026-11-01") for n in range(1, 60)], [])
        _, many = render.week_view(read.week(big, "MEJ", TODAY, v3_week_view=True), TODAY, SITE)
        self.assertLessEqual(
            len(
                render.summary(
                    "This week (Matt)", render.stamp(datetime(2026, 11, 18, tzinfo=ZoneInfo("America/Chicago"))), many
                )
            ),
            render.SUMMARY_MAX,
        )
        self.assertLessEqual(len(many), 6)

    def test_an_invalid_or_failed_read_fails_closed_for_both_boards(self):
        for project in ("JFM", "MEJ"):
            for needle in ("sprint in openSprints()", "sprint not in openSprints()", "statusCategory = Done"):

                class Failing(Board):
                    fail_on = needle

                    def get(self, path, params):
                        if self.fail_on in params["jql"]:
                            self.queries.append(params["jql"])
                            raise JiraError("ACCOUNTABILITY_JIRA_HTTP_400")
                        return super().get(path, params)

                board = Failing(project, [], [])
                with self.assertRaises(JiraError):
                    read.week(board, project, TODAY, v3_week_view=True)
                self.assertFalse(
                    any('statusCategory = "In Progress"' in q for q in board.queries)
                )  # never falls back to arbitrary In Progress issues

    def test_the_same_queries_run_on_both_boards_except_the_project(self):
        a, b = fixture("JFM"), fixture("MEJ")
        read.week(a, "JFM", TODAY, v3_week_view=True)
        read.week(b, "MEJ", TODAY, v3_week_view=True)
        self.assertEqual([q.replace("JFM", "P") for q in a.queries], [q.replace("MEJ", "P") for q in b.queries])
        self.assertTrue(all("project =" in q for q in a.queries))

    def test_the_view_never_writes(self):
        board = fixture("MEJ")
        read.week(board, "MEJ", TODAY, v3_week_view=True)
        self.assertFalse(hasattr(board, "post") or hasattr(board, "put"))

    def test_compact_header_has_week_and_dates_without_a_second_refresh_time(self):
        now = datetime(2026, 11, 18, 10, 0, tzinfo=ZoneInfo("America/Chicago"))
        title = weekview.plain(weekview.spec(weekview._fixture("JFM"), TODAY, SITE, "JFM", now))[0]
        self.assertEqual(title, "JFM W47 2026 · Nov 16 – Nov 22")

    def test_a_nonzero_unknown_state_count_is_never_dropped_without_an_unknown_tile(self):
        week = weekview._fixture("JFM")
        week["committed"].append({**week["committed"][0], "key": "JFM-40", "status": "Custom", "category": "unknown"})
        week["open"] = week["committed"]
        text = "\n".join(
            weekview.plain(
                weekview.spec(week, TODAY, SITE, "JFM", datetime(2026, 11, 18, tzinfo=ZoneInfo("America/Chicago")))
            )
        )
        self.assertIn("1 committed items are in states not classified", text)
        self.assertNotIn("Other / unknown states", text)
        self.assertNotIn("Completed", text)

    def test_the_progress_bar_is_25_cells_and_a_zero_denominator_is_empty(self):
        self.assertEqual(weekview.progress_bar(0, 0), "░" * 25)
        self.assertEqual(weekview.progress_bar(4, 4), "█" * 25)
        self.assertEqual(weekview.progress_bar(1, 4), "█" * 6 + "░" * 19)

    def test_the_bar_is_a_green_filled_run_and_a_gray_empty_run_and_the_line_says_complete(self):
        colours = lambda d, c: [(p[0], p[3]) for p in weekview.bar_pieces(d, c)]
        self.assertEqual(colours(3, 25), [("█" * 3, "green"), ("░" * 22, "gray")])
        self.assertEqual(colours(0, 5), [("░" * 25, "gray")])  # nothing done: all gray, no empty green piece
        self.assertEqual(colours(5, 5), [("█" * 25, "green")])  # all done: no empty gray piece
        self.assertEqual(colours(0, 0), [("░" * 25, "gray")])
        week_ = {
            "v3": True,
            "open": [],
            "subtasks": {},
            "blocked": [],
            "overdue": [],
            "done": [],
            "jql": "x",
            "outside_jql": "y",
        }
        line = weekview.spec(
            week_,
            date(2026, 11, 25),
            "https://example.invalid",
            "MEJ",
            datetime(2026, 11, 25, 8, tzinfo=ZoneInfo("America/Chicago")),
        )[1]
        self.assertTrue(
            line["rich"][0][0].startswith("—% complete · 0 of 0 · ") or "complete · 0 of 0 · " in line["rich"][0][0]
        )

    def test_sprint_metrics_include_done_commitments_and_classify_every_state(self):
        def row(key, status, category, due=None):
            return {
                "key": key,
                "summary": key,
                "status": status,
                "category": category,
                "done": category == "done",
                "due": due,
            }

        week = {
            "committed": [
                row("P-1", "Done", "done"),
                row("P-2", "In Progress", "indeterminate", "2026-11-17"),
                row("P-3", "To Do", "new"),
                row("P-4", "Blocked", "new"),
                row("P-5", "Custom", "unknown"),
            ],
            "blocked": [row("P-6", "Blocked", "new")],
            "overdue": [row("P-7", "To Do", "new", "2026-11-10")],
            "overdue_scheduled": [row("P-8", "To Do", "new", "2026-11-12")],
        }
        got = read.metrics(week, TODAY)
        self.assertEqual(
            {
                key: got[key]
                for key in (
                    "committed",
                    "done",
                    "percent",
                    "in_progress",
                    "to_do",
                    "blocked_in_sprint",
                    "other",
                    "overdue",
                    "blocked_outside",
                )
            },
            {
                "committed": 5,
                "done": 1,
                "percent": 20,
                "in_progress": 1,
                "to_do": 1,
                "blocked_in_sprint": 1,
                "other": 1,
                "overdue": 3,
                "blocked_outside": 1,
            },
        )
        self.assertEqual([row["key"] for _, row in got["priorities"]], ["P-7", "P-8", "P-2"])

    def test_an_overdue_blocked_item_outside_the_sprint_counts_as_overdue_like_the_drill_through_link(self):
        def row(key, status, category, due=None):
            return {"key": key, "summary": key, "status": status, "category": category, "done": False, "due": due}

        week = {
            "committed": [
                row("P-1", "Blocked", "new", "2026-11-01")
            ],  # blocked in the sprint and overdue: counted once
            "blocked": [
                row("P-2", "Blocked", "new", "2026-11-02"),  # blocked outside the sprint and overdue: counted
                row("P-3", "Blocked", "new", "2999-01-01"),  # blocked outside, not due yet: not counted
                row("P-4", "Blocked", "new"),  # blocked outside, no due date: not counted
            ],
            "overdue": [row("P-5", "To Do", "new", "2026-11-03")],
            "overdue_scheduled": [],
        }
        got = read.metrics(week, TODAY)
        self.assertEqual((got["overdue"], got["blocked_in_sprint"], got["blocked_outside"]), (3, 1, 3))
        # the three priorities are unchanged: overdue work first, then blocked work
        self.assertEqual([row["key"] for _, row in got["priorities"]], ["P-1", "P-5", "P-2"])

    def test_zero_commitments_have_unknown_percent_and_no_division_error(self):
        got = read.metrics({"committed": [], "blocked": [], "overdue": [], "overdue_scheduled": []}, TODAY)
        self.assertEqual((got["committed"], got["done"], got["percent"]), (0, 0, None))


MAIN_WEEK_QUERIES = [
    'project = {p} AND issuetype != Epic AND statusCategory != Done AND (sprint in openSprints() OR duedate <= "2026-11-22") ORDER BY duedate ASC, key ASC',
    'project = {p} AND issuetype != Epic AND statusCategory = Done AND statusCategoryChangedDate >= "2026-11-16" ORDER BY key ASC',
]
MAIN_SNAPSHOT_QUERIES = [
    "sprint = 178 AND issuetype != Epic AND statusCategory != Done ORDER BY Rank ASC",
    'project = {p} AND issuetype != Epic AND statusCategory != Done AND duedate < "2026-11-18" ORDER BY Rank ASC',
    "project = {p} AND issuetype != Epic AND status = blocked ORDER BY Rank ASC",
    "project = {p} AND sprint is EMPTY AND issuetype != Epic AND statusCategory != Done ORDER BY Rank ASC",
    "issuetype != Epic AND sprint = 178 AND statusCategory = Done ORDER BY Rank ASC",
]


class SnapshotBoard:
    def __init__(self, project):
        self.project, self.queries = project, []

    def board(self, board_id):
        return {"type": "scrum", "name": "Synthetic Board"}

    def sprints(self, board_id, state):
        return (
            [
                {
                    "id": 178,
                    "name": f"{self.project} Sprint 12",
                    "state": "active",
                    "startDate": "2026-11-16T00:00:00-06:00",
                    "endDate": "2026-11-22T23:30:00-06:00",
                }
            ]
            if state == "active"
            else []
        )

    def board_issues(self, board_id, jql, fields):
        self.queries.append(jql)
        return []


class OffByDefault(unittest.TestCase):
    def test_default_week_is_mains_for_both_boards_with_the_new_argument_unset_or_false(self):
        for project in ("JFM", "MEJ"):
            for kwargs in ({}, {"v3_week_view": False}):

                class Main:
                    queries = []
                    rows = [issue(f"{project}-1")]

                    def get(self, path, params):
                        Main.queries.append(params["jql"])
                        return {"issues": [] if "statusCategory = Done" in params["jql"] else self.rows, "isLast": True}

                Main.queries = []
                got = read.week(Main(), project, TODAY, **kwargs)
                self.assertEqual(Main.queries, [q.format(p=project) for q in MAIN_WEEK_QUERIES])
                self.assertEqual(set(got), {"open", "done", "jql"})

    def test_default_snapshot_is_mains_for_both_boards_and_the_view_only_drops_subtasks(self):
        now = datetime(2026, 11, 18, tzinfo=ZoneInfo("America/Chicago"))
        for project in ("JFM", "MEJ"):
            off = SnapshotBoard(project)
            project_snapshot(off, project, 38, True, now, keys=[project])
            self.assertEqual(sorted(off.queries), sorted(q.format(p=project) for q in MAIN_SNAPSHOT_QUERIES))
            on = SnapshotBoard(project)
            project_snapshot(on, project, 38, True, now, keys=[project], v3_week_view=True)
            self.assertTrue(on.queries)
            self.assertTrue(all("issuetype != Sub-task" in q for q in on.queries))

    def test_only_the_gated_week_builder_and_never_the_scheduled_snapshot_passes_the_argument(self):
        from lifeos.jira import snapshot

        self.assertEqual(
            inspect.getsource(week_caller).count("v3_week_view=True"), 1
        )  # only the V3_WEEK_VIEW-gated builder passes it
        self.assertIn('switches.on("V3_WEEK_VIEW"', inspect.getsource(week_caller))
        self.assertNotIn("v3_week_view", inspect.getsource(snapshot.run))

    def test_the_default_view_text_is_unchanged_by_the_new_branch(self):
        got = {
            "open": [{"key": "JFM-1", "summary": "S", "status": "blocked", "due": "2026-11-10", "done": False}],
            "done": [],
            "jql": "project = JFM",
        }
        _, lines = render.week_view(got, TODAY, SITE)
        self.assertEqual(lines[0], "1 open · 1 overdue · 1 blocked · 0 done this week")


if __name__ == "__main__":
    unittest.main()
