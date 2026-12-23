"""Megibow on Jim & Matt V3 — fixtures for Jim's and Matt's callouts (ticket step 9)."""

import unittest
from datetime import date, datetime, timedelta, timezone

from tests.fakes.gmail import FakeGmail as SharedGmail

from lifeos.megibow import classify as C, project as P, render as R, review, v3, warnings as W, weekly
from lifeos.megibow.windows import CHI, visible_weeks
from lifeos.platform.notion.notion_adapter import NotionError
from lifeos.sources.cards import megibow as stage

NOW = datetime(2026, 11, 13, 14, 0, tzinfo=CHI)  # Friday
WEEKS = visible_weeks(NOW.date())


def CELL(t):
    return [{"type": "text", "plain_text": t, "text": {"content": t}}]


DASHES = [["Activity", "Sep 21", "Sep 28", "Oct 5", "Oct 12", "Oct 19", "Oct 26", "Nov 2", "Nov 9", "Cumulative"]] + [
    [label] + ["–"] * 9
    for label in ("Outreach", "Scheduled", "Networking calls", "Recruiter calls", "Company calls", "Total")
]


MATT_ID, GONE_ID = "00000000-0000-0000-0000-000000000103", "00000000-0000-0000-0000-000000000104"
JIM_ID, ELSEWHERE_ID = "00000000-0000-0000-0000-000000000102", "00000000-0000-0000-0000-000000000105"
JIM_DB_ID, MATT_DB_ID = "00000000-0000-0000-0000-000000000111", "00000000-0000-0000-0000-000000000112"


def para(i, text):
    return {"id": i, "type": "paragraph", "paragraph": {"rich_text": CELL(text)}}


class Page:
    """One V3 page: Jim's and Matt's callouts, their summary pages, the register and Matt's database."""

    def __init__(self, matt_rows=None, matt_down=False, register_block=MATT_ID, jim_block="jim", matt_native=False):
        self.blocks = {}
        self.kids = {}
        for who, note in (
            ("jim", None),
            ("matt", "A dash means the week is not entered yet. It is never counted as zero."),
        ):
            kids = [f"{who}-h", f"{who}-stamp", f"{who}-tbl"] + ([f"{who}-note"] if note else []) + [f"{who}-sum"]
            self.blocks[who] = {
                "id": who,
                "type": "callout",
                "parent": {"type": "page_id", "page_id": "v3page"},
                "callout": {"rich_text": []},
            }
            self.blocks[f"{who}-h"] = {
                "id": f"{who}-h",
                "type": "heading_3",
                "heading_3": {"rich_text": CELL(f"Megibow ({who.title()})")},
            }
            self.blocks[f"{who}-stamp"] = para(f"{who}-stamp", "Not updated yet")
            self.blocks[f"{who}-tbl"] = {"id": f"{who}-tbl", "type": "table", "table": {"table_width": 10}}
            if note:
                self.blocks[f"{who}-note"] = para(f"{who}-note", note)
            self.blocks[f"{who}-sum"] = {
                "id": f"{who}-sum",
                "type": "paragraph",
                "paragraph": {
                    "rich_text": CELL("Summary for Claude: ")
                    + [
                        {
                            "type": "mention",
                            "plain_text": "V3 summary",
                            "mention": {"type": "page", "page": {"id": f"{who}-page"}},
                        }
                    ]
                },
            }
            self.kids[who] = kids
            self.kids[f"{who}-tbl"] = []
            for r, row in enumerate(DASHES):
                rid = f"{who}-r{r}"
                self.blocks[rid] = {"id": rid, "type": "table_row", "table_row": {"cells": [CELL(c) for c in row]}}
                self.kids[f"{who}-tbl"].append(rid)
            self.blocks[f"{who}-page-p"] = para(f"{who}-page-p", "Machine page.")
            self.kids[f"{who}-page"] = [f"{who}-page-p"]
        self.blocks["reg-code"] = {
            "id": "reg-code",
            "type": "code",
            "code": {
                "rich_text": CELL(
                    f"R2  jim.megibow     {jim_block}\nR3  matt.megibow    {register_block}\n"
                    f"R4L jim.week {JIM_DB_ID}\nR4L matt.week {MATT_DB_ID}\n"
                    f"R5  jim.megibow.source {JIM_DB_ID}\nR5  matt.megibow.source {MATT_DB_ID}"
                )
            },
        }
        self.kids["register"] = ["reg-code"]
        self.blocks["elsewhere"] = {
            "id": "elsewhere",
            "type": "callout",
            "parent": {"type": "page_id", "page_id": "otherpage"},
            "callout": {"rich_text": []},
        }
        self.matt_rows, self.matt_down, self.matt_native = matt_rows or [], matt_down, matt_native
        self.jim_rows = []
        self.writes, self.inserted = [], 0

    def snapshot(self):
        return {k: repr(v) for k, v in self.blocks.items()}, {k: list(v) for k, v in self.kids.items()}

    def text(self, block_id):
        return "".join(
            p.get("plain_text") or p["text"]["content"]
            for p in self.blocks[block_id][self.blocks[block_id]["type"]]["rich_text"]
        )

    def cells(self, who):
        return [
            [c[0]["text"]["content"] for c in self.blocks[r]["table_row"]["cells"]] for r in self.kids[f"{who}-tbl"]
        ]

    def call(self, method, path, body=None):
        path = (
            path.replace(MATT_ID, "matt")
            .replace(JIM_ID, "jim")
            .replace(ELSEWHERE_ID, "elsewhere")
            .replace(JIM_DB_ID, "jimdb")
            .replace(MATT_DB_ID, "mattdb")
        )
        if method == "POST" and path == "/search":
            kind = body["filter"]["value"]
            if kind == "page":
                return {
                    "results": [
                        {
                            "id": "register",
                            "properties": {"Name": {"type": "title", "title": [{"plain_text": v3.REGISTER_TITLE}]}},
                        },
                        {
                            "id": "other",
                            "properties": {
                                "Name": {"type": "title", "title": [{"plain_text": v3.REGISTER_TITLE + " (old)"}]}
                            },
                        },
                    ],
                    "has_more": False,
                }
            return {
                "results": [
                    {"id": "jimdb", "title": [{"plain_text": weekly.JIM_SOURCE_TITLE}]},
                    {"id": "mattdb", "title": [{"plain_text": v3.MATT_SOURCE_TITLE}]},
                ],
                "has_more": False,
            }
        if method == "GET" and path == "/data_sources/jimdb":
            fields = {**weekly.LEGACY_FIELDS, "Week": "title"}
            return {
                "title": [{"plain_text": weekly.JIM_SOURCE_TITLE}],
                "properties": {n: {"type": t} for n, t in fields.items()},
            }
        if method == "GET" and path == "/data_sources/mattdb":
            if self.matt_down:
                raise NotionError("NOTION_HTTP_404")
            props = {
                "Week Start": {"type": "date"},
                "Week": {"type": "title"},
                **{a: {"type": "number"} for a in C.ACTIVITIES},
            }
            if self.matt_native:
                props["Source"] = {"type": "select"}
                props[v3.VISIBLE_FIELD] = {"type": "checkbox"}
                props["Total"] = {"type": "formula", "formula": {"expression": v3.MATT_TOTAL_FORMULA}}
            return {"title": [{"plain_text": v3.MATT_SOURCE_TITLE}], "properties": props}
        if method == "GET" and path.startswith("/data_sources/"):
            return {
                "parent": {"type": "database_id", "database_id": "review-db"},
                "properties": {n: {"type": t} for n, t in review.SCHEMA.items()},
            }
        if method == "GET" and path.startswith("/pages/"):
            name = v3.V3_PAGE_TITLE if path.endswith("v3page") else "Some other page"
            return {
                "id": path.split("/")[2],
                "properties": {"title": {"type": "title", "title": [{"plain_text": name}]}},
            }
        if method == "GET" and "/children" in path:
            parent = path.split("/")[2]
            if parent not in self.kids:
                raise NotionError("NOTION_HTTP_404")
            return {"results": [self.blocks[k] for k in self.kids[parent]], "has_more": False}
        if method == "GET" and path.startswith("/blocks/"):
            bid = path.split("/")[2]
            if bid not in self.blocks:
                raise NotionError("NOTION_HTTP_404")
            return self.blocks[bid]
        raise AssertionError((method, path))

    def call_once(self, method, path, body=None):
        if method == "POST" and path == "/pages":
            target = self.jim_rows if body["parent"].get("data_source_id") in ("jimdb", JIM_DB_ID) else self.matt_rows
            label = "jim" if target is self.jim_rows else "matt"
            source = body["properties"].get("Source", {}).get("select", {}).get("name")
            ident = f"{label}-summary" if source == "Summary" else f"{label}-new-{len(target)}"
            target.append({"id": ident, "last_edited_time": "2026-11-20T00:00:00Z", "properties": body["properties"]})
            return {}
        path = path.replace(MATT_ID, "matt").replace(JIM_ID, "jim").replace(ELSEWHERE_ID, "elsewhere")
        bid = path.split("/")[2]
        if path.endswith("/children"):
            assert bid in ("jim", "matt"), path  # a new paragraph only ever goes inside a callout
            new = f"{bid}-notes"
            self.blocks[new] = {
                "id": new,
                "type": "paragraph",
                "paragraph": {
                    "rich_text": [
                        dict(p, plain_text=p["text"]["content"]) for p in body["children"][0]["paragraph"]["rich_text"]
                    ]
                },
            }
            self.kids[bid].insert(self.kids[bid].index(body["after"]) + 1, new)
            self.inserted += 1
        else:
            assert bid in self.blocks and not bid.startswith(
                ("jim-h", "matt-h", "jim-sum", "matt-sum", "matt-note", "reg")
            ), path
            kind = self.blocks[bid]["type"]
            if kind == "table_row":
                self.blocks[bid]["table_row"]["cells"] = [
                    [dict(c[0], plain_text=c[0]["text"]["content"])] for c in body["table_row"]["cells"]
                ]
            else:
                self.blocks[bid][kind]["rich_text"] = [
                    dict(p, plain_text=p["text"]["content"]) for p in body[kind]["rich_text"]
                ]
        self.writes.append(bid)
        return {}

    def query_data_source(self, source_id, body):
        if source_id in ("jimdb", JIM_DB_ID):
            return {"results": self.jim_rows, "has_more": False}
        if source_id in ("mattdb", MATT_DB_ID):
            return {"results": self.matt_rows, "has_more": False}
        return {"results": [], "has_more": False}

    def update_page_properties(self, page_id, props):
        for rows in (self.jim_rows, self.matt_rows):
            if any(r["id"] == page_id for r in rows):
                next(r for r in rows if r["id"] == page_id)["properties"].update(props)
                return {}
        raise AssertionError("no review rows in these fixtures")


def row(
    monday, outreach, scheduled=0, net=0, rec=0, comp=0, edited="2026-11-01T00:00:00Z", source="Sheet", visible=False
):
    nums = dict(zip(C.ACTIVITIES, (outreach, scheduled, net, rec, comp), strict=True))
    return {
        "id": f"p{monday}",
        "last_edited_time": edited,
        "properties": {
            "Week": {"title": [{"plain_text": f"Week of {monday.isoformat()}"}]},
            "Week Start": {"date": {"start": monday.isoformat()}},
            "Source": {"select": {"name": source}},
            v3.VISIBLE_FIELD: {"checkbox": visible},
            **{a: {"number": n} for a, n in nums.items()},
        },
    }


def matt(page, live=True, now=NOW):
    return stage._matt(page, now, live)


class ManualParity(unittest.TestCase):
    def test_both_native_scorecards_roll_over_without_automated_sources(self):
        class ManualPage(Page):
            def call(self, method, path, body=None):
                if method == "GET" and path in (f"/data_sources/{JIM_DB_ID}", "/data_sources/jimdb"):
                    meta = super().call("GET", "/data_sources/mattdb")
                    return {**meta, "title": [{"plain_text": weekly.JIM_SOURCE_TITLE}]}
                return super().call(method, path, body)

        previous = row(WEEKS[-2], 4, 2)
        historical = row(WEEKS[0], 3, 1)
        manual_matt = row(WEEKS[-2], 5, 1)
        manual_matt["id"] = "matt-manual"
        page = ManualPage([manual_matt], jim_block=JIM_ID, matt_native=True)
        page.jim_rows = [historical, previous]
        page.kids["jim"] = ["jim-h", "jim-stamp", "jim-sum"]
        page.kids["matt"] = ["matt-h", "matt-stamp", "matt-sum"]
        from unittest.mock import patch

        with patch.object(stage, "_jim", side_effect=AssertionError("automated path must stay inactive")):
            first = stage.run_manual(0, True, notion=page, now=NOW)
            self.assertEqual(first["failed"], 0)
            self.assertEqual(first["jim"]["status"], "OK")
            self.assertEqual(first["matt"]["status"], "OK")
            jim, _ = v3.matt_rows(page, JIM_DB_ID, native=True)
            self.assertIsNone(jim[WEEKS[-1]])
            self.assertEqual(jim.summary["counts"][C.OUTREACH], 7)
            self.assertEqual(jim.summary["counts"][C.SCHEDULED], 3)
            current_id = jim.meta[WEEKS[-1]]["id"]
            page.update_page_properties(current_id, {C.OUTREACH: {"number": 2}})
            second = stage.run_manual(0, True, notion=page, now=NOW)
            self.assertEqual(second["jim"]["placeholders"], 0)
            self.assertEqual(second["matt"]["placeholders"], 0)
            after, _ = v3.matt_rows(page, JIM_DB_ID, native=True)
            self.assertEqual(after[WEEKS[-1]][C.OUTREACH], 2)
            self.assertEqual(after.summary["counts"][C.OUTREACH], 9)
            self.assertEqual(previous["properties"][C.OUTREACH]["number"], 4)
            self.assertEqual(manual_matt["properties"][C.OUTREACH]["number"], 5)
            monday_now = NOW + timedelta(days=3)
            stage.run_manual(0, True, notion=page, now=monday_now)
            rolled, _ = v3.matt_rows(page, JIM_DB_ID, native=True)
            next_week = visible_weeks(monday_now.date())[-1]
            self.assertIsNone(rolled[next_week])
            self.assertEqual(rolled[WEEKS[-1]][C.OUTREACH], 2)


class NativeLayout(unittest.TestCase):
    def test_native_database_targets_are_resolved_only_from_the_stable_register(self):
        page = Page()
        self.assertEqual(v3.registered_source(page, "jim.megibow.source", weekly.JIM_SOURCE_TITLE), JIM_DB_ID)
        self.assertEqual(v3.registered_source(page, "matt.megibow.source", v3.MATT_SOURCE_TITLE), MATT_DB_ID)
        with self.assertRaises(v3.V3Error):
            v3.registered_source(page, "jim.megibow.source", v3.MATT_SOURCE_TITLE)
        # the callout key `jim.megibow` is a different row: it never resolves as a data-source key
        with self.assertRaises(v3.V3Error):
            v3.registered_source(page, "jim.megibow", weekly.JIM_SOURCE_TITLE)

    def test_native_callout_is_accepted_and_its_linked_view_is_never_patched(self):
        page = Page()
        page.kids["jim"] = ["jim-h", "jim-stamp", "jim-sum"]
        page.blocks["jim-view"] = {
            "id": "jim-view",
            "type": "child_database",
            "child_database": {"title": "Jim — MegIBOW weekly"},
        }
        page.kids["v3page"] = ["jim-view"]
        found = v3.locate(page, "jim")
        self.assertEqual(found["mode"], "native")
        out = v3.write(page, "jim", "Last refreshed 11/13 · 2:00 PM CT", None, [("note", None)], True)
        self.assertEqual((out["rows_written"], out["stamp_written"], out["notes_written"]), (0, True, True))
        self.assertEqual(page.blocks["jim-view"]["type"], "child_database")
        self.assertNotIn("jim-view", page.writes)


class Matt(unittest.TestCase):
    def test_native_placeholders_are_blank_and_existing_human_rows_are_untouched(self):
        human = row(WEEKS[-1], 0, 1)
        page = Page([human], matt_native=True)
        entered, _ = v3.matt_rows(page, "mattdb", native=True)
        created = v3.ensure_matt_visible_rows(page, "mattdb", entered, WEEKS[-6:], True)
        self.assertEqual(created, 5)
        self.assertEqual(human["properties"][C.OUTREACH]["number"], 0)
        new_rows = [r for r in page.matt_rows if r["id"].startswith("matt-new-")]
        self.assertEqual(len(new_rows), 5)
        self.assertTrue(all(r["properties"][a]["number"] is None for r in new_rows for a in C.ACTIVITIES))

    def test_native_placeholder_readback_detects_concurrent_human_input(self):
        class ConcurrentPage(Page):
            def call_once(self, method, path, body=None):
                if method == "POST" and path == "/pages":
                    self.matt_rows[0]["properties"][C.OUTREACH]["number"] = 9
                return super().call_once(method, path, body)

        human = row(WEEKS[-1], 3, 1)
        page = ConcurrentPage([human], matt_native=True)
        entered, _ = v3.matt_rows(page, "mattdb", native=True)
        with self.assertRaisesRegex(v3.V3Error, "MEGIBOW_V3_MATT_CONCURRENT_EDIT"):
            v3.ensure_matt_visible_rows(page, "mattdb", entered, WEEKS[-6:], True)
        self.assertEqual(human["properties"][C.OUTREACH]["number"], 9)

    def test_native_lifetime_summary_is_persisted_without_editing_human_week_rows(self):
        human = row(WEEKS[1], 3, 1)
        page = Page([human], matt_native=True)
        entered, _ = v3.matt_rows(page, "mattdb", native=True)
        lifetime = {a: i for i, a in enumerate(C.ACTIVITIES, start=1)}
        v3.sync_matt_summary(page, "mattdb", entered, lifetime, True)
        self.assertEqual(human["properties"][C.OUTREACH]["number"], 3)
        self.assertEqual(page.matt_rows[-1]["properties"]["Source"]["select"]["name"], "Summary")
        self.assertEqual(page.matt_rows[-1]["properties"][C.OUTREACH]["number"], 1)
        self.assertNotIn("Week Start", page.matt_rows[-1]["properties"])

    def test_native_matt_reader_fails_closed_on_malformed_date(self):
        bad = row(WEEKS[1], 3)
        bad["properties"]["Week Start"]["date"]["start"] = "not-a-date"
        with self.assertRaisesRegex(v3.V3Error, "MEGIBOW_V3_MATT_ROW_INVALID"):
            v3.matt_rows(Page([bad], matt_native=True), "mattdb", native=True)

    def test_native_matt_reader_fails_closed_on_negative_and_fractional_counts(self):
        for invalid in (-1, 1.5):
            with self.subTest(invalid=invalid):
                bad = row(WEEKS[1], invalid)
                with self.assertRaisesRegex(v3.V3Error, "MEGIBOW_V3_MATT_ROW_INVALID"):
                    v3.matt_rows(Page([bad], matt_native=True), "mattdb", native=True)

    def test_native_matt_reader_fails_closed_on_incomplete_properties(self):
        bad = row(WEEKS[1], 3)
        del bad["properties"][C.SCHEDULED]
        with self.assertRaisesRegex(v3.V3Error, "MEGIBOW_V3_MATT_ROW_INVALID"):
            v3.matt_rows(Page([bad], matt_native=True), "mattdb", native=True)

    def test_native_matt_reader_keeps_valid_blank_zero_and_summary_rows_distinct(self):
        blank = row(WEEKS[1], None, None, None, None, None)
        zero = row(WEEKS[2], 0)
        summary = {
            "id": "summary",
            "last_edited_time": "2026-11-20T00:00:00Z",
            "properties": {
                "Week": {"title": [{"plain_text": "All time"}]},
                "Source": {"select": {"name": "Summary"}},
                v3.VISIBLE_FIELD: {"checkbox": True},
                **{a: {"number": None} for a in C.ACTIVITIES},
            },
        }
        rows, _ = v3.matt_rows(Page([blank, zero, summary], matt_native=True), "mattdb", native=True)
        self.assertIsNone(rows[WEEKS[1]])
        self.assertEqual(rows[WEEKS[2]][C.OUTREACH], 0)
        self.assertEqual(rows.summary_count, 1)

    def test_a_manual_row_with_an_empty_source_is_accepted(self):
        manual = row(WEEKS[1], 3, 1, source=None)
        manual["properties"]["Source"] = {"select": None}
        rows, ignored = v3.matt_rows(Page([manual], matt_native=True), "mattdb", native=True)
        self.assertEqual((rows[WEEKS[1]][C.OUTREACH], ignored), (3, 0))

    def test_visibility_is_the_six_chicago_monday_weeks_plus_the_summary_and_nothing_else(self):
        old = [row(w, 2, visible=True) for w in WEEKS[:2]]  # expired weeks still ticked
        current = [row(w, 1, visible=False) for w in WEEKS[2:]]
        summary = {
            "id": "summary",
            "last_edited_time": "2026-11-20T00:00:00Z",
            "properties": {
                "Week": {"title": [{"plain_text": "All time"}]},
                "Source": {"select": {"name": "Summary"}},
                v3.VISIBLE_FIELD: {"checkbox": False},
                **{a: {"number": 1} for a in C.ACTIVITIES},
            },
        }
        page = Page([*old, *current, summary], matt_native=True)
        self.assertEqual(
            v3.sync_matt_visibility(page, "mattdb", WEEKS[-6:], True), 9
        )  # 2 cleared, 6 ticked, summary ticked
        flags = {r["id"]: r["properties"][v3.VISIBLE_FIELD]["checkbox"] for r in page.matt_rows}
        self.assertEqual(
            [flags[f"p{w}"] for w in WEEKS], [False, False, True, True, True, True, True, True]
        )  # nothing deleted: all eight weeks plus the summary are still there
        self.assertTrue(flags["summary"])
        self.assertEqual(len(page.matt_rows), 9)
        self.assertEqual(v3.sync_matt_visibility(page, "mattdb", WEEKS[-6:], True), 0)  # a repeat writes nothing
        self.assertEqual([r["properties"][C.OUTREACH]["number"] for r in page.matt_rows][:3], [2, 2, 1])

    def test_visibility_rolls_on_the_chicago_monday_not_on_utc_midnight(self):
        sunday_night = datetime(2026, 11, 15, 23, 30, tzinfo=CHI)  # Monday Nov 16 in UTC
        monday_morning = datetime(2026, 11, 16, 0, 5, tzinfo=CHI)
        before = visible_weeks(sunday_night.date())[-6:]
        after = visible_weeks(monday_morning.date())[-6:]
        self.assertEqual(before[-1], date(2026, 11, 9))
        self.assertEqual(after[-1], date(2026, 11, 16))
        self.assertNotIn(date(2026, 10, 5), after)
        self.assertIn(date(2026, 10, 5), before)

    def test_a_concurrent_manual_edit_during_a_visibility_write_fails_closed(self):
        class Racing(Page):
            def update_page_properties(self, page_id, props):
                self.matt_rows[-1]["properties"][C.OUTREACH]["number"] = 9
                return super().update_page_properties(page_id, props)

        page = Racing([row(w, 1) for w in WEEKS], matt_native=True)
        with self.assertRaisesRegex(v3.V3Error, "MEGIBOW_V3_MATT_CONCURRENT_EDIT"):
            v3.sync_matt_visibility(page, "mattdb", WEEKS[-6:], True)

    def test_the_hourly_native_stage_uses_the_distinct_source_key_and_leaves_the_exact_six_weeks_visible(self):
        manual = row(WEEKS[-1], 3, 1, source=None)  # Matt's own hand-typed row: empty Source
        manual["properties"]["Source"] = {"select": None}
        expired = row(WEEKS[0], 2, visible=True)
        page = Page([manual, expired], matt_native=True)
        page.kids["matt"] = ["matt-h", "matt-stamp", "matt-sum"]
        out = stage._matt(page, NOW, True)
        self.assertEqual((out["status"], out["code"]), ("OK", ""))
        self.assertEqual(
            out["visibility_changed"], 2
        )  # new rows are born visible; his row ticks, the expired week clears
        flags = {
            r["properties"]["Week Start"]["date"]["start"]: r["properties"][v3.VISIBLE_FIELD]["checkbox"]
            for r in page.matt_rows
            if "Week Start" in r["properties"]
        }
        self.assertEqual({d for d, v in flags.items() if v}, {w.isoformat() for w in WEEKS[-6:]})
        self.assertFalse(flags[WEEKS[0].isoformat()])
        self.assertEqual(manual["properties"][C.OUTREACH]["number"], 3)  # his count is untouched
        self.assertEqual(
            sum(
                r["properties"]["Source"]["select"]["name"] == "Summary"
                for r in page.matt_rows
                if r["properties"]["Source"]["select"]
            ),
            1,
        )
        again = stage._matt(page, NOW, True)
        self.assertEqual(again["visibility_changed"], 0)  # a repeated hourly run writes nothing more

    def test_the_native_stage_stops_when_the_distinct_source_key_is_missing(self):
        page = Page([row(WEEKS[-1], 3)], matt_native=True)
        page.kids["matt"] = ["matt-h", "matt-stamp", "matt-note", "matt-sum"]
        page.blocks["reg-code"]["code"]["rich_text"] = CELL(
            f"R3  matt.megibow    {MATT_ID}\nR4L matt.week {MATT_DB_ID}"
        )
        out = stage._matt(page, NOW, True)
        self.assertEqual(out["status"], "DEGRADED")
        self.assertEqual(out["code"], "MEGIBOW_V3_TARGET_NOT_FOUND")

    def test_dry_run_reports_but_writes_no_visibility(self):
        page = Page([row(w, 1) for w in WEEKS], matt_native=True)
        self.assertEqual(v3.sync_matt_visibility(page, "mattdb", WEEKS[-6:], False), 6)
        self.assertFalse(any(r["properties"][v3.VISIBLE_FIELD]["checkbox"] for r in page.matt_rows))

    def test_native_matt_malformed_summary_row_fails_closed(self):
        summary = {
            "id": "summary",
            "last_edited_time": "2026-11-20T00:00:00Z",
            "properties": {"Source": {"select": {"name": "Summary"}}},
        }
        with self.assertRaisesRegex(v3.V3Error, "MEGIBOW_V3_MATT_ROW_INVALID"):
            v3.matt_rows(Page([summary], matt_native=True), "mattdb", native=True)

    def test_native_matt_malformed_row_degrades_without_replacing_last_display(self):
        bad = row(WEEKS[1], -1)
        page = Page([bad], matt_native=True)
        page.kids["matt"] = ["matt-h", "matt-stamp", "matt-note", "matt-sum"]
        out = stage._matt(page, NOW, True)
        self.assertEqual(out["code"], "MEGIBOW_V3_MATT_ROW_INVALID")
        self.assertTrue(page.text("matt-stamp").startswith("DEGRADED at"))

    def test_all_eight_weeks_are_shown_with_cumulative_and_warnings_evaluated(self):
        page = Page([row(w, 5, 1, 1, 1, 1) for w in WEEKS[:-1]] + [row(WEEKS[-1], 0, 0, 0, 0, 0)])
        out = matt(page)
        self.assertEqual((out["status"], out["entered"]), ("OK", 8))
        t = page.cells("matt")
        self.assertEqual(t[1], ["Outreach"] + ["5"] * 7 + ["0", "35"])
        self.assertEqual(t[6], ["Total"] + ["9"] * 7 + ["0", "63"])
        notes = page.text("matt-notes")
        self.assertIn(W.NO_MEETINGS, notes)  # Friday, the week is entered with Scheduled 0
        self.assertIn(W.OUTREACH_DROP, notes)
        self.assertIn(W.CONVERSATION_DROP, notes)
        self.assertTrue(page.text("matt-stamp").startswith("Last refreshed 11/13 · 2:00 PM CT"))
        self.assertEqual(page.kids["matt"][-2:], ["matt-notes", "matt-sum"])
        self.assertEqual(page.kids["matt"][3], "matt-note")

    def test_some_weeks_show_dashes_never_zero_and_cumulative_adds_entered_weeks_only(self):
        page = Page([row(WEEKS[1], 3, 1, 0, 2, 0), row(WEEKS[4], 4, 0, 1, 0, 1)])
        out = matt(page)
        t = page.cells("matt")
        self.assertEqual(t[1], ["Outreach", "–", "3", "–", "–", "4", "–", "–", "–", "7"])
        self.assertEqual(t[6], ["Total", "–", "6", "–", "–", "6", "–", "–", "–", "12"])
        self.assertEqual((out["entered"], out["warnings"]), (2, 0))

    def test_no_entries_keeps_every_cell_a_dash(self):
        page = Page([])
        out = matt(page)
        self.assertEqual(page.cells("matt"), DASHES)
        self.assertEqual(out["status"], "OK")
        self.assertIn("Warnings start once 4 weeks are entered (0 so far)", page.text("matt-notes"))

    def test_fewer_than_four_entered_weeks_shows_no_warning(self):
        page = Page([row(WEEKS[-3], 9, 2, 3, 0, 0), row(WEEKS[-2], 9, 2, 3, 0, 0), row(WEEKS[-1], 0, 0, 0, 0, 0)])
        out = matt(page)
        self.assertEqual(out["warnings"], 0)
        self.assertNotIn("⚠", page.text("matt-notes"))

    def test_an_unentered_current_week_fires_no_warning(self):
        page = Page([row(w, 5, 1, 1, 1, 0) for w in WEEKS[:-1]])
        out = matt(page)
        self.assertEqual(out["warnings"], 0)
        self.assertEqual(page.cells("matt")[1][8], "–")

    def test_unreadable_database_is_degraded_and_keeps_the_last_accepted_rows(self):
        page = Page([row(WEEKS[1], 3)])
        matt(page)
        before = page.cells("matt")
        page.matt_down = True
        out = matt(page, now=NOW + timedelta(hours=1))
        self.assertEqual(out["status"], "DEGRADED")
        self.assertEqual(page.cells("matt"), before)
        self.assertTrue(page.text("matt-stamp").startswith("DEGRADED at 11/13 · 3:00 PM CT"))

    def test_missing_target_block_writes_nothing(self):
        page = Page([row(WEEKS[1], 3)], register_block=GONE_ID)
        before = page.snapshot()
        out = matt(page)
        self.assertEqual((out["status"], out["code"]), ("DEGRADED", "MEGIBOW_V3_BLOCK_NOT_FOUND"))
        self.assertEqual(page.snapshot(), before)

    def test_second_run_is_a_no_op_and_dry_run_writes_nothing(self):
        page = Page([row(WEEKS[1], 3)])
        dry = matt(page, live=False)
        self.assertEqual((page.writes, dry["rows_changed"]), ([], 6))  # every activity row: the week and Cumulative
        matt(page)
        writes = len(page.writes)
        matt(page)
        self.assertEqual((len(page.writes), page.inserted), (writes, 1))

    def test_summary_page_is_plain_and_at_most_1000_characters(self):
        page = Page([row(w, 5, 1, 1, 1, 0) for w in WEEKS])
        matt(page)
        text = page.text("matt-page-p")
        self.assertLessEqual(len(text), v3.SUMMARY_MAX)
        self.assertIn("Week of Sep 21: 5/1/1/1/0 = 8", text)

    def test_duplicate_and_blank_rows(self):
        dup = [
            row(WEEKS[2], 1, edited="2026-10-01T00:00:00Z"),
            row(WEEKS[2], 4, edited="2026-10-02T00:00:00Z"),
            row(WEEKS[3], None, None, None, None, None),
        ]
        got, ignored = v3.matt_rows(Page(dup), "mattdb")
        self.assertEqual((got[WEEKS[2]][C.OUTREACH], WEEKS[3] in got, ignored), (4, False, 1))


ENV = {"MEGIBOW_BLOCK_ID": "jim", "MEGIBOW_REVIEW_DB_ID": "abc123", "NOTION_JIRA_TOKEN": "t"}


def make_gmail(records):
    fake = SharedGmail()
    fake.records = records

    def list_ids_complete(self, query, limit):
        return list(self.records)

    fake.handle('list_ids_complete', list_ids_complete)

    def sent_record(self, i):
        return self.records[i]

    fake.handle('sent_record', sent_record)

    def profile_address(self):
        return 'jim@example.com'

    fake.handle('profile_address', profile_address)
    return fake


class Gcal:
    def list_events(self, a, b):
        return []


def sent(i, when):
    return {"id": i, "to": "pat@lensa.com", "cc": "", "subject": "Hello", "snippet": "", "sent_at": when, "bulk": False}


def run(page, env=ENV, gcal=None):
    gm = make_gmail(
        {
            "a": sent("a", datetime(2026, 11, 10, 15, 0, tzinfo=timezone.utc)),
            "b": sent("b", datetime(2026, 11, 3, 15, 0, tzinfo=timezone.utc)),
        }
    )
    return stage.run(
        0, True, environ=env, gmail=gm, gcal=gcal or Gcal(), outlook_clients=[], notion=page, now=NOW, known={"lensa"}
    )


class Jim(unittest.TestCase):
    def test_jims_v3_callout_is_written_and_matt_is_isolated(self):
        page = Page([row(WEEKS[1], 3)])
        counts = run(page)
        self.assertEqual((counts["layout"], counts["matt"]["status"]), ("v3", "OK"))
        t = page.cells("jim")
        self.assertEqual(t[0][-1], "Cumulative")
        self.assertEqual((t[1][-2], t[1][-3], t[6][-2]), ("1", "1", "1"))  # Outreach this week and last week
        self.assertTrue(page.text("jim-stamp").startswith("Last refreshed 11/13 · 2:00 PM CT"))
        self.assertIn("Review needed — none · MegIBOW Review", page.text("jim-notes"))
        link = [p for p in page.blocks["jim-notes"]["paragraph"]["rich_text"] if p["text"].get("link")]
        self.assertEqual(link[0]["text"]["link"]["url"], "https://www.notion.so/reviewdb")
        self.assertIn("Week of Nov 9:", page.text("jim-page-p"))

    def test_jims_callout_updates_when_matts_database_is_down(self):
        page = Page([row(WEEKS[1], 3)], matt_down=True)
        counts = run(page)
        self.assertEqual((counts["matt"]["status"], counts["failed"]), ("DEGRADED", 1))
        self.assertTrue(page.text("jim-stamp").startswith("Last refreshed"))
        self.assertTrue(page.text("matt-stamp").startswith("DEGRADED at"))

    def test_jims_missing_block_writes_nothing_for_jim_and_matt_still_runs(self):
        page = Page([row(WEEKS[1], 3)])
        with self.assertRaises(NotionError) as caught:
            run(page, env=dict(ENV, MEGIBOW_BLOCK_ID="nope"))
        self.assertIn("MEGIBOW_V3_BLOCK_NOT_FOUND", str(caught.exception))
        self.assertFalse(any(w.startswith("jim") for w in page.writes))
        self.assertTrue(any(w.startswith("matt") for w in page.writes))

    def test_a_failed_source_keeps_jims_table_and_says_degraded(self):
        class Down(Gcal):
            def list_events(self, a, b):
                from lifeos.platform.gcal import GcalError

                raise GcalError("GCAL_DOWN")

        page = Page()
        with self.assertRaises(stage.MegibowError):
            run(page, gcal=Down())
        self.assertEqual(page.cells("jim"), DASHES)
        self.assertTrue(page.text("jim-stamp").startswith("DEGRADED at"))

    def test_the_register_row_names_jims_callout_so_no_github_value_is_needed(self):
        page = Page([row(WEEKS[1], 3)], jim_block=JIM_ID)
        counts = run(page, env=dict(ENV, MEGIBOW_BLOCK_ID="v2-block-that-must-not-be-touched"))
        self.assertEqual((counts["block_source"], counts["layout"]), ("register", "v3"))
        self.assertTrue(page.text("jim-stamp").startswith("Last refreshed"))

    def test_a_register_row_pointing_off_the_v3_page_is_refused(self):
        page = Page([row(WEEKS[1], 3)], register_block=ELSEWHERE_ID)
        before = page.snapshot()
        out = matt(page)
        self.assertEqual((out["status"], out["code"]), ("DEGRADED", "MEGIBOW_V3_TARGET_NOT_FOUND"))
        self.assertEqual(page.snapshot(), before)

    def test_jims_v3_totals_equal_the_v2_table_for_the_same_weeks(self):
        outcomes = [
            {"status": C.COUNTED, "activity": a, "week": w, "key": f"{a}{w}{i}", "reason": "x"}
            for i, (a, w) in enumerate(
                [
                    (C.OUTREACH, WEEKS[-1]),
                    (C.OUTREACH, WEEKS[-2]),
                    (C.SCHEDULED, WEEKS[-2]),
                    (C.RECRUITER, WEEKS[-3]),
                    (C.COMPANY, WEEKS[-1]),
                ]
            )
        ]
        frozen = {WEEKS[-4]: {a: 2 for a in C.ACTIVITIES}, WEEKS[-5]: {a: 1 for a in C.ACTIVITIES}}
        proj = P.project(
            outcomes,
            NOW.date(),
            frozen,
            {a: 3 for a in C.ACTIVITIES},
            date(2026, 10, 5),
            {WEEKS[0]: {a: 1 for a in C.ACTIVITIES}, WEEKS[1]: {a: 0 for a in C.ACTIVITIES}},
        )
        old, new = R.table(proj), v3.table(proj["weeks"], proj["counts"], proj["cumulative"])
        for r in range(1, 7):
            self.assertEqual(old[r][2:], new[r][1:9])
            self.assertEqual(old[r][1], new[r][9])


if __name__ == "__main__":
    unittest.main()
