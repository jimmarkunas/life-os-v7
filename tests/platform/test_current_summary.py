"""A current summary of one person, company or project: true now, changed lately, unknown, each with source and day."""

import time
import unittest
from datetime import date, datetime, timedelta
from unittest import mock

from lifeos.platform import jim_context, synthesis
from lifeos.platform.gate import mcp_access
from lifeos.platform.graph import graph_index as gi
from lifeos.platform.graph import graph_life_key
from lifeos.platform.graph import graph_tools as gt
from tests.platform.test_graph_tools import Counting, state

NOW = datetime(2026, 12, 25, 12, 0)


class CurrentSummary(unittest.TestCase):
    def setUp(self):
        self.pat, lee = (graph_life_key.key("person", n) for n in ("Pat Sample", "Lee Sample"))
        nodes = [
            {"kind": "Person", "person": self.pat, "name": "Pat Sample"},
            {"kind": "Person", "person": lee, "name": "Lee Sample"},
        ]
        edges = []
        nodes += [
            {"kind": "Company", "co": graph_life_key.key("co", n), "name": n} for n in ("Acme Labs", "Beta Works")
        ]
        for person, company, day in (
            (self.pat, "Acme Labs", "2024-05-01"),
            (self.pat, "Beta Works", "2026-12-20"),
            (lee, "Acme Labs", "2026-03-01"),
        ):
            edges.append(
                {
                    "type": "WORKS_AT",
                    "src": f"Person:{person}",
                    "dst": f"Company:{graph_life_key.key('co', company)}",
                    "ws": "Personal",
                    "evidence_at": day,
                    "basis": "confirmed",
                    "ref": "repo:docs/x.md",
                }
            )
        self.client, self.store = Counting(), gi.MemoryStore()
        gi.apply(self.client, self.store, gt.NS, nodes, edges, NOW)

    def ask(self, question, client="mac-claude-code", **over):
        have = {
            **state(self.client, self.store, NOW),
            "access": mcp_access.load(),
            "honcho": lambda _q: {"items": []},
            "drive_search": lambda *_a: {"results": []},
            "drive_read": lambda *_a: None,
            "granola_naming": lambda *_a: [],
            **over,
        }
        return gt.run("ask_sources", {"question": question, "_client": client}, have)

    def test_a_replaced_employer_is_not_current_and_health_and_money_stay_out(self):
        notes = [
            {"id": "m1", "text": "Pat Sample prefers short notes.", "stored_at_ct": "Dec 24 2026, 9:00 AM CT"},
            {"id": "m2", "text": "Pat Sample is in therapy.", "stored_at_ct": "Dec 24 2026, 9:00 AM CT"},
            {"id": "m3", "text": "Pat Sample asked for $250,000.", "stored_at_ct": "Dec 24 2026, 9:00 AM CT"},
            {"id": "m4", "text": "Pat Sample is in the hospital.", "stored_at_ct": "Dec 24 2026, 9:00 AM CT"},
            {"id": "m5", "text": "Pat Sample earns 250,000 a year.", "stored_at_ct": "Dec 24 2026, 9:00 AM CT"},
            {"id": "m6", "text": "Lee Sample is leaving for Gamma.", "stored_at_ct": "Dec 24 2026, 9:00 AM CT"},
            {"id": "m7", "text": "Pat Sample works at Acme Labs.", "stored_at_ct": "May 1 2024, 9:00 AM CT"},
        ]
        out = self.ask("What should I know before talking to Pat Sample?", honcho=lambda _q: {"items": notes})
        said = out["summary"]
        self.assertEqual((out["status"], said["unknown"]), ("OK", ["relationship"]))
        self.assertEqual(
            [(r["fact"], r["source"], r["date"]) for r in said["now"]],
            [("works at: Beta Works", "graph: repo:docs/x.md", "2026-12-20")],
        )
        self.assertEqual(
            [(r["source"], r["date"]) for r in said["notes"]],
            [("honcho: memory m1", "2026-12-24"), ("honcho: memory m7", "2024-05-01")],
        )
        self.assertEqual(
            [(r["fact"], r["before"], r["now"], r["date"]) for r in said["changed"]],
            [("works at: Acme Labs -> Beta Works", "Acme Labs", "Beta Works", "2026-12-20")],
        )
        self.assertNotRegex(str(out), "therapy|250,000|hospital|Gamma")

    def test_a_company_does_not_list_someone_who_moved_as_working_there(self):
        said = self.ask("Current understanding of Acme Labs")["summary"]
        self.assertEqual([r["fact"] for r in said["now"]], ["works here: Lee Sample"])
        self.assertEqual([r["fact"] for r in said["changed"]], ["Pat Sample: works here -> now at Beta Works"])

    def test_leaving_a_company_ends_the_job_there(self):
        nodes = {
            "Person:p": {"kind": "Person", "name": "Pat Sample"},
            "Company:c": {"kind": "Company", "name": "City Clinic"},
        }
        works, left = ("WORKS_AT", "Person:p", "Company:c"), ("WORKED_FOR", "Person:p", "Company:c")
        edges = {works: {"evidence_at": "2026-01-01"}, left: {"evidence_at": "2026-06-01"}}
        said = lambda start: [f["subject"] for f in synthesis.graph_facts(start, nodes, edges)]
        self.assertEqual(said("Person:p"), ["formerly worked for City Clinic"])
        self.assertEqual(said("Company:c"), ["Pat Sample worked for City Clinic"])
        edges[works]["evidence_at"] = "2026-09-01"  # hired again; a company's own name is never taken for a health fact
        now = synthesis.summary(synthesis.graph_facts("Person:p", nodes, edges), "Person", "2026-12-25")["now"]
        self.assertIn("works at: City Clinic", [r["fact"] for r in now])

    def test_a_summary_asks_drive_once_and_never_reads_the_file(self):
        hit = {
            "name": "Pat Sample notes",
            "modified": "2026-12-20T10:00:00Z",
            "web_view_link": "https://drive.example/f",
        }

        def no_read(*_a):
            raise AssertionError("the summary read a file")

        out = self.ask(
            "What should I know before talking to Pat Sample?",
            drive_search=lambda *_a: {"results": [hit]},
            drive_read=no_read,
        )
        self.assertIn("Drive file Pat Sample notes", [r["fact"] for r in out["summary"]["now"]])

    def test_the_last_meeting_shows_its_title_and_day_and_never_the_internal_key(self):
        nodes = {"Person:p": {"kind": "Person", "name": "Pat Sample"}, "Meeting:0123456789abcdef": {}}
        edges = {("ATTENDED", "Person:p", "Meeting:0123456789abcdef"): {"evidence_at": "2026-12-10"}}
        facts = lambda: synthesis.graph_facts("Person:p", nodes, edges)
        self.assertEqual(facts(), [])  # no title in the graph: the line is left out
        nodes["Meeting:0123456789abcdef"] = {"name": "Weekly sync"}
        now = synthesis.summary(facts(), "Person", "2026-12-25")["now"]
        self.assertEqual([(r["fact"], r["date"]) for r in now], [("last meeting: Weekly sync", "2026-12-10")])
        nodes["Meeting:fedcba9876543210"] = {}  # an untitled one the same day, and a titled one still to come
        nodes["Meeting:aaaaaaaaaaaaaaaa"] = {"name": "Next week"}
        edges[("ATTENDED", "Person:p", "Meeting:fedcba9876543210")] = {"evidence_at": "2026-12-10"}
        edges[("ATTENDED", "Person:p", "Meeting:aaaaaaaaaaaaaaaa")] = {"evidence_at": "2026-12-30"}
        said = synthesis.graph_facts("Person:p", nodes, edges, "2026-12-25")
        self.assertEqual([f["value"] for f in said if f["subject"] == "last meeting"], ["Weekly sync"])
        edges[("ATTENDED", "Person:p", "Meeting:aaaaaaaaaaaaaaaa")] = {"evidence_at": "2026-12-25"}  # today, no time
        last = lambda clock, **e: [
            f["value"]
            for f in synthesis.graph_facts(
                "Person:p",
                nodes,
                {**edges, ("ATTENDED", "Person:p", "Meeting:aaaaaaaaaaaaaaaa"): {"evidence_at": "2026-12-25", **e}},
                "2026-12-25",
                clock,
            )
            if f["subject"] == "last meeting"
        ]
        self.assertEqual(last(600), ["Weekly sync"])  # no time: not held
        self.assertEqual(last(600, evidence_time="15:00"), ["Weekly sync"])  # later today: not held yet
        self.assertEqual(last(960, evidence_time="15:00"), ["Next week"])  # held at 3 PM, now 4 PM Chicago

    def test_the_newest_meetings_with_a_title_are_shown_up_to_three(self):
        """Dec 28: the newest held meeting had no title, so a person with many meetings showed none."""
        nodes = {"Person:p": {"kind": "Person", "name": "Pat Sample"}}
        edges = {}
        for n, (day, title) in enumerate(
            [
                ("2026-12-20", None),
                ("2026-12-18", "Weekly sync"),
                ("2026-12-11", "Weekly sync"),
                ("2026-12-09", "Roadmap review"),
                ("2026-12-02", "Intro call"),
                ("2026-11-20", "Kickoff"),
            ]
        ):
            nodes[f"Meeting:{n:016x}"] = {"name": title} if title else {}
            edges[("ATTENDED", "Person:p", f"Meeting:{n:016x}")] = {"evidence_at": day}
        said = synthesis.summary(synthesis.graph_facts("Person:p", nodes, edges, "2026-12-25"), "Person", "2026-12-25")
        self.assertEqual(
            [(r["fact"], r["date"]) for r in said["now"]],
            [
                ("last meeting: Weekly sync", "2026-12-18"),
                ("earlier meeting: Roadmap review", "2026-12-09"),
                ("earlier meeting: Intro call", "2026-12-02"),
            ],
        )
        self.assertEqual(said["changed"], [])  # meetings are history, not changes

    def test_what_changed_holds_real_changes_only(self):
        facts = [
            {"subject": "status", "value": "Blocked", "ref": "r1", "revised": "2026-12-01", "link": True},
            {"subject": "status", "value": "In Progress", "ref": "r2", "revised": "2026-12-20", "link": True},
            {
                "subject": "owner",
                "value": "Lee",
                "ref": "r3",
                "revised": "2026-12-22",
                "link": True,
            },  # nothing before it
            {"subject": "phase", "value": "two", "ref": "r4", "revised": "2026-12-02", "link": True},
            {"subject": "phase", "value": "two", "ref": "r5", "revised": "2026-12-21", "link": True},  # the same again
        ]
        said = synthesis.summary(facts, "Project", "2026-12-25")
        self.assertEqual(
            said["changed"],
            [
                {
                    "fact": "status: Blocked -> In Progress",
                    "before": "Blocked",
                    "now": "In Progress",
                    "source": "r2",
                    "date": "2026-12-20",
                }
            ],
        )
        self.assertEqual([r["fact"] for r in said["now"]], ["owner: Lee", "phase: two", "status: In Progress"])

    def test_a_person_shows_the_relationship_jim_context_gives(self):
        pack = {
            "people": {
                "status": "ok",
                "fetched_ct": "Dec 25 2026, 12:00 PM CT",
                "people": [
                    {"name": "Lee Sample", "relationship": "friend", "relationship_source": "people graph"},
                    {"name": "Pat Sample", "relationship": "former colleague", "relationship_source": "people graph"},
                ],
            }
        }
        said = self.ask("What should I know before talking to Pat Sample?", jim_context=lambda: pack)["summary"]
        self.assertIn(
            ("relationship: former colleague", "people: people graph"), [(r["fact"], r["source"]) for r in said["now"]]
        )
        self.assertEqual(said["unknown"], [])
        unknown = {"people": {"status": "ok", "people": [{"name": "Pat Sample", "relationship": "unknown"}]}}
        said = self.ask("What should I know before talking to Pat Sample?", jim_context=lambda: unknown)["summary"]
        self.assertEqual(said["unknown"], ["relationship"])
        for words in ("client at TGP", "works at Bytalos"):  # client matter and the work side stay out of this line
            client = {"people": {"status": "ok", "people": [{"name": "Pat Sample", "relationship": words}]}}
            shown = self.ask("What should I know before talking to Pat Sample?", jim_context=lambda p=client: p)
            self.assertNotIn(words, repr(shown))
        denied = self.ask("What should I know before talking to Pat Sample?", client="nobody", jim_context=lambda: pack)
        self.assertNotIn("former colleague", repr(denied))

    def test_a_project_is_found_by_its_everyday_name_and_two_equal_ones_are_a_choice(self):
        row = lambda key, title: {"key": key, "summary": title, "status": "In Progress", "status_changed": "2026-12-20"}
        pack = lambda *rows: {
            "projects": {"status": "ok", "fetched_ct": "Dec 25 2026, 12:00 PM CT", "projects": list(rows)}
        }
        one = pack(row("JFM-1", "Home move to the coast - phase 2 (Wave 3)"), row("JFM-2", "Garden shed rebuild"))
        out = self.ask("What changed on the home move?", jim_context=lambda: one)
        self.assertEqual(out["summary"]["now"][0]["source"], "jira: JFM-1")
        two = pack(row("JFM-1", "Home move"), row("JFM-3", "Home office move"))
        out = self.ask("Catch me up on the move", jim_context=lambda: two)
        self.assertEqual(out["summary"]["now"][0]["source"], "jira: JFM-1")  # half of "home move", a third of the other
        out = self.ask(
            "Current summary of the home move",
            jim_context=lambda: pack(row("JFM-4", "Home move"), row("JFM-5", "Move home")),
        )
        self.assertEqual(
            (out["status"], out["candidates"]), ("AMBIGUOUS", [{"project": "home move"}, {"project": "move home"}])
        )

    def test_words_about_hospital_stays_pay_and_losing_a_job_leave_a_note_out_in_every_form(self):
        said = lambda text: synthesis.summary(
            [{"subject": "noted m1", "value": text, "ref": "memory m1", "revised": "2026-12-01", "note": True}],
            "Person",
            "2026-12-25",
        )["notes"]
        for text in (
            "Taken to the emergency room.",
            "He was admitted on Friday.",
            "A bonus of a few thousand.",
            "Got severance.",
            "She was laid off in May.",
            "Laid-off again.",
            "Another layoff round.",
            "A lay-off notice.",
            "admission to the ward",
        ):
            self.assertEqual(said(text), [], text)
        self.assertEqual(len(said("Likes long walks.")), 1)

    def test_a_project_answers_from_the_active_projects_and_needs_their_grant(self):
        pack = {
            "projects": {
                "status": "ok",
                "fetched_ct": "Dec 25 2026, 12:00 PM CT",
                "projects": [
                    {
                        "key": "JFM-9",
                        "summary": "Second brain (Wave 2)",
                        "status": "In Progress",
                        "updated": "2026-12-28",
                        "status_changed": "2026-12-23T10:00:00.000-0600",
                    }
                ],
            }
        }
        question = "What changed on the second brain?"
        out = self.ask(question, jim_context=lambda: pack)
        # the day the status changed, not the day the ticket was last touched; no earlier status known: no change line
        self.assertEqual(
            out["summary"]["now"], [{"fact": "status: In Progress", "source": "jira: JFM-9", "date": "2026-12-23"}]
        )
        self.assertEqual(out["summary"]["changed"], [])
        self.assertNotIn("summary", self.ask(question, client="nobody", jim_context=lambda: pack))
        denied = self.ask("Summarize Pat Sample", client="nobody")
        self.assertNotIn("summary", denied)  # a caller without the people right sees nothing of the person
        self.assertNotIn("Acme Labs", repr(denied))

    def reload(self, people=(), jobs=()):
        """The same graph loaded on NOW's day, plus made-up people and jobs (person key, company, day)."""
        nodes = [{"kind": "Person", "person": graph_life_key.key("person", n), "name": n} for n in people]
        nodes += [
            {"kind": "Company", "co": graph_life_key.key("co", c), "name": c}
            for c in ("Acme Labs", "Beta Works", "Gamma Co")
        ]
        nodes += [
            {"kind": "Person", "person": graph_life_key.key("person", n), "name": n}
            for n in ("Pat Sample", "Lee Sample")
        ]
        edges = [
            {
                "type": "WORKS_AT",
                "src": f"Person:{graph_life_key.key('person', p)}",
                "dst": f"Company:{graph_life_key.key('co', c)}",
                "ws": "Personal",
                "evidence_at": day,
                "basis": "confirmed",
                "ref": "repo:docs/x.md",
            }
            for p, c, day in (("Pat Sample", "Beta Works", "2026-12-20"), *jobs)
        ]
        self.client, self.store = Counting(), gi.MemoryStore()
        gi.apply(self.client, self.store, gt.NS, nodes, edges, NOW)

    def test_a_change_dated_the_day_of_the_load_says_its_date_is_not_known(self):
        self.reload(
            jobs=(("Pat Sample", "Gamma Co", "2026-12-25"),)
        )  # the loader found no date: it wrote the day it ran
        said = self.ask("Summarize Pat Sample")["summary"]
        self.assertEqual(
            [(r["fact"], r["date"]) for r in said["changed"]], [("works at: Beta Works -> Gamma Co", "date not known")]
        )

    def test_meetings_from_the_notes_show_for_a_person_and_a_company_and_a_caller_without_the_right_is_told(self):
        rows = [
            {"start": "2026-12-22T10:00:00-06:00", "title": "Coffee with Pat"},
            {"start": "2026-12-18T09:00:00-06:00", "title": "Acme Labs intro"},
        ]
        asked = []

        def notes(full, first=None):
            asked.append((full, first))
            return [r for r in rows if full in r["title"] or (first and first in r["title"])]

        said = self.ask("Summarize Pat Sample", granola_naming=notes)["summary"]
        self.assertIn(
            {"fact": "last meeting: Coffee with Pat", "source": "meetings: granola", "date": "2026-12-22"}, said["now"]
        )
        self.assertEqual(asked, [("Pat Sample", "Pat")])  # one person is called Pat: a title with the first name counts
        said = self.ask("Catch me up on Acme Labs", granola_naming=notes)["summary"]
        self.assertIn("last meeting: Acme Labs intro", [r["fact"] for r in said["now"]])
        out = self.ask(
            "Summarize Pat Sample", client="codex", granola_naming=notes
        )  # codex holds no granola_search right
        self.assertEqual(out["skipped"]["meetings"], "denied")
        self.assertEqual(
            out["summary"]["meetings_unread"], "meetings could not be read: this caller has no granola_search right"
        )

    def test_an_open_project_counts_whatever_its_status(self):
        row = {
            "key": "JFM-12",
            "summary": "Garden shed",
            "status": "To Do",
            "due": None,
            "updated": "2026-12-27",
            "status_changed": "2026-12-01T10:00:00.000-0600",
        }
        out = self.ask("What changed on the garden shed?", jira_open=lambda _limit: [row])
        self.assertEqual(
            out["summary"]["now"], [{"fact": "status: To Do", "source": "jira: JFM-12", "date": "2026-12-01"}]
        )

    def test_a_first_name_one_person_carries_gets_the_summary_and_several_are_named(self):
        self.assertEqual(self.ask("Catch me up on Pat")["summary"]["subject"], "Pat Sample")
        self.reload(people=("Pat Other",), jobs=(("Pat Other", "Acme Labs", "2026-12-01"),))
        out = self.ask("Catch me up on Pat")
        self.assertEqual(out["status"], "AMBIGUOUS")
        self.assertEqual(sorted(c["person"] for c in out["candidates"]), ["Pat Other", "Pat Sample"])

    def test_a_title_long_dash_ends_the_project_name_like_a_spaced_hyphen(self):
        def row(summary):
            return {
                "key": "JFM-14",
                "summary": summary,
                "status": "To Do",
                "status_changed": "2026-12-02T10:00:00.000-0600",
            }

        for title in (
            "Kite gap \u2014 work out what the kite club lacks and write it up",
            "Kite gap\u2014work out what the kite club lacks and write it up",
            "Kite gap \u2013 work out what the kite club lacks and write it up",
            "Kite gap - work out what the kite club lacks and write it up",
            "Kite gap; work out what the kite club lacks and write it up",
        ):
            out = self.ask("Catch me up on the kite gap", jira_open=lambda _limit, t=title: [row(t)])
            self.assertEqual(out["summary"]["subject"], "kite gap", title)

    def test_a_hyphen_inside_a_word_stays_part_of_the_name(self):
        row = {"key": "JFM-15", "summary": "Follow-up kite photos \u2014 send them to the club", "status": "To Do"}
        out = self.ask("What changed on the follow-up kite photos?", jira_open=lambda _limit: [row])
        self.assertEqual(out["summary"]["subject"], "follow up kite photos")
        row = {"key": "JFM-16", "summary": "Kite plan 2026\u20132027\u2014where to fly", "status": "To Do"}
        out = self.ask("What changed on the kite plan 2026-2027?", jira_open=lambda _limit: [row])
        self.assertEqual(out["summary"]["subject"], "kite plan 2026 2027")  # a span of years stays whole

    def test_a_person_shows_the_last_contact_day_even_when_the_relationship_stays_out(self):
        for words in ("former colleague", "works at Bytalos"):
            pack = {
                "people": {
                    "status": "ok",
                    "fetched_ct": "Dec 25 2026, 12:00 PM CT",
                    "people": [{"name": "Pat Sample", "relationship": words, "last_contact": "2026-12-21"}],
                }
            }
            said = self.ask("What should I know before talking to Pat Sample?", jim_context=lambda p=pack: p)["summary"]
            self.assertIn(
                {"fact": "last contact: 2026-12-21", "source": "people: people table", "date": "2026-12-21"},
                said["now"],
            )
            self.assertEqual(words == "former colleague", words in repr(said))
            self.assertNotIn("last contact", repr(said["changed"]))

    def test_no_last_contact_line_without_a_day_or_the_people_right(self):
        pack = {
            "people": {
                "status": "ok",
                "fetched_ct": "Dec 25 2026, 12:00 PM CT",
                "people": [{"name": "Pat Sample", "relationship": "friend", "last_contact": "soon"}],
            }
        }
        said = self.ask("What should I know before talking to Pat Sample?", jim_context=lambda: pack)["summary"]
        self.assertNotIn("last contact", repr(said))
        pack["people"]["people"][0]["last_contact"] = "2026-12-21"
        denied = self.ask("What should I know before talking to Pat Sample?", client="nobody", jim_context=lambda: pack)
        self.assertNotIn("2026-12-21", repr(denied))
        pack["people"]["people"][0]["relationship"] = "client contact at TGP"
        said = self.ask("What should I know before talking to Pat Sample?", jim_context=lambda: pack)
        self.assertNotIn("2026-12-21", repr(said))


PAGE = "Name | Also appears as | Relationship | Said\nPat Sample | Patty Sample | former colleague | Dec 16 2026\n"


def people_state(page_wait=0.0, table_wait=0.0):
    """Made-up people table rows (no addresses): Pat Sample is met far less than eleven others, partly under another name."""
    day = date(2026, 12, 20)
    busy = [("calendar", "", f"Kim Busy{n}", day - timedelta(days=d), 1) for n in range(11) for d in range(6)]
    pat = [
        ("granola", "", "Patty Sample", day - timedelta(days=9), 1),
        ("calendar", "", "Pat Sample", day - timedelta(days=3), 1),
        ("gmail", "", "Pat Sample", day, 1),
    ]

    def table(_since):
        time.sleep(table_wait)
        return {"contacts": busy + pat + [("gmail", "", "Lee Writer", day, 3)], "others": [], "fresh": {}}

    def fetch(_page):
        time.sleep(page_wait)
        return {"text": PAGE}

    def never(*_a):
        raise AssertionError("the one-person read reads nothing else")

    return {"people_table": table, "fetch": fetch, "ids": lambda _n: "key-page", "people": never, "todoist": never}


class OnePerson(unittest.TestCase):
    setUp = CurrentSummary.setUp  # the same made-up graph and grants as the summaries above

    def test_a_slow_other_part_of_the_pack_does_not_lose_the_last_contact_day(self):
        def slow_pack():
            time.sleep(9)  # the rest of the pack (goals, Jira, Todoist, Followup) is slow today
            return {}

        one = lambda name: jim_context.person(name, people_state())  # noqa: E731
        began = time.monotonic()
        said = CurrentSummary.ask(
            self, "What should I know before talking to Pat Sample?", jim_context=slow_pack, jim_person=one
        )
        self.assertLess(time.monotonic() - began, 5)
        self.assertIn(
            {"fact": "last contact: 2026-12-20", "source": "people: people table", "date": "2026-12-20"},
            said["summary"]["now"],
        )
        self.assertIn("relationship: former colleague", repr(said["summary"]["now"]))

    def test_one_person_is_found_past_the_top_ten_under_another_name_and_a_mail_only_writer_is_no_person(self):
        got = jim_context.person("Pat Sample", people_state())
        self.assertEqual((got["status"], got["key_people_page"]), ("ok", "ok"))
        self.assertEqual(
            [(p["name"], p["last_contact"], p["relationship"]) for p in got["people"]],
            [("Pat Sample", "2026-12-20", "former colleague")],
        )
        self.assertEqual(sorted(got["seconds"]), ["key_people_page", "store"])
        self.assertEqual(jim_context.person("Lee Writer", people_state())["people"], [])

    def test_a_late_key_people_page_is_named_and_then_no_last_contact_is_shown(self):
        with mock.patch.object(jim_context, "KEY_PEOPLE_WAIT", 0.2):
            began = time.monotonic()
            got = jim_context.person("Pat Sample", people_state(page_wait=2))
            self.assertLess(time.monotonic() - began, 1.5)
            self.assertEqual((got["key_people_page"], got["people"][0]["relationship"]), ("late", "unknown"))
            said = CurrentSummary.ask(
                self, "What should I know before talking to Pat Sample?", jim_person=lambda _n: got
            )
        self.assertNotIn("last contact", repr(said["summary"]))

    def test_a_person_with_a_client_or_work_side_address_is_left_out_though_not_on_the_key_people_page(self):
        day, state = date(2026, 12, 20), people_state()
        at = lambda user, domain: user + chr(64) + domain  # noqa: E731 - built here, so no address stands in this file
        rows = [
            ("calendar", at("robin", "tgpsample.invalid"), "Robin Client", day, 1),
            ("granola", at("sam", "bytalos.invalid"), "Sam Work", day, 1),
            ("calendar", at("dana", "sample.invalid"), "Dana Friend", day, 1),
        ]
        state["people_table"] = lambda _since: {"contacts": rows, "others": [], "fresh": {}}
        for name in ("Robin Client", "Sam Work"):
            self.assertEqual(jim_context.person(name, state)["people"], [])
        self.assertEqual(jim_context.person("Dana Friend", state)["people"][0]["last_contact"], "2026-12-20")

    def test_a_person_on_the_key_people_page_is_read_without_their_client_addresses(self):
        day, state = date(2026, 12, 10), people_state()
        at = lambda user, domain: user + chr(64) + domain  # noqa: E731 - built here, so no address stands in this file
        rows = [
            ("calendar", at("pat", "sample.invalid"), "Pat Sample", day, 1),
            ("granola", at("pat", "bytalos.invalid"), "Pat Sample", day + timedelta(days=2), 1),
            ("granola", at("pat", "tgpsample.invalid"), "Pat Sample", day + timedelta(days=9), 1),
        ]
        state["people_table"] = lambda _since: {"contacts": rows, "others": [], "fresh": {}}
        got = jim_context.person("Pat Sample", state)["people"]
        self.assertEqual([p["last_contact"] for p in got], ["2026-12-12"])  # never the client address's later day
        rows.append(
            ("calendar", "", "Pat Sample", day + timedelta(days=9), 1)
        )  # the same meeting, listed with no address
        rows.append(("granola", at("pat", "sample.invalid"), "Pat Sample", day + timedelta(days=9), 1))
        got = jim_context.person("Pat Sample", state)["people"]
        self.assertEqual([p["last_contact"] for p in got], ["2026-12-12"])
        long = "former colleague, " * 8 + "now a client contact at TGP"  # the client is named past the cut shown
        for words in ("client contact at TGP", long):
            state["fetch"] = lambda _page, words=words: {"text": PAGE.replace("former colleague", words)}
            self.assertEqual(jim_context.person("Pat Sample", state)["people"], [])


if __name__ == "__main__":
    unittest.main()
