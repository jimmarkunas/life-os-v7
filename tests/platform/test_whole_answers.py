"""LOS8-41 part C: whole sections from the pages, a ticket's sub-tasks, the calendar for a caller who holds it, and no test,
baseline or graph-model page as a source. Every text, key and title is made up."""

import datetime
import json
import unittest
from unittest import mock

from lifeos.platform import calendar_question, memory_router
from lifeos.platform.graph import graph_canon_search as canon, graph_tools as gt
from lifeos.platform.jira import jira_ticket
from tests.platform import test_graph_canon_search as pages
from lifeos.platform.gate import mcp_access
from tests.platform.test_graph_tools import loaded, state

ROOT = pages.ROOT
NOW = datetime.datetime(2026, 12, 29, 8, 0, tzinfo=datetime.timezone.utc)


def page(notion, ident, title, *blocks):
    notion.edit(pages.RULES, pages.block("paragraph", "Frames are green."))  # the made-up rule page does not compete
    notion.nodes[ident] = [title, ("page_id", ROOT)]
    notion.times[ident] = "2026-12-02T10:00:00.000Z"
    notion.blocks[ident] = list(blocks)


class Sections(unittest.TestCase):
    setUp, search = pages.Pages.setUp, pages.Pages.search  # the made-up workspace of the page tests, not their tests

    def test_a_page_that_clearly_fits_gives_its_whole_section_and_the_sections_near_the_question(self):
        b = pages.block
        page(
            self.notion,
            "9" * 32,
            "Kite field guide",
            b("heading_2", "Launch"),
            b("paragraph", "A kite needs two people to launch."),
            b("paragraph", "One holds the string, one lets go."),
            b("paragraph", "Launch with the wind behind the people."),
            b("heading_2", "Landing"),
            b("paragraph", "Two people bring the kite down slowly."),
            b("heading_2", "Colors"),
            b("paragraph", "The tail is blue, a shade of green on the frame."),
        )
        facts = self.search().ask("How many people launch a kite?", {})["facts"]
        first = facts[0]
        self.assertEqual((first["title"], first["heading"], first["section"]), ("Kite field guide", "Launch", "whole"))
        for line in ("two people to launch", "holds the string", "wind behind"):
            self.assertIn(line, first["value"])
        related = [f for f in facts if f.get("section") == "related"]
        self.assertEqual([f["heading"] for f in related], ["Landing"])
        self.assertNotIn("blue", " ".join(f["value"] for f in facts if f["title"] == "Kite field guide"))

    def test_a_long_section_is_cut_and_says_so(self):
        b = pages.block
        page(
            self.notion,
            "9" * 32,
            "Kite field guide",
            b("heading_2", "Launch"),
            *(b("paragraph", f"Kite launch people step {n}.") for n in range(40)),
        )
        with mock.patch.object(canon, "SECTION_MAX", 200):
            first = self.search().ask("kite launch people", {})["facts"][0]
        self.assertLessEqual(len(first["value"]), 200)
        self.assertIn("cut", first)

    def test_test_baseline_and_graph_model_pages_and_what_hangs_below_them_are_never_sources(self):
        b = pages.block
        page(self.notion, "7" * 32, "Kite field notes", b("paragraph", "Two people launch a kite."))
        for n, title in enumerate(("Kite launch test run", "Kite people baseline", "AuraDB kite data for a gate")):
            page(self.notion, str(n + 3) * 32, title, b("paragraph", f"Seven people launch a kite, says page {n}."))
        self.notion.nodes["8" * 32] = ["Notes", ("page_id", "3" * 32)]
        self.notion.times["8" * 32] = "2026-12-02T10:00:00.000Z"
        self.notion.blocks["8" * 32] = [b("paragraph", "Nine people launch a kite, says the page below.")]
        said = " ".join(f["value"] for f in self.search().ask("how many people launch a kite", {})["facts"])
        self.assertNotIn("Seven", said)
        self.assertNotIn("Nine", said)
        self.assertIn("Two people", said)

    def test_the_rule_is_general_and_keeps_ordinary_titles(self):
        for title in (
            "Launch tests",
            "Q4 baseline",
            "Graph store model",
            "Neo4j schema notes",
            "Archive",
            "Retired rules",
        ):
            self.assertTrue(canon.left_out(title), title)
        for title in ("How kites are launched", "Contest rules", "Latest plan", "Graph of the week"):
            self.assertFalse(canon.left_out(title), title)


def _reply(body):
    class Reply:
        sent = False

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read1(self, n):
            if self.sent:
                return b""
            self.sent = True
            return json.dumps(body).encode()

    return Reply()


def _issue(key, summary, status="To Do", due=None, kids=(), text="kite launch plan"):
    doc = {"type": "doc", "content": [{"type": "paragraph", "content": [{"type": "text", "text": text}]}]}
    fields = {
        "summary": summary,
        "status": {"name": status},
        "updated": "2026-12-20",
        "duedate": due,
        "description": doc,
    }
    if kids:
        fields["subtasks"] = [{"key": k, "fields": {"summary": s, "status": {"name": "To Do"}}} for k, s in kids]
    return {"key": key, "fields": fields}


class SubTasks(unittest.TestCase):
    def test_a_ticket_found_by_its_words_brings_its_sub_tasks_by_due_day_and_hides_client_matter(self):
        kids = (
            ("JFM-12", "Book the field"),
            ("JFM-11", "Buy the string"),
            ("JFM-13", "TGP kite order"),
            ("JFM-14", "Pick a day"),
        )
        parent = _issue("JFM-10", "Kite launch plan", kids=kids)
        dated = [
            _issue("JFM-12", "Book the field", due="2027-02-01"),
            _issue("JFM-11", "Buy the string", due="2027-01-15"),
        ]
        dated += [_issue("JFM-13", "TGP kite order", due="2027-01-01"), _issue("JFM-14", "Pick a day", status="Done")]
        asked = []

        def opener(request, timeout):
            asked.append(request.full_url)
            if "JFM-11" in request.full_url:
                return _reply({"issues": dated})
            return _reply({"issues": [parent]})

        rows = jira_ticket.text_searcher("https://jira.example", "agent", "t", opener)(
            ["kite", "launch", "plan"], 5
        )
        self.assertEqual([k["key"] for k in rows[0]["subtasks"]], ["JFM-13", "JFM-11", "JFM-12", "JFM-14"])
        line = jira_ticket.subtask_lines(rows[0])
        self.assertIn("JFM-11 To Do, due 2027-01-15: Buy the string; JFM-12 To Do, due 2027-02-01", line)
        self.assertNotIn("TGP", line)
        self.assertIn("1 not shown", line)
        self.assertTrue(all("POST" not in u for u in asked))

    def test_a_ticket_without_sub_tasks_asks_nothing_more(self):
        asked = []

        def opener(request, timeout):
            asked.append(request.full_url)
            return _reply({"issues": [_issue("JFM-10", "Kite launch plan")]})

        rows = jira_ticket.text_searcher("https://jira.example", "agent", "t", opener)(
            ["kite", "launch", "plan"], 5
        )
        self.assertEqual((jira_ticket.subtask_lines(rows[0]), len(asked)), ("", 3))


EVENTS = [
    {
        "summary": "Kite club meeting",
        "status": "confirmed",
        "start": "2026-12-10T10:00:00-06:00",
        "start_ct": "Dec 10 2026, 10:00 AM CT",
        "end_ct": "Dec 10 2026, 11:00 AM CT",
        "attendee_count": 3,
        "organizer_domain": "example.com",
    },
    {
        "summary": "TGP review",
        "status": "confirmed",
        "start": "2026-12-11T10:00:00-06:00",
        "start_ct": "x",
        "end_ct": "y",
    },
    {"summary": "Dropped call", "status": "cancelled", "start": "2026-12-12T10:00:00-06:00"},
]


class Calendar(unittest.TestCase):
    def test_this_quarter_in_the_past_tense_ends_now_and_takes_two_reads(self):
        start, end = calendar_question.window("Who did I meet this quarter?", NOW)
        self.assertEqual((start.month, start.day, end.date()), (10, 1, datetime.date(2026, 12, 29)))
        self.assertEqual(len(calendar_question._pieces(start, end)), 2)
        start, end = calendar_question.window("What meetings do I have next week?", NOW)
        self.assertEqual((start.date(), end.date()), (datetime.date(2027, 1, 4), datetime.date(2027, 1, 11)))

    def test_events_show_title_and_times_never_client_matter_or_cancelled_ones(self):
        got = calendar_question.read(
            "Which meetings did I have last month?",
            "personal",
            lambda *a: {"results": EVENTS, "freshness": "fresh"},
            NOW,
        )
        said = " ".join(f["value"] for f in got["facts"])
        self.assertIn("Kite club meeting", said)
        self.assertNotIn("TGP", said)
        self.assertNotIn("Dropped", said)
        self.assertEqual(got["provenance"]["not_shown"], 1)

    def test_a_meeting_question_plans_the_calendar(self):
        self.assertIn("calendar", memory_router.plan("Who did I meet this week?"))
        self.assertNotIn("calendar", memory_router.plan("What is the launch rule?"))


class CalendarGrant(unittest.TestCase):
    """Through the question tool: only a caller who holds the calendar grant gets it, and one who does not sees no trace."""

    def ask(self, question, **over):
        client, store = loaded()
        st = {**state(client, store), "access": mcp_access.load(), "honcho": lambda _recall: {"items": []}, **over}
        return gt.run("ask_sources", {"question": question, "_client": "mac-claude-code"}, st)

    def asked(self, allowed):
        reads = []
        events = lambda *a: reads.append(a) or {"results": EVENTS[:1], "freshness": "fresh"}
        own = gt._drive_allowed
        fake = lambda args, state, account, tool: (
            allowed if tool == "calendar_events" else own(args, state, account, tool)
        )
        with mock.patch.object(gt, "_drive_allowed", fake):
            out = self.ask("Which meetings did I have last month?", calendar_events=events, jira_text=lambda w, n: [])
        return out, reads

    def test_with_the_grant_the_calendar_answers(self):
        out, reads = self.asked(True)
        self.assertTrue(reads)
        self.assertIn("Kite club meeting", str(out["facts"]))

    def test_without_it_nothing_is_read_and_nothing_says_so(self):
        out, reads = self.asked(False)
        self.assertEqual(reads, [])
        self.assertNotIn("calendar", json.dumps({k: out.get(k) for k in ("used", "skipped", "plan")}))
