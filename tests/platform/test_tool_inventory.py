import io
import json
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
        self.assertEqual(gmail[5], "native: app-cc1 | unknown: orca-cc1")  # app-cc1 reported google, which covers Gmail
        self.assertEqual(rows[2], [""] * 7)
        self.assertIn("Slack: none: orca-cx2", rows[3][6])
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


if __name__ == "__main__":
    unittest.main()
