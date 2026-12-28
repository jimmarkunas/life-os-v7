"""Connected search: off changes nothing, no workspace shows in another, and an old or withdrawn vector is never used."""

from datetime import date, timedelta
import threading
import unittest
from unittest import mock

from lifeos.platform.graph import graph_aura, graph_connected as gc, graph_index as gi, graph_workspace as gw
from lifeos.platform.graph import graph_tools as gt, graph_workspace_read as gwr
from tests.platform.test_graph_workspace import FakeAura
from tools import graph_vectors as tool

TODAY = date(2026, 12, 25)


class Embed:
    version = "made-up-1"

    def __call__(self, text, query=False):
        return [1.0] * gc.DIMENSIONS


class Fake(FakeAura):
    """The statements of the search over plain dicts. `leak` answers a vector search with every workspace's vectors."""

    def __init__(self):
        super().__init__()
        self.vectors, self.leak, self.sent = {}, False, []

    def __call__(self, text, mode, **q):
        if text not in gc.READS | tool.LoaderDriver("neo4j+s://abc123.databases.neo4j.io", "u", "p")._allowed:
            if text not in gwr.STATEMENTS:
                raise AssertionError("statement is not on an allowlist")
        self.sent.append(text)
        if text == gi.READ_VERSION:
            return [{"version": "5.27-aura"}]
        if text in gc.WORKSPACE_INDEX.values() or text == gc.FILTERED_INDEX:
            return []
        if text == gc.READ_VECTORS:
            return [{"record": i, **v} for i, v in self.vectors.items()]
        if text in gc.WRITE_VECTOR.values():
            self.vectors.update({r["record"]: dict(r["p"]) for r in q["rows"]})
            return []
        if text == gc.DROP_VECTOR:
            for r in q["rows"]:
                self.vectors[r["record"]].update(state="removed", embedding=None)
            return []
        if text == gc.NEAR_FILTERED or text in gc.NEAR_PER_WORKSPACE.values():
            return [
                {"id": i, "ws": v["ws"], "score": 1.0}
                for i, v in self.vectors.items()
                if (self.leak or v["ws"] == q["ws"])
                and v["state"] == "active"
                and v["expires"] > q["today"]
                and (n := self.nodes.get(i))
                and not n["suppressed"]
                and n["source_version"] == v["source_version"]
            ]
        seen = {
            i: n
            for i, n in self.nodes.items()
            if n["ns"] == q.get("ns") and n["ws"] in q.get("ws", ()) and not n["suppressed"]
        }
        if text == gc.TRAVERSE:
            named = [
                n["id"]
                for n in sorted(seen.values(), key=lambda row: row["id"])
                if any(word in n.get("name", "").lower() for word in q["words"])
            ][: gc.MAX_STARTS]
            starts = list(dict.fromkeys([*q["vector_starts"], *named]))[: gc.MAX_STARTS]

            def adjacent(frontier):
                found = []
                for at in frontier:
                    for link_id, edge in self.links.items():
                        a, b = edge["src"], edge["dst"]
                        if at not in (a, b) or a not in seen or b not in seen or edge["t"] == "MAY_RELATE_TO":
                            continue
                        found.append({"at": at, "link": link_id, "to": b if at == a else a})
                return sorted(found, key=lambda row: (row["link"], row["at"]))[: gwr.MAX_ROWS]

            first = adjacent(starts)
            frontier = list(dict.fromkeys(row["to"] for row in first if row["to"] not in starts))
            second = adjacent(frontier)
            ids = list(dict.fromkeys([*starts, *(row["to"] for row in first), *(row["to"] for row in second)]))
            link_ids = {row["link"] for row in (*first, *second)}
            rows = [
                {"kind": "record", "p": seen[i], "ws": seen[i]["ws"], "selected_starts": starts}
                for i in ids
                if i in seen
            ]
            rows.extend(
                {
                    "kind": "link",
                    "p": edge["p"],
                    "ws": edge["p"]["ws"],
                    "selected_starts": starts,
                    "type": edge["t"],
                    "src": edge["src"],
                    "dst": edge["dst"],
                }
                for i, edge in self.links.items()
                if i in link_ids and edge["src"] in seen and edge["dst"] in seen
            )
            return rows
        return self._rows(text, q)


class Connected(unittest.TestCase):
    def setUp(self):
        gwr._HELD.clear()
        self.fake = Fake()
        self.area = gw.AuraArea(self.fake)
        self.area.run = self.fake
        self.filtered, self.counts = tool.load(self.area, Embed(), TODAY)
        self.access = tool.made_up_access(owner=("personal", "bytalos", "tgp"), partner=("bytalos",))

    def reader(self, name, want=None):
        return gwr.Reader(self.fake, gw.NS_TEST, "http", {"credential": name}, want, access=lambda: self.access)

    def search(self, way, check=gc.made_up_check):
        return gc.Search(way, Embed(), self.filtered, lambda: TODAY, check)

    def test_person_records_need_a_name_mention_or_a_shown_direct_fact_and_drop_notes(self):
        person_id, role_id = "Personal/Person:synthetic", "Personal/Role:synthetic"
        person = {
            "id": person_id,
            "kind": "Person",
            "ws": "Personal",
            "source": "fixture:synthetic-person",
            "source_version": "1",
            "name": "Avery Example",
            "alias": "crude synthetic label",
            "rel": "private synthetic note",
            "suppressed": False,
        }
        role = {
            "id": role_id,
            "kind": "Role",
            "ws": "Personal",
            "source": "fixture:synthetic-role",
            "source_version": "1",
            "name": "Synthetic Analyst",
            "suppressed": False,
        }

        def check(source):
            return "1" if source.startswith("fixture:synthetic-") else None

        unrelated = self.search("graph", check)._checked(
            {"records": [person], "links": [], "starts": [person_id]}, TODAY, "show project milestones"
        )
        self.assertEqual(unrelated["records"], [])
        self.assertNotIn("crude synthetic label", str(unrelated))
        self.assertNotIn("private synthetic note", str(unrelated))

        contact_for = {
            "id": "Personal/CONTACT_FOR|synthetic",
            "type": "CONTACT_FOR",
            "src": person_id,
            "dst": role_id,
            "ws": "Personal",
            "source": "fixture:synthetic-link",
            "source_version": "1",
            "true_until": "unknown",
            "true_from": "unknown",
            "seen_on": "2026-12-25",
            "basis": "confirmed",
            "suppressed": False,
        }
        named = self.search("graph", check)._checked(
            {"records": [person, role], "links": [contact_for], "starts": [person_id]},
            TODAY,
            "What role does Avery Example have?",
        )
        self.assertEqual(named["records"][0]["name"], "Avery Example")
        self.assertEqual(named["records"][0]["role"], ["Synthetic Analyst"])
        self.assertNotIn("crude synthetic label", str(named))
        self.assertNotIn("private synthetic note", str(named))

        linked = self.search("graph", check)._checked(
            {"records": [person, role], "links": [contact_for], "starts": [role_id]}, TODAY, "show project milestones"
        )
        self.assertEqual(linked["facts"][0]["subject"], "Avery Example")
        self.assertNotIn("crude synthetic label", str(linked))
        self.assertNotIn("private synthetic note", str(linked))

    def test_real_loader_vector_text_uses_only_persisted_fields_for_approved_kinds(self):
        for kind in gc.VECTOR_KINDS:
            with self.subTest(kind=kind):
                expected = "synthetic words" if kind == "Page" else ""
                self.assertEqual(gc.loader_vector_text({"kind": kind, "name": "synthetic words"}), expected)
        self.assertEqual(gc.loader_vector_text({"kind": "Page", "title": "synthetic title"}), "")
        self.assertEqual(gc.loader_vector_text({"kind": "Page", "text": "synthetic text"}), "")
        self.assertEqual(gc.loader_vector_text({"kind": "Page", "statement": "synthetic statement"}), "")
        self.assertEqual(gc.loader_vector_text({"kind": "Person", "name": "synthetic person"}), "")

    def test_the_attack_across_workspaces_and_the_three_ways(self):
        self.assertFalse(self.filtered)  # 5.27 has no filter inside the search: one index per workspace
        result = tool.checks(self.fake, Embed(), self.filtered)
        self.assertTrue(all(result.values()), result)
        self.fake.leak = True  # a broken index hands over everything: the whole answer is refused
        with self.assertRaisesRegex(gi.Failed, "ROW_OUTSIDE_SCOPE"):
            self.search("vectors").answer(self.reader("partner"), "made-up idea")
        self.fake.sent.clear()
        for who in (self.reader("nobody"), self.reader("partner", ["Personal"])):
            with self.assertRaises(gi.Refused):
                self.search("vectors").answer(who, "made-up idea")
        self.assertEqual(self.fake.sent, [])

    def test_search_uses_one_guarded_graph_read_for_names_paths_and_results(self):
        self.fake.sent.clear()
        out = self.search("graph").answer(self.reader("owner"), "made-up idea")
        graph_reads = [statement for statement in self.fake.sent if statement in gc.READS | gwr.STATEMENTS]
        self.assertTrue(out["facts"])
        self.assertEqual(graph_reads.count(gc.TRAVERSE), 1)
        self.assertEqual(len(graph_reads), 1)

    def test_a_grant_that_ended_is_not_served_from_the_held_answer(self):
        self.search("graph").answer(self.reader("partner"), "made-up idea")
        self.access.grants = ()
        with self.assertRaises(gi.Refused):
            self.search("graph").answer(self.reader("partner"), "made-up idea")

    def test_an_old_or_withdrawn_vector_is_never_used(self):
        self.assertEqual(self.counts["embedded"], self.counts["wanted"])
        ids = [i for i, v in self.fake.vectors.items() if v["ws"] == "Bytalos"]
        changed, hidden = ids[0], ids[1]
        self.fake.nodes[changed]["source_version"] = "2"
        self.fake.nodes[hidden]["suppressed"] = True
        near = self.search("vectors").near(self.reader("partner"), Embed()("q"))
        self.assertEqual(set(near), set(ids[2:]))
        records = self.area.read_area(gw.NS_TEST)[0]
        counts = gc.sync(self.fake, gw.NS_TEST, records, tool.made_up_text, Embed(), TODAY)
        self.assertEqual((counts["removed"], counts["embedded"]), (2, 1))  # the changed one is made anew
        self.assertIsNone(self.fake.vectors[hidden]["embedding"])
        self.assertFalse(any("text" in v for v in self.fake.vectors.values()))  # never the words
        later = self.search("vectors")
        later.today = lambda: TODAY + timedelta(days=gc.DAYS_VALID)
        self.assertEqual(later.near(self.reader("partner"), Embed()("q")), [])

    def test_a_fact_its_source_no_longer_holds_is_not_stated(self):
        changed = self.search("graph", lambda _source: "2").answer(self.reader("partner"), "made-up person")
        self.assertEqual((changed["facts"], changed["records"]), ([], []))
        self.assertTrue(changed["not_checked"])
        gwr._HELD.clear()
        unknown = self.search("graph", lambda _source: None).answer(self.reader("partner"), "made-up person")
        self.assertEqual(unknown["facts"], [])
        self.assertTrue(unknown["not_checked"])

    def test_rows_from_one_source_keep_their_own_versions(self):
        source = "synthetic:source"
        first, second, missing, unapproved = (
            "synthetic-area/Item:one",
            "synthetic-area/Item:two",
            "synthetic-area/Item:three",
            "synthetic-area/Item:four",
        )
        rows = [
            {"id": first, "ws": "synthetic-area", "source": source, "source_version": "2026-12-24"},
            {"id": second, "ws": "synthetic-area", "source": source, "source_version": "2026-12-25"},
            {"id": missing, "ws": "synthetic-area", "source": source, "source_version": None},
            {
                "id": unapproved,
                "ws": "synthetic-area",
                "source": "synthetic:unapproved",
                "source_version": "2026-12-25",
            },
        ]
        with (
            mock.patch.object(gc.gw, "WORKSPACES", {"synthetic-area"}),
            mock.patch.object(gc.gw, "g2_approved", side_effect=lambda _ws, name: name == source),
        ):
            checked = gc.Search("graph", Embed(), check=None)._checked(
                {"records": rows, "links": [], "starts": [first, second, missing, unapproved]}, TODAY
            )

        self.assertEqual([row["id"] for row in checked["records"]], [first, second])
        self.assertEqual([row["source_version"] for row in checked["records"]], ["2026-12-24", "2026-12-25"])
        self.assertEqual(checked["not_checked"], [source, "synthetic:unapproved"])

    def test_a_search_that_outlasts_the_time_left_answers_unavailable_and_adds_nothing(self):
        release = threading.Event()
        search = mock.Mock(way="graph")
        wired = {"run": self.fake, "search": search}
        with mock.patch.object(gc, "_for_caller", lambda *a: release.wait(5) or {"status": "OK", "facts": [1]}):
            slow = gc.for_caller(wired, "owner", "made-up idea", 0.1)
            spent = gc.for_caller(wired, "owner", "made-up idea", -2.0)
        release.set()
        self.assertEqual((slow, spent), ({"way": "graph", "status": "DEADLINE_EXCEEDED"},) * 2)

    def test_real_wiring_serves_g2_sources_inside_the_workspace_walls(self):
        live = Fake()
        area = gw.AuraArea(live)
        area.run = live
        personal = {
            "kind": "Company",
            "ws": "Personal",
            "key": "a" * 16,
            "name": "Made-up Personal plan",
            "source": "notion:target-companies",
            "source_version": "1",
        }
        company = {
            "kind": "Company",
            "ws": "Bytalos",
            "key": "b" * 16,
            "name": "Made-up Bytalos plan",
            "source": "notion:business-plan",
            "source_version": "1",
        }
        meeting = {
            "kind": "Meeting",
            "ws": "Bytalos",
            "key": "c" * 16,
            "name": "Made-up Bytalos review",
            "source": "notion:business-plan",
            "source_version": "1",
        }
        meeting_id, company_id = gw.record_id(meeting), gw.record_id(company)
        link = {
            "type": "ABOUT",
            "src": meeting_id,
            "dst": company_id,
            "ws": "Bytalos",
            "true_from": gw.UNKNOWN,
            "true_until": gw.UNKNOWN,
            "seen_on": "2026-12-25",
            "source": "notion:business-plan",
            "source_version": "1",
            "basis": "confirmed",
            "confidence": "high",
        }
        gw.apply(area, gw.NS_REAL, [personal, company, meeting], [link])
        access = tool.made_up_access(owner=("personal",), partner=("bytalos",), tgp_only=("tgp",))
        base_reader = gwr.Reader

        def reader_factory(run, ns, transport, facts, want=None, build=False, **kwargs):
            return base_reader(run, ns, transport, facts, want, build, access=lambda: access, **kwargs)

        with (
            mock.patch.object(gc.gw, "AuraArea", return_value=area),
            mock.patch.object(gwr, "Reader", reader_factory),
        ):
            wired = gc.wire({"GRAPH_SEARCH": "graph"}, ("neo4j+s://abc123.databases.neo4j.io", "user", "password"))
            partner = gc.for_caller(wired, "partner", "Made-up Bytalos plan")
            owner = gc.for_caller(wired, "owner", "Made-up Personal plan")
            before_refusals = len(live.sent)
            unknown = gc.for_caller(wired, "unknown", "Made-up Bytalos plan")
            tgp = gc.for_caller(wired, "tgp_only", "Made-up Bytalos plan")
            after_refusals = len(live.sent)
            no_match = gc.for_caller(wired, "owner", "Zebra")

        self.assertEqual(partner["status"], "OK")
        self.assertEqual({row["workspace"] for row in partner["records"]}, {"Bytalos"})
        self.assertTrue(partner["facts"])
        self.assertTrue(
            all(row["source"] == "notion:business-plan" and row["source_version"] == "1" for row in partner["records"])
        )
        self.assertTrue(
            all(row["source"] == "notion:business-plan" and row["source_version"] == "1" for row in partner["facts"])
        )
        self.assertEqual({row["workspace"] for row in owner["records"]}, {"Personal"})
        self.assertEqual(unknown["status"], "denied")
        self.assertEqual(tgp["status"], "denied")
        self.assertEqual(after_refusals, before_refusals)
        self.assertEqual((no_match["status"], no_match["facts"], no_match["records"]), ("NO_RESULTS", [], []))

    def test_connected_failures_return_only_fixed_codes(self):
        class BrokenSearch:
            way = "graph"

            def __init__(self, error):
                self.error = error

            def answer(self, *_args):
                raise self.error

        class AuthorizedReader:
            def __init__(self, *_args, **_kwargs):
                pass

            def _scope(self):
                return "made-up-client", ("Personal",)

        cases = (
            (gi.Unserved("NO_LOAD"), "NO_LOAD"),
            (graph_aura.AuraHttpError("AURA_UNREACHABLE"), "AURA_UNREACHABLE"),
            (graph_aura.AuraHttpError("AURA_REJECTED"), "AURA_REJECTED"),
            (graph_aura.AuraHttpError("AURA_BAD_REPLY"), "AURA_BAD_REPLY"),
            (graph_aura.AuraHttpError("AURA_STATEMENT_REFUSED"), "AURA_STATEMENT_REFUSED"),
            (RuntimeError("made-up private detail"), "GRAPH_ERROR"),
        )
        for error, code in cases:
            with self.subTest(code=code):
                wired = {"run": self.fake, "search": BrokenSearch(error)}
                with mock.patch.object(gwr, "Reader", AuthorizedReader):
                    out = gc._for_caller(wired, "owner", "made-up")
                self.assertEqual(out, {"way": "graph", "status": code})
                if code == "GRAPH_ERROR":
                    self.assertNotIn("made-up private detail", repr(out))

    def test_a_vector_whose_record_moved_to_another_workspace_is_made_anew_there(self):
        moved = next(i for i, v in self.fake.vectors.items() if v["ws"] == "Bytalos")
        self.fake.vectors[moved]["ws"] = "Personal"  # the vector was made when the record sat in another workspace
        records = self.area.read_area(gw.NS_TEST)[0]
        counts = gc.sync(self.fake, gw.NS_TEST, records, tool.made_up_text, Embed(), TODAY)
        self.assertEqual((counts["removed"], counts["embedded"]), (1, 1))
        self.assertEqual(self.fake.vectors[moved]["ws"], "Bytalos")

    def test_a_slow_connected_search_costs_nothing_but_itself_through_run(self):
        release = threading.Event()
        search = mock.Mock(way="graph")
        base = {"status": "OK", "facts": [{"subject": "a"}], "skipped": {}, "used": ["graph"]}
        args = {"question": "made-up idea", "_client": "owner"}
        wired = {"run": self.fake, "search": search}
        with (
            mock.patch.object(gt, "READ_BUDGET", 1.0),
            mock.patch.object(gt, "_ask_sources", lambda *_a: dict(base)),
            mock.patch.object(gc, "_for_caller", lambda *a: release.wait(5) or {"status": "OK", "facts": [1]}),
        ):
            off = gt.run("ask_sources", args, {})
            on = gt.run("ask_sources", args, {"connected": wired})
        release.set()
        self.assertEqual((off["status"], on["status"], on["facts"]), ("OK", "OK", base["facts"]))
        self.assertEqual(on["connected"], {"way": "graph", "status": "DEADLINE_EXCEEDED"})
        self.assertNotIn("timeout", repr(on["skipped"]))

    def test_a_vector_written_again_loses_the_label_of_every_other_workspace(self):
        for ws, text in gc.WRITE_VECTOR.items():
            others = [label for other, label in gc.LABEL.items() if other != ws]
            self.assertIn("REMOVE v:" + ":".join(others), text)
            self.assertTrue(text.endswith(f"v:{gc.LABEL[ws]}"))

    def test_a_wiring_error_of_any_kind_leaves_the_switch_off_and_the_gateway_starting(self):
        for error in (RuntimeError("x"), ValueError("y"), KeyError("z")):
            state = {}
            with mock.patch.object(gt.graph_connected, "wire", side_effect=error):
                gt.wire({}, state)
            self.assertIsNone(state["connected"])

    def test_off_is_the_default_and_adds_nothing(self):
        for value in (None, "", "on", "yes"):
            self.assertIsNone(gc.wire({"GRAPH_SEARCH": value} if value else {}, ["a", "b", "c"]))
        self.assertIsNone(gc.for_caller(None, "owner", "made-up idea"))
        self.fake.sent.clear()
        self.assertIsNone(self.search("off").answer(self.reader("owner"), "made-up idea"))
        self.assertEqual(self.fake.sent, [])


class QuestionsGoFirst(unittest.TestCase):
    def test_a_waiting_question_is_measured_before_the_texts_that_queue_behind_it(self):
        import json

        order, held, asking = [], threading.Event(), threading.Event()

        def opener(request, timeout=0):
            said = json.loads(request.data)["input"]
            order.append(said)
            if "tulip" in said:
                asking.set()
                held.wait(5)
            reply = mock.MagicMock()
            vector = {"data": [{"embedding": [1.0] * gc.DIMENSIONS}]}
            reply.__enter__.return_value.read.return_value = json.dumps(vector).encode()
            return reply

        model = gc.Embedder(opener, timeout=5)
        question = threading.Thread(target=model, args=("tulip?", True))
        question.start()
        self.assertTrue(asking.wait(5))
        texts = [threading.Thread(target=model, args=(f"text {n}",)) for n in range(3)]
        for thread in texts:
            thread.start()
        texts[0].join(0.2)
        self.assertEqual(order, ["search_query: tulip?"])  # none of them went to the model meanwhile
        held.set()
        for thread in (question, *texts):
            thread.join(5)
        self.assertEqual(len(order), 4)

    def test_a_question_that_fails_does_not_hold_the_texts(self):
        def down(request, timeout=0):
            raise OSError

        model = gc.Embedder(down, timeout=5)
        with self.assertRaises(gi.Unserved):
            model("tulip?", True)
        self.assertEqual(gc._QUESTIONS, [0])


if __name__ == "__main__":
    unittest.main()
