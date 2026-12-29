import threading
import unittest
from datetime import date
from unittest import mock

from lifeos.platform.graph import graph_life_key, graph_questions as gq, graph_tools as gt, graph_workspace as gw
from lifeos.platform.graph import graph_workspace_sources as gws
from lifeos.sources.pipeline import graph_workspace_career, graph_workspace_jira, graph_workspace_readers as gwn
from tests.platform.test_graph_proactive import link, node, rid
from tests.platform import test_graph_workspace_career_projects as made, test_graph_workspace_readers as lists
from tests.platform.test_graph_workspace import FakeAura
from tools.graph_workspace import made_up_access

TODAY = date(2026, 12, 27)  # the day the helpers of test_graph_proactive count from
TARGET, CAREER, PEOPLE, FOLLOW = (
    "notion:target-companies",
    "notion:career-evidence",
    "drive:people2",
    "followup:personal",
)


class World(FakeAura):
    """The four statements over made-up records. A record passes the graph's own checks before the new marks are added."""

    def __init__(self):
        super().__init__()
        self.sent, self.leak = [], False
        n, k = [], []

        def add(kind, word, name=None, **kw):
            n.append(node(kind, word, **({"name": name} if name else {}), **kw))
            return n[-1]

        def tie(kind, a, b, **kw):
            k.append(link(kind, a, b, **kw))

        kite, oak, elm = (add("Company", w, f"Made-up {w.title()}", source=TARGET) for w in ("kite", "oak", "elm"))
        ana, ben, cal = (add("Person", w, f"{w.title()} Example", source=PEOPLE) for w in ("ana", "ben", "cal"))
        tie("WORKS_AT", ana, kite, source=PEOPLE)
        tie("WORKS_AT", ben, oak, source="contacts:people2-name-match", basis="inferred")
        maps = add("Industry", "maps", "Cartography", source=CAREER)
        tie("IN_INDUSTRY", kite, maps, source=CAREER)
        for who, days in ((ana, -40), (ana, -10), (cal, -5), (ben, -200), (cal, 9)):
            talk = add("Meeting", f"talk {who['key']} {days}", f"Made-up talk {-days}", source="calendar:people2")
            tie("ATTENDED", who, talk, source="calendar:people2", seen=days)
        move = add("Goal", "g1", "Made-up boat move", source="jira:jfm", status="In Progress", quarter="goals-2027-q1")
        move["key"] = graph_life_key.id_key("goal", "JFM-7")
        add("Goal", "g2", "Made-up quiet goal", source="jira:jfm", status="To Do", quarter="goals-2027-q1")
        late, soon, bare = (
            add("Task", w, f"Made-up {w}", source="jira:jfm", status="To Do", **due)
            for w, due in (
                ("late step", {"due": "2027-02-01"}),
                ("soon step", {"due": "2027-01-04"}),
                ("bare step", {}),
            )
        )
        done = add("Task", "done", "Made-up done step", source="jira:jfm", status="Done", due="2026-12-01")
        for task, top in ((late, move), (soon, late), (bare, move), (done, move)):
            tie("PART_OF", task, top)
        sails, knots, ropes = (add("Skill", w, w.title(), source=CAREER) for w in ("sails", "knots", "ropes"))
        trip = add("Experience", "trip", "Made-up harbour rescue programme", source=CAREER)
        proof, end = (
            add(kd, "p", nm, source=CAREER) for kd, nm in (("Evidence", "Made-up Oak"), ("Outcome", "Ten boats saved"))
        )
        role = add("Role", "role", "Made-up mate", source=CAREER)
        tie("DEMONSTRATES", trip, sails, source=CAREER)
        tie("SUPPORTED_BY", trip, proof, source=CAREER)
        tie("LED_TO", trip, end, source=CAREER)
        tie("USES", role, knots, source=CAREER)
        mine = add(
            "Commitment", "mine", source=FOLLOW, status="open", due="2027-01-02", owed="by_jim", due_basis="guess"
        )
        add("Commitment", "theirs", source=FOLLOW, status="open", owed="to_jim")
        add("Commitment", "past", source=FOLLOW, status="closed", owed="by_jim")
        tie("OWES", mine, ana, source=FOLLOW, basis="inferred")
        other = add("Person", "zed", "Zed Partner", ws="Bytalos", source="calendar:work")
        desk = add("Meeting", "desk", "Made-up desk talk", ws="Bytalos", source="calendar:work")
        tie("ATTENDED", other, desk, source="calendar:work", seen=-4)
        self.hold(n, k)
        self.kite, self.oak, self.elm = (self.nodes[rid(c)] for c in (kite, oak, elm))
        self.kite.update(visa_route="H-1B", search_tier="Tier 1", markets="A, B")
        self.elm.update(visa_route="TN", search_tier="Tier 2")

    def hold(self, records, links):
        nodes, links = gw.validate_all(records, links)
        self.nodes = {i: {**r, "id": i, "ns": gw.NS_REAL} for i, r in nodes.items()}
        self.links = {i: {"t": e["type"], "p": e, "src": e["src"], "dst": e["dst"]} for i, e in links.items()}

    def run(self, text, mode, **q):
        assert text in gq.STATEMENTS and mode == "READ" and q["ns"] == gw.NS_REAL
        self.sent.append(text)
        spaces = gw.WORKSPACES if self.leak else q["ws"]
        seen = {i: n for i, n in self.nodes.items() if n["ws"] in spaces and not n["suppressed"]}
        if text == gq.RECORDS:
            marked = lambda n: (
                not q["targets"] or n["source"] in q["targets"] or n.get("visa_route") or n.get("search_tier")
            )
            return [{"ws": n["ws"], "n": n} for n in seen.values() if n["kind"] == q["kind"] and marked(n)]
        rows = [
            {"type": e["t"], "ws": e["p"]["ws"], "r": e["p"], "a": seen[e["src"]], "b": seen[e["dst"]]}
            for e in self.links.values()
            if e["src"] in seen and e["dst"] in seen
        ]
        if text == gq.MET:
            return [r for r in rows if r["type"] == "ATTENDED" and q["low"] <= r["r"]["seen_on"] <= q["high"]]
        end = "a" if text == gq.TIES_OUT else "b"
        return [r for r in rows if r["type"] in q["types"] and r[end]["id"] in q["ids"]]


class Questions(unittest.TestCase):
    def setUp(self):
        self.world = World()
        self.access = made_up_access(owner=("personal", "bytalos"), partner=("bytalos",), client=("tgp",))

    def ask(self, question, who="owner"):
        """-> (the rows as "subject | value", the notes), or the fixed word a refusal gives."""
        asked = gq.plans(question, TODAY)
        self.assertTrue(asked, question)
        out = gq.for_caller(self.world.run, who, asked, TODAY, access=lambda: self.access)
        if isinstance(out, str):
            return out
        for fact in (f for part in out for f in part["facts"]):
            self.assertRegex(fact["cite"]["revision"], r"^2026-\d\d-\d\d$")
            self.assertTrue(gw.g2_approved(fact["workspace"], fact["cite"]["source"]))
        return [f"{f['subject']} | {f['value']}" for p in out for f in p["facts"]], "; ".join(
            n for p in out for n in p["notes"]
        )

    def test_contacts_by_route_tier_and_industry(self):
        rows, notes = self.ask("Who do I know at companies with a visa route, and how are they tied?")
        self.assertEqual(
            rows,
            [
                "Ana Example | works at Made-up Kite; route H-1B; tier Tier 1; markets A, B; industry Cartography; from the LinkedIn export"
            ],
        )
        self.assertIn("1 of 3 target companies carry no route; 2 target companies fit", notes)
        self.assertIn("no contact recorded at 1 of 2 matching companies: Made-up Elm", notes)
        self.assertEqual(self.ask("Which contacts do I have at tier 2 companies?")[0], [])
        self.assertEqual(self.ask("Which contacts do I have at H-1B companies?")[0], rows)
        self.assertEqual(self.ask("Who do I know at cartography companies?")[0], rows)
        rows, _ = self.ask("Which contacts work at my target companies?")
        self.assertIn("Ben Example | works at Made-up Oak; from the contacts, inferred", rows)

    def test_a_mark_no_company_carries_is_named_and_nothing_is_filled_in(self):
        for company in (self.world.kite, self.world.elm):
            company.pop("visa_route")
        rows, notes = self.ask("Who do I know at companies with a visa route?")
        self.assertEqual(
            (rows, notes), ([], "no target company in the graph carries a route, so it cannot be filtered by route")
        )

    def test_open_tasks_in_due_order_with_the_steps_below_them(self):
        names = ["Made-up soon step", "Made-up late step", "Made-up bare step"]
        for question in (
            "What is still open under JFM-7, in due order?",
            "Which open tasks are left for the boat move goal?",
        ):
            rows, notes = self.ask(question)
            self.assertEqual([r.split(" | ")[0] for r in rows], names)
            self.assertIn("3 open and 1 done", notes)
        self.assertIn("no due date recorded", rows[-1])
        self.assertEqual(len(self.ask("Which open tasks under JFM-7 are due by January 10?")[0]), 1)
        self.assertEqual(self.ask("What is open under JFM-99?"), ([], "JFM-99 is not in the graph"))

    def test_goals_with_their_open_tasks_and_the_ones_with_none(self):
        rows, _ = self.ask("Which goals for Q1 2027 have open tasks?")
        self.assertIn("3 open tasks: Made-up soon step (due 2027-01-04)", rows[0])
        self.assertEqual(
            self.ask("Which goals have no open task?")[0], ["Made-up quiet goal | no open task in the graph [2027-q1]"]
        )

    def test_skills_without_an_experience_and_experience_with_its_evidence(self):
        rows, notes = self.ask("Which skills have no experience behind them?")
        self.assertEqual(
            sorted(rows),
            [
                "skill named in a job, with no experience that shows it | Knots",
                "skill with no experience linked | Ropes",
            ],
        )
        self.assertIn("2 of 3 skills", notes)
        for question in ("What experience shows sails?", "What experience do I have with harbour rescue?"):
            rows, _ = self.ask(question)
            self.assertEqual(len(rows), 1)
            self.assertIn("at a company not recorded; led to: Ten boats saved; evidence: Made-up Oak", rows[0])
        self.assertEqual(self.ask("What experience shows ropes?"), ([], "no experience is linked to Ropes"))

    def test_people_met_in_a_period_with_company_and_industry(self):
        rows, notes = self.ask("Who have I met since November 1, and what company and industry are they in?")
        self.assertEqual([r.split(" | ")[0] for r in rows], ["Zed Partner", "Cal Example", "Ana Example"])
        self.assertIn("2 meetings in this period; company Made-up Kite; industry Cartography", rows[2])
        self.assertIn("company not recorded; industry not recorded", rows[1])
        self.assertIn("company not recorded for 2 of them", notes)
        self.assertEqual(self.ask("Who did I meet in September?")[0], [])
        rows, _ = self.ask("Which contacts at tier 1 companies did I meet since November 1?")
        self.assertEqual([r.split(" | ")[0] for r in rows], ["Ana Example"])
        rows, notes = self.ask("Who did I speak with this week at companies with a visa route?")
        self.assertEqual((rows, "cannot be filtered by route" in notes), ([], True))

    def test_open_promises_with_person_and_date(self):
        rows, notes = self.ask("Which promises are still open?")
        self.assertEqual(
            rows,
            [
                "Jim owes: Ana Example | open; due 2027-01-02 (a guess, nobody wrote it down)",
                "owed to Jim by: person not recorded | open; no due date recorded",
            ],
        )
        self.assertIn("person not recorded for 1 of 2", notes)
        self.assertEqual(len(self.ask("What do I owe Ana?")[0]), 1)
        self.assertEqual(self.ask("What do I owe Zelda?")[0], [])

    def test_periods(self):
        day = date.fromisoformat
        for words, ahead, low, high in (
            ("since Oct 7", False, "2026-10-07", "2026-12-27"),
            ("in the last 3 weeks", False, "2026-12-06", "2026-12-27"),
            ("last month", False, "2026-11-01", "2026-11-30"),
            ("since last quarter", False, "2026-07-01", "2026-12-27"),
            ("in October 2025", False, "2025-10-01", "2025-10-31"),
            ("between January 5 and February 2", True, "2027-01-05", "2027-02-02"),
            ("next week", True, "2026-12-28", "2027-01-03"),
            ("in Q1 2027", True, "2027-01-01", "2027-03-31"),
        ):
            self.assertEqual(gq.period(words, TODAY, ahead), (day(low), day(high)), words)
        self.assertIsNone(gq.period("on February 31", TODAY))

    def test_ordinary_questions_are_left_alone(self):
        for question in (
            "What are my goals?",
            "Where does Ana Example work?",
            "What did we decide about the gateway?",
            "What is open under LOS8-41?",
            "Who is the owner of the release?",
            "What is the policy on evidence?",
            "",
            None,
        ):
            self.assertEqual(gq.plans(question, TODAY), [], question)

    def test_who_may_read_what(self):
        question = "Who did I meet since November 1?"
        self.assertEqual([r.split(" | ")[0] for r in self.ask(question, "partner")[0]], ["Zed Partner"])
        self.world.sent.clear()
        for who in ("client", "nobody"):  # a TGP grant alone, and no grant
            self.assertEqual(self.ask(question, who), "denied")
        self.assertEqual(self.world.sent, [])
        self.world.leak = True  # a row of another workspace refuses the whole answer
        self.assertEqual(self.ask(question, "partner"), "unavailable")

    def test_the_loaders_own_rows_answer_the_questions(self):
        """The rows come from the real readers and the real merge, so a name or shape that changes there fails here."""
        day = TODAY.isoformat()
        choice = lambda name: {"type": "select", "select": {"name": name}}
        columns = {
            "Name": {"type": "title", "title": [{"plain_text": "Made-up employer"}]},
            "Visa Route": choice("TN, H-1B"),
            "Search Tier": choice("Tier 1"),
            "Markets": {"type": "multi_select", "multi_select": [{"name": "North"}, {"name": "South"}]},
        }

        class Targets(lists.Notion):
            def query_data_source(self, source_id, body):
                return {"results": [{"id": "r1", "properties": columns, "last_edited_time": day}], "has_more": False}

        ids = {gwn.page_mark(lists.LIVE): lists.LIVE}
        targets = gwn.database(
            Targets(), lists.rows("Personal", TARGET), tuple(ids), "Company", "co", ids, gwn.TARGET_COLUMNS
        )
        career = graph_workspace_career.records([made.career_row()], day)
        steps = [
            made.task(f"JFM-{n}", "JFM-201", f"Made-up step {n}", due)
            for n, due in ((202, "2027-03-01"), (203, "2027-02-01"), (204, None))
        ]
        top = made.Jira([made.epic("JFM-101", "Made-up project")], [made.task("JFM-201", "JFM-101", due=None)], steps)
        records, links, rejected, _ = gws.combine(
            [gws.from_source_rows(*part[:2]) for part in (career, targets, graph_workspace_jira.records(top, day))]
        )
        self.assertEqual(rejected, [])
        firm = next(r for r in records if r["kind"] == "Company")
        ana = node("Person", "ana", source=PEOPLE, name="Ana Example")
        talk = node("Meeting", "talk", source="calendar:people2", name="Made-up talk")
        links += [link("WORKS_AT", ana, firm, source=PEOPLE), link("ATTENDED", ana, talk, source="calendar:people2")]
        self.world.hold([*records, ana, talk], links)
        marks = "route TN, H-1B; tier Tier 1; markets North, South; industry Made-up industry (inferred)"
        for question in ("Who do I know at companies with a TN route?", "Who do I know at tier 1 companies?"):
            rows, notes = self.ask(question)
            self.assertEqual(rows, [f"Ana Example | works at Made-up employer; {marks}; from the LinkedIn export"])
            self.assertIn("1 target companies fit", notes)
        self.assertIn("industry Made-up industry (inferred)", self.ask("Who did I meet this month?")[0][0])
        order = [e for e in links if e["type"] == "DUE_BEFORE"]
        self.assertTrue(order)
        for key, most in (("JFM-101", 4), ("JFM-201", 3)):
            names = [r.split(" | ")[0].split(" ", 1)[1] for r in self.ask(f"What is still open under {key}?")[0]]
            self.assertEqual((len(names), names[:2]), (most, ["Made-up step 203", "Made-up step 202"]))
            for edge in order:  # the order shown is the order the loader linked
                first, then = (self.world.nodes[edge[end]]["name"] for end in ("src", "dst"))
                self.assertLess(names.index(first), names.index(then))

    def through(self, question, run, base):
        with (
            mock.patch.object(gt, "_ask_sources", lambda *_a: dict(base)),
            mock.patch.object(gq.mcp_access, "load", lambda: self.access),
            mock.patch.object(gq.for_caller, "__defaults__", (lambda: self.access,)),
            mock.patch.object(gq.clock, "today_ct", lambda: TODAY),
        ):
            return gt.ask_sources({"question": question, "_client": "owner"}, {"graph_questions": run})

    def test_in_ask_sources_facts_first_an_empty_result_said_and_late_or_broken_never_ok(self):
        base = {"status": "UNKNOWN", "facts": [], "skipped": {}, "used": [], "plan": []}
        ok = {**base, "status": "OK", "facts": [{"subject": "a", "value": "b", "source": "jira"}]}
        question = "Who did I meet since November 1?"
        out = self.through(question, self.world.run, base)
        self.assertEqual((out["status"], out["facts"][0]["subject"], out["used"]), ("OK", "Zed Partner", [gq.SOURCE]))
        self.assertEqual(out["graph_questions"], [{"kind": "met", "status": "OK", "matched": 3, "left_out": 0}])
        empty = self.through("Who did I meet in September?", self.world.run, base)
        self.assertEqual((empty["status"], len(empty["facts"])), ("UNKNOWN", 1))
        self.assertIn("nothing found; no meeting with a named person in this period", empty["facts"][0]["value"])
        self.assertEqual(self.through(question, None, ok), ok)  # off
        self.assertEqual(self.through("What are my goals?", self.world.run, ok), ok)
        listed = {**ok, "commitments": {"shown": 2}}
        self.assertEqual(self.through("Which promises are still open?", self.world.run, listed), listed)
        held = threading.Event()
        with mock.patch.object(gq, "SECONDS", 0.1):
            late = self.through(question, lambda *_a, **_k: held.wait(3) and [], ok)
        held.set()
        broken = self.through(question, mock.Mock(side_effect=RuntimeError("made-up private detail")), ok)
        for got, why in ((late, "timeout"), (broken, "unavailable")):
            self.assertEqual((got["status"], got["skipped"], got["facts"]), ("DEGRADED", {gq.SOURCE: why}, ok["facts"]))

    def test_the_switch_is_off_unless_it_says_on_and_the_reader_cannot_write(self):
        login = ["neo4j+s://abc123.databases.neo4j.io", "u", "p"]
        for value, on in ((None, False), ("off", False), ("on", True)):
            environ = {"GRAPH_QUESTIONS": value} if value else {}
            self.assertEqual(gq.wire(environ, login) is not None, on)
        self.assertIsNone(gq.wire({"GRAPH_QUESTIONS": "on"}, ["", "", ""]))
        self.assertFalse(gq.Driver(*login)._allowed & gw.LOADER)
        for text in gq.STATEMENTS:
            self.assertIn("ws IN $ws", text)
            self.assertNotRegex(text, r"\b(?:CREATE|MERGE|SET|DELETE|REMOVE)\b")
            self.assertIn("LIMIT $limit", text)


if __name__ == "__main__":
    unittest.main()
