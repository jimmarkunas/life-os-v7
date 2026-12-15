import io
import json
import os
import pathlib
import sys
import unittest

from lifeos.platform import native_first as nf, tool_inventory as ti

ROOT = pathlib.Path(__file__).resolve().parents[2]


def mac_name_categories():
    text = (ROOT / "lifeos/edge/agent_start/mac/mac_name.py").read_text()
    start = text.index("NATIVE_CATEGORIES = (")
    end = text.index(")", start)
    return tuple(
        part.strip().strip('"') for part in text[start + len("NATIVE_CATEGORIES = (") : end].split(",") if part.strip()
    )


class ToolInventoryTest(unittest.TestCase):
    def answer(self, windows):
        mac = type("Mac", (), {"natives": staticmethod(lambda: windows)})
        return nf.run("agent_native", {}, {"orch": {"mac": mac}})

    def test_every_inventory_row_has_a_category(self):
        for label, parts in ti.ROWS.items():
            for _name, category, fallback in parts:
                self.assertIn(category, nf.CATEGORIES, label)
                self.assertTrue(fallback is None or fallback in nf.CATEGORIES, label)
                self.assertIn(category, nf.NATIVE_TOOLS, label)

    def test_mac_report_path_takes_the_same_categories(self):
        self.assertEqual(mac_name_categories(), nf.CATEGORIES)

    def test_inventory_clients_never_decide_a_gateway_call(self):
        access = json.loads((ROOT / "lifeos/platform/mcp_access.json").read_text())
        credentials = {c["id"] for c in access["credentials"] + access["clients"]} | {
            g["principal"] for g in access["grants"]
        }
        for client in nf.INVENTORY_BASELINE:
            if client not in nf.BASELINE:
                self.assertTrue(client.endswith("-app"), client)
                self.assertNotIn(client, credentials)
        # the six decision categories of the two chat clients are the Dec 1 baseline, unchanged by the inventory rows
        for client in nf.BASELINE:
            self.assertFalse(set(nf.INVENTORY_BASELINE.get(client, {})) & set(nf.BASELINE[client]), client)

    def test_rows_line_up_with_column_a_and_unknown_labels_are_emptied(self):
        answer = self.answer(
            {
                "app-cc1": {"google": {"state": "native", "confirmed": "2026-12-15T19:32:07Z"}},
                "orca-cx2": {"slack": {"state": "none", "confirmed": "2026-12-15T19:10:55Z"}},
            }
        )
        labels = ["Capability", "Gmail", "Roadmap", "Slack / Microsoft 365 / HubSpot", "How this was checked"]
        rows = ti.build(answer, ("app-cc1", "orca-cc1", "orca-cx2"), labels, "Dec 15 2026, 2:30 PM CT")
        self.assertEqual(len(rows), len(labels))
        self.assertTrue(all(len(r) == 7 for r in rows))
        self.assertEqual(rows[0][0], "Claude chat (CHAT-CL1)")
        gmail = rows[1]
        self.assertEqual(gmail[0], "native (confirmed Dec 15 2026)")
        self.assertEqual(gmail[1], "none (confirmed Dec 15 2026)")
        # app-cc1 reported google, which covers Gmail; orca-cc1 never reported and shows the Claude Code seed
        self.assertEqual(gmail[5], "native: app-cc1, orca-cc1 (seed)")
        self.assertEqual(rows[2], [""] * 7)
        self.assertIn("Slack: none: orca-cx2;", rows[3][6])  # its own report wins over the Codex seed
        self.assertIn("Dec 15 2026, 2:30 PM CT", rows[4][0])
        self.assertEqual(rows[4][1:], [""] * 6)

    def test_command_prints_the_range_for_the_labels_given(self):
        out = io.StringIO()
        labels = io.StringIO(json.dumps(["Capability", "Notion", "Browser"]))
        real, sys.stdout = sys.stdout, out
        try:
            code = ti.main(["--labels", "-"], stdin=labels, natives=lambda: {})
        finally:
            sys.stdout = real
        self.assertEqual(code, 0)
        printed = json.loads(out.getvalue())
        self.assertEqual(printed["range"], "'Tool Inventory'!B1:H3")
        self.assertEqual(len(printed["values"]), 3)
        self.assertTrue(printed["read_ct"].endswith("CT"))

    def test_the_seed_fills_only_what_a_window_never_reported_and_never_decides_a_call(self):
        record = self.answer({"vsc-cx1": {"google": {"state": "none", "confirmed": "2026-12-15T20:31:00Z"}}})[
            "windows"
        ]["vsc-cx1"]
        self.assertEqual(record["google"]["state"], "none")  # its own report wins
        self.assertEqual(record["gmail"]["state"], "unknown")  # and its google covers Gmail
        self.assertEqual(record["slack"], {"state": "native", "confirmed": "2026-12-15", "source": nf.SEED_SOURCE})
        rows = nf.window_rows({"mac": type("Mac", (), {"natives": staticmethod(lambda: {"vsc-cx1": {}})})})
        self.assertIsNone(
            nf.decide("source_read", {}, nf.record_for("vsc-cx1", None, rows))
        )  # the seed decides nothing
        self.assertEqual((nf.WINDOW_SEED["cc"]["linkedin"], nf.WINDOW_SEED["cc"]["docs"]), ("native_denied", "none"))

    def test_a_directory_window_with_no_record_shows_its_program_seed(self):
        rows = ti.build(self.answer({}), ("app-cc2", "vsc-cx1"), ["Slack / Microsoft 365 / HubSpot"], "now")
        self.assertEqual(
            rows[0][5],
            "Slack: native: app-cc2 (seed); Microsoft 365: native: app-cc2 (seed); HubSpot: native: app-cc2 (seed)",
        )
        self.assertIn("native: vsc-cx1 (seed)", rows[0][6])
        self.assertEqual(ti.oracle({}), (3, {"result": "refused", "reason": "not_configured"}))


class ClientReportTest(unittest.TestCase):
    def test_a_client_writes_only_its_own_record_and_agent_native_shows_it(self):
        import tempfile

        env = {"STATE_DIRECTORY": tempfile.mkdtemp()}
        for client in ("claude-chat", "mac-claude-code", None, "hermes-app"):
            with self.assertRaises(nf.NativeError, msg=client):
                nf.report({"_client": client, "pairs": "gmail=native"}, env)
        for pairs in ("", "gmail=yes", "nosuch=native", "gmail=native,gmail=none", "gmail native"):
            with self.assertRaises(nf.NativeError, msg=pairs):
                nf.report({"_client": "openclaw", "pairs": pairs}, env)
        got = nf.report({"_client": "hermes-main", "pairs": "gmail=native,slack=none"}, env, now="2026-12-15T21:00:00Z")
        self.assertEqual(got["recorded"], {"gmail": "native", "slack": "none"})
        nf.report({"_client": "hermes-main", "pairs": "slack=native"}, env, now="2026-12-15T22:00:00Z")
        clients = nf.run("agent_native", {}, {"orch": {}, "environ": env})["clients"]
        self.assertEqual(
            clients["hermes-app"]["gmail"],
            {"state": "native", "confirmed": "2026-12-15T21:00:00Z", "source": "self-report"},
        )
        self.assertEqual(
            clients["hermes-app"]["slack"]["confirmed"], "2026-12-15T22:00:00Z"
        )  # only that category changed
        self.assertEqual(clients["hermes-app"]["notion"]["state"], "native")  # the baseline stays under the rest
        self.assertEqual(os.listdir(os.path.join(env["STATE_DIRECTORY"], "native-reports")), ["hermes-app.json"])

    def test_the_report_op_is_a_write_granted_to_the_three_clients_only(self):
        self.assertEqual(
            [nf.route(op, {}, "personal")[1] for op in ("agent_native_report", "agent_native")], ["write", "read"]
        )
        access = json.loads((ROOT / "lifeos/platform/mcp_access.json").read_text())
        granted = {g["principal"] for g in access["grants"] if g["tool"] == "agent_native_report"}
        credential = {c["id"]: (c.get("facts") or {}).get("credential") for c in access["clients"]}
        self.assertEqual({credential[p] for p in granted}, set(nf.REPORTERS))
        self.assertIn(
            '"agent_native_report"', (ROOT / "lifeos/buzz/mcp.py").read_text()
        )  # the caller, never an argument

    def test_only_the_tool_inventory_tab_columns_b_to_h_as_plain_values(self):
        from urllib.parse import quote

        from lifeos.platform import google_write as gw

        sheet, body = (
            gw.SHEETS + "/abcdefghij0123456789/values/",
            {"range": "x", "majorDimension": "ROWS", "values": []},
        )
        gw._allowed("PUT", sheet + quote("'Tool Inventory'!B1:H21", safe="") + "?valueInputOption=RAW", body)
        gw._allowed("GET", sheet + quote("'Tool Inventory'!A1:A60", safe=""))
        for method, a1, query in (
            ("PUT", "'Tool Inventory'!B1:H21", "?valueInputOption=USER_ENTERED"),
            ("PUT", "'Tool Inventory'!A1:H21", "?valueInputOption=RAW"),
            ("PUT", "'Canon Index'!B1:H21", "?valueInputOption=RAW"),
            ("GET", "'Canon Index'!A1:A60", ""),
        ):
            with self.assertRaises(gw.GoogleError, msg=(method, a1, query)):
                gw._allowed(method, sheet + quote(a1, safe="") + query, body if method == "PUT" else None)


if __name__ == "__main__":
    unittest.main()
