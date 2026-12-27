"""Links the graph copied from memory: one memory read per question, a revoked one is not served, a silent service leaves out only those."""

import threading
import unittest
from datetime import datetime
from unittest import mock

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
        for company, ref in (
            ("Acme Labs", "memory:people-1"),
            ("Beta Works", "memory:people-1"),
            ("Gamma Co", "repo:x"),
        ):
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

    def ask(self, texts, client="mac-claude-code", **over):
        def read(subject):
            self.reads.append(subject)
            if texts is None:
                raise RuntimeError("down")
            if callable(texts):
                return texts()
            return texts

        have = {
            **state(self.client, self.store, NOW),
            "access": mcp_access.load(),
            "honcho": lambda _q: self.reads.append("honcho") or {"items": []},
            "honcho_texts": read,
            "drive_search": lambda *_a: {"results": []},
            "drive_read": lambda *_a: None,
            **over,
        }
        return gt.run("ask_sources", {"question": ASK, "_client": client}, have)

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

    works = staticmethod(lambda out: [r["fact"] for r in out["summary"]["now"] if r["fact"].startswith("works at")])

    def test_a_text_that_holds_both_names_but_denies_or_changes_the_link_does_not_keep_it(self):
        out = self.ask(["Pat Sample no longer works at Acme Labs.", "Pat Sample worked at Beta Works."])
        self.assertEqual(self.works(out), ["works at: Gamma Co"])

    def test_a_relationship_text_copied_from_memory_goes_as_soon_as_one_of_its_links_is_withdrawn(self):
        nodes = {
            "Person:p": {"kind": "Person", "name": "Pat Sample", "rel": "works at", "relc": "high"},
            "Company:c": {"kind": "Company", "name": "Acme Labs"},
            "Company:d": {"kind": "Company", "name": "Beta Works"},
        }
        edges = {
            ("WORKS_AT", "Person:p", "Company:c"): {"ref": "memory:people-1"},
            ("WORKS_AT", "Person:p", "Company:d"): {"ref": "memory:people-1"},
        }
        both = ["Pat Sample works at Acme Labs.", "Pat Sample works at Beta Works."]
        for texts, kept in ((both, True), (both[:1], False)):  # one live link must not keep the text of a withdrawn one
            have = {"access": mcp_access.load(), "honcho_texts": lambda _s, t=texts: t}
            got, links, _why = gt._memory_verified(have, {"_client": "mac-claude-code"}, nodes, edges, "Pat Sample")
            self.assertEqual(("rel" in got["Person:p"], len(links)), (kept, 2 if kept else 1))

    def test_the_graph_read_and_the_list_of_same_named_records_leave_out_what_memory_no_longer_states(self):
        entity = "Person:Pat Sample"
        read = lambda texts, client="mac-claude-code": gt.run(
            "graph_related",
            {"entity": entity, "_client": client},
            {**state(self.client, self.store, NOW), "access": mcp_access.load(), "honcho_texts": lambda _s: texts},
        )
        names = lambda out: sorted(k["name"] for k in out["related"])
        self.assertEqual(names(read(["Pat Sample works at Acme Labs."])), ["Acme Labs", "Gamma Co"])
        self.assertEqual(names(read(["Pat Sample left Acme Labs."])), ["Gamma Co"])
        real = gt._canonical_allowed
        with mock.patch.object(
            gt, "_canonical_allowed", lambda a, s, tool="jira_ticket": tool != "memory_recall" and real(a, s, tool)
        ):
            self.assertEqual(names(read(["Pat Sample works at Acme Labs."])), ["Gamma Co"])
        nodes = {
            "Person:a": {"kind": "Person", "name": "Pat Sample"},
            "Person:b": {"kind": "Person", "name": "Pat Sample"},
            "Company:c": {"kind": "Company", "name": "Acme Labs"},
        }
        edges = {("WORKS_AT", "Person:a", "Company:c"): {"ref": "memory:people-1"}}
        have = {"access": mcp_access.load(), "honcho_texts": lambda _s: []}
        left, edges, _why = gt._memory_verified(have, {"_client": "mac-claude-code"}, nodes, edges, "Pat Sample")
        with self.assertRaises(gt.Ambiguous) as clash:
            gt._resolve("Person:x", "Person:Pat Sample", left, edges)
        self.assertNotIn("Acme Labs", str(clash.exception.candidates))

    def test_a_hanging_memory_service_loses_only_its_links_and_a_summary_reads_memory_once(self):
        release = threading.Event()
        with mock.patch.object(gt, "MEMORY_READ", 0.2):
            out = self.ask(lambda: release.wait(5) and [])
        release.set()
        self.assertEqual((self.works(out), out["skipped"].get("memory_links")), (["works at: Gamma Co"], "unavailable"))
        self.reads.clear()
        self.ask(["Pat Sample works at Acme Labs."])
        self.assertEqual(len(self.reads), 1)  # the link check and the notes share the one read

    def test_a_caller_who_may_not_read_memory_is_not_served_links_copied_from_it(self):
        real = gt._canonical_allowed
        deny = lambda args, state, tool="jira_ticket": tool != "memory_recall" and real(args, state, tool)
        with mock.patch.object(gt, "_canonical_allowed", deny):
            out = self.ask(["Pat Sample works at Acme Labs."])
        self.assertEqual(
            (self.works(out), self.reads, out["skipped"].get("memory_links")), (["works at: Gamma Co"], [], "denied")
        )

    def test_a_job_memory_ended_stays_ended_when_memory_is_silent_and_the_end_is_never_shown(self):
        pat, acme = key.key("person", "Pat Sample"), key.key("co", "Acme Labs")
        nodes = [
            {"kind": "Person", "person": pat, "name": "Pat Sample"},
            {"kind": "Company", "co": acme, "name": "Acme Labs"},
        ]
        edge = lambda kind, ref, day: {
            "type": kind,
            "src": f"Person:{pat}",
            "dst": f"Company:{acme}",
            "ws": "Personal",
            "evidence_at": day,
            "basis": "confirmed",
            "ref": ref,
        }
        edges = [edge("WORKS_AT", "repo:x", "2024-05-01"), edge("WORKED_FOR", "memory:people-2", "2026-12-01")]
        self.client, self.store = Counting(), gi.MemoryStore()
        gi.apply(self.client, self.store, gt.NS, nodes, edges, NOW)
        out = self.ask(None)
        shown = " ".join(r["fact"] for part in ("now", "changed") for r in out["summary"][part])
        self.assertNotIn("Acme Labs", shown)
        self.assertEqual(out["skipped"].get("memory_links"), "unavailable")

    def test_a_people_search_never_offers_an_ended_job_and_names_the_gap_when_memory_is_silent(self):
        pat, acme = key.key("person", "Pat Sample"), key.key("co", "Acme Labs")
        nodes = [
            {"kind": "Person", "person": pat, "name": "Pat Sample"},
            {"kind": "Company", "co": acme, "name": "Acme Labs"},
        ]
        edge = lambda kind, ref, day: {
            "type": kind,
            "src": f"Person:{pat}",
            "dst": f"Company:{acme}",
            "ws": "Personal",
            "evidence_at": day,
            "basis": "confirmed",
            "ref": ref,
        }
        edges = [edge("WORKS_AT", "repo:x", "2024-05-01"), edge("WORKED_FOR", "memory:people-2", "2026-12-01")]
        self.client, self.store = Counting(), gi.MemoryStore()
        gi.apply(self.client, self.store, gt.NS, nodes, edges, NOW)
        have = {**state(self.client, self.store, NOW), "access": mcp_access.load(), "honcho_texts": lambda _s: None}
        out = gt.run("ask_sources", {"question": "Who works at Acme Labs?", "_client": "mac-claude-code"}, have)
        self.assertNotIn("works at Acme", " ".join(f["value"] for f in out["facts"]))
        self.assertEqual(out["skipped"].get("memory_links"), "unavailable")

    def test_a_shared_name_never_lists_a_withdrawn_company_and_a_read_by_key_searches_by_the_name(self):
        ids = [key.key("person", "Pat Sample"), key.key("person", "Pat Sample 2")]
        acme = key.key("co", "Acme Labs")
        nodes = [{"kind": "Person", "person": i, "name": "Pat Sample"} for i in ids]
        nodes.append({"kind": "Company", "co": acme, "name": "Acme Labs"})
        edge = lambda src: {
            "type": "WORKS_AT",
            "src": f"Person:{src}",
            "dst": f"Company:{acme}",
            "ws": "Personal",
            "evidence_at": "2026-12-20",
            "basis": "confirmed",
            "ref": "memory:people-1",
        }
        self.client, self.store = Counting(), gi.MemoryStore()
        gi.apply(self.client, self.store, gt.NS, nodes, [edge(i) for i in ids], NOW)
        real = gt._canonical_allowed
        deny = lambda a, s, tool="jira_ticket": tool != "memory_recall" and real(a, s, tool)
        with mock.patch.object(gt, "_canonical_allowed", deny):
            out = self.ask(["Pat Sample works at Acme Labs."])
        self.assertNotIn("Acme Labs", repr(out))
        asked = []
        have = {
            **state(self.client, self.store, NOW),
            "access": mcp_access.load(),
            "honcho_texts": lambda subject: asked.append(subject) or ["Pat Sample works at Acme Labs."],
        }
        got = gt.run("graph_related", {"entity": f"Person:{ids[0]}", "_client": "mac-claude-code"}, have)
        self.assertEqual(([k["name"] for k in got["related"]], asked), (["Acme Labs"], ["Pat Sample"]))

    def test_a_job_a_worked_for_link_ends_is_not_served_as_current_when_memory_does_not_state_that_link(self):
        pat, acme = key.key("person", "Pat Sample"), key.key("co", "Acme Labs")
        nodes = [
            {"kind": "Person", "person": pat, "name": "Pat Sample"},
            {"kind": "Company", "co": acme, "name": "Acme Labs"},
        ]
        edge = lambda kind, ref, day: {
            "type": kind,
            "src": f"Person:{pat}",
            "dst": f"Company:{acme}",
            "ws": "Personal",
            "evidence_at": day,
            "basis": "confirmed",
            "ref": ref,
        }
        edges = [edge("WORKS_AT", "repo:x", "2024-05-01"), edge("WORKED_FOR", "memory:people-2", "2026-12-01")]
        self.client, self.store = Counting(), gi.MemoryStore()
        gi.apply(self.client, self.store, gt.NS, nodes, edges, NOW)
        for texts in (None, ["Pat Sample likes tea."]):  # memory silent, or its five lines miss the link
            have = {
                **state(self.client, self.store, NOW),
                "access": mcp_access.load(),
                "honcho_texts": lambda _s, t=texts: t,
            }
            got = gt.run("graph_related", {"entity": f"Person:{pat}", "_client": "mac-claude-code"}, have)
            self.assertEqual(got["related"], [])

    def test_the_candidates_of_a_shared_name_in_a_summary_question_leave_out_a_withdrawn_company(self):
        ids = [key.key("person", "Pat Sample"), key.key("person", "Pat Sample 2")]
        acme = key.key("co", "Acme Labs")
        nodes = [{"kind": "Person", "person": i, "name": "Pat Sample"} for i in ids]
        nodes.append({"kind": "Company", "co": acme, "name": "Acme Labs"})
        edges = [
            {
                "type": "WORKS_AT",
                "src": f"Person:{i}",
                "dst": f"Company:{acme}",
                "ws": "Personal",
                "evidence_at": "2026-12-20",
                "basis": "confirmed",
                "ref": "memory:people-1",
            }
            for i in ids
        ]
        self.client, self.store = Counting(), gi.MemoryStore()
        gi.apply(self.client, self.store, gt.NS, nodes, edges, NOW)
        have = {
            **state(self.client, self.store, NOW),
            "access": mcp_access.load(),
            "honcho": lambda _q: {"items": []},
            "honcho_texts": lambda _s: ["Pat Sample left Acme Labs."],
            "drive_search": lambda *_a: {"results": []},
            "drive_read": lambda *_a: None,
        }
        question = "What is the current summary of Pat Sample?"
        out = gt.run("ask_sources", {"question": question, "_client": "mac-claude-code"}, have)
        self.assertEqual(out["status"], "AMBIGUOUS")
        self.assertNotIn("Acme Labs", repr(out))

    def test_a_drive_file_is_kept_only_when_its_name_holds_the_full_name(self):
        for title, kept in (("Pat Sample notes", 1), ("Pat Jones notes", 0)):
            doc = {"name": title, "web_view_link": "https://x.test/f", "modified": "2026-12-01", "text": "t"}
            out = self.ask(
                ["Pat Sample works at Acme Labs."],
                drive_search=lambda *_a, d=doc: {
                    "results": [{"id": "f1", **{k: d[k] for k in ("name", "modified", "web_view_link")}}]
                },
                drive_read=lambda *_a, d=doc: d,
            )
            self.assertEqual(sum(r["fact"].startswith("Drive file") for r in out["summary"]["now"]), kept)

    def test_a_memory_that_answers_keeps_a_place_and_one_that_is_not_near_does_not(self):
        def shown(near):
            facts = [("status T-1", "Done", "jira"), ("LINK a", "x", "jira"), ("LINK b", "x", "jira")]
            facts = [
                {"subject": s, "value": v, "source": o, "authority": "canonical", "cite": "c"} for s, v, o in facts
            ]
            memory = {
                "subject": "memory m",
                "value": "One coat.",
                "source": "honcho",
                "authority": "derived",
                "cite": "c",
            }
            out = gt._gate({"facts": [*facts, {**memory, "_near": near}]}, {}, {"question": "Painted twice?"}, True)
            self.assertNotIn("_near", str(out))
            return [f["subject"] for f in out["facts"]]

        self.assertEqual(shown(0.7), ["status T-1", "LINK a", "memory m"])
        self.assertEqual(shown(None), ["status T-1", "LINK a", "memory m"])  # not measured: Honcho's word is taken
        self.assertEqual(shown(0.3), ["status T-1", "LINK a", "LINK b"])

    def test_the_memories_that_answer_are_given_again_and_a_lesser_one_is_not(self):
        def shown(*near):
            facts = [
                {
                    "subject": f"memory {n}",
                    "value": f"Text {n}.",
                    "source": "honcho",
                    "authority": "derived",
                    "cite": "c",
                }
                | {"_near": x}
                for n, x in enumerate(near)
            ]
            st, args = {}, {"question": "Are made-up kites painted twice?", "_client": "c"}
            return [[f["subject"][-1] for f in gt._gate({"facts": facts}, st, args, True)["facts"]] for _ in range(2)]

        self.assertEqual(shown(0.3, 0.7, 0.3), [["0", "1", "2"], ["0", "1"]])
        self.assertEqual(shown(None, None), [["0", "1"], ["0"]])


if __name__ == "__main__":
    unittest.main()
