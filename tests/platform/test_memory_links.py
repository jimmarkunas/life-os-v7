"""Links the graph copied from memory: one memory read per question, a revoked one is not served, a silent service leaves out only those."""

import unittest
from datetime import datetime

from lifeos.platform.gate import mcp_access
from lifeos.platform.graph import graph_index as gi
from lifeos.platform.graph import graph_life_key as key
from lifeos.platform.graph import graph_tools as gt
from tests.platform.test_graph_tools import Counting, state

NOW = datetime(2026, 12, 25, 12, 0)
ASK = "What should I know before talking to Pat Sample?"


class MemoryLinks(unittest.TestCase):
    def setUp(self):
        pat = key.key("person", "Pat Sample")
        nodes = [{"kind": "Person", "person": pat, "name": "Pat Sample"}]
        edges = []
        for company, ref in (("Acme Labs", "memory:people-1"), ("Beta Works", "memory:people-1"), ("Gamma Co", "repo:x")):
            nodes.append({"kind": "Company", "co": key.key("co", company), "name": company})
            edges.append(
                {
                    "type": "WORKS_AT",
                    "src": f"Person:{pat}",
                    "dst": f"Company:{key.key('co', company)}",
                    "ws": "Personal",
                    "evidence_at": "2026-12-20",
                    "basis": "confirmed",
                    "ref": ref,
                }
            )
        self.client, self.store, self.reads = Counting(), gi.MemoryStore(), []
        gi.apply(self.client, self.store, gt.NS, nodes, edges, NOW)

    def ask(self, texts, **over):
        def read(subject):
            self.reads.append(subject)
            if texts is None:
                raise RuntimeError("down")
            return texts

        have = {
            **state(self.client, self.store, NOW),
            "access": mcp_access.load(),
            "honcho": lambda _q: {"items": []},
            "honcho_texts": read,
            "drive_search": lambda *_a: {"results": []},
            "drive_read": lambda *_a: None,
            **over,
        }
        return gt.run("ask_sources", {"question": ASK, "_client": "mac-claude-code"}, have)

    def test_one_read_serves_every_link_and_a_link_no_live_memory_states_is_not_served(self):
        out = self.ask(["Pat Sample works at Acme Labs."])
        works = [r["fact"] for r in out["summary"]["now"] if r["fact"].startswith("works at")]
        self.assertEqual((len(self.reads), sorted(works[0].split(": ")[1].split("; "))), (1, ["Acme Labs", "Gamma Co"]))

    def test_a_silent_memory_service_leaves_out_only_the_memory_links_and_says_so(self):
        out = self.ask(None)
        works = [r["fact"] for r in out["summary"]["now"] if r["fact"].startswith("works at")]
        self.assertEqual(
            (works, out["skipped"].get("memory_links"), out["status"]),
            (["works at: Gamma Co"], "unavailable", "DEGRADED"),
        )

    def test_a_drive_file_is_kept_only_when_its_name_holds_the_full_name(self):
        for title, kept in (("Pat Sample notes", 1), ("Pat Jones notes", 0)):
            doc = {"name": title, "web_view_link": "https://x.test/f", "modified": "2026-12-01", "text": "t"}
            out = self.ask(["Pat Sample works at Acme Labs."], drive_search=lambda *_a: {"results": [{"id": "f1"}]}, drive_read=lambda *_a, d=doc: d)
            self.assertEqual(sum(r["fact"].startswith("Drive file") for r in out["summary"]["now"]), kept)


if __name__ == "__main__":
    unittest.main()
