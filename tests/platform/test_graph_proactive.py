import hashlib
import unittest
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone

from lifeos.platform import jim_context, memory_honcho
from lifeos.platform.graph import (
    graph_life_key,
    graph_proactive as gp,
    graph_workspace as gw,
    graph_workspace_read as gwr,
)
from tests.platform import test_memory_honcho as memory
from tools.graph_workspace import made_up_access

TODAY = date(2026, 12, 27)


def d(days):
    return (TODAY + timedelta(days=days)).isoformat()


def key(word):
    return hashlib.sha256(word.encode()).hexdigest()[:16]


def node(kind, word, ws="Personal", source="todoist:personal-tasks", version=-3, **kw):
    k = f"project-{word}" if kind == "Project" else key(word)
    return {"kind": kind, "ws": ws, "key": k, "source": source, "source_version": d(version), **kw}


def rid(n):
    return gw.record_id(n)


def link(kind, a, b, source="jira:jfm", basis="confirmed", seen=-3):
    return {
        "type": kind,
        "src": rid(a),
        "dst": rid(b),
        "ws": a["ws"],
        "true_from": gw.UNKNOWN,
        "true_until": gw.UNKNOWN,
        "seen_on": d(seen),
        "source": source,
        "source_version": d(seen),
        "basis": basis,
        "confidence": "high" if basis == "confirmed" else "low",
    }


def world():
    """Made-up records in the shape the loaders store, with planted signals and records that must stay out. The records go
    through the real validators first (gw.validate_all): a shape the graph would refuse cannot be used here."""
    n, k = [], []

    def add(*rows):
        n.extend(rows)
        return rows if len(rows) > 1 else rows[0]

    fu = "followup:personal"
    # 1. commitments
    over = add(node("Commitment", "over", source=fu, status="open", due=d(-3), owed="by_jim", due_basis="source"))
    soon = add(node("Commitment", "soon", source=fu, status="open", due=d(5), owed="to_jim", due_basis="source"))
    add(node("Commitment", "far", source=fu, status="open", due=d(40), owed="by_jim", due_basis="source"))
    add(node("Commitment", "closed", source=fu, status="closed", due=d(-9), owed="by_jim", due_basis="source"))
    add(node("Commitment", "nobody", source=fu, status="open", due=d(-1), owed=gw.UNKNOWN, due_basis="source"))
    add(node("Commitment", "guess", source=fu, status="open", due=d(-1), owed="by_jim", due_basis="guess"))
    ana = add(node("Person", "ana", source="contacts:people2", name="Ana Example"))
    k.append(link("OWES", ana, soon, source=fu, basis="inferred"))
    # 2. tasks holding up a project, and goals
    p1 = add(node("Project", "one", source="jira:jfm", name="Made-up project one", status="In Progress", due=d(20)))
    late = add(node("Task", "late", source="jira:jfm", name="Made-up late task", status="In Progress", due=d(-2)))
    add(node("Task", "done", source="jira:jfm", name="Made-up done task", status="Done", due=d(-5)))
    add(node("Task", "later", source="jira:jfm", name="Made-up later task", status="To Do", due=d(30)))
    sub = add(node("Task", "sub", source="jira:jfm", name="Made-up subtask", status="To Do", due=d(1)))
    alone = add(
        node("Task", "alone", source="todoist:personal-tasks", name="Made-up loose task", status="open", due=d(-1))
    )
    for t in (late, n[-4], n[-3]):
        k.append(link("PART_OF", t, p1))
    k.append(link("PART_OF", sub, late))
    g1 = add(
        node(
            "Goal",
            "g1",
            source="notion:vision-master",
            name="Made-up goal one",
            status="active",
            quarter="goals-2026-q4",
        )
    )
    g2 = add(
        node("Goal", "g2", source="jira:jfm", name="Made-up project one", status="active", quarter="goals-2026-q4")
    )
    add(
        node(
            "Goal",
            "g3",
            source="notion:vision-master",
            name="Made-up goal far",
            status="active",
            quarter="goals-2027-q4",
        )
    )
    g4 = add(
        node(
            "Goal",
            "g4",
            source="notion:vision-master",
            name="Made-up goal four",
            status="active",
            quarter="goals-2026-q4",
        )
    )
    k.append(link("SUPPORTS", p1, g4, source="notion:vision-master"))  # a project of it has open tasks: it is moving
    # 3. a person met before who works at a target company
    co1 = add(node("Company", "co1", source="notion:target-companies", name="Examplecorp"))
    co2 = add(node("Company", "co2", source="notion:target-companies", name="Samplecorp"))
    co3 = add(node("Company", "co3", source="contacts:people2", name="Plaincorp"))
    meet = add(node("Meeting", "meet", source="calendar:people2", version=-1, name="Made-up meeting"))
    bob, cat, dan = (
        add(node("Person", w, source="contacts:people2", name=f"{w.title()} Example")) for w in ("bob", "cat", "dan")
    )
    for person, company in ((bob, co1), (cat, co2), (dan, co3)):
        k.append(link("WORKS_AT", person, company, source="contacts:people2"))
        k.append(link("ATTENDED", person, meet, source="calendar:people2", seen=-20))  # the day of the meeting
    add(node("Task", "write", source="todoist:personal-tasks", name="Write to Samplecorp", status="open"))
    # outside: TGP, hidden
    add(node("Commitment", "tgp", ws="TGP", source=fu, status="open", due=d(-3), owed="by_jim", due_basis="source"))
    add(
        node(
            "Commitment",
            "hidden",
            source=fu,
            status="open",
            due=d(-3),
            owed="by_jim",
            due_basis="source",
            suppressed=True,
        )
    )
    by_id, by_link = gw.validate_all(n, k)
    return list(by_id.values()), list(by_link.values())


def found(allowed=("Personal", "Bytalos")):
    n, k = world()
    return {s["key"]: s for s in gp.detect(n, k, allowed, TODAY)}


def titles(**over):
    return [s["title"] for s in found(**over).values()]


class Proactive(unittest.TestCase):
    def test_the_records_are_in_the_shape_the_graph_stores_and_pass_its_validators(self):
        n, k = world()  # validate_all ran inside
        self.assertTrue(all("id" not in x and "src" not in x for x in n))  # no id of its own and no old shape
        self.assertTrue(any(x["type"] == "WORKS_AT" for x in k))

    def test_a_commitment_by_or_to_jim_that_is_overdue_or_due_within_a_week(self):
        got = found()
        text = " ".join(titles())
        self.assertEqual(sum(s["kind"] == "promise" for s in got.values()), 3)  # over, soon and the guessed date
        self.assertIn("by you is overdue since " + d(-3), text)
        self.assertIn("to you is due " + d(5), text)
        self.assertIn("Ana Example", text)  # the person comes from an inferred link and says so
        self.assertIn("inferred", text)
        inferred = [s for s in got.values() if "Ana Example" in s["title"]]
        self.assertEqual([s["confirmed"] for s in inferred], [False])  # a person added from its words: inferred
        self.assertEqual(
            sum(e["source"] == "followup:personal" for e in inferred[0]["evidence"]), 2
        )  # and its link is cited
        guess = [s for s in got.values() if s["kind"] == "promise" and not s["confirmed"] and "guess" in s["why_now"]]
        self.assertEqual(len(guess), 1)  # a date nobody wrote down is not stated as fact
        self.assertNotIn(d(40), text)  # too far; and closed, direction unknown, TGP and hidden ones are out

    def test_an_open_task_that_is_late_or_due_soon_and_holds_up_a_project(self):
        got = [s for s in found().values() if s["kind"] == "risk"]
        names = sorted(s["title"].split(" is ")[0] for s in got)
        self.assertEqual(
            names, ["Made-up late task", "Made-up subtask"]
        )  # the subtask reaches the project by its parent
        self.assertTrue(all("Made-up project one" in s["title"] for s in got))
        self.assertNotIn("Made-up loose task", " ".join(titles()))  # part of nothing: it holds nothing up
        self.assertNotIn("Made-up done task", " ".join(titles()))
        self.assertNotIn("Made-up later task", " ".join(titles()))

    def test_missing_or_unknown_task_status_never_creates_a_due_task_risk(self):
        project = node("Project", "status-project", source="jira:jfm", name="Made-up project")
        unknown = node("Task", "unknown-status", source="jira:jfm", name="Unknown status", status=gw.UNKNOWN, due=d(1))
        missing = node("Task", "missing-status", source="jira:jfm", name="Missing status", due=d(1))
        nodes = [project, unknown, missing]
        links = [link("PART_OF", unknown, project), link("PART_OF", missing, project)]
        gw.validate_all(nodes, links)
        signals = gp.detect(nodes, links, ["Personal"], TODAY)
        self.assertFalse(any(signal["kind"] == "risk" for signal in signals))

    def test_a_task_of_unknown_status_stops_the_claim_that_nothing_is_open(self):
        for status, said in ((gw.UNKNOWN, 0), (None, 0), ("To Do", 0), ("Done", 1)):
            goal = node("Goal", "status-goal", source="jira:jfm", name="Made-up status goal", quarter="goals-2026-q4")
            extra = {} if status is None else {"status": status}
            task = node("Task", "status-task", source="jira:jfm", name="Made-up task", **extra)
            signals = gp.detect([goal, task], [link("PART_OF", task, goal)], ["Personal"], TODAY)
            self.assertEqual(sum(s["kind"] == "neglected" for s in signals), said, status)

    def test_a_goal_with_a_date_and_no_open_task_moving_it(self):
        got = {s["title"]: s for s in found().values() if s["kind"] == "neglected"}
        self.assertEqual(set(got), {"No open task moves Made-up goal one"})
        self.assertTrue(got["No open task moves Made-up goal one"]["confirmed"])
        # the goal that shares its title with a project that has open tasks is moving (matched by title: inferred)
        self.assertNotIn("No open task moves Made-up project one", got)

    def test_a_person_met_before_at_a_target_company_with_nothing_open_about_it(self):
        got = [s for s in found().values() if s["kind"] == "connection"]
        self.assertEqual(len(got), 1)
        self.assertIn("Bob Example", got[0]["title"])
        self.assertIn("Examplecorp", got[0]["title"])
        self.assertIn(d(-20), got[0]["title"])
        self.assertEqual(
            {e["source"] for e in got[0]["evidence"]},
            {"calendar:people2", "contacts:people2", "notion:target-companies"},
        )
        self.assertIn(
            d(-20), got[0]["title"]
        )  # the day the attendance link was seen, not the meeting record's version (d(-1))
        facts = got[0]["facts"]
        self.assertTrue(any(key("bob") in f for f in facts))  # the person, and the attendance evidence, are in what a
        self.assertIn("calendar:people2", facts)  # dismissal is tied to
        for left_out in (lambda f: key("bob") in f, lambda f: f == "calendar:people2"):
            fewer = {**got[0], "facts": [f for f in facts if not left_out(f)]}
            self.assertNotEqual(gp._print(fewer), gp._print(got[0]))
        text = " ".join(titles())
        self.assertNotIn("Samplecorp", text)  # an open task names it
        self.assertNotIn("Plaincorp", text)  # not a target company

    def test_a_person_tied_by_name_only_is_said_so_and_still_shown(self):
        for tied in ("ATTENDED", "WORKS_AT"):
            n, k = world()
            for row in k:
                if row["type"] == tied:
                    row.update(source=row["source"] + "-name-match", basis="inferred", confidence="medium")
            gw.validate_all(n, k)
            [met] = [s for s in gp.detect(n, k, ("Personal",), TODAY) if s["kind"] == "connection"]
            said = (
                "A contact named Bob Example works at Examplecorp, a target company; you met someone of that name on "
            )
            self.assertEqual((met["title"], met["confirmed"]), (said + d(-20), False), tied)
            self.assertEqual(gp.brief([met], {}, TODAY)[0], [met])

    def test_every_signal_has_a_source_and_a_date_and_at_most_three_are_shown(self):
        shown, _, text = gp.brief(list(found().values()), {}, TODAY)
        self.assertEqual(len(shown), 3)
        self.assertTrue(all(s["evidence"] and all(e["source"] and e["seen"] for e in s["evidence"]) for s in shown))
        self.assertEqual(text.count("Sources:"), 3)

    def test_due_date_breaks_ties_and_stale_overdue_signals_do_not_beat_soon_work(self):
        def candidate(key_, offset, score):
            return {
                "key": key_,
                "kind": "risk",
                "title": key_,
                "why_now": "made-up evidence",
                "evidence": [{"source": "fixture:jira", "seen": d(0)}],
                "due": d(offset),
                "effort": "low",
                "workspaces": ["Personal"],
                "confirmed": True,
                "next": "Review the made-up row",
                "score": score,
            }

        rows = [
            candidate("nearer", 2, 7),
            candidate("farther", 5, 7),
            candidate("recent-overdue", -2, 7),
            candidate("stale-overdue", -60, 7),
        ]
        shown, _, _ = gp.brief(rows, {}, TODAY)
        self.assertEqual([row["key"] for row in shown], ["nearer", "farther", "recent-overdue"])

        soon = gp._signal(
            "risk",
            ["soon"],
            "soon",
            "due",
            [{"source": "fixture:jira", "seen": d(0)}],
            "low",
            {"Personal"},
            TODAY,
            due=TODAY + timedelta(days=2),
        )
        stale = gp._signal(
            "risk",
            ["stale"],
            "stale",
            "overdue",
            [{"source": "fixture:jira", "seen": d(0)}],
            "low",
            {"Personal"},
            TODAY,
            due=TODAY - timedelta(days=60),
        )
        self.assertGreater(soon["score"], stale["score"])

    def test_dismissed_signals_stay_out_even_after_a_reload_that_only_moves_the_source_day(self):
        cands = list(found().values())
        shown, memory, _ = gp.brief(cands, {}, TODAY)
        for s in shown:
            memory = gp.answer(memory, s["key"], "dismiss", TODAY)
        n, k = world()
        for row in (*n, *k):
            row["source_version"] = d(0)  # every load writes today
            if "seen_on" in row and row["type"] != "ATTENDED":  # the day of a meeting does not move with a load
                row["seen_on"] = d(0)
        again, _, _ = gp.brief(gp.detect(n, k, ("Personal", "Bytalos"), TODAY), memory, TODAY)
        self.assertFalse({s["key"] for s in again} & {s["key"] for s in shown})
        due_moved = [s for s in cands if s["key"] == shown[0]["key"]][0]
        self.assertEqual(gp._print(due_moved), gp._print(dict(due_moved)))

    def test_snooze_returns_after_its_date(self):
        cands = list(found().values())
        shown, memory, _ = gp.brief(cands, {}, TODAY)
        key_ = shown[0]["key"]
        memory = gp.answer(memory, key_, "snooze", TODAY, days=7)
        self.assertNotIn(key_, [s["key"] for s in gp.brief(cands, memory, TODAY)[0]])
        self.assertIn(key_, [s["key"] for s in gp.brief(cands, memory, TODAY + timedelta(days=8))[0]])

    def test_a_hidden_record_or_link_and_the_wrong_workspace_are_never_used(self):
        n, k = world()
        for row in k:
            if row["type"] == "WORKS_AT":
                row["suppressed"] = True
        self.assertFalse([s for s in gp.detect(n, k, ("Personal",), TODAY) if s["kind"] == "connection"])
        self.assertEqual(gp.detect(n, k, ("TGP",), TODAY), [])
        self.assertFalse([s for s in gp.detect(n, k, ("TGP", "Personal"), TODAY) if "TGP" in s["workspaces"]])
        self.assertEqual(gp.detect(n, k, ("Build",), TODAY), [])

    def test_quiet_when_nothing_is_worth_it_and_degraded_is_not_quiet(self):
        n, k = world()
        self.assertEqual(gp.detect([], [], ("Personal",), TODAY), [])
        shown, _, text = gp.brief([], {}, TODAY)
        self.assertEqual((shown, text), ([], ""))
        self.assertIn("Not checked", gp.brief([], {}, TODAY, degraded=("Drive",))[2])

    def test_analytics_may_give_nothing_or_fail(self):
        n, k = world()
        self.assertEqual(gp.hints(None, n, k, ("Personal",), TODAY), [])
        self.assertEqual(gp.hints(lambda *a: 1 / 0, n, k, ("Personal",), TODAY), [])
        self.assertEqual(gp.hints(lambda *a: [{"x": 1}], n, k, ("Personal",), TODAY), [])

    def test_analytics_hints_without_a_source_or_from_a_workspace_not_allowed_are_dropped(self):
        n, k = world()
        good = {
            "key": "x",
            "kind": "risk",
            "score": 5,
            "title": "A pattern",
            "why_now": "it repeats",
            "next": "Look at it",
            "effort": "low",
            "confirmed": False,
            "due": None,
            "facts": ["a"],
            "evidence": [{"source": "s", "seen": "2026-12-01"}],
            "workspaces": ["Personal"],
        }
        bad = [
            {k: v for k, v in good.items() if k != "title"},
            {**good, "confirmed": "no"},
            {**good, "effort": "huge"},
            {**good, "facts": "a"},
            {**good, "evidence": [{"source": "s", "seen": "yesterday"}]},
            {**good, "evidence": []},
            {**good, "evidence": [{"source": "", "seen": "2026-12-01"}]},
            {**good, "workspaces": ["TGP"]},
            {**good, "workspaces": ["Personal", "Bytalos", "TGP"]},
            {**good, "workspaces": []},
            {**good, "workspaces": ["Bytalos"]},
        ]
        seen = []
        kept = gp.hints(lambda *a: seen.append(a) or [good, *bad], n, k, ("Personal",), TODAY)
        self.assertEqual(kept, [{**good, "timing": "no deadline", "effort": "low (estimate)"}])  # as every signal has
        self.assertEqual(seen, [(n, k, ("Personal",), TODAY)])  # the one call
        shown, _, text = gp.brief(kept, {}, TODAY)  # and it can be briefed as it is
        self.assertIn("A pattern (inferred)", text)

    def test_off_by_default(self):
        self.assertFalse(gp.enabled(None))
        self.assertTrue(gp.enabled("on"))


class DailyPicture(unittest.TestCase):
    """The `signals` part of jim_context, over made-up records, grants and memory."""

    def setUp(self):
        gwr._HELD.clear()
        made = made_up_access(owner=("personal", "bytalos", "tgp"), partner=("bytalos",), nobody=())
        made.grants += tuple(replace(g, tool="memory_recall") for g in made.grants if g.principal == "owner")
        self.access, self.honcho, self.down = made, memory.FakeHoncho(), False

    def run_(self, text, mode, **q):
        if self.down:
            raise OSError("private words")
        if text == gwr.LOAD:
            return [{"load": 1}]
        self.assertEqual((q["ns"], "TGP" in q["ws"]), (gw.NS_REAL, False))
        nodes, links = world()
        rows = links if text == gwr.SIGNAL_LINKS else [{**n, "id": rid(n)} for n in nodes]
        return [r for r in rows if r["ws"] in q["ws"] and not r.get("suppressed")]

    def pack(self, client="owner"):
        def signals(who, today):
            codes = lambda: memory_honcho.live_codes(self.honcho, gp.DISMISSED)  # noqa: E731
            return gp.for_caller(self.run_, codes, who, today, access=lambda: self.access)

        now = datetime(TODAY.year, TODAY.month, TODAY.day, 18, tzinfo=timezone.utc)
        state = {"people_table": lambda since: [], "signals": signals, "now": lambda: now}
        return jim_context.run("jim_context", {"_client": client} if client else {}, state)

    def test_new_signals_come_first_and_one_repeated_date_fills_a_place_that_is_left(self):
        got = self.pack()["signals"]
        said = [s["title"] for s in got["items"]]
        self.assertEqual((got["status"], len(said)), ("ok", 3))
        self.assertIn("No open task moves", said[0])
        self.assertIn("You met Bob Example", said[1])
        self.assertTrue(all(s["evidence"] for s in got["items"]))
        self.assertEqual(
            [(s["effort"], s["timing"]) for s in got["items"]],
            [
                ("low (estimate: one task to write)", "by 2026-12-31"),
                ("low (estimate: one message)", "no deadline; last met " + d(-20)),
                ("unknown", "by " + got["items"][2]["due"]),
            ],
        )

    def test_what_a_signal_says_about_itself_does_not_change_its_dismissal_code(self):
        [met] = [s for s in found().values() if s["kind"] == "connection"]
        self.assertEqual(gp.code(met), "sig-ljkkmgekkg")  # as it was before timing, estimate and employer source

    def test_three_new_ones_leave_no_place_and_nothing_at_all_is_an_answer(self):
        new = [{**s, "key": f"n{i}"} for i in range(3) for s in found().values() if s["kind"] == "connection"]
        dated = [s for s in found().values() if s["repeats"]]
        self.assertGreater(len(dated), 1)
        self.assertEqual([s["key"] for s in gp.pick([*dated, *new], TODAY)], ["n0", "n1", "n2"])
        self.assertEqual((len(gp.pick(dated, TODAY)), gp.pick([], TODAY)), (1, []))

    def test_evidence_names_the_ticket_or_what_the_record_is_and_never_its_own_key(self):
        ticket = {**node("Goal", "x", source="jira:jfm"), "key": graph_life_key.id_key("goal", "JFM-12")}
        for record, said in (
            (ticket, "JFM-12"),
            ({**ticket, "key": key("not a ticket")}, "goal"),
            ({**ticket, "source": "notion:vision-master"}, "goal"),
            (link("ATTENDED", ticket, ticket), "attended link"),
            (link("ATTENDED", ticket, ticket, source="calendar:people2-name-match"), "attended link, matched by name"),
            (link("WORKS_AT", ticket, ticket, source="drive:people2"), "employer from the LinkedIn export of " + d(-3)),
            (
                link("WORKS_AT", ticket, ticket, source="contacts:people2-name-match"),
                f"employer from the contacts of {d(-3)}, matched by name",
            ),
        ):
            self.assertEqual(gp._evidence(record)[0]["ref"], said)

    def test_a_dismissed_one_stays_away_until_that_is_taken_back(self):
        first = self.pack()["signals"]["items"][0]["code"]
        line = {"workspace": "Personal", "text": gp.DISMISS + first, "source": "jim_context"}
        kept = memory.run("memory_store", line, self.honcho)
        self.assertNotIn(first, [s["code"] for s in self.pack()["signals"]["items"]])
        memory.run("memory_revoke", {"workspace": "Personal", "id": kept["id"], "reason": "asked"}, self.honcho)
        self.assertIn(first, [s["code"] for s in self.pack()["signals"]["items"]])

    def test_a_caller_sees_only_what_their_grants_allow(self):
        self.assertEqual(self.pack("nobody")["signals"]["status"], "not_allowed")
        self.assertEqual(self.pack("stranger")["signals"]["status"], "not_allowed")
        self.assertEqual(self.pack("partner")["signals"]["status"], "unknown")  # may not read the dismissals
        self.assertNotIn("signals", self.pack(None))

    def test_a_source_that_is_down_is_named_and_nothing_is_shown(self):
        self.honcho.down = True
        self.assertIn("Honcho", self.pack()["signals"]["source"])
        gwr._HELD.clear()
        self.down = True
        self.assertEqual(self.pack()["signals"], {"status": "unknown", "source": "AuraDB workspace graph"})

    def test_the_switch_is_off_unless_it_says_on(self):
        for environ, on in (({}, False), ({"GRAPH_PROACTIVE": "off"}, False), ({"GRAPH_PROACTIVE": "on"}, True)):
            state = {}
            jim_context.wire(environ, state, {})
            self.assertEqual(state["signals"] is not None, on)


if __name__ == "__main__":
    unittest.main()
