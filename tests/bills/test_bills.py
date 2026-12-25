import json
import unittest
from datetime import date, datetime, timezone

from lifeos.bills import card, paid, snapshot, state
from lifeos.platform.notion import notion_adapter
from tests.kit.db import BillsPaidDB, BillsSnapshotDB
from tests.kit.notion import DataSourcePages, PaidBillTracker


TODAY = date(2026, 4, 2)


def page(name="Example Cable", paid=False, status="Active", cycle="Monthly", due="2026-04-01", next_due="2026-04-02"):
    return {
        "id": "synthetic-page",
        "properties": {
            "Name": {"type": "title", "title": [{"plain_text": name}]},
            "Status": {"type": "status", "status": {"name": status}},
            "Cycle": {"type": "select", "select": {"name": cycle} if cycle is not None else None},
            "Paid": {"type": "checkbox", "checkbox": paid},
            "Due Date": {"type": "date", "date": {"start": due} if due else None},
            "Next Due": {
                "type": "formula",
                "formula": {"type": "date", "date": {"start": next_due} if next_due else None},
            },
            "Last Paid": {"type": "date", "date": None},
            "Costs per Cycle": {"type": "number", "number": 12.34},
            "Last Observed Amount": {"type": "number", "number": 12.34},
        },
    }


def payload_rows(rows):
    return {
        "schema": snapshot.SCHEMA_V,
        "taken_at": "2026-04-02T00:00:00-05:00",
        "timezone": "America/Chicago",
        "rows": rows,
    }


class BillSnapshotTests(unittest.TestCase):
    def test_paginates_and_reads_evaluated_formula_next_due(self):
        first = page()
        second = page(name="Example Systems")
        client = DataSourcePages(
            {"results": [first], "has_more": True, "next_cursor": "cursor-1"}, {"results": [second], "has_more": False}
        )
        rows = snapshot.query_all(client)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["Next Due"], "2026-04-02")
        self.assertEqual(client.requests[1][1]["start_cursor"], "cursor-1")

    def test_incomplete_page_raises_and_previous_snapshot_survives(self):
        old = payload_rows([{"page_id": "old-private-row", "Name": "Example Cable"}])
        database = BillsSnapshotDB(old)
        client = DataSourcePages({"results": [page()], "has_more": True, "next_cursor": None})
        with self.assertRaises(snapshot.BillsError) as caught:
            snapshot.run(
                1,
                True,
                client=client,
                now=datetime(2026, 4, 2, tzinfo=timezone.utc),
                connect=lambda database=database: database,
            )
        self.assertEqual(str(caught.exception), "BILLS_PAGE_INCOMPLETE")
        self.assertEqual(json.loads(database.payload), old)
        self.assertEqual(database.sql, [])

    def test_errors_never_include_private_property_content(self):
        bad = page(name="Private Synthetic Name")
        del bad["properties"]["Paid"]
        with self.assertRaises(snapshot.BillsError) as caught:
            snapshot.compact(bad)
        self.assertEqual(str(caught.exception), "BILLS_PROPERTY_MISSING")
        self.assertNotIn("Private Synthetic Name", str(caught.exception))

    def test_unexpected_read_error_is_replaced_with_a_fixed_code(self):
        client = DataSourcePages(RuntimeError("Private Synthetic Name 12.34"))
        with self.assertRaises(snapshot.BillsError) as caught:
            snapshot.query_all(client)
        self.assertEqual(str(caught.exception), "BILLS_READ_FAILED")

    def test_live_save_reads_back_private_snapshot_and_dry_run_only_returns_counts(self):
        client = DataSourcePages({"results": [page()], "has_more": False})
        database = BillsSnapshotDB()
        counts = snapshot.run(
            1,
            True,
            client=client,
            now=datetime(2026, 4, 3, 0, 30, tzinfo=timezone.utc),
            connect=lambda database=database: database,
        )
        self.assertEqual(
            counts,
            {
                "rows": 1,
                "active": 1,
                "paid": 0,
                "stale_due": 1,
                "autopay_unconfirmed": 0,
                "due_today": 1,
                "due_7d": 0,
                "saved": 1,
            },
        )
        self.assertEqual(snapshot.load(database)["rows"][0]["Next Due"], "2026-04-02")
        dry_counts = snapshot.run(
            1,
            False,
            client=DataSourcePages({"results": [page()], "has_more": False}),
            now=datetime(2026, 4, 2, tzinfo=timezone.utc),
        )
        self.assertEqual(
            set(dry_counts),
            {"rows", "active", "paid", "stale_due", "autopay_unconfirmed", "due_today", "due_7d", "saved"},
        )
        self.assertNotIn("Example Cable", repr(dry_counts))
        self.assertNotIn("12.34", repr(dry_counts))


class BillStateTests(unittest.TestCase):
    def test_stale_due_definition_and_every_exclusion(self):
        overdue = {"Status": "Active", "Paid": False, "Cycle": "Monthly", "Due Date": "2026-04-01"}
        excluded = [
            {**overdue, "Paid": True},
            {**overdue, "Status": "Inactive"},
            {**overdue, "Cycle": "Lifetime"},
            {**overdue, "Cycle": "One Time"},
            {**overdue, "Cycle": None},
            {**overdue, "Due Date": None},
            {**overdue, "Cycle": "4 Years"},
            {**overdue, "Cycle": "Not A Cycle"},
            {**overdue, "Due Date": "2026-04-02"},
        ]
        buckets = state.classify([overdue, *excluded], TODAY)
        self.assertEqual(buckets["stale_due"], [overdue])
        self.assertEqual(len(buckets["paid"]), 1)

    def test_the_pay_tag_decides_overdue_and_an_auto_bill_past_its_date_is_unconfirmed_never_paid(self):
        # The hidden Paid checkbox is always false since the Pay tag replaced it, so an Auto bill the processor could
        # not advance was counted overdue. Made-up rows.
        unpaid = {"Status": "Active", "Paid": False, "Cycle": "Monthly", "Due Date": "2026-04-01", "Pay": "Unpaid"}
        untagged = {**unpaid, "Pay": None}
        auto = {**unpaid, "Pay": "Auto"}
        tagged_paid = {**unpaid, "Pay": "Paid"}
        buckets = state.classify([unpaid, untagged, auto, tagged_paid], TODAY)
        self.assertEqual(buckets["stale_due"], [unpaid, untagged])
        self.assertEqual(buckets["autopay_unconfirmed"], [auto])
        self.assertEqual((buckets["paid"], buckets["paid_not_moved"]), ([tagged_paid], [tagged_paid]))
        rows = [
            {**row, "Name": f"Bill {i}", "page_id": f"p{i}", "Next Due": None}
            for i, row in enumerate(buckets["stale_due"] + [auto, tagged_paid])
        ]
        blocks, counts = card.render(payload_rows(rows), now=datetime(2026, 4, 2, 9, tzinfo=timezone.utc))
        text = blocks[0]["paragraph"]["rich_text"][0]["text"]["content"]
        self.assertIn("2 overdue · 1 autopay past its date, payment not confirmed", text)
        self.assertIn("1 marked paid, not moved to the next date", text)
        self.assertEqual((counts["overdue"], counts["autopay_unconfirmed"]), (2, 1))

    def test_due_today_and_next_seven_days_use_chicago_date(self):
        today = {"Status": "Active", "Paid": False, "Cycle": "Monthly", "Due Date": None, "Next Due": "2026-04-02"}
        seventh = {**today, "Next Due": "2026-04-09"}
        eighth = {**today, "Next Due": "2026-04-10"}
        buckets = state.classify([today, seventh, eighth], TODAY)
        self.assertEqual(buckets["due_today"], [today])
        self.assertEqual(buckets["due_next_7_days"], [seventh])


class NotionClientBillsTests(unittest.TestCase):
    def test_separate_credentials_and_query_helper_use_common_call_path(self):
        client = notion_adapter.Client(
            {"NOTION_BILLS_TOKEN": "synthetic-token", "NOTION_BILLS_DATA_SOURCE_ID": "abc-123"},
            token_name="NOTION_BILLS_TOKEN",
            source_name="NOTION_BILLS_DATA_SOURCE_ID",
        )
        calls = []
        client.call = lambda method, path, body=None: (
            calls.append((method, path, body)) or {"results": [], "has_more": False}
        )
        client.query_data_source(body={"page_size": 100})
        self.assertEqual(calls, [("POST", "/data_sources/abc-123/query", {"page_size": 100})])


if __name__ == "__main__":
    unittest.main()


class DisplayFieldTests(unittest.TestCase):
    def page(self, **extra):
        props = {
            "Name": {"type": "title", "title": [{"plain_text": "Example Bill"}]},
            "Status": {"type": "select", "select": {"name": "Active"}},
            "Cycle": {"type": "select", "select": {"name": "Monthly"}},
            "Paid": {"type": "checkbox", "checkbox": False},
            "Due Date": {"type": "date", "date": {"start": "2026-10-01"}},
            "Next Due": {"type": "formula", "formula": {"type": "date", "date": {"start": "2026-11-01"}}},
        }
        props.update(extra)
        return {"id": "p1", "properties": props}

    def test_an_unfamiliar_display_field_shape_is_none_not_a_failed_snapshot(self):
        row = snapshot.compact(self.page(**{"Costs per Cycle": {"type": "rollup", "rollup": {}}}))
        self.assertIsNone(row["Costs per Cycle"])
        self.assertIsNone(row["Last Paid"])  # missing display property

    def test_an_unfamiliar_critical_field_still_fails_closed(self):
        with self.assertRaises(snapshot.BillsError):
            snapshot.compact(self.page(Cycle={"type": "rollup", "rollup": {}}))


def paid_page(
    *,
    page_id="11111111-1111-4111-8111-111111111111",
    cycle="Monthly",
    paid=False,
    status="Active",
    next_due="2026-10-10",
    pay="Paid",
    due="2026-10-01",
):
    return {
        "id": page_id,
        "parent": {"type": "data_source_id", "data_source_id": PaidBillTracker.SOURCE},
        "properties": {
            "Name": {"type": "title", "title": [{"plain_text": "Example Systems"}]},
            "Status": {"type": "select", "select": {"name": status} if status else None},
            "Cycle": {"type": "select", "select": {"name": cycle} if cycle else None},
            "Paid": {"type": "checkbox", "checkbox": paid},
            "Pay": {"type": "select", "select": {"name": pay} if pay else None},
            "Due Date": {"type": "date", "date": {"start": due}},
            "Next Due": {
                "type": "formula",
                "formula": {"type": "date", "date": {"start": next_due} if next_due else None},
            },
            "Last Paid": {"type": "date", "date": None},
            "Costs per Cycle": {"type": "number", "number": 12.34},
            "Last Observed Amount": {"type": "number", "number": 12.34},
        },
    }


class PaidProcessorTests(unittest.TestCase):
    def setUp(self):
        from zoneinfo import ZoneInfo

        self.now = datetime(2026, 10, 3, 12, tzinfo=ZoneInfo("America/Chicago"))

    def run_paid(self, client, database=None, *, live=True, limit=40):
        database = database or BillsPaidDB(client.event_log)
        counts = paid.run(limit, live, client=client, now=self.now, connect=lambda database=database: database)
        return counts, database

    def test_recurring_paid_uses_captured_formula_date_and_clears_last(self):
        page = paid_page()
        events = []
        client = PaidBillTracker(page, event_log=events)
        counts, database = self.run_paid(client)
        props = client.pages[page["id"]]["properties"]
        self.assertEqual(counts["advanced"], 1)
        self.assertEqual(props["Due Date"]["date"]["start"], "2026-10-10")
        self.assertEqual(props["Last Paid"]["date"]["start"], "2026-10-03")
        self.assertGreater(props["Next Due"]["formula"]["date"]["start"], "2026-10-10")
        self.assertFalse(props["Paid"]["checkbox"])
        self.assertEqual(client.writes, [("Last Paid", "Due Date"), ("Pay",)])
        self.assertEqual(props["Pay"]["select"]["name"], "Unpaid")  # the Paid tag goes back to Unpaid
        first_update = next(i for i, event in enumerate(events) if event[0] == "update")
        self.assertLess(next(i for i, event in enumerate(events) if event == ("ledger", "prepared")), first_update)
        self.assertEqual(json.loads(database.rows[page["id"]])["step"], "complete")

    def test_one_time_sets_inactive_without_advancing_due(self):
        page = paid_page(cycle="One Time")
        client = PaidBillTracker(page)
        counts, _ = self.run_paid(client)
        props = client.pages[page["id"]]["properties"]
        self.assertEqual(counts["one_time"], 1)
        self.assertEqual(props["Status"]["select"]["name"], "Inactive")
        self.assertEqual(props["Due Date"]["date"]["start"], "2026-10-01")
        self.assertEqual(props["Last Paid"]["date"]["start"], "2026-10-03")
        self.assertFalse(props["Paid"]["checkbox"])
        self.assertEqual(client.writes, [("Last Paid", "Status"), ("Pay",)])

    def test_unsupported_or_unknown_cycles_and_missing_next_due_stay_checked(self):
        pages = [
            paid_page(page_id=f"00000000-0000-4000-8000-{i:012d}", cycle=cycle)
            for i, cycle in enumerate(("Lifetime", "4 Years", None), 1)
        ]
        pages.append(paid_page(page_id="00000000-0000-4000-8000-000000000004", next_due=None))
        client = PaidBillTracker(*pages)
        counts, _ = self.run_paid(client)
        self.assertEqual(counts["review"], 4)
        self.assertEqual(client.writes, [])
        self.assertTrue(all(p["properties"]["Pay"]["select"]["name"] == "Paid" for p in client.pages.values()))

    def test_dry_run_and_snapshot_never_update_notion_or_create_ledger_rows(self):
        page = paid_page()
        client = PaidBillTracker(page)
        counts = paid.run(
            40, False, client=client, now=self.now, connect=lambda: self.fail("dry run must not open the ledger")
        )
        self.assertEqual(counts["writes"], 0)
        self.assertEqual(client.writes, [])
        self.assertEqual(BillsPaidDB().rows, {})
        snapshot.run(40, True, client=client, now=self.now, connect=BillsSnapshotDB)
        self.assertEqual(client.writes, [])

    def test_incomplete_listing_and_duplicate_ids_fail_before_writes(self):
        page = paid_page()
        client = PaidBillTracker(page, responses=[{"results": [page], "has_more": True, "next_cursor": None}])
        with self.assertRaises(paid.PaidError) as caught:
            paid.run(40, True, client=client, now=self.now, connect=BillsPaidDB)
        self.assertEqual(str(caught.exception), "BILLS_PAGE_INCOMPLETE")
        self.assertEqual(client.writes, [])
        client = PaidBillTracker(page, responses=[{"results": [page, page], "has_more": False}])
        with self.assertRaises(paid.PaidError) as caught:
            paid.run(40, True, client=client, now=self.now, connect=BillsPaidDB)
        self.assertEqual(str(caught.exception), "BILLS_DUPLICATE_PAGE_ID")
        self.assertEqual(client.writes, [])

    def test_complete_queue_paginates_before_any_row_write(self):
        first, second = paid_page(), paid_page(page_id="22222222-2222-4222-8222-222222222222")
        client = PaidBillTracker(
            first,
            second,
            responses=[
                {"results": [first], "has_more": True, "next_cursor": "cursor-example"},
                {"results": [second], "has_more": False},
            ],
        )
        counts = paid.run(1, False, client=client, now=self.now)
        self.assertEqual(counts["paid_rows"], 2)
        self.assertEqual(counts["skipped"], 1)
        self.assertEqual(client.requests[1][1]["start_cursor"], "cursor-example")
        self.assertEqual(client.writes, [])

    def test_one_malformed_row_is_skipped_and_counted_and_the_rest_still_process(self):
        good = paid_page()
        odd = paid_page(page_id="33333333-3333-4333-8333-333333333333")
        del odd["properties"]["Status"]
        client = PaidBillTracker(good, odd)
        counts, _ = self.run_paid(client)
        self.assertEqual((counts["invalid"], counts["advanced"]), (1, 1))
        self.assertEqual(client.pages[good["id"]]["properties"]["Pay"]["select"]["name"], "Unpaid")
        self.assertEqual(client.pages[odd["id"]]["properties"]["Pay"]["select"]["name"], "Paid")

    def test_wrong_source_and_incomplete_error_are_fixed_codes(self):
        page = paid_page()
        page["parent"]["data_source_id"] = "22222222-2222-4222-8222-222222222222"
        client = PaidBillTracker(page)
        with self.assertRaises(paid.PaidError) as caught:
            paid.run(40, True, client=client, now=self.now, connect=BillsPaidDB)
        self.assertEqual(str(caught.exception), "BILLS_SOURCE_MISMATCH")
        self.assertNotIn("Example Systems", str(caught.exception))

    def test_formula_readback_mismatch_and_write_failure_leave_paid_checked(self):
        page = paid_page()
        client = PaidBillTracker(page, recalculate_formula=False)
        counts, _ = self.run_paid(client)
        self.assertEqual(counts["failed"], 1)
        self.assertEqual(client.pages[page["id"]]["properties"]["Pay"]["select"]["name"], "Paid")
        page = paid_page()
        client = PaidBillTracker(page)

        def fail_write(*_args, **_kwargs):
            raise RuntimeError("Example Systems 12.34")

        client.update_page_properties = fail_write
        counts, _ = self.run_paid(client)
        self.assertEqual(counts["failed"], 1)
        self.assertEqual(client.pages[page["id"]]["properties"]["Pay"]["select"]["name"], "Paid")
        self.assertNotIn("Example Systems", repr(counts))
        self.assertNotIn("12.34", repr(counts))

    def test_crash_after_steps_three_four_and_five_resumes_without_advancing_twice(self):
        scenarios = (
            ("after_step_3", None, True),
            ("after_step_4", "verified", False),
            ("after_step_5", "complete", False),
        )
        for label, fail_step, fail_read in scenarios:
            with self.subTest(step=label):
                page = paid_page()
                client = PaidBillTracker(page, fail_read_after_update=fail_read)
                database = BillsPaidDB(client.event_log, fail_step=fail_step)
                if fail_read:
                    counts, _ = self.run_paid(client, database)
                    self.assertEqual(counts["failed"], 1)
                else:
                    counts = paid.run(40, True, client=client, now=self.now, connect=lambda database=database: database)
                    self.assertEqual(counts["failed"], 1)
                due_after_crash = client.pages[page["id"]]["properties"]["Due Date"]["date"]["start"]
                self.assertEqual(due_after_crash, "2026-10-10")
                counts = paid.run(40, True, client=client, now=self.now, connect=lambda database=database: database)
                props = client.pages[page["id"]]["properties"]
                self.assertEqual(props["Due Date"]["date"]["start"], "2026-10-10")
                self.assertEqual(props["Pay"]["select"]["name"], "Unpaid")
                self.assertEqual(json.loads(database.rows[page["id"]])["step"], "complete")
                self.assertEqual(counts["failed"], 0)
                # A third pass is a no-op after acknowledgement.
                writes = len(client.writes)
                paid.run(40, True, client=client, now=self.now, connect=lambda database=database: database)
                self.assertEqual(len(client.writes), writes)

    def test_paid_ticked_again_on_the_same_day_is_review_not_a_second_advance(self):
        page = paid_page()
        client = PaidBillTracker(page)
        database = BillsPaidDB(client.event_log)
        self.run_paid(client, database)
        writes = len(client.writes)
        props = client.pages[page["id"]]["properties"]
        due = props["Due Date"]["date"]["start"]
        props["Pay"]["select"] = {"name": "Paid"}  # an accidental second tag, same day
        counts = paid.run(40, True, client=client, now=self.now, connect=lambda database=database: database)
        self.assertEqual((counts["review"], counts["advanced"], counts["failed"]), (1, 0, 0))
        self.assertEqual(len(client.writes), writes)
        self.assertEqual(props["Due Date"]["date"]["start"], due)
        self.assertEqual(props["Pay"]["select"]["name"], "Paid")  # left tagged for a person
        from datetime import timedelta

        counts = paid.run(
            40, True, client=client, now=self.now + timedelta(days=1), connect=lambda database=database: database
        )
        self.assertEqual(counts["advanced"], 1)  # the next day a tick is a new payment

    def test_per_run_cap_leaves_extra_commands_checked(self):
        pages = [paid_page(page_id=f"00000000-0000-4000-8000-{i:012d}") for i in range(1, 23)]
        client = PaidBillTracker(*pages)
        counts = paid.run(40, False, client=client, now=self.now)
        self.assertEqual(counts["paid_rows"], 22)
        self.assertEqual(counts["skipped"], 2)
        self.assertEqual(counts["advanced"], paid.MAX_LIMIT)
        self.assertEqual(client.writes, [])

    def test_unexpected_api_error_is_redacted(self):
        page = paid_page()
        client = PaidBillTracker(page, responses=[RuntimeError("Example Systems 12.34")])
        with self.assertRaises(paid.PaidError) as caught:
            paid.run(40, True, client=client, now=self.now, connect=BillsPaidDB)
        self.assertEqual(str(caught.exception), "BILLS_READ_FAILED")
        self.assertNotIn("Example Systems", str(caught.exception))
        self.assertNotIn("12.34", str(caught.exception))

    def test_page_update_helper_uses_single_non_retried_patch_and_only_requested_property(self):
        client = notion_adapter.Client(
            {"NOTION_BILLS_TOKEN": "synthetic-token", "NOTION_BILLS_DATA_SOURCE_ID": PaidBillTracker.SOURCE},
            token_name="NOTION_BILLS_TOKEN",
            source_name="NOTION_BILLS_DATA_SOURCE_ID",
        )
        calls = []
        client.call_once = lambda method, path, body=None: calls.append((method, path, body)) or {}
        client.update_page_properties("11111111-1111-4111-8111-111111111111", {"Paid": {"checkbox": False}})
        self.assertEqual(
            calls, [("PATCH", "/pages/11111111111141118111111111111111", {"properties": {"Paid": {"checkbox": False}}})]
        )


class PayTagTests(unittest.TestCase):
    """the Pay tag (Unpaid, Paid, Auto) next to the legacy checkbox."""

    def setUp(self):
        from zoneinfo import ZoneInfo

        self.now = datetime(2026, 10, 3, 12, tzinfo=ZoneInfo("America/Chicago"))

    def go(self, client, database=None, now=None):
        database = database or BillsPaidDB(client.event_log)
        return paid.run(
            40, True, client=client, now=now or self.now, connect=lambda database=database: database
        ), database

    def props(self, client, page):
        return client.pages[page["id"]]["properties"]

    def test_the_paid_tag_advances_one_cycle_sets_last_paid_today_and_resets_to_unpaid(self):
        page = paid_page(paid=False, pay="Paid")
        client = PaidBillTracker(page)
        counts, _ = self.go(client)
        props = self.props(client, page)
        self.assertEqual((counts["advanced"], counts["failed"]), (1, 0))
        self.assertEqual(
            (props["Due Date"]["date"]["start"], props["Last Paid"]["date"]["start"], props["Pay"]["select"]["name"]),
            ("2026-10-10", "2026-10-03", "Unpaid"),
        )
        self.assertEqual(client.writes, [("Last Paid", "Due Date"), ("Pay",)])
        self.assertFalse(props["Paid"]["checkbox"])

    def test_auto_before_or_on_its_due_date_is_left_alone(self):
        for due in ("2026-10-03", "2026-10-05"):
            page = paid_page(paid=False, pay="Auto", due=due)
            client = PaidBillTracker(page)
            counts, _ = self.go(client)
            self.assertEqual((counts["auto_rows"], counts["advanced"], client.writes), (0, 0, []), due)

    def test_auto_after_its_due_date_advances_once_keeps_auto_and_last_paid_is_the_old_due_date(self):
        page = paid_page(paid=False, pay="Auto", due="2026-10-01")
        client = PaidBillTracker(page)
        counts, database = self.go(client)
        props = self.props(client, page)
        self.assertEqual((counts["auto_rows"], counts["advanced"], counts["failed"]), (1, 1, 0))
        self.assertEqual(
            (props["Due Date"]["date"]["start"], props["Last Paid"]["date"]["start"], props["Pay"]["select"]["name"]),
            ("2026-10-10", "2026-10-01", "Auto"),
        )
        self.assertEqual(client.writes, [("Last Paid", "Due Date")])
        self.assertEqual(json.loads(database.rows[page["id"]])["step"], "complete")
        writes = len(client.writes)
        counts, _ = self.go(client, database)
        self.assertEqual((counts["auto_rows"], counts["advanced"], len(client.writes)), (0, 0, writes))

    def test_auto_never_advances_twice_on_one_day_even_when_still_behind_after_one_cycle(self):
        page = paid_page(paid=False, pay="Auto", due="2026-07-01", next_due="2026-08-01")
        client = PaidBillTracker(page)
        counts, database = self.go(client)
        self.assertEqual(self.props(client, page)["Due Date"]["date"]["start"], "2026-08-01")
        writes = len(client.writes)
        counts, _ = self.go(client, database)
        self.assertEqual((counts["advanced"], counts["review"], len(client.writes)), (0, 1, writes))
        from datetime import timedelta

        counts, _ = self.go(client, database, now=self.now + timedelta(days=1))
        self.assertEqual(counts["advanced"], 1)  # one cycle per day, never two in a run

    def test_auto_resumes_after_a_crash_without_advancing_twice_and_keeps_the_tag(self):
        page = paid_page(paid=False, pay="Auto", due="2026-10-01")
        client = PaidBillTracker(page)
        database = BillsPaidDB(client.event_log, fail_step="verified")
        counts = paid.run(40, True, client=client, now=self.now, connect=lambda database=database: database)
        self.assertEqual(counts["failed"], 1)
        counts, _ = self.go(client, database)
        props = self.props(client, page)
        self.assertEqual(
            (counts["failed"], props["Due Date"]["date"]["start"], props["Pay"]["select"]["name"]),
            (0, "2026-10-10", "Auto"),
        )
        self.assertEqual(json.loads(database.rows[page["id"]])["step"], "complete")

    def test_auto_whose_formula_date_is_not_after_the_due_date_or_whose_cycle_is_one_time_is_never_written(self):
        stuck = paid_page(
            page_id="00000000-0000-4000-8000-000000000001",
            paid=False,
            pay="Auto",
            due="2026-10-01",
            next_due="2026-10-01",
        )
        once = paid_page(
            page_id="00000000-0000-4000-8000-000000000002", paid=False, pay="Auto", due="2026-10-01", cycle="One Time"
        )
        client = PaidBillTracker(stuck, once)
        counts, _ = self.go(client)
        self.assertEqual((counts["advanced"], counts["one_time"], client.writes), (0, 0, []))
        self.assertEqual(counts["review"], 1)

    def test_an_active_bill_with_no_tag_gets_unpaid_and_an_inactive_one_does_not(self):
        empty = paid_page(page_id="00000000-0000-4000-8000-000000000001", pay=None)
        inactive = paid_page(page_id="00000000-0000-4000-8000-000000000002", pay=None, status="Inactive")
        client = PaidBillTracker(empty, inactive)
        dry = paid.run(40, False, client=client, now=self.now)
        self.assertEqual((dry["backfilled"], client.writes), (1, []))
        counts, _ = self.go(client)
        self.assertEqual((counts["backfilled"], client.writes), (1, [("Pay",)]))
        self.assertEqual(self.props(client, empty)["Pay"]["select"]["name"], "Unpaid")
        self.assertIsNone(self.props(client, inactive)["Pay"]["select"])

    def test_a_missing_or_retyped_pay_column_stops_the_run_with_the_fixed_code_before_any_write(self):
        for label, change in (
            ("missing", lambda p: p["properties"].pop("Pay")),
            ("retyped", lambda p: p["properties"]["Pay"].update({"type": "checkbox", "checkbox": False})),
        ):
            page = paid_page()
            change(page)
            client = PaidBillTracker(page)
            with self.assertRaises(paid.PaidError) as caught:
                paid.run(40, True, client=client, now=self.now, connect=BillsPaidDB)
            self.assertEqual((str(caught.exception), client.writes), ("BILLS_PAY_PROPERTY_INVALID", []), label)

    def test_dry_run_counts_the_pay_work_and_writes_nothing(self):
        pages = [
            paid_page(page_id="00000000-0000-4000-8000-000000000001", paid=False, pay="Paid"),
            paid_page(page_id="00000000-0000-4000-8000-000000000002", paid=False, pay="Auto", due="2026-10-01"),
        ]
        client = PaidBillTracker(*pages)
        counts = paid.run(
            40, False, client=client, now=self.now, connect=lambda: self.fail("dry run must not open the ledger")
        )
        self.assertEqual(
            (counts["paid_rows"], counts["auto_rows"], counts["advanced"], counts["writes"], client.writes),
            (1, 1, 2, 0, []),
        )
