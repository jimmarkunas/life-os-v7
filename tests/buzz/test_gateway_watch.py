"""deploy/buzz-mcp/gateway-watch with a fake systemctl, an in-process fake port and a fake alert command."""

import importlib.machinery
import importlib.util
import io
import os
import tempfile
import threading
import unittest
from contextlib import redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

SCRIPT = Path(__file__).resolve().parents[2] / "deploy/buzz-mcp/gateway-watch"


def load():
    loader = importlib.machinery.SourceFileLoader("gateway_watch", str(SCRIPT))
    spec = importlib.util.spec_from_loader("gateway_watch", loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


class Port(ThreadingHTTPServer):
    def __init__(self, status):
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(status)
                self.end_headers()

            def log_message(self, *args):
                pass

        super().__init__(("127.0.0.1", 0), Handler)
        threading.Thread(target=lambda: self.serve_forever(poll_interval=0.01), daemon=True).start()


class GatewayWatch(unittest.TestCase):
    def setUp(self):
        self.gw = load()
        self.state = tempfile.mkdtemp()
        self.sent = []
        self.active = {"lifeos-buzz-mcp": True, "tailscaled-buzz": True}

    def run_check(self, status=401, alert_ok=True, port=True):
        server = Port(status)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.gw.HOST, self.gw.PORT = "127.0.0.1", server.server_address[1] if port else 1

        def fake_alert(subject, details, urgency):
            self.sent.append((subject, details, urgency))
            return alert_ok

        out = io.StringIO()
        with (
            mock.patch.object(self.gw, "unit_active", lambda unit: self.active[unit]),
            mock.patch.object(self.gw, "alert", fake_alert),
            redirect_stdout(out),
        ):
            code = self.gw.check(self.state)
        return code, out.getvalue().strip()

    def test_all_good_is_one_ok_line_and_no_alert(self):
        self.assertEqual(self.run_check(), (0, "ok"))
        self.assertEqual(self.sent, [])

    def test_first_failure_sends_one_now_alert_and_a_continuing_failure_sends_nothing(self):
        self.active["lifeos-buzz-mcp"] = False
        code, line = self.run_check()
        self.assertEqual((code, line), (1, "down lifeos-buzz-mcp"))
        self.assertEqual([(s, u) for s, _, u in self.sent], [("Buzz gateway down", "Now")])
        self.assertEqual(self.run_check(), (1, "down lifeos-buzz-mcp"))
        self.assertEqual(len(self.sent), 1)

    def test_recovery_updates_the_same_subject_once_with_fyi_and_clears_the_marker(self):
        self.active["tailscaled-buzz"] = False
        self.run_check()
        self.active["tailscaled-buzz"] = True
        self.assertEqual(self.run_check(), (0, "recovered"))
        self.assertEqual(
            [(s, u) for s, _, u in self.sent], [("Buzz gateway down", "Now"), ("Buzz gateway down", "FYI")]
        )
        self.assertEqual(self.run_check(), (0, "ok"))
        self.assertEqual(len(self.sent), 2)

    def test_a_wrong_answer_or_a_closed_port_is_a_loopback_failure(self):
        self.assertEqual(self.run_check(status=200), (1, "down loopback_401"))
        os.remove(os.path.join(self.state, "down"))
        self.assertEqual(self.run_check(port=False), (1, "down loopback_401"))

    def test_a_failed_alert_is_said_but_never_hides_the_result(self):
        self.active["lifeos-buzz-mcp"] = False
        self.assertEqual(self.run_check(alert_ok=False), (1, "down lifeos-buzz-mcp alert_failed"))

    def test_details_carry_only_check_names(self):
        self.active["lifeos-buzz-mcp"] = self.active["tailscaled-buzz"] = False
        self.run_check()
        details = self.sent[0][1]
        self.assertIn("lifeos-buzz-mcp, tailscaled-buzz", details)
        self.assertNotIn("Bearer", details)

    def test_main_needs_the_check_word_and_the_unit_state_directory(self):
        out = io.StringIO()
        with mock.patch.dict(os.environ, {}, clear=False), redirect_stdout(out):
            os.environ.pop("STATE_DIRECTORY", None)
            self.assertEqual(self.gw.main(["gateway-watch", "check"]), 2)
            self.assertEqual(self.gw.main(["gateway-watch"]), 2)

    def test_usage_counts_only_wake_lines_per_central_day(self):
        import datetime
        import zoneinfo

        now = datetime.datetime.now(zoneinfo.ZoneInfo("America/Chicago")).replace(hour=12, minute=0)
        stamp = now.timestamp()
        wake = '{"tool":"buzz_watch","outcome":"wake"}'
        other = '{"tool":"buzz_watch","outcome":"refused"}'
        text = "\n".join(
            [f"{stamp} h python3[1]: {wake}", f"{stamp} h python3[1]: {wake}", f"{stamp} h python3[1]: {other}", "junk"]
        )
        days = self.gw.wake_days(text, 2)
        self.assertEqual(sorted(days.values()), [0, 2])
        self.assertEqual(days[now.date()], 2)


if __name__ == "__main__":
    unittest.main()
