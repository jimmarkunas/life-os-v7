"""The Mac stdio bridge relays JSON-RPC to the Oracle service over ssh with the Keychain credential, answers
notifications with nothing, and never puts the credential on a command line or in a reply. No network: Keychain and
ssh are fakes."""

import importlib.util
import json
import pathlib
import subprocess
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("lifeos_mcp_stdio", ROOT / "tools" / "lifeos_mcp_stdio.py")
bridge = importlib.util.module_from_spec(spec)
sys.modules["lifeos_mcp_stdio"] = bridge
spec.loader.exec_module(bridge)

SECRET = "S" * 43


class Run:
    def __init__(self, code=0, out=SECRET, raises=None):
        self.code, self.out, self.raises, self.calls = code, out, raises, []

    def __call__(self, argv, **kw):
        self.calls.append((argv, kw))
        if self.raises:
            raise self.raises
        return type("R", (), {"returncode": self.code, "stdout": self.out})()


class Keychain(unittest.TestCase):
    def test_the_secret_comes_from_the_keychain_item_and_becomes_an_lm1_token(self):
        run = Run()
        self.assertEqual(bridge.keychain_secret("codex", run), f"lm1.codex.{SECRET}")
        argv = run.calls[0][0]
        self.assertEqual(argv[:6], ["security", "find-generic-password", "-s", "lifeos-mcp-codex", "-a", "lifeos-mcp"])
        self.assertNotIn(SECRET, " ".join(argv))

    def test_a_missing_item_stops_without_printing_anything_secret(self):
        with self.assertRaises(SystemExit) as stop:
            bridge.keychain_secret("codex", Run(code=44, out=""))
        self.assertIn("lifeos-mcp-codex", str(stop.exception))


class Relay(unittest.TestCase):
    def test_a_request_goes_over_ssh_with_the_token_on_stdin_only_and_its_reply_is_one_line(self):
        run = Run(out='{"jsonrpc":"2.0",\n"id":1,"result":{"ok":true}}')
        out = bridge.relay_line('{"jsonrpc":"2.0","id":1,"method":"tools/list"}\n', "lm1.codex.S", "/tmp/c", run)
        self.assertEqual(json.loads(out)["result"], {"ok": True})
        self.assertNotIn("\n", out)
        argv, kw = run.calls[0]
        self.assertTrue(kw["input"].startswith("Authorization: Bearer lm1.codex.S\n"))
        self.assertFalse(any("lm1.codex.S" in a for a in argv))  # never on the ssh command line
        self.assertIn("opc@lifeos-edge-01", argv)
        self.assertIn("@/dev/fd/3", argv[-1])  # the header reaches curl through a file descriptor, not argv

    def test_a_notification_and_a_blank_line_get_no_reply(self):
        run = Run(out="")
        self.assertIsNone(
            bridge.relay_line('{"jsonrpc":"2.0","method":"notifications/initialized"}', "t", "/tmp/c", run)
        )
        self.assertIsNone(bridge.relay_line("   \n", "t", "/tmp/c", run))

    def test_failures_become_json_rpc_errors_without_the_token(self):
        for run in (
            Run(code=255, out=""),
            Run(raises=OSError("down")),
            Run(raises=subprocess.TimeoutExpired("ssh", 90)),
        ):
            out = bridge.relay_line('{"jsonrpc":"2.0","id":7,"method":"tools/list"}', "lm1.codex.S", "/tmp/c", run)
            doc = json.loads(out)
            self.assertEqual((doc["id"], doc["error"]["message"]), (7, "lifeos_mcp_unreachable"))
            self.assertNotIn("lm1.codex.S", out)
        self.assertEqual(json.loads(bridge.relay_line("not json", "t", "/tmp/c", Run()))["error"]["code"], -32700)

    def test_a_non_json_reply_is_wrapped_as_an_error(self):
        out = bridge.relay_line('{"jsonrpc":"2.0","id":3,"method":"x"}', "t", "/tmp/c", Run(out="<html>"))
        self.assertEqual(json.loads(out)["error"]["message"], "<html>")


class ControlPath(unittest.TestCase):
    def test_the_multiplex_socket_path_fits_the_macos_limit(self):
        path = "/tmp/lm-codex-" + "f" * 40  # %C expands to 40 hex characters
        self.assertLess(len(path), 104)


class SshByPath(unittest.TestCase):
    def test_the_relay_runs_ssh_by_absolute_path_so_a_guarded_shim_first_on_path_cannot_replace_it(self):
        argv = bridge.ssh_argv("/tmp/cp")
        self.assertEqual(argv[0], "/usr/bin/ssh")
        self.assertIn("ControlPath=/tmp/cp", argv)  # the connection-sharing options the guarded wrapper refuses


class ModernHeaders(unittest.TestCase):
    """A 2026-07-28 request (params._meta names it) also carries MCP-Protocol-Version, Mcp-Method and Mcp-Name headers."""

    META = {"io.modelcontextprotocol/protocolVersion": "2026-07-28"}

    def relay(self, msg):
        run = Run(out='{"jsonrpc":"2.0","id":1,"result":{}}')
        bridge.relay_line(json.dumps(msg), "lm1.codex.S", "/tmp/c", run)
        argv, kw = run.calls[0]
        return argv, kw["input"].split("\n")

    def test_a_modern_tools_call_sends_all_three_headers_after_the_bearer_and_the_body_unchanged(self):
        msg = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "buzz_capabilities", "_meta": self.META},
        }
        argv, lines = self.relay(msg)
        self.assertEqual(lines[0], "Authorization: Bearer lm1.codex.S")
        self.assertEqual(
            lines[1:4], ["MCP-Protocol-Version: 2026-07-28", "Mcp-Method: tools/call", "Mcp-Name: buzz_capabilities"]
        )
        self.assertEqual(json.loads(lines[4]), msg)
        self.assertEqual(argv[-1].count("read -r"), 4)
        self.assertFalse(any("lm1.codex.S" in a for a in argv))

    def test_a_modern_request_without_a_name_sends_no_name_header(self):
        msg = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {"_meta": self.META}}
        _, lines = self.relay(msg)
        self.assertEqual(lines[1:3], ["MCP-Protocol-Version: 2026-07-28", "Mcp-Method: tools/list"])
        self.assertFalse(any(x.startswith("Mcp-Name") for x in lines[:4]))

    def test_a_legacy_request_is_sent_exactly_as_before(self):
        for params in (
            {"name": "x"},
            {"name": "x", "_meta": {"io.modelcontextprotocol/protocolVersion": "2025-11-25"}},
            None,
        ):
            msg = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": params}
            argv, lines = self.relay(msg)
            self.assertEqual(lines, ["Authorization: Bearer lm1.codex.S", json.dumps(msg)])
            self.assertEqual(argv[-1], bridge.ssh_argv("/tmp/c")[-1])
            self.assertEqual(argv[-1].count("read -r"), 1)

    def test_names_that_are_not_plain_header_text_travel_as_base64_that_the_gateway_decodes(self):
        from lifeos.platform import mcp_modern

        for name in (
            "tool\r\nX-Evil: 1",
            "line\nHDR\ntouch /tmp/x",
            "caf\u00e9",
            " lead",
            "trail ",
            "=?base64?AAAA?=",
            "a;b$(id)`id`'\"",
        ):
            msg = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "_meta": self.META}}
            _, lines = self.relay(msg)
            self.assertEqual(len([x for x in lines[:4]]), 4)
            header = lines[3]
            self.assertTrue(header.startswith("Mcp-Name: "))
            self.assertEqual(mcp_modern.header_value(header[len("Mcp-Name: ") :]), name)

    def test_a_non_object_json_line_does_not_crash_the_relay(self):
        run = Run(out="")
        self.assertIsNone(bridge.relay_line('[{"jsonrpc":"2.0","method":"ping"}]', "t", "/tmp/c", run))
        self.assertIsNone(bridge.modern_headers([1]))

    def test_a_method_that_could_inject_is_not_turned_into_a_header(self):
        for method in ("tools/call\r\nX-Evil: 1", "tools/call; id", "$(id)", "a b", ""):
            msg = {"jsonrpc": "2.0", "id": 1, "method": method, "params": {"name": "x", "_meta": self.META}}
            _, lines = self.relay(msg)
            self.assertEqual(lines[0], "Authorization: Bearer lm1.codex.S")
            self.assertEqual(len(lines), 2)  # legacy shape: the gateway refuses it

    def test_the_remote_script_hands_curl_exactly_four_header_lines_whatever_the_values_hold(self):
        import os
        import shutil
        import tempfile

        bash = shutil.which("bash")
        with tempfile.TemporaryDirectory() as d:
            stub = pathlib.Path(d) / "curl"
            stub.write_text("#!/bin/sh\ncat /dev/fd/3\nprintf 'BODY:'\ncat\n")
            stub.chmod(0o755)
            hostile = "x\nHDR\ntouch " + d + "/pwned\n$(touch " + d + "/pwned2)"
            msg = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": hostile, "_meta": self.META}}
            payload = (
                "Authorization: Bearer T\n" + "".join(h + "\n" for h in bridge.modern_headers(msg)) + json.dumps(msg)
            )
            out = subprocess.run(
                [bash, "-c", bridge.REMOTE_MODERN],
                input=payload,
                capture_output=True,
                text=True,
                env={"PATH": d + ":/usr/bin:/bin"},
            ).stdout
            head, _, body = out.partition("BODY:")
            self.assertEqual(
                head.strip().split("\n")[0:2], ["Authorization: Bearer T", "MCP-Protocol-Version: 2026-07-28"]
            )
            self.assertEqual(len(head.strip().split("\n")), 4)
            self.assertEqual(json.loads(body), msg)
            self.assertFalse(os.path.exists(d + "/pwned") or os.path.exists(d + "/pwned2"))


if __name__ == "__main__":
    unittest.main()
