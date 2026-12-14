"""The live readers for the personal graph, with fake Notion and gateway reads (no network)."""

from datetime import datetime, timezone
import unittest

from lifeos.platform.graph import graph_life_live as live
from lifeos.platform.graph.graph_sources import SourceError
from tests.platform.test_graph_life_sources import LEDGER, OUTREACH, TODAY

NOW = datetime(2026, 11, 30, 18, 0, tzinfo=timezone.utc)


class Reads(unittest.TestCase):
    def test_gateway_read_routes_memory_recall_directly_and_keeps_other_reads_on_buzz_read(self):
        import json

        calls = []

        class Reply:
            def __enter__(self):
                return self

            def __exit__(self, *_):
                return False

            def read(self):
                return b'{"result":{"content":[{"text":"{\\"ok\\":true}"}]}}'

        def opener(request, timeout):
            calls.append((json.loads(request.data), timeout))
            return Reply()

        read = live.gateway_read("key", opener=opener)
        memory_arguments = {"workspace": "Personal", "query": "count"}
        read("memory_recall", memory_arguments)
        normal_arguments = {"community": "buzz-production"}
        read("list_channels", normal_arguments)

        self.assertEqual(calls[0][0]["params"], {"name": "memory_recall", "arguments": memory_arguments})
        self.assertEqual(
            calls[1][0]["params"],
            {"name": "buzz_read", "arguments": {"operation": "list_channels", "arguments": normal_arguments}},
        )

    def test_a_paged_query_collects_every_row_and_sends_the_stage_filter_to_the_ledger_only(self):
        seen = []

        def query(source, body):
            seen.append((source, body))
            if source == "ledger" and "start_cursor" not in body:
                return {"results": LEDGER[:2], "has_more": True, "next_cursor": "c2"}
            return {"results": LEDGER[2:] if source == "ledger" else OUTREACH, "has_more": False}

        excluded = {}
        nodes, edges = live.live_life_records(query, "ledger", "outreach", None, TODAY, NOW, excluded)
        self.assertIn("filter", seen[0][1])
        self.assertNotIn("filter", seen[-1][1])
        self.assertEqual((excluded["life_ledger_configured"], excluded["life_calendar_configured"]), (1, 0))
        self.assertTrue(nodes and edges)

    def test_a_source_that_is_not_configured_is_left_out_and_counted(self):
        excluded = {}
        nodes, edges = live.live_life_records(lambda *_: {"results": []}, "", "", None, TODAY, NOW, excluded)
        self.assertEqual([n["kind"] for n in nodes], ["Goal"])
        self.assertEqual(edges, [])
        self.assertEqual((excluded["life_ledger_configured"], excluded["life_outreach_configured"]), (0, 0))

    def test_the_calendar_is_read_one_day_at_a_time_and_a_full_day_is_counted_not_failed(self):
        calls = []

        def read(operation, arguments):
            calls.append((operation, arguments))
            return {"ok": True, "data": {"results": [], "has_more": len(calls) == 2}}

        excluded = {"calendar_days_truncated": 0}
        live.calendar_events(read, NOW, excluded)
        self.assertEqual(len(calls), live.DAYS_BACK + live.DAYS_AHEAD)
        self.assertTrue(all(c[0] == "calendar_events" and c[1]["account"] == "personal" for c in calls))
        self.assertEqual(excluded["calendar_days_truncated"], 1)

    def test_a_calendar_reply_of_the_wrong_shape_or_a_query_past_the_bound_is_incomplete(self):
        with self.assertRaises(SourceError):
            live.calendar_events(lambda *_: {"ok": False}, NOW, {"calendar_days_truncated": 0})
        with self.assertRaises(SourceError):
            live.query_all(lambda *_: {"results": [], "has_more": True, "next_cursor": "x"}, "s")


class Load(unittest.TestCase):
    def test_the_personal_load_holds_the_job_search_records_and_no_build_record(self):
        from datetime import timedelta

        from lifeos.platform.graph import graph_index as gi, graph_life_sources as life
        from tests.platform.test_graph_index import T0
        from tests.platform.test_graph_real import records, run_cli

        client, store = gi.MemoryClient(), gi.MemoryStore()

        def fake_life(environ, excluded, now):
            return life.life_records(LEDGER, OUTREACH, [], TODAY, excluded)

        code, _ = run_cli(
            ["--source", "real", "--apply", "--live", "--ns", "prod"],
            client=client,
            store=store,
            records=records,
            environ={"GI3_PROD_LOAD_APPROVED": "1"},
            life=fake_life,
        )
        self.assertEqual(code, 0)
        nodes, _edges = gi.serve(client, store, gi.NS_PROD, T0 + timedelta(hours=1))
        kinds = {n["kind"] for n in nodes.values()}
        self.assertTrue({"Company", "Role", "Person", "Page", "Goal"} <= kinds)
        self.assertFalse(kinds & {"Ticket", "PullRequest", "Proof", "Requirement", "Agent", "Tool", "Host"})
