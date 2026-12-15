"""The live readers for the personal graph: fake Notion and gateway reads, and a real loopback server for the gateway restart (GatewayRestart)."""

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


class GatewayRestart(unittest.TestCase):
    """The calendar read over a real loopback HTTP server through the real `gateway_read`: a server that is down for a moment (a gateway deploy
    restarts it) or answers `google_unavailable` once is waited out, and a server that stays down still stops the load with SOURCE_INCOMPLETE."""

    def setUp(self):
        import socket

        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            self.port = probe.getsockname()[1]
        self.calls, self.unavailable_once, self.server = [], set(), None

    def tearDown(self):
        if self.server:
            self.server.shutdown()
            self.server.server_close()

    def start(self):
        import json
        import threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        test = self

        class Gateway(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                day = body["params"]["arguments"]["arguments"]["time_min"]
                test.calls.append(day)
                if day in test.unavailable_once:
                    test.unavailable_once.discard(day)
                    reply = {"ok": False, "error": "google_unavailable"}
                else:
                    reply = {"ok": True, "data": {"results": [{"id": "e-" + day[:10]}], "has_more": False}}
                text = json.dumps({"result": {"content": [{"text": json.dumps(reply)}]}}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(text)))
                self.end_headers()
                self.wfile.write(text)

            def log_message(self, *_):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", self.port), Gateway)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def read(self):
        return live.retrying(live.gateway_read("key", url=f"http://127.0.0.1:{self.port}/mcp"))

    def test_a_gateway_that_restarts_mid_read_is_waited_out_and_every_day_is_read(self):
        import threading
        from unittest.mock import patch

        threading.Timer(0.5, self.start).start()  # down when the read starts, up half a second later
        with patch.object(live, "RETRY_WAITS", (1, 1)):
            events = live.calendar_events(self.read(), NOW, {"calendar_days_truncated": 0})
        self.assertEqual(len(events), live.DAYS_BACK + live.DAYS_AHEAD)
        self.assertEqual(len(self.calls), live.DAYS_BACK + live.DAYS_AHEAD)

    def test_one_google_unavailable_answer_is_tried_again(self):
        from unittest.mock import patch

        self.start()
        self.unavailable_once.add(
            (NOW.replace(hour=0) - live.timedelta(days=live.DAYS_BACK - 3)).strftime("%Y-%m-%dT%H:%M:%SZ")
        )
        with patch.object(live, "RETRY_WAITS", (0.1,)):
            events = live.calendar_events(self.read(), NOW, {"calendar_days_truncated": 0})
        self.assertEqual(len(events), live.DAYS_BACK + live.DAYS_AHEAD)
        self.assertEqual(len(self.calls), live.DAYS_BACK + live.DAYS_AHEAD + 1)

    def test_a_gateway_that_stays_down_still_stops_the_load(self):
        from unittest.mock import patch

        with patch.object(live, "RETRY_WAITS", (0.1, 0.1)), self.assertRaises(SourceError) as stop:
            live.calendar_events(self.read(), NOW, {"calendar_days_truncated": 0})
        self.assertEqual(str(stop.exception), "SOURCE_INCOMPLETE")
