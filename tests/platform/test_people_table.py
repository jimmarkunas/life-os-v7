"""The people table: each source's job writes only its own rows; the refresh reads only the table."""

import io
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta
from unittest.mock import patch

from lifeos.jobs import store
from lifeos.platform import people_table
from lifeos.platform.graph import graph_index as gi, graph_people_jobs as J, graph_people_sources as P
from tests.platform.test_graph_people_sources import sync

NOW = datetime(2026, 12, 15, 13, 0)  # Central wall clock


class MemoryTable:
    """The Table interface held in memory; the real one is proved against the Hostinger store in a live run."""

    def __init__(self):
        self.held, self.status = {}, {}

    def replace(self, source, rows, detail="", reason="", state="ok", now=None):
        self.held[source] = list(rows)
        self.status[source] = {
            "state": state,
            "reason": reason,
            "error": "",
            "last_success_ct": now,
            "last_attempt_ct": now,
            "rows": len(rows),
            "detail": detail,
        }

    def record(self, source, state, reason="", error="", detail="", now=None):
        old = self.status.get(source, {})
        self.status[source] = {
            "state": state,
            "reason": reason,
            "error": error,
            "last_success_ct": old.get("last_success_ct"),
            "last_attempt_ct": now,
            "rows": old.get("rows", 0),
            "detail": detail,
        }

    def statuses(self):
        return self.status

    def rows(self):
        return self.held


def row(source, name, email=""):
    return {"s": source, "name": name, "email": email, "company": "Acme", "day": "2026-12-01"}


class PeopleTable(unittest.TestCase):
    def test_a_job_replaces_only_its_own_rows_and_records_its_own_success(self):
        table = MemoryTable()
        table.replace("calendar", [row("calendar", "Alex Example")], now=NOW)
        with patch.object(P, "_granola_people", lambda read, day, ex: [row("granola", "Sam Sample")]):
            result = J.run_job("granola", table, read=lambda *a: None, now=NOW)
        self.assertEqual((result["state"], result["rows"]), ("ok", 1))
        self.assertEqual([r["name"] for r in table.held["calendar"]], ["Alex Example"])
        self.assertEqual(table.status["granola"]["last_success_ct"], NOW)

    def test_a_failed_job_keeps_the_last_good_rows_and_records_why_so_the_other_sources_still_land(self):
        table = MemoryTable()
        table.replace("gmail", [row("gmail", "Alex Example", "a@example.com")], now=NOW - timedelta(hours=1))
        table.replace("calendar", [row("calendar", "Sam Sample")], now=NOW)

        def broken(read, after, excluded):
            P._fail(excluded, "gmail", "time_cap")
            return []

        with patch.object(P, "_gmail_people", broken):
            result = J.run_job("gmail", table, read=lambda *a: None, now=NOW)
        self.assertEqual((result["state"], result["reason"]), ("error", "time_cap"))
        self.assertEqual(len(table.held["gmail"]), 1)  # the last good rows stay
        self.assertEqual(table.status["gmail"]["last_success_ct"], NOW - timedelta(hours=1))
        report, rows = J.source_report(table, NOW)
        by = {r["source"]: r for r in report}
        self.assertEqual((by["gmail"]["state"], by["gmail"]["reason"], by["gmail"]["rows"]), ("error", "time_cap", 1))
        self.assertEqual(by["calendar"]["state"], "ok")
        self.assertEqual(len(rows), 2)  # the refresh still gets both sources' rows

    def test_a_job_that_stopped_running_makes_its_source_stale_with_its_last_success_time(self):
        table = MemoryTable()
        table.replace("gmail", [row("gmail", "Alex Example", "a@example.com")], now=NOW - timedelta(hours=5))
        table.replace("calendar", [row("calendar", "Sam Sample")], now=NOW - timedelta(minutes=20))
        report, rows = J.source_report(table, NOW)
        by = {r["source"]: r for r in report}
        self.assertEqual((by["gmail"]["state"], by["gmail"]["reason"]), ("stale", "job_not_run"))
        self.assertEqual(by["gmail"]["fresh_ct"], "Dec 15 2026, 8:00 AM CT")
        self.assertEqual(by["calendar"]["state"], "ok")
        self.assertEqual(len(rows), 2)
        self.assertEqual(by["memory"]["state"], "unavailable")  # never run
        self.assertEqual(by["memory"]["fresh_ct"], "never")

    def test_linkedin_stale_data_is_stale_not_an_error_and_keeps_its_freshness_line(self):
        table = MemoryTable()

        def stale(day, excluded):
            P._fail(excluded, "linkedin", "stale")
            excluded["people_linkedin_status"] = "LinkedIn last updated Sep 5 2026"
            return []

        with patch.object(P, "_linkedin_people", stale):
            result = J.run_job("linkedin", table, now=NOW)
        self.assertEqual((result["state"], result["reason"]), ("stale", "stale"))
        report, _ = J.source_report(table, NOW)
        by = {r["source"]: r for r in report}
        self.assertEqual(
            (by["linkedin"]["state"], by["linkedin"]["detail"]), ("stale", "LinkedIn last updated Sep 5 2026")
        )

    def test_an_empty_contacts_push_never_wipes_the_held_contacts(self):
        table = MemoryTable()
        table.replace("contacts", [row("contacts", "Alex Example")], now=NOW)
        result = J.run_job("contacts", table, contacts=[], now=NOW)
        self.assertEqual((result["state"], result["reason"]), ("error", "no_rows"))
        self.assertEqual(len(table.held["contacts"]), 1)
        lines = ['{"s":"contacts","name":"Sam Sample","company":"Acme","email":"s@example.com","day":"2026-12-15"}']
        rows = J.contacts_from_lines(lines)
        self.assertEqual(J.run_job("contacts", table, contacts=rows, now=NOW)["rows"], 1)
        with self.assertRaises(P.SourceError):
            J.contacts_from_lines(['{"s":"gmail","name":"X Y","day":"2026-12-15"}'])

    def test_pushed_contacts_pass_the_refresh_row_check_and_become_people(self):
        table = MemoryTable()
        lines = [
            '{"s":"contacts","name":"Sam Sample","company":"Acme","email":"s@example.com","day":"2026-12-15"}',
            '{"s":"contacts","name":"Alex Example","company":"","email":"","day":"2026-12-15"}',
        ]
        J.run_job("contacts", table, contacts=J.contacts_from_lines(lines), now=NOW)
        excluded = {}
        nodes, _, report = J.table_people_records("2026-12-15", excluded, table, NOW)
        by = {r["source"]: r for r in report}
        self.assertEqual((by["contacts"]["state"], by["contacts"]["rows"]), ("ok", 2))
        self.assertEqual(excluded["people_live_records"], 2)
        self.assertTrue(nodes)

    def test_with_only_no_word_of_a_stale_or_unlisted_source_is_in_any_record(self):
        table, later = MemoryTable(), NOW + timedelta(days=30)
        table.replace("gmail", [row("gmail", "Sam Oldname", "s@example.com")], now=NOW)
        table.replace("memory", [row("memory", "Sam Memory", "m@example.com")], now=later)
        table.replace("contacts", [row("contacts", "Sam Sample", "s@example.com")], now=later)
        nodes, edges, report = J.table_people_records("2027-01-14", {}, table, later, only=("contacts", "gmail"))
        self.assertEqual({r["source"]: r["state"] for r in report}["gmail"], "stale")
        self.assertIn("Sam Sample", str(nodes))
        for old in ("Oldname", "Memory", "gmail:", "memory:"):
            self.assertNotIn(old, str((nodes, edges)))

    def test_an_old_export_is_read_for_the_named_source_and_keeps_its_own_date(self):
        table, later = MemoryTable(), NOW + timedelta(days=60)
        held = [row("linkedin", "Sam Sample")]
        table.replace("linkedin", held, reason="stale", state="partial", now=NOW)

        def read():
            nodes, edges, report = J.table_people_records(
                "2027-02-13", {}, table, later, only=("linkedin",), old_ok=("linkedin",)
            )
            return {r["source"]: r["state"] for r in report}["linkedin"], nodes, edges

        state, nodes, edges = read()
        self.assertEqual(state, "ok")
        self.assertIn("Sam Sample", str(nodes))
        self.assertEqual({e["ref"] for e in edges}, {"drive:people2-2026-12-01"})
        self.assertEqual({e["evidence_at"] for e in edges}, {"2026-12-01"})
        table.replace("contacts", [{**row("contacts", "Sam Sample"), "day": "2027-01-05"}], now=later)
        edges = J.table_people_records(
            "2027-02-13", {}, table, later, only=("contacts", "linkedin"), old_ok=("linkedin",)
        )[1]
        self.assertEqual(
            [(e["ref"].split(":")[0], e["evidence_at"]) for e in edges if e["type"] == "WORKS_AT"],
            [("contacts", "2027-01-05")],
        )
        for bad, why in (("error", "store_error"), ("partial", "import_unfinished")):
            table.record("linkedin", bad, why, now=later)
            self.assertNotIn("Sam Sample", str(read()[1]), bad)
        table.replace("linkedin", [], now=later)
        self.assertEqual(read()[1], [])

    def test_an_exception_in_a_reader_is_a_fixed_error_and_never_raises_out_of_the_job(self):
        table = MemoryTable()

        def boom(read, day, excluded):
            raise RuntimeError("private driver detail")

        with patch.object(P, "_memory_people", boom):
            result = J.run_job("memory", table, now=NOW)
        self.assertEqual((result["state"], result["reason"]), ("error", "job_error"))
        self.assertEqual(table.status["memory"]["error"], "RuntimeError")

    def test_the_refresh_reads_only_the_table_and_prints_one_status_per_source_without_names(self):
        table = MemoryTable()
        for source in people_table.SOURCES:
            table.replace(source, [row(source, f"Alex {source.title()}", f"{source}@example.com")], detail="x", now=NOW)
        output = io.StringIO()

        def no_source_call(*a, **k):
            raise AssertionError("the refresh called a source")

        with (
            patch.object(sync, "real_records_live", return_value=([], [], {})),
            patch.object(sync, "life_records_live", return_value=([], [])),
            patch.object(sync, "jfm_records_live", return_value=([], [])),
            patch.object(sync.graph_life_live, "gateway_read", no_source_call),
            patch.object(J.people_table, "Table", lambda: table),
            patch.object(J.people_table, "now_ct", lambda: NOW),
            patch.object(P, "_calendar_people", no_source_call),
            patch.object(P, "_gmail_people", no_source_call),
            redirect_stdout(output),
        ):
            result = sync.main(
                ["--source", "real", "--ns", "prod"],
                client=gi.MemoryClient(),
                store=gi.MemoryStore(),
                now=lambda: datetime(2026, 12, 15, 19),
                environ={},
            )
        self.assertEqual(result, 0)
        report = output.getvalue()
        for source in people_table.SOURCES:
            self.assertIn(f'"source": "{source}"', report)
        self.assertIn('"state": "ok"', report)
        self.assertNotIn("Alex", report)
        self.assertNotIn("@example.com", report)

    def test_a_refresh_retires_people_it_no_longer_builds_and_one_that_built_none_keeps_them(self):
        client, store = gi.MemoryClient(), gi.MemoryStore()

        def refresh(rows):
            table = MemoryTable()
            if rows:
                table.replace("contacts", rows, detail="x", now=NOW)
            with (
                patch.object(sync, "real_records_live", return_value=([], [], {})),
                patch.object(sync, "life_records_live", return_value=([], [])),
                patch.object(sync, "jfm_records_live", return_value=([], [])),
                patch.object(J.people_table, "Table", lambda: table),
                patch.object(J.people_table, "now_ct", lambda: NOW),
                redirect_stdout(io.StringIO()),
            ):
                code = sync.main(
                    ["--source", "real", "--ns", "prod", "--apply"],
                    client=client,
                    store=store,
                    now=lambda: datetime(2026, 12, 15, 19),
                    environ={},
                )
            self.assertEqual(code, 0)
            nodes = client.read_namespace("gi3-prod-v1")[0].values()
            return {n["name"]: n["suppressed"] for n in nodes if n["kind"] == "Person"}

        both = [row("contacts", "Alex Example", "a@example.com"), row("contacts", "Sam Sample", "s@example.com")]
        self.assertEqual(refresh(both), {"Alex Example": False, "Sam Sample": False})
        people = refresh(both[:1])  # Sam is no longer built: suppressed, never deleted, so it can be restored
        self.assertEqual(people, {"Alex Example": False, "Sam Sample": True})
        self.assertEqual(refresh([]), people)  # a run that built no people (an empty table) retires nothing

    def test_both_tables_are_in_the_store_registry_so_every_agent_finds_them(self):
        self.assertIn(people_table.CREATE, store.SCHEMA)
        self.assertIn(people_table.CREATE_STATUS, store.SCHEMA)
        self.assertIn(people_table.TABLE, store.TABLES)
        self.assertIn(people_table.STATUS, store.TABLES)


if __name__ == "__main__":
    unittest.main()
