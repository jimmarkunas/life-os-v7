"""AC3 (synthetic): the V3 weekly sprint view as native blocks, built to the approved wireframe."""

import unittest
from datetime import date, datetime
from unittest import mock
from zoneinfo import ZoneInfo

from lifeos.accountability import read, region, render, week, weekview
from tests.accountability import fakes as F
from tests.accountability import test_v3_week_view as W
from tests.accountability.treefake import TreeNotion

NOW = datetime(2026, 11, 25, 8, 0, tzinfo=ZoneInfo("America/Chicago"))
TODAY = date(2026, 11, 25)
SITE = "https://example.invalid"


class Wireframe(unittest.TestCase):
    def test_both_boards_render_the_same_structure_as_the_wireframe(self):
        for project in ("JFM", "MEJ"):
            specs = weekview.spec(weekview._fixture(project), TODAY, SITE, project, NOW)
            kinds = [s["type"] for s in specs]
            self.assertEqual(
                kinds,
                [
                    "paragraph",
                    "paragraph",
                    "column_list",
                    "paragraph",
                    "bulleted_list_item",
                    "bulleted_list_item",
                    "bulleted_list_item",
                    "paragraph",
                ],
            )
            self.assertEqual(specs[0]["rich"][0][0], f"{project} W48 2026 · Nov 23 – Nov 29")
            # One completion line: percent, done of committed, one 25-cell bar (6 filled for 1 of 4).
            self.assertEqual("".join(p[0] for p in specs[1]["rich"]), "25% complete · 1 of 4 · " + "█" * 6 + "░" * 19)
            # the bar is a green filled run then a gray empty run, the line says "complete"
            self.assertEqual([(p[0], p[3]) for p in specs[1]["rich"][1:]], [("█" * 6, "green"), ("░" * 19, "gray")])
            columns = specs[2]["children"]
            self.assertEqual([c["type"] for c in columns], ["column", "column"])
            labels = [[t["children"][1]["rich"][0][0] for t in c["children"]] for c in columns]
            self.assertEqual(
                labels,
                [
                    ["Committed scope", "In progress", "To do"],
                    ["Blocked in sprint", "Overdue", "Blocked outside sprint"],
                ],
            )  # exactly six tiles in two inner columns: no Completed tile, no Other tile
            subtitles = [
                [
                    t["children"][1]["rich"][1][0].strip() if len(t["children"][1]["rich"]) > 1 else None
                    for t in c["children"]
                ]
                for c in columns
            ]
            self.assertEqual(
                subtitles,
                [[None, "Active sprint", "Active sprint"], [None, "All unresolved work", "Backlog and future sprint"]],
            )  # gray subtitles removed only from Committed and Blocked in sprint
            numbers = [
                [(t["children"][0]["rich"][0][0], t["children"][0]["rich"][0][3]) for t in c["children"]]
                for c in columns
            ]
            self.assertEqual(
                numbers,
                [
                    [("4", None), ("1", None), ("1", None)],
                    [("1", "red"), ("2", "red"), ("2", "red")],
                ],
            )
            self.assertEqual(specs[4]["rich"][1][0], f"{project}-20")  # Highest deterministic priority is overdue.
            self.assertEqual(
                ["".join(piece[0] for piece in s["rich"]) for s in specs[4:7]],
                [
                    f"Overdue: {project}-20 — Synthetic {project}-20",
                    f"Overdue: {project}-23 — Synthetic {project}-23",
                    f"Blocked in sprint: {project}-3 — Synthetic {project}-3",
                ],
            )
            self.assertEqual(
                [piece[0] for piece in specs[-1]["rich"] if piece[1]],
                ["Active sprint", "Overdue", "Blocked outside sprint"],
            )

    def test_zero_counts_are_not_red_and_empty_sections_say_nothing(self):
        empty = {
            "v3": True,
            "open": [],
            "subtasks": {},
            "blocked": [],
            "overdue": [],
            "done": [],
            "jql": "x",
            "outside_jql": "y",
        }
        specs = weekview.spec(empty, TODAY, SITE, "MEJ", NOW)
        tiles = [t for c in specs[1]["children"] for t in c["children"]]
        self.assertTrue(all(t["children"][0]["rich"][0][3] is None for t in tiles))
        self.assertIn("No evidence-backed priority items.", weekview.plain(specs))

    def test_a_long_list_stays_compact_and_does_not_render_issue_details(self):
        rows = [
            {"key": f"MEJ-{n}", "summary": "s", "status": "To Do", "due": None, "done": False, "labels": []}
            for n in range(1, 16)
        ]
        week_ = {
            "v3": True,
            "open": rows,
            "subtasks": {},
            "blocked": [],
            "overdue": [],
            "done": [],
            "jql": "project = MEJ",
            "outside_jql": "project = MEJ",
        }
        text = weekview.plain(weekview.spec(week_, TODAY, SITE, "MEJ", NOW))
        self.assertNotIn("MEJ-1", " ".join(text))

    def test_the_pure_renderer_is_the_same_for_both_date_variants(self):
        a = weekview.spec(
            weekview._fixture("JFM"),
            date(2026, 12, 31),
            SITE,
            "JFM",
            datetime(2026, 12, 31, 8, tzinfo=ZoneInfo("America/Chicago")),
        )
        self.assertEqual(a[0]["rich"][0][0], "JFM W53 2026 · Dec 28 – Jan 3")  # ISO week 53 and the year end


def page(notion):
    for who in ("jim", "matt"):
        notion.callout(
            f"b-{who}-week", f"This week {who}", "Not updated yet", [F.para(f"body-{who}", "Nothing yet.")], f"pg-{who}"
        )


class Writer(unittest.TestCase):
    def run_stage(self, notion, live, environ=None):
        env = {"JIRA_SITE_URL": SITE, "V3_WEEK_VIEW": "on", **(environ or {})}
        with mock.patch.object(region, "address", lambda _n, key: f"b-{key.split('.')[0]}-week"):
            return week.run(0, live, environ=env, jira=BOARDS, notion=notion, now=NOW)

    def test_a_live_run_replaces_the_legacy_paragraph_with_the_tree_and_reads_it_back(self):
        notion = TreeNotion()
        page(notion)
        self.run_stage(notion, True)
        for who, project in (("jim", "JFM"), ("matt", "MEJ")):
            order = notion.kids[f"b-{who}-week"]
            self.assertEqual(notion.blocks[order[0]]["type"], "heading_3")
            self.assertEqual(order[1], f"b-{who}-week-st")
            self.assertEqual(order[-1], f"s-pg-{who}")  # the Summary for Claude line stays last
            self.assertNotIn(f"body-{who}", order)
            tree = [notion.blocks[k]["type"] for k in order[2:-1]]
            self.assertEqual(tree[:2], ["paragraph", "column_list"])  # completion line, then the tiles
            # the sprint title and the refresh time are one paragraph under the heading, as on the live panel
            self.assertEqual(
                notion.text(f"b-{who}-week-st"), f"{project} W48 2026 · Nov 23 – Nov 29 · Updated 11/25 · 8:00 AM CT"
            )
            self.assertTrue(
                notion.text(f"pg-{who}-p").startswith(
                    f"This week ({'Jim' if who == 'jim' else 'Matt'}) · Last refreshed"
                )
            )

    def test_a_second_run_changes_nothing(self):
        notion = TreeNotion()
        page(notion)
        self.run_stage(notion, True)
        notion.writes.clear()
        self.run_stage(notion, True)
        self.assertEqual(notion.writes, [])

    def test_a_dry_run_writes_nothing(self):
        notion = TreeNotion()
        page(notion)
        counts = self.run_stage(notion, False)
        self.assertEqual(notion.writes, [])
        self.assertEqual(counts["jim"]["changed"], 2)

    def test_the_switch_off_is_the_legacy_stage(self):
        notion = TreeNotion()
        page(notion)
        with mock.patch.object(region, "address", lambda _n, key: f"b-{key.split('.')[0]}-week"):
            week.run(0, True, environ={"JIRA_SITE_URL": SITE}, jira=F.Jira({}), notion=notion, now=NOW)
        self.assertEqual(notion.kids["b-jim-week"][2], "body-jim")
        self.assertTrue(
            notion.text("body-jim").startswith(
                "0 open · 0 overdue · 0 blocked · 0 done this week\nIn progress / To do (0)"
            )
        )

    def test_an_unknown_block_in_the_body_is_refused_and_nothing_is_written(self):
        notion = TreeNotion()
        page(notion)
        notion.blocks["tbl"] = {"id": "tbl", "type": "table", "table": {"table_width": 2}}
        notion.kids["b-jim-week"].insert(3, "tbl")
        with self.assertRaises(region.AccountabilityError) as caught, mock.patch("sys.stderr") as err:
            self.run_stage(notion, True)
        self.assertEqual(str(caught.exception), "ACCOUNTABILITY_SHAPE")
        self.assertEqual([w for w in notion.writes if w.startswith("b-jim")], [])
        # the refusal names the check and the block types (never text or ids), so a failed run says what refused
        said = "".join(c.args[0] for c in err.write.call_args_list)
        self.assertIn("predicate=body_block_type_not_allowed", said)
        self.assertIn("table", said)

    def test_a_write_that_cannot_be_read_back_fails_verify(self):
        notion = TreeNotion()
        page(notion)
        real = TreeNotion._make
        with mock.patch.object(
            TreeNotion,
            "_make",
            lambda self, parent, child: (
                real(self, parent, {**child, child["type"]: {**child[child["type"]], "rich_text": []}})
                if child["type"] == "heading_3"
                else real(self, parent, child)
            ),
        ):
            with mock.patch("lifeos.platform.readback.time.sleep"):
                with self.assertRaises(region.AccountabilityError) as caught:
                    self.run_stage(notion, True)
        self.assertEqual(str(caught.exception), "ACCOUNTABILITY_VERIFY_FAILED")


class Jira(W.Board):
    pass


class Both:
    """One fake Jira answering for either board."""

    def get(self, path, params):
        project = "JFM" if "project = JFM" in params["jql"] else "MEJ"
        return W.fixture(project).get(path, params)


BOARDS = Both()


if __name__ == "__main__":
    unittest.main()
