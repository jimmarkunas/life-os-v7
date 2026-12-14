"""Synthetic people rows only: no real name, email or company."""

import json
import importlib.util
import io
from contextlib import redirect_stdout
from pathlib import Path
import tempfile
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

from lifeos.platform.graph import graph_index as gi, graph_people_sources as P
from lifeos.platform.graph.graph_life_key import id_key, key
from lifeos.platform.graph.graph_sources import SourceError

DAY = "2026-12-12"
ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("graph_index_sync", ROOT / "tools" / "graph_index_sync.py")
sync = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sync)


def row(s, name, company="", email="", day=DAY, mid="", mtitle="", **more):
    return {"s": s, "name": name, "company": company, "email": email, "day": day, "mid": mid, "mtitle": mtitle, **more}


def fact(name, kind, company, src, day="2026-11-01", **more):
    return {
        "s": "fact",
        "name": name,
        "kind": kind,
        "company": company,
        "src": src,
        "day": day,
        "rel": "worked together",
        **more,
    }


class People(unittest.TestCase):
    def build(self, rows):
        excluded, proposals, info = {}, [], {}
        nodes, edges, people = P.people_records(rows, DAY, excluded, proposals, info)
        gi.validate_all(nodes, edges)  # the graph's own rules accept every record
        return nodes, edges, people, excluded, proposals, info

    def test_live_gmail_reader_uses_only_sender_and_recipient_values_and_reports_counts(self):
        calls = []

        def read(operation, arguments):
            calls.append((operation, arguments))
            return {
                "ok": True,
                "data": {
                    "results": [
                        {
                            "id": "msg111111",
                            "internal_date": "1796083200000",
                            "from": "Alex Example <alex@example.com>",
                            "to": "Sam Sample <sam@example.com>, Pat Person <pat@example.com>",
                        }
                    ],
                    "truncated": False,
                },
            }

        excluded = {}
        rows = P._gmail_people(read, "2026-06-13", excluded)
        self.assertEqual([row["name"] for row in rows], ["Alex Example", "Sam Sample", "Pat Person"])
        self.assertEqual([row["s"] for row in rows], ["gmail"] * 3)
        self.assertEqual(calls, [("gmail_headers", {"account": "personal", "after": "2026-06-13", "limit": 100})])
        self.assertEqual((excluded["people_gmail_messages"], excluded["people_gmail_rows"]), (1, 3))

    def test_live_memory_reader_keeps_only_explicit_structured_employment_rows(self):
        calls = []

        def read(operation, arguments):
            calls.append((operation, arguments))
            return {
                "ok": True,
                "items": [
                    {
                        "id": "mem111111",
                        "text": "Alex Example works at Acme Inc",
                        "stored_at_ct": "2026-11-01T09:00:00-06:00",
                    },
                    {
                        "id": "mem222222",
                        "text": "The quarterly planning reminder",
                        "stored_at_ct": "2026-11-01T09:00:00-06:00",
                    },
                ],
            }

        excluded = {}
        rows = P._memory_people(read, DAY, excluded)
        self.assertEqual([(r["s"], r.get("kind")) for r in rows], [("memory", None), ("fact", "works_at")])
        self.assertEqual(rows[1]["stated"], "1")
        self.assertEqual(calls[0][0], "memory_recall")
        self.assertEqual(calls[0][1]["workspace"], "Personal")
        self.assertEqual(calls[0][1]["top_k"], 3)
        self.assertEqual((excluded["people_memory_items"], excluded["people_memory_rows"]), (2, 2))

    def test_memory_reader_accepts_the_flat_reply_the_first_class_tool_really_returns(self):
        import json
        from lifeos.platform import memory_tools

        envelope = {
            "ok": True,
            "data": {
                "items": [
                    {
                        "id": "mem111111",
                        "text": "Alex Example works at Acme Inc",
                        "stored_at_ct": "2026-11-01T09:00:00-06:00",
                    }
                ],
                "count": 1,
                "excluded": {},
                "label": "memory",
            },
        }
        reply = memory_tools.unwrap(
            {"result": {"content": [{"type": "text", "text": json.dumps(envelope)}]}}, {"_memory_tool": "memory_recall"}
        )
        flat = json.loads(reply["result"]["content"][0]["text"])
        self.assertNotIn("data", flat)
        excluded = {}
        rows = P._memory_people(lambda operation, arguments: flat, DAY, excluded)
        self.assertNotIn("people_memory_unavailable", excluded)
        self.assertEqual((excluded["people_memory_items"], excluded["people_memory_rows"]), (1, 2))
        self.assertEqual([(r["s"], r.get("kind")) for r in rows], [("memory", None), ("fact", "works_at")])

    def test_live_people_records_combines_sources_and_gracefully_counts_unavailable_grants(self):
        def read(operation, arguments):
            return None

        excluded = {}
        nodes, edges = P.live_people_records(read, DAY, excluded)
        self.assertEqual((nodes, edges), ([], []))
        self.assertEqual((excluded["people_gmail_unavailable"], excluded["people_memory_unavailable"]), (1, 1))

    def test_existing_personal_refresh_calls_both_readers_and_emits_counts_only(self):
        calls = []

        def read(operation, arguments):
            calls.append(operation)
            if operation == "gmail_headers":
                return {
                    "ok": True,
                    "data": {
                        "results": [
                            {
                                "id": "msg111111",
                                "internal_date": "1796083200000",
                                "from": "Alex Example <alex@example.com>",
                                "to": "Sam Sample <sam@example.com>",
                            }
                        ],
                        "truncated": False,
                    },
                }
            return {"ok": True, "items": []}

        output = io.StringIO()
        with (
            patch.object(sync, "real_records_live", return_value=([], [], {})),
            patch.object(sync, "life_records_live", return_value=([], [])),
            patch.object(sync, "jfm_records_live", return_value=([], [])),
            patch.object(sync.graph_life_live, "gateway_read", return_value=read),
            redirect_stdout(output),
        ):
            result = sync.main(
                ["--source", "real", "--ns", "prod"],
                client=gi.MemoryClient(),
                store=gi.MemoryStore(),
                now=lambda: datetime(2026, 12, 12),
                environ={},
            )
        self.assertEqual(result, 0)
        self.assertEqual(calls, ["gmail_headers", "memory_recall"])
        report = output.getvalue()
        self.assertIn('"gmail_messages": 1', report)
        self.assertIn('"gmail_rows": 2', report)
        self.assertIn('"memory_items": 0', report)
        self.assertIn('"memory_rows": 0', report)
        self.assertNotIn("Alex Example", report)
        self.assertNotIn("alex@example.com", report)

    def test_a_full_name_from_different_sources_is_one_person_with_dated_company_history_tagged_name_match(self):
        rows = [
            row("contacts", "Alex Example", "Acme Inc", "alex@example.com", "2026-11-01"),
            row("linkedin", "Alex Example", "Newco", "", "2026-12-01"),
            row("gmail", "A. Example", "", "ALEX@example.com", "2026-11-30"),
        ]
        nodes, edges, people, ex, _, _ = self.build(rows)
        self.assertEqual((len(people), ex["people_name_match_merged"]), (1, 1))
        works = sorted((e["evidence_at"], e["dst"]) for e in edges if e["type"] == "WORKS_AT")
        self.assertEqual(len(works), 2)
        self.assertEqual(works[-1][0], "2026-12-01")  # the newest company comes first in the history
        self.assertTrue([e for e in edges if e["type"] == "DOCUMENTED_IN" and "name-match" in e["ref"]])
        person = next(n for n in nodes if n["kind"] == "Person")
        self.assertEqual(person["alias"], "A. Example")

    def test_two_records_from_one_source_a_one_word_name_and_an_initial_stay_apart(self):
        _, _, people, ex, _, _ = self.build(
            [
                row("contacts", "Alex Example", "A Co"),
                row("contacts", "Alex Example", "B Co"),
                row("gmail", "Alex Example", "", "x@example.com"),
            ]
        )
        self.assertEqual((len(people), ex["people_apart_same_source"]), (3, 3))
        _, _, people, ex, _, _ = self.build(
            [row("contacts", "Alexander", "A Co"), row("gmail", "Alexander", "", "x@example.com")]
        )
        self.assertEqual((len(people), ex["people_apart_short_name"]), (2, 2))
        _, _, people, _, _, _ = self.build(
            [row("contacts", "A. Example", "A Co"), row("gmail", "A. Example", "", "x@example.com")]
        )
        self.assertEqual(len(people), 2)

    def test_a_unique_name_is_keyed_by_the_name_alone_and_attendance_is_kept(self):
        nodes, edges, people, _, _, _ = self.build(
            [row("calendar", "Sam Sample", "", "", "2026-10-01", "ev9", "Review")]
        )
        self.assertIn("Person:" + key("person", "Sam Sample"), people)
        self.assertIn("Meeting:" + id_key("meet", "ev9"), {gi.node_id(n) for n in nodes})
        self.assertEqual(sorted({e["type"] for e in edges}), ["ATTENDED", "DOCUMENTED_IN"])

    def test_a_relationship_is_written_on_two_sources_or_jims_word_and_one_inferred_source_is_a_proposal(self):
        base = [row("contacts", "Alex Example", "Acme"), row("gmail", "Sam Sample", "", "s@example.com")]
        rows = [
            *base,
            fact("Alex Example", "co_founder_of", "Acme", "gmail"),
            fact("Alex Example", "co_founder_of", "Acme", "calendar"),
            fact("Sam Sample", "advises", "Beta", "granola"),
            fact("Sam Sample", "worked_for", "Gamma", "memory", stated="1"),
        ]
        nodes, edges, people, ex, proposals, info = self.build([*rows, fact("Kim Keeper", "bytalos", "", "gmail")])
        self.assertEqual(len(people), 2)  # a Bytalos contact is a proposal only: no Person is written for them
        self.assertEqual(proposals.pop(0)["kind"], "bytalos")
        self.assertEqual(
            sorted(e["type"] for e in edges if e["type"] in P.LINKS.values() and e["type"] != "WORKS_AT"),
            ["CO_FOUNDER_OF", "WORKED_FOR"],
        )
        self.assertEqual([(p["kind"], p["company"]) for p in proposals], [("advises", "Beta")])
        person = next(n for n in nodes if n.get("name") == "Alex Example")
        self.assertEqual(person["relc"], "high")
        self.assertEqual((ex["people_links_co_founder_of"], ex["people_links_proposed"]), (1, 2))
        self.assertEqual({v["name"]: v["links"] for v in info.values()}["Alex Example"], {"co_founder_of"})

    def test_suggestions_are_at_most_three_skip_what_was_sent_and_name_a_meeting_or_a_quiet_relationship(self):
        rows = [
            row("calendar", "Alex Example", "", "", "2026-12-13", "ev1", "Sync", up="1"),
            row("gmail", "Sam Sample", "", "s@example.com", "2026-01-05"),
            fact("Sam Sample", "advises", "Beta", "gmail"),
            fact("Sam Sample", "advises", "Beta", "granola"),
            *[fact(f"Pat Person{c}", "advises", "Beta", "gmail") for c in "abcd"],
            *[row("contacts", f"Pat Person{c}") for c in "abcd"],
        ]
        _, _, _, _, proposals, info = self.build(rows)
        items = P.suggestions(proposals, info, DAY, [])
        self.assertEqual(len(items), 5)  # 3 facts to confirm and 2 suggestions, each group capped at 3
        again = P.suggestions(proposals, info, DAY, [i["key"] for i in items])
        self.assertFalse({i["key"] for i in items} & {i["key"] for i in again})
        subjects = " ".join(i["subject"] for i in P.suggestions([], info, DAY, []))
        self.assertIn("meeting in the next 24 hours", subjects)
        self.assertIn("no contact for 6 months", subjects)

    def test_a_refresh_without_the_private_file_keeps_the_people_and_names_resolve_by_alias(self):
        nodes, edges, _, _, _, _ = self.build(
            [row("contacts", "Alex Example", "Acme", "a@example.com"), row("gmail", "A. Example", "", "a@example.com")]
        )
        client = gi.MemoryClient()
        gi.apply(client, gi.MemoryStore(), "gi3-prod-v1", nodes, edges, datetime(2026, 12, 12, tzinfo=timezone.utc))
        kept_nodes, kept_edges = P.carry(*client.read_namespace("gi3-prod-v1")[:2])
        self.assertEqual((len(kept_nodes), len(kept_edges)), (len(nodes), len(edges)))
        self.assertTrue(all("suppressed" not in x for x in (*kept_nodes, *kept_edges)))

    def test_short_names_are_counted_and_a_row_of_the_wrong_shape_stops_the_load(self):
        _, _, people, ex, _, _ = self.build([row("contacts", "Al"), row("contacts", "Alex Example")])
        self.assertEqual((len(people), ex["people_rows_no_name"]), (1, 1))
        for bad in (
            {"s": "outlook", "name": "Alex Example"},
            {"s": "contacts", "name": 5},
            {"s": "fact", "kind": "owns", "name": "Alex Example"},
            "x",
        ):
            with self.assertRaises(SourceError):
                P.people_records([bad], DAY)

    def test_the_private_file_is_json_lines_and_a_bad_line_stops_the_load(self):
        with tempfile.NamedTemporaryFile("w", suffix=".jsonl") as f:
            f.write(json.dumps(row("contacts", "Alex Example")) + "\n\n")
            f.flush()
            self.assertEqual(len(P.load_rows(f.name)), 1)
            f.write("{nope\n")
            f.flush()
            with self.assertRaises(SourceError):
                P.load_rows(f.name)


if __name__ == "__main__":
    unittest.main()
