"""MCP 2026-07-28 beside the legacy protocol on the one /mcp endpoint, over the real loopback server: modern
discovery, list and call, the events methods through the same store, header and version refusals, and the legacy
handshake (including 2025-11-25) unchanged. Synthetic secrets, a fake receiver and a fake resolver only."""

import base64
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from lifeos.buzz import mcp as buzz_mcp
from lifeos.platform.buzz import buzz_events as ev
from lifeos.platform import mcp_modern as M
from tests.buzz.test_events import CHAN, EVENT, MASTER, PK, SUB, Net
from tests.buzz.test_remote_mcp import USERS as HTTP_USERS
from tests.buzz.test_remote_mcp import Server, token

LIFE_OS = {**EVENT, "community": "life-os"}  # the HTTP test user signs in for life-os and bytalos
META = {
    M.META: M.MODERN,
    "io.modelcontextprotocol/clientInfo": {"name": "synthetic-client", "version": "1.0.0"},
    "io.modelcontextprotocol/clientCapabilities": {},
}


class Era(Server):
    def setUp(self):
        self.start()
        self.net, self.log = Net(), []
        self.events = ev.Events(
            ev.Store(Path(tempfile.mkdtemp()) / "e.json"), ev.Vault(MASTER), ["chatgpt"], ["claude-code"], [("life-os", CHAN)],
            {"user-chatgpt": HTTP_USERS["user-chatgpt"]}, {("chatgpt", "life-os"): PK}, self.log.append,
            post=self.net, resolve=lambda h: ["93.184.216.34"], spawn=lambda fn: fn(),
        )  # fmt: skip
        buzz_mcp.EVENTS["on"] = self.events
        self.addCleanup(buzz_mcp.EVENTS.clear)
        self.gpt, self.claude = token(sub="user-chatgpt"), token(sub="user-claude")

    def modern(self, tok, method, params=None, id=1, name=None, **over):
        """A 2026-07-28 request with the headers the transport page requires; `over` replaces or adds any header."""
        hdr = {"MCP_Protocol_Version": M.MODERN, "Mcp_Method": method, **({"Mcp_Name": name} if name else {}), **over}
        body = {"jsonrpc": "2.0", "id": id, "method": method, "params": {**(params or {}), "_meta": META}}
        status, raw, _ = self.req("POST", "/mcp", body, tok, **hdr)
        return status, json.loads(raw) if raw else None


class Discovery(Era):
    def test_discover_names_the_versions_the_server_serves_and_the_events_only_for_the_events_client(self):
        status, out = self.modern(self.gpt, "server/discover")
        res = out["result"]
        self.assertEqual((status, res["resultType"]), (200, "complete"))
        self.assertEqual(res["supportedVersions"][0], M.MODERN)
        self.assertEqual((res["ttlMs"], res["cacheScope"]), (60000, "private"))  # both required by the official schema
        self.assertIn("2025-06-18", res["supportedVersions"])
        self.assertEqual(res["capabilities"], {"tools": {}, "events": {}})
        self.assertEqual(res["_meta"][M.SERVER_INFO]["name"], "life-os-buzz-bridge")
        other = self.modern(self.claude, "server/discover")[1]["result"]
        self.assertEqual(other["capabilities"], {"tools": {}})

    def test_discover_declares_resources_only_for_the_watch_client_while_the_watch_is_on(self):
        from lifeos.platform.buzz import buzz_watch as bw

        hub = bw.Hub("/nonexistent/watch.json", ["chatgpt"], ["claude-code"], [], {}, lambda r: None)
        bw.STATE["hub"] = hub
        self.addCleanup(bw.STATE.update, hub=None)
        self.assertEqual(self.modern(self.gpt, "server/discover")[1]["result"]["capabilities"]["resources"], {})
        self.assertNotIn("resources", self.modern(self.claude, "server/discover")[1]["result"]["capabilities"])

    def test_discover_needs_sign_in_like_every_other_call(self):
        self.assertEqual(self.modern(None, "server/discover")[0], 401)

    def test_a_modern_client_lists_and_calls_the_frozen_tools_with_resultType(self):
        status, out = self.modern(self.gpt, "tools/list")
        names = [t["name"] for t in out["result"]["tools"]]
        self.assertEqual((status, out["result"]["resultType"], "buzz_capabilities" in names), (200, "complete", True))
        self.assertEqual((out["result"]["ttlMs"], out["result"]["cacheScope"]), (60000, "private"))
        status, out = self.modern(
            self.gpt, "tools/call", {"name": "buzz_capabilities", "arguments": {}}, name="buzz_capabilities"
        )
        self.assertEqual((status, out["result"]["resultType"], out["result"]["isError"]), (200, "complete", False))
        self.assertIn("contract", json.loads(out["result"]["content"][0]["text"]))


class Routed(Era):
    """The calls that are answered before the normal path (day_snapshot, the retired memory alias) are modern replies too."""

    def test_day_snapshot_answers_a_modern_client_exactly_as_it_answers_a_legacy_one(self):
        call = {"name": "day_snapshot", "arguments": {}}
        status, modern = self.modern(self.gpt, "tools/call", call, name="day_snapshot")
        legacy = self.rpc(self.gpt, "tools/call", call)[1]
        self.assertEqual((status, modern["result"]["resultType"]), (200, "complete"))
        text = modern["result"]["content"][0]["text"]
        self.assertEqual(text, legacy["result"]["content"][0]["text"])  # its own loopback calls stay legacy-era
        self.assertIn("access_denied", text)  # a source answered with its own code, so the loopback calls reached it

    def test_the_retired_memory_alias_refusal_carries_resultType_for_a_modern_client(self):
        call = {"name": "buzz_read", "arguments": {"operation": "memory_recall"}}
        status, out = self.modern(self.gpt, "tools/call", call, name="buzz_read")
        self.assertEqual((status, out["result"]["resultType"], out["result"]["isError"]), (200, "complete", True))
        self.assertIn("use_memory_tool", out["result"]["content"][0]["text"])

    def test_discover_leaves_one_names_only_audit_line_and_a_modern_initialize_is_not_a_method(self):
        self.modern(self.gpt, "server/discover")
        lines = [a for a in self.audit if a.get("tool") == "server/discover"]
        self.assertEqual(len(lines), 1)
        self.assertEqual(
            (lines[0]["asked_version"], lines[0]["client_name"], lines[0]["events_offered"], lines[0]["outcome"]),
            (M.MODERN, "synthetic-client", True, "ok"),
        )
        self.assertNotIn("instructions", json.dumps(lines[0]))
        status, out = self.modern(self.gpt, "initialize", {"protocolVersion": "2025-06-18"})
        self.assertEqual((status, out["error"]["code"]), (404, -32601))


class Encoding(Era):
    """Mcp-Name travels as plain header-safe ASCII or as =?base64?...?= when it cannot; both are compared after decoding."""

    def call(self, header):
        params = {"name": "buzz_capabilities", "arguments": {}}
        return self.modern(self.gpt, "tools/call", params, name=header)

    def test_every_supported_tool_name_is_plain_header_safe_ascii_so_no_client_needs_the_encoded_form(self):
        names = [t["name"] for t in self.modern(self.gpt, "tools/list")[1]["result"]["tools"]]
        self.assertTrue(names)
        for name in names:
            self.assertRegex(name, r"^[A-Za-z0-9_.-]+$")
            self.assertFalse(name.startswith("=?base64?"))

    def test_the_encoded_form_is_decoded_before_the_comparison(self):
        encode = lambda text: "=?base64?" + base64.b64encode(text.encode()).decode() + "?="  # noqa: E731
        self.assertEqual(self.call(encode("buzz_capabilities"))[0], 200)
        status, out = self.call(encode("buzz_read"))
        self.assertEqual((status, out["error"]["code"]), (400, -32020))
        self.assertIn(
            "buzz_read", out["error"]["message"] + "buzz_read"
        )  # the refusal never echoes a header value back
        self.assertNotIn("buzz_read", out["error"]["message"])

    def test_an_undecodable_or_not_header_safe_value_is_a_header_mismatch(self):
        for bad in (
            "=?base64?%%%not-base64?=",
            "=?base64?/w==?=",
            "buzz_capabilities\x7f",
            "buzz_capabilit\xe9s",
            "BUZZ_CAPABILITIES",
        ):
            status, out = self.call(bad)
            self.assertEqual((status, out["error"]["code"]), (400, -32020), bad)


class FailClosed(Era):
    """If the protocol module is missing from a build, a modern request is refused (never waved through) and the legacy checks hold."""

    def test_without_the_protocol_module_a_modern_request_is_refused_and_legacy_still_works(self):
        with mock.patch.object(buzz_mcp, "mcp_modern", None):
            status, raw, _ = self.req(
                "POST",
                "/mcp",
                {"jsonrpc": "2.0", "id": 1, "method": "server/discover", "params": {"_meta": META}},
                self.gpt,
                MCP_Protocol_Version=M.MODERN,
                Mcp_Method="server/discover",
            )
            self.assertEqual((status, json.loads(raw)), (400, {"error": "unsupported_protocol_or_accept"}))
            self.assertEqual(
                self.req("POST", "/mcp", {"id": 1, "method": "ping"}, self.gpt, MCP_Protocol_Version="1999-01-01")[0],
                400,
            )
            self.assertEqual(
                self.req("POST", "/mcp", {"id": 1, "method": "ping"}, self.gpt, Accept="text/html")[0], 400
            )
            self.assertEqual(self.rpc(self.gpt, "ping")[0], 200)
            self.assertEqual(self.rpc(self.gpt, "ping", MCP_Protocol_Version="2025-11-25")[0], 200)
            self.assertEqual(self.rpc(self.gpt, "tools/list")[0], 200)


class Events(Era):
    def test_list_subscribe_verify_wake_and_unsubscribe_through_the_same_store(self):
        status, out = self.modern(self.gpt, "events/list")
        self.assertEqual([e["name"] for e in out["result"]["events"]], ["buzz.completion", "buzz.blocker"])
        status, sub = self.modern(self.gpt, "events/subscribe", SUB)
        self.assertEqual((status, sub["result"]["id"][:4]), (200, "sub_"))
        self.assertEqual(json.loads(self.net.calls[0][3])["type"], "verification")  # the callback is verified first
        self.events.emit(LIFE_OS)
        wake = [c for c in self.net.calls if json.loads(c[3]).get("type") != "verification"]
        self.assertEqual(len(wake), 1)
        self.assertEqual(json.loads(wake[0][3])["name"], "buzz.completion")
        status, gone = self.modern(
            self.gpt,
            "events/unsubscribe",
            {k: SUB[k] for k in ("name", "arguments")}
            | {"delivery": {"mode": "webhook", "url": SUB["delivery"]["url"]}},
        )
        self.assertEqual((status, gone["result"]["resultType"]), (200, "complete"))
        self.events.emit({**LIFE_OS, "id": "after"})
        self.assertEqual(len([c for c in self.net.calls if json.loads(c[3]).get("type") != "verification"]), 1)

    def test_another_client_gets_method_not_found_as_a_404_and_no_subscription(self):
        status, out = self.modern(self.claude, "events/list")
        self.assertEqual((status, out["error"]["code"]), (404, -32601))
        status, out = self.modern(self.claude, "events/subscribe", SUB)
        self.assertEqual((status, out["error"]["code"]), (404, -32601))
        self.assertEqual(self.net.calls, [])


class Refusals(Era):
    def test_an_unsupported_version_is_400_with_what_is_supported(self):
        for header in ({"MCP_Protocol_Version": "1900-01-01"},):
            status, out = self.modern(self.gpt, "tools/list", **header)
            self.assertEqual((status, out["error"]["code"]), (400, -32022))
            self.assertEqual(out["error"]["data"]["requested"], "1900-01-01")
            self.assertEqual(out["error"]["data"]["supported"][0], M.MODERN)
        body = {"jsonrpc": "2.0", "id": 4, "method": "tools/list", "params": {"_meta": {**META, M.META: "1900-01-01"}}}
        status, raw, _ = self.req(
            "POST", "/mcp", body, self.gpt, MCP_Protocol_Version=M.MODERN, Mcp_Method="tools/list"
        )
        self.assertEqual((status, json.loads(raw)["error"]["code"]), (400, -32022))

    def test_a_header_that_does_not_match_the_body_is_a_header_mismatch(self):
        for method, over in (
            ("tools/list", {"MCP_Protocol_Version": "2025-06-18"}),  # _meta says modern, the header says legacy
            ("tools/list", {"Mcp_Method": "tools/call"}),
            ("tools/call", {"Mcp_Name": "buzz_read"}),
        ):
            params = {"name": "buzz_capabilities", "arguments": {}} if method == "tools/call" else None
            status, out = self.modern(
                self.gpt, method, params, name="buzz_capabilities" if method == "tools/call" else None, **over
            )
            self.assertEqual((status, out["error"]["code"]), (400, -32020), (method, over))

    def test_missing_required_headers_are_refused_and_an_unknown_method_is_404(self):
        body = {"jsonrpc": "2.0", "id": 5, "method": "tools/list", "params": {"_meta": META}}
        status, raw, _ = self.req("POST", "/mcp", body, self.gpt, MCP_Protocol_Version=M.MODERN)  # no Mcp-Method
        self.assertEqual((status, json.loads(raw)["error"]["code"]), (400, -32020))
        status, raw, _ = self.req("POST", "/mcp", body, self.gpt)  # _meta only, no headers at all
        self.assertEqual((status, json.loads(raw)["error"]["code"]), (400, -32020))
        status, out = self.modern(self.gpt, "no/such")
        self.assertEqual((status, out["error"]["code"]), (404, -32601))

    def test_a_modern_notification_is_accepted_without_a_body(self):
        body = {"jsonrpc": "2.0", "method": "notifications/initialized", "params": {"_meta": META}}
        status, raw, _ = self.req(
            "POST", "/mcp", body, self.gpt, MCP_Protocol_Version=M.MODERN, Mcp_Method="notifications/initialized"
        )
        self.assertEqual((status, raw), (202, b""))

    def test_the_scope_check_still_applies_to_a_modern_tool_call(self):
        writer = token(sub="user-claude", scope="buzz:read")
        status, out = self.modern(writer, "tools/call", {"name": "buzz_publish", "arguments": {}}, name="buzz_publish")
        self.assertEqual(status, 403)


class Legacy(Era):
    def test_the_legacy_handshake_is_unchanged_for_every_version_including_2025_11_25(self):
        for asked, answered in (
            ("2025-06-18", "2025-06-18"),
            ("2025-03-26", "2025-03-26"),
            ("2099-01-01", "2025-06-18"),
        ):
            out = self.rpc(self.claude, "initialize", {"protocolVersion": asked})[1]["result"]
            self.assertEqual((out["protocolVersion"], "resultType" in out), (answered, False))
        out = self.rpc(self.gpt, "initialize", {"protocolVersion": "2025-11-25"})[1]["result"]
        self.assertEqual(
            (out["protocolVersion"], "events" in out["capabilities"], "resultType" in out), ("2025-11-25", True, False)
        )
        status, out = self.rpc(self.gpt, "tools/list", MCP_Protocol_Version="2025-11-25")
        self.assertEqual((status, "resultType" in out["result"]), (200, False))
        self.assertEqual(
            self.rpc(self.gpt, "events/list", MCP_Protocol_Version="2025-11-25")[1]["result"]["events"][0]["name"],
            "buzz.completion",
        )

    def test_a_legacy_unknown_method_and_an_unknown_header_version_keep_their_answers(self):
        status, out = self.rpc(self.gpt, "no/such")
        self.assertEqual((status, out["error"]["code"]), (200, -32601))
        status, out = self.rpc(self.gpt, "ping", MCP_Protocol_Version="1999-01-01")
        self.assertEqual(
            (status, out["error"]["code"]), (400, -32022)
        )  # an unknown version is the same answer in either era
        self.assertEqual(out["error"]["data"]["supported"][-1], "2024-11-05")
        self.assertEqual(self.req("POST", "/mcp", {"id": 1, "method": "ping"}, self.gpt, Accept="text/html")[0], 400)
        self.assertEqual(self.rpc(self.gpt, "ping")[0], 200)


if __name__ == "__main__":
    unittest.main()
