"""(synthetic): Jim's weekly database is the history and the source of his lifetime Cumulative"""

import unittest
from datetime import date, datetime, timedelta, timezone

from lifeos.megibow import classify as C, project as P, v3, weekly
from lifeos.sources.cards import megibow as stage
from tests.megibow import test_v3 as T

SHEET = {
    date(2026, 7, 27): (2, 0, 0, 6, 0),
    date(2026, 8, 3): (5, 2, 1, 7, 0),
    date(2026, 8, 10): (2, 4, 1, 5, 4),
    date(2026, 8, 17): (4, 0, 1, 5, 4),
    date(2026, 8, 24): (4, 1, 5, 3, 0),
    date(2026, 8, 31): (1, 0, 0, 3, 1),
    date(2026, 9, 7): (1, 3, 0, 2, 1),
    date(2026, 9, 14): (1, 1, 2, 1, 3),
    date(2026, 9, 21): (0, 1, 1, 3, 1),
    date(2026, 9, 28): (0, 1, 0, 1, 1),
    date(2026, 10, 5): (0, 0, 1, 2, 0),
    date(2026, 10, 12): (0, 0, 0, 4, 0),
    date(2026, 10, 19): (0, 0, 0, 0, 0),
    date(2026, 10, 26): (0, 2, 0, 2, 0),
    date(2026, 11, 2): (4, 0, 0, 1, 0),
    date(2026, 11, 9): (0, 0, 0, 0, 0),
}
LIFETIME = {"Outreach": 24, "Scheduled": 15, "Networking Calls": 12, "Recruiter Calls": 45, "Company Calls": 15}


def wrow(monday, nums, source="Sheet", over=None, edited="2026-11-01T00:00:00Z"):
    props = {
        "Week": {"title": [{"plain_text": f"Week of {monday.isoformat()}"}]},
        "Week Start": {"date": {"start": monday.isoformat()}},
        "Source": {"select": {"name": source}},
        **{a: {"number": n} for a, n in zip(C.ACTIVITIES, nums, strict=True)},
        **{o: {"number": (over or {}).get(a)} for a, o in weekly.OVERRIDE.items()},
        **{f"Displayed {a}": {"number": None} for a in C.ACTIVITIES},
        weekly.RESOLVE_FIELD: {"checkbox": False},
        weekly.VISIBLE_FIELD: {"checkbox": False},
    }
    return {"id": f"w{monday}", "last_edited_time": edited, "properties": props}


class WeeklyPage(T.Page):
    """The V3 fake plus Jim's weekly database and the two history pages."""

    def __init__(
        self, jim_rows, history=True, schema_ok=True, missing_jim_source=False, duplicate_jim_source=False, **kw
    ):
        super().__init__(**kw)
        self.jim_rows, self.history, self.schema_ok, self.created = list(jim_rows), history, schema_ok, []
        self.missing_jim_source = missing_jim_source
        self.duplicate_jim_source = duplicate_jim_source

    def call(self, method, path, body=None):
        path = path.replace(T.JIM_DB_ID, "jimdb")
        if method == "POST" and path == "/search":
            kind = body["filter"]["value"]
            base = super().call(method, path, body)
            if kind == "page" and self.history:
                base["results"] += [
                    {
                        "id": "histjim",
                        "properties": {"title": {"type": "title", "title": [{"plain_text": v3.HISTORY_TITLE["Jim"]}]}},
                    },
                    {
                        "id": "histmatt",
                        "properties": {"title": {"type": "title", "title": [{"plain_text": v3.HISTORY_TITLE["Matt"]}]}},
                    },
                ]
            if kind == "data_source" and self.missing_jim_source:
                base["results"] = [
                    r for r in base["results"] if r.get("title") != [{"plain_text": weekly.JIM_SOURCE_TITLE}]
                ]
            if kind == "data_source" and self.duplicate_jim_source:
                base["results"].append({"id": "jimdb-duplicate", "title": [{"plain_text": weekly.JIM_SOURCE_TITLE}]})
            return base
        if method == "GET" and path.replace(T.JIM_DB_ID, "jimdb") == "/data_sources/jimdb":
            types = {"Week": "title", **weekly.LEGACY_FIELDS}
            if not self.schema_ok:
                types.pop("Source")
            return {
                "title": [{"plain_text": weekly.JIM_SOURCE_TITLE}],
                "properties": {
                    n: ({"type": t, "formula": {"expression": weekly.TOTAL_FORMULA}} if n == "Total" else {"type": t})
                    for n, t in types.items()
                },
            }
        return super().call(method, path, body)

    def query_data_source(self, source_id, body):
        return (
            {"results": self.jim_rows, "has_more": False}
            if source_id in ("jimdb", T.JIM_DB_ID)
            else super().query_data_source(source_id, body)
        )

    def call_once(self, method, path, body=None):
        if method == "POST" and path == "/pages":
            p = body["properties"]
            if "Week Start" not in p:  # the derived all-time row
                self.summary_writes = getattr(self, "summary_writes", 0) + 1
                self.jim_rows.append({"id": "summary", "last_edited_time": "2026-11-20T00:00:00Z", "properties": p})
                return {}
            self.created.append(date.fromisoformat(p["Week Start"]["date"]["start"]))
            self.jim_rows.append(
                {
                    "id": f"new{len(self.created)}",
                    "last_edited_time": "2026-11-20T00:00:00Z",
                    "properties": {**p, **{o: {"number": None} for o in weekly.OVERRIDE.values()}},
                }
            )
            return {}
        return super().call_once(method, path, body)

    def update_page_properties(self, page_id, props):
        for r in self.jim_rows:
            if r["id"] == page_id:
                r["properties"].update(props)
                if page_id == "summary":
                    self.summary_writes = getattr(self, "summary_writes", 0) + 1
                else:
                    self.created.append(("finalized", page_id))
                return {}
        raise AssertionError(page_id)


class NativeWeeklyPage(WeeklyPage):
    def __init__(self, jim_rows, **kwargs):
        migrated = []
        for row in jim_rows:
            props = row["properties"]
            source = ((props.get("Source") or {}).get("select") or {}).get("name")
            if source != weekly.SUMMARY_SOURCE:
                for activity in C.ACTIVITIES:
                    if activity in props:
                        props[weekly.RAW_FIELDS[activity]] = props.pop(activity)
                    old_display = f"Displayed {activity}"
                    if old_display in props:
                        props[activity] = props.pop(old_display)
            migrated.append(row)
        super().__init__(migrated, **kwargs)

    def call(self, method, path, body=None):
        result = super().call(method, path, body)
        if method == "GET" and path.replace(T.JIM_DB_ID, "jimdb") == "/data_sources/jimdb":
            result["properties"] = {
                name: (
                    {"type": "formula", "formula": {"expression": weekly.TOTAL_FORMULA}}
                    if name == "Total"
                    else {"type": kind}
                )
                for name, kind in weekly.NATIVE_FIELDS.items()
            }
        return result


def sheet_rows(changes=None):
    return [wrow(w, nums, **(changes or {}).get(w, {})) for w, nums in SHEET.items()]


def run(page, now=T.NOW, mail=True):
    gm = T.make_gmail(
        {
            "a": T.sent("a", datetime(2026, 11, 10, 15, 0, tzinfo=timezone.utc)),
            "b": T.sent("b", datetime(2026, 11, 3, 15, 0, tzinfo=timezone.utc)),
        }
        if mail
        else {}
    )
    return stage.run(
        0, True, environ=T.ENV, gmail=gm, gcal=T.Gcal(), outlook_clients=[], notion=page, now=now, known={"lensa"}
    )


def cumulative(page):
    return {a: int(page.cells("jim")[i][-1]) for i, a in enumerate(C.ACTIVITIES, start=1)}


class History(unittest.TestCase):
    def test_the_loaded_sheet_gives_jims_lifetime_cumulative_of_111(self):
        page = WeeklyPage(sheet_rows())
        run(page, mail=False)
        self.assertEqual(cumulative(page), LIFETIME)
        self.assertEqual(page.cells("jim")[6][-1], "111")
        self.assertEqual(page.cells("jim")[0][1:4], ["Sep 21", "Sep 28", "Oct 5"])
        self.assertEqual(
            [r[1] for r in page.cells("jim")[1:6]], ["0", "1", "1", "3", "1"]
        )  # the Sep 21 week as typed in the sheet

    def test_a_week_that_leaves_the_eight_week_table_still_counts(self):
        later = datetime(2026, 12, 4, 14, 0, tzinfo=T.CHI)
        page = WeeklyPage(sheet_rows())
        run(page, now=later, mail=False)
        self.assertNotIn("Sep 21", page.cells("jim")[0])  # gone from the table
        self.assertEqual(cumulative(page), LIFETIME)  # but still in the lifetime total

    def test_a_finished_week_with_a_row_is_frozen_and_the_open_week_is_live(self):
        page = WeeklyPage(sheet_rows())
        run(page)
        t = page.cells("jim")
        self.assertEqual((t[1][-3], t[1][-2]), ("4", "1"))
        self.assertEqual(cumulative(page)["Outreach"], 25)  # 24 + the open week's live 1
        self.assertEqual(page.created, [])

    def test_a_typed_override_replaces_the_number_marks_it_and_counts(self):
        page = WeeklyPage(sheet_rows({date(2026, 11, 2): {"over": {"Outreach": 9}}}))
        run(page, mail=False)
        t = page.cells("jim")
        self.assertEqual(t[1][-3], "9*")
        self.assertEqual(cumulative(page)["Outreach"], 29)
        self.assertIn(v3.TYPED_NOTE, page.text("jim-notes"))

    def test_a_typed_sheet_row_is_never_rewritten_by_the_engine_when_its_week_ends(self):
        later = datetime(2026, 11, 20, 14, 0, tzinfo=T.CHI)
        page = WeeklyPage(sheet_rows())
        run(page, now=later)
        self.assertNotIn(("finalized", f"w{date(2026, 11, 9)}"), page.created)
        kept = next(r for r in page.jim_rows if r["id"] == f"w{date(2026, 11, 9)}")
        self.assertEqual(kept["properties"]["Source"]["select"]["name"], "Sheet")
        before = len(page.created)
        run(page, now=later)
        self.assertEqual(len(page.created), before)  # nothing written twice

    def test_a_week_with_no_row_shows_the_engine_reading_and_is_written_when_it_ends(self):
        rows = [r for r in sheet_rows() if r["properties"]["Week Start"]["date"]["start"] != "2026-11-02"]
        page = WeeklyPage(rows)
        run(page, now=T.NOW)
        self.assertEqual(page.created, [date(2026, 11, 2)])
        made = next(r for r in page.jim_rows if r["id"] == "new1")
        self.assertEqual(made["properties"]["Source"]["select"]["name"], "Engine")
        self.assertEqual(page.cells("jim")[1][-3], "1")

    def test_native_display_upsert_persists_current_values_without_touching_manual_inputs(self):
        class NativePage(NativeWeeklyPage):
            def call(self, method, path, body=None):
                result = super().call(method, path, body)
                if method == "GET" and path == "/data_sources/jimdb":
                    result["properties"].update({n: {"type": "number"} for n in weekly.DISPLAY_FIELDS.values()})
                    result["properties"][weekly.RESOLVE_FIELD] = {"type": "checkbox"}
                    result["properties"][weekly.VISIBLE_FIELD] = {"type": "checkbox"}
                    result["properties"]["Week"] = {"type": "title"}
                    result["properties"]["Total"] = {"type": "formula", "formula": {"expression": weekly.TOTAL_FORMULA}}
                return result

        week = date(2026, 11, 9)
        manual_row = wrow(week, (2, 1, 0, 0, 0), over={"Outreach": 3})
        page = NativePage([manual_row])
        rows, _ = weekly.read(page, "jimdb", native=True)
        displayed = {a: 4 for a in C.ACTIVITIES}
        weekly.sync_displayed(page, "jimdb", rows, {week: displayed, date(2026, 11, 2): None}, True)
        self.assertEqual(manual_row["properties"][weekly.RAW_FIELDS["Outreach"]]["number"], 2)
        self.assertEqual(manual_row["properties"][weekly.OVERRIDE["Outreach"]]["number"], 3)
        self.assertEqual(manual_row["properties"][weekly.DISPLAY_FIELDS["Outreach"]]["number"], 4)
        new_row = next(r for r in page.jim_rows if r["properties"]["Week Start"]["date"]["start"] == "2026-11-02")
        self.assertEqual(new_row["properties"][weekly.RAW_FIELDS["Outreach"]]["number"], None)
        self.assertIsNone(new_row["properties"][weekly.DISPLAY_FIELDS["Outreach"]]["number"])
        rows_after, _ = weekly.read(page, "jimdb", native=True)
        self.assertEqual(rows_after[date(2026, 11, 2)]["stored"], None)
        lifetime = {a: 12 for a in C.ACTIVITIES}
        self.assertEqual(weekly.sync_summary(page, "jimdb", rows_after, lifetime, True), "created")
        read_summary, _ = weekly.read(page, "jimdb", native=True)
        self.assertEqual(read_summary.summary["counts"], lifetime)
        summary_row = next(r for r in page.jim_rows if r["id"] == "summary")
        self.assertNotIn(weekly.RAW_FIELDS[C.OUTREACH], summary_row["properties"])
        self.assertEqual(summary_row["properties"][weekly.DISPLAY_FIELDS[C.OUTREACH]]["number"], 12)
        weekly.verify_native(page, "jimdb", rows_after, {week: displayed, date(2026, 11, 2): None}, lifetime)

    def test_native_resolution_checkbox_is_consumed_after_state_is_saved(self):
        class NativePage(NativeWeeklyPage):
            def call(self, method, path, body=None):
                result = super().call(method, path, body)
                if method == "GET" and path == "/data_sources/jimdb":
                    result["properties"].update({n: {"type": "number"} for n in weekly.DISPLAY_FIELDS.values()})
                    result["properties"][weekly.RESOLVE_FIELD] = {"type": "checkbox"}
                    result["properties"][weekly.VISIBLE_FIELD] = {"type": "checkbox"}
                    result["properties"]["Week"] = {"type": "title"}
                    result["properties"]["Total"] = {"type": "formula", "formula": {"expression": weekly.TOTAL_FORMULA}}
                return result

        item = wrow(date(2026, 11, 9), (0, 0, 0, 0, 0), over={"Outreach": 3})
        item["properties"][weekly.RESOLVE_FIELD] = {"checkbox": True}
        page = NativePage([item])
        rows, _ = weekly.read(page, "jimdb", native=True)
        self.assertEqual(weekly.clear_resolutions(page, "jimdb", rows, True), 1)
        after, _ = weekly.read(page, "jimdb", native=True)
        self.assertFalse(after[date(2026, 11, 9)]["resolve"])
        self.assertEqual(after[date(2026, 11, 9)]["over"]["Outreach"], 3)

    def test_resolution_clear_refuses_a_newer_row_revision(self):
        class NativePage(NativeWeeklyPage):
            def call(self, method, path, body=None):
                result = super().call(method, path, body)
                if method == "GET" and path == "/data_sources/jimdb":
                    result["properties"].update({n: {"type": "number"} for n in weekly.DISPLAY_FIELDS.values()})
                    result["properties"][weekly.RESOLVE_FIELD] = {"type": "checkbox"}
                    result["properties"][weekly.VISIBLE_FIELD] = {"type": "checkbox"}
                    result["properties"]["Week"] = {"type": "title"}
                    result["properties"]["Total"] = {
                        "type": "formula",
                        "formula": {"expression": weekly.TOTAL_FORMULA},
                    }
                return result

        item = wrow(date(2026, 11, 9), (0, 0, 0, 0, 0), over={"Outreach": 3})
        item["properties"][weekly.RESOLVE_FIELD] = {"checkbox": True}
        page = NativePage([item])
        rows, _ = weekly.read(page, "jimdb", native=True)
        item["last_edited_time"] = "2026-11-03T00:00:00Z"  # a newer confirmation/edit landed after the snapshot
        with self.assertRaisesRegex(weekly.WeeklyError, "MEGIBOW_WEEKLY_CONCURRENT_EDIT"):
            weekly.clear_resolutions(page, "jimdb", rows, True)
        self.assertTrue(item["properties"][weekly.RESOLVE_FIELD]["checkbox"])

    def test_concurrent_blank_to_zero_edit_fails_readback_without_overwriting_input(self):
        class NativePage(NativeWeeklyPage):
            def call(self, method, path, body=None):
                result = super().call(method, path, body)
                if method == "GET" and path == "/data_sources/jimdb":
                    result["properties"].update({n: {"type": "number"} for n in weekly.DISPLAY_FIELDS.values()})
                    result["properties"][weekly.RESOLVE_FIELD] = {"type": "checkbox"}
                    result["properties"][weekly.VISIBLE_FIELD] = {"type": "checkbox"}
                    result["properties"]["Week"] = {"type": "title"}
                    result["properties"]["Total"] = {
                        "type": "formula",
                        "formula": {"expression": weekly.TOTAL_FORMULA},
                    }
                return result

            def update_page_properties(self, page_id, props):
                self.jim_rows[0]["properties"][weekly.RAW_FIELDS["Scheduled"]]["number"] = 0
                return super().update_page_properties(page_id, props)

        week = date(2026, 11, 9)
        item = wrow(week, (None, None, None, None, None), over={"Outreach": 2})
        page = NativePage([item])
        rows, _ = weekly.read(page, "jimdb", native=True)
        with self.assertRaisesRegex(weekly.WeeklyError, "MEGIBOW_WEEKLY_CONCURRENT_EDIT"):
            weekly.sync_displayed(page, "jimdb", rows, {week: {a: 2 for a in C.ACTIVITIES}}, True)
        self.assertEqual(item["properties"][weekly.RAW_FIELDS["Scheduled"]]["number"], 0)

    def test_an_unreadable_weekly_database_keeps_the_last_table_and_says_degraded(self):
        page = WeeklyPage(sheet_rows(), schema_ok=False)
        with self.assertRaisesRegex(stage.MegibowError, "jim_weekly:MEGIBOW_WEEKLY_SCHEMA"):
            run(page, mail=False)
        self.assertEqual(page.cells("jim"), T.DASHES)
        self.assertTrue(page.text("jim-stamp").startswith("DEGRADED at"))

    def test_missing_canonical_weekly_source_fails_closed_instead_of_stamping_engine_data(self):
        page = WeeklyPage(sheet_rows(), missing_jim_source=True)
        with self.assertRaisesRegex(stage.MegibowError, "MEGIBOW_DEGRADED"):
            run(page, mail=False)
        self.assertEqual(page.cells("jim"), T.DASHES)
        self.assertTrue(page.text("jim-stamp").startswith("DEGRADED at"))
        self.assertEqual(page.created, [])

    def test_ambiguous_canonical_weekly_source_fails_closed(self):
        page = WeeklyPage(sheet_rows(), duplicate_jim_source=True)
        with self.assertRaisesRegex(stage.MegibowError, "MEGIBOW_WEEKLY_SOURCE_MISSING_OR_AMBIGUOUS"):
            run(page, mail=False)
        self.assertTrue(page.text("jim-stamp").startswith("DEGRADED at"))
        self.assertEqual(page.created, [])

    def test_both_callouts_link_to_their_history_page(self):
        page = WeeklyPage(sheet_rows(), matt_rows=[T.row(T.WEEKS[1], 3)])
        run(page, mail=False)
        for who, ident in (("jim", "histjim"), ("matt", "histmatt")):
            links = [
                p["text"]["link"]["url"]
                for p in page.blocks[f"{who}-notes"]["paragraph"]["rich_text"]
                if p["text"].get("link")
            ]
            self.assertIn(f"https://www.notion.so/{ident}", links)
        self.assertIn("Megibow history", page.text("jim-notes"))

    def test_without_history_pages_the_note_lines_have_no_link_and_nothing_fails(self):
        page = WeeklyPage(sheet_rows(), history=False)
        run(page, mail=False)
        self.assertNotIn("Megibow history", page.text("jim-notes"))


class Reader(unittest.TestCase):
    def test_duplicate_rows_for_a_week_use_the_newest_and_bad_rows_are_ignored(self):
        old, new = (
            wrow(date(2026, 11, 2), (1, 0, 0, 0, 0), edited="2026-11-01T00:00:00Z"),
            wrow(date(2026, 11, 3), (7, 0, 0, 0, 0), edited="2026-11-05T00:00:00Z"),
        )
        bad = wrow(date(2026, 11, 9), (1, 0, 0, 0, 0))
        bad["properties"]["Outreach"] = {"number": -1}
        rows, ignored = weekly.read(WeeklyPage([old, new, bad]), "jimdb")
        self.assertEqual((rows[date(2026, 11, 2)]["stored"]["Outreach"], ignored), (7, 2))
        self.assertNotIn(date(2026, 11, 9), rows)

    def test_the_schema_must_match(self):
        with self.assertRaises(weekly.WeeklyError) as caught:
            weekly.read(WeeklyPage([], schema_ok=False), "jimdb")
        self.assertEqual(str(caught.exception), "MEGIBOW_WEEKLY_SCHEMA")

    def test_native_reader_fails_closed_on_malformed_date(self):
        bad = wrow(date(2026, 11, 2), (1, 0, 0, 0, 0))
        bad["properties"]["Week Start"]["date"]["start"] = "not-a-date"
        with self.assertRaisesRegex(weekly.WeeklyError, "MEGIBOW_WEEKLY_ROW_INVALID"):
            weekly.read(NativeWeeklyPage([bad]), "jimdb", native=True)

    def test_native_reader_fails_closed_on_negative_and_fractional_counts(self):
        for invalid in (-1, 1.5):
            with self.subTest(invalid=invalid):
                bad = wrow(date(2026, 11, 2), (invalid, 0, 0, 0, 0))
                with self.assertRaisesRegex(weekly.WeeklyError, "MEGIBOW_WEEKLY_ROW_INVALID"):
                    weekly.read(NativeWeeklyPage([bad]), "jimdb", native=True)

    def test_native_reader_fails_closed_on_incomplete_properties(self):
        bad = wrow(date(2026, 11, 2), (1, 0, 0, 0, 0))
        del bad["properties"][weekly.OVERRIDE["Outreach"]]
        with self.assertRaisesRegex(weekly.WeeklyError, "MEGIBOW_WEEKLY_ROW_INVALID"):
            weekly.read(NativeWeeklyPage([bad]), "jimdb", native=True)

    def test_native_reader_keeps_valid_blank_zero_and_summary_rows_distinct(self):
        blank = wrow(date(2026, 11, 2), (None, None, None, None, None))
        zero = wrow(date(2026, 11, 9), (0, None, None, None, None))
        summary = {
            "id": "summary",
            "last_edited_time": "2026-11-20T00:00:00Z",
            "properties": {
                "Week": {"title": [{"plain_text": "All time"}]},
                "Source": {"select": {"name": "Summary"}},
                weekly.VISIBLE_FIELD: {"checkbox": True},
                **{n: {"number": None} for n in weekly.DISPLAY_FIELDS.values()},
            },
        }
        rows, _ = weekly.read(NativeWeeklyPage([blank, zero, summary]), "jimdb", native=True)
        self.assertIsNone(rows[date(2026, 11, 2)]["stored"])
        self.assertEqual(rows[date(2026, 11, 9)]["stored"][C.OUTREACH], 0)
        self.assertEqual(rows.summary_count, 1)

    def test_visibility_is_exact_hides_expired_weeks_without_deleting_and_leaves_inputs_alone(self):
        mondays = [date(2026, 10, 5) + timedelta(days=7 * i) for i in range(8)]  # Oct 5 .. Nov 23
        rows = [wrow(m, (1, 0, 0, 0, 0), over={"Outreach": 2}) for m in mondays]
        rows[0]["properties"][weekly.VISIBLE_FIELD]["checkbox"] = True  # an expired week still ticked
        summary = {
            "id": "summary",
            "last_edited_time": "2026-11-20T00:00:00Z",
            "properties": {
                "Week": {"title": [{"plain_text": "All time"}]},
                "Source": {"select": {"name": "Summary"}},
                weekly.VISIBLE_FIELD: {"checkbox": False},
                **{n: {"number": 5} for n in weekly.DISPLAY_FIELDS.values()},
            },
        }
        page = NativeWeeklyPage([*rows, summary])
        window = mondays[-6:]
        self.assertEqual(weekly.sync_visibility(page, "jimdb", window, True), 8)  # 1 cleared, 6 ticked, summary ticked
        flags = [r["properties"][weekly.VISIBLE_FIELD]["checkbox"] for r in page.jim_rows]
        self.assertEqual(flags, [False, False, True, True, True, True, True, True, True])
        self.assertEqual(len(page.jim_rows), 9)  # nothing deleted
        self.assertTrue(all(r["properties"][weekly.RAW_FIELDS["Outreach"]]["number"] == 1 for r in page.jim_rows[:8]))
        self.assertTrue(all(r["properties"]["Outreach override"]["number"] == 2 for r in page.jim_rows[:8]))
        self.assertEqual(weekly.sync_visibility(page, "jimdb", window, True), 0)  # replay writes nothing

    def test_visibility_rolls_forward_one_week_and_clears_the_week_that_expired(self):
        mondays = [date(2026, 10, 5) + timedelta(days=7 * i) for i in range(9)]
        page = NativeWeeklyPage([wrow(m, (1, 0, 0, 0, 0)) for m in mondays])
        weekly.sync_visibility(page, "jimdb", mondays[-6:], True)
        weekly.sync_visibility(page, "jimdb", mondays[-5:] + [date(2026, 12, 7)], True)
        flags = {r["id"]: r["properties"][weekly.VISIBLE_FIELD]["checkbox"] for r in page.jim_rows}
        self.assertFalse(flags[f"w{mondays[-6]}"])
        self.assertTrue(flags[f"w{mondays[-5]}"])

    def test_a_missing_visible_property_is_a_schema_stop(self):
        class NoVisible(NativeWeeklyPage):
            def call(self, method, path, body=None):
                result = super().call(method, path, body)
                if method == "GET" and path.replace(T.JIM_DB_ID, "jimdb") == "/data_sources/jimdb":
                    result["properties"].pop(weekly.VISIBLE_FIELD)
                return result

        with self.assertRaisesRegex(weekly.WeeklyError, "MEGIBOW_WEEKLY_SCHEMA"):
            weekly.read(NoVisible([]), "jimdb", native=True)

    def test_a_concurrent_typed_edit_during_a_visibility_write_fails_closed(self):
        class Racing(NativeWeeklyPage):
            def update_page_properties(self, page_id, props):
                self.jim_rows[0]["properties"][weekly.RAW_FIELDS["Outreach"]]["number"] = 9
                return super().update_page_properties(page_id, props)

        mondays = [date(2026, 10, 5) + timedelta(days=7 * i) for i in range(8)]
        page = Racing([wrow(m, (1, 0, 0, 0, 0)) for m in mondays])
        with self.assertRaisesRegex(weekly.WeeklyError, "MEGIBOW_WEEKLY_CONCURRENT_EDIT"):
            weekly.sync_visibility(page, "jimdb", mondays[-6:], True)

    def test_native_malformed_summary_row_fails_closed(self):
        summary = {
            "id": "summary",
            "last_edited_time": "2026-11-20T00:00:00Z",
            "properties": {"Source": {"select": {"name": "Summary"}}},
        }
        with self.assertRaisesRegex(weekly.WeeklyError, "MEGIBOW_WEEKLY_ROW_INVALID"):
            weekly.read(NativeWeeklyPage([summary]), "jimdb", native=True)

    def test_native_malformed_jim_row_degrades_receipt_and_preserves_last_display(self):
        bad = wrow(date(2026, 11, 2), (1, 0, 0, 0, 0))
        bad["properties"][C.OUTREACH]["number"] = -2
        page = NativeWeeklyPage([bad])
        page.blocks["jim-view"] = {
            "id": "jim-view",
            "type": "child_database",
            "child_database": {"title": weekly.JIM_SOURCE_TITLE},
        }
        page.kids["jim"] = ["jim-h", "jim-stamp", "jim-view", "jim-sum"]
        with self.assertRaisesRegex(stage.MegibowError, "jim_weekly:MEGIBOW_WEEKLY_ROW_INVALID"):
            run(page, mail=False)
        self.assertTrue(page.text("jim-stamp").startswith("DEGRADED at"))
        self.assertEqual(page.created, [])

    def test_an_override_only_row_uses_the_engine_for_the_rest(self):
        rows = {
            date(2026, 11, 2): {
                "stored": None,
                "over": {
                    "Outreach": 5,
                    "Scheduled": None,
                    "Networking Calls": None,
                    "Recruiter Calls": None,
                    "Company Calls": None,
                },
                "source": "Typed",
                "id": "x",
            }
        }
        engine = {a: 2 for a in C.ACTIVITIES}
        counts, typed = weekly.shown(date(2026, 11, 2), date(2026, 11, 9), rows[date(2026, 11, 2)], engine)
        self.assertEqual((counts["Outreach"], counts["Scheduled"], typed), (5, 2, frozenset({"Outreach"})))
        self.assertEqual(weekly.shown(date(2026, 11, 2), date(2026, 11, 9), None, None), (None, frozenset()))

    def test_a_future_dated_row_never_counts(self):
        proj = P.project([], date(2026, 11, 13))
        rows = {
            date(2026, 12, 7): {
                "stored": {a: 9 for a in C.ACTIVITIES},
                "over": {a: None for a in C.ACTIVITIES},
                "source": "Typed",
                "id": "f",
            }
        }
        self.assertEqual(weekly.project(proj, rows)["cumulative"], P.zero())


class Matt(unittest.TestCase):
    def test_matts_cumulative_counts_every_entered_week_even_those_that_left_the_table(self):
        old = T.WEEKS[0] - (T.WEEKS[1] - T.WEEKS[0]) * 3
        page = T.Page([T.row(old, 5, 1, 0, 2, 0), T.row(T.WEEKS[3], 1, 0, 0, 0, 0)])
        out = T.matt(page)
        self.assertEqual(out["status"], "OK")
        self.assertEqual(page.cells("matt")[1][-1], "6")  # Outreach 5 (not in the table) + 1
        self.assertEqual(page.cells("matt")[6][-1], "9")


if __name__ == "__main__":
    unittest.main()
