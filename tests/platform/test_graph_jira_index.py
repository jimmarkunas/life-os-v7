"""Tickets by meaning: what is kept, what is left out, and what a question gets. Every ticket and word is made up."""

import json
import os
import shutil
import tempfile
import threading
import time
import unittest
from unittest import mock

from lifeos.platform.gate import mcp_access
from lifeos.platform.graph import graph_canon_search as canon, graph_jira_index as gji, graph_tools as gt
from lifeos.platform.jira import jira_ticket
from tests.platform.test_graph_tools import loaded, state

CONCEPTS = (  # words that mean the same thing to the made-up model
    "tidy file paperwork records organize",
    "dentist teeth cleaning",
    "garden seedlings plant",
    "invoice billing payment",
)


class Model:
    """A made-up measure: a vector counts the words of each concept; the same meaning is close, another is not."""

    version = "made-up"

    def __init__(self):
        self.calls = []

    def __call__(self, text, query=False):
        self.calls.append(text)
        words = set(text.casefold().replace(".", " ").replace(",", " ").split())
        return [float(len(words & set(c.split()))) + 0.01 for c in CONCEPTS]


def issue(key, summary, status="To Do", due="", updated="2026-12-20T10:00:00.000-0600", text="", **fields):
    return {
        "key": key,
        "fields": {
            "summary": summary,
            "status": {"name": status},
            "duedate": due or None,
            "updated": updated,
            **fields,
        },
        "_text": text,
    }


class Lister:
    """The made-up Jira: pages of two, the changed ones since a minute, keys only on request."""

    def __init__(self, issues):
        self.issues, self.asked = list(issues), []

    def __call__(self, since=None, page=None, keys=False):
        self.asked.append((since, bool(page), keys))
        rows = [i for i in self.issues if not since or i["fields"]["updated"][:16].replace("T", " ") >= since]
        rows.sort(key=lambda i: i["fields"]["updated"])
        start = int(page or 0)
        chunk = rows[start : start + 2]
        more = str(start + 2) if start + 2 < len(rows) else None
        if keys:
            return [{"key": i["key"]} for i in self.issues], None
        return [
            {
                "key": i["key"],
                "summary": i["fields"]["summary"],
                "status": i["fields"]["status"]["name"],
                "updated": i["fields"]["updated"][:16].replace("T", " "),
                "due": i["fields"]["duedate"] or "",
                "text": i["_text"],
                "issue": {"key": i["key"], "fields": {"summary": i["fields"]["summary"], "description": i["_text"]}},
            }
            for i in chunk
        ], more


TICKETS = [
    issue("LOS8-1", "File the records", "In Progress", "2026-12-30", text="Sort the old forms into folders."),
    issue("LOS8-2", "Book the dentist", "To Do", text="Cleaning appointment for the teeth."),
    issue("LIFE-3", "Plant the seedlings", "Done", text="Garden bed two."),
    issue("LOS8-4", "Zorbo billing", "To Do", text="Invoice the Zorbo payment, not the old one."),
    issue("LOS8-5", "TGP records", "To Do", text="Organize the TGP paperwork records."),
    issue(
        "LOS8-6",
        "Tidy notes",
        "To Do",
        text="Organize records.\nThe password is hunter2hunter2.\nFrom: a@example.com\nKeep the red folder.",
    ),
]


class Index(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.model = Model()
        self.canon = canon.CanonSearch(None, os.path.join(self.dir, "index.db"), embed=self.model)
        self.lister = Lister(TICKETS)
        self.index = gji.JiraIndex(self.canon, self.lister)
        self.index.refresh()

    def kept(self):
        with self.canon._open() as db:
            return {k: p for k, p in db.execute("SELECT key, passage FROM ticket")}

        kept = self.kept()
        # the TGP ticket and the ticket holding a secret value and email text are left out whole
        self.assertEqual(set(kept), {"LOS8-1", "LOS8-2", "LIFE-3", "LOS8-4"})
        self.assertEqual(self.index.counts(), {"tickets": 4, "unmeasured": 0})
        self.assertNotIn("hunter2", " ".join(kept.values()))

    def test_the_same_meaning_in_other_words_is_found_with_key_status_due_and_last_change(self):
        found = self.index.ask("Did we tidy the paperwork?")
        self.assertEqual(found[0]["key"], "LOS8-1")
        self.assertEqual(
            (found[0]["status"], found[0]["due"], found[0]["updated"]), ("In Progress", "2026-12-30", "2026-12-20")
        )
        self.assertLessEqual(len(found), 3)

    def test_below_the_floor_or_without_every_name_number_and_not_nothing_is_shown(self):
        self.assertEqual(self.index.ask("Where is the rocket fuel stored?"), [])  # no ticket means it
        self.assertEqual(self.index.ask("Did we file the Quill records?"), [])  # a name no ticket holds
        self.assertEqual(self.index.ask("Did we file the records for 2031?"), [])  # a number no ticket holds
        self.assertEqual(self.index.ask("Why did we not file the records?"), [])  # "not" is in no ticket that means it
        self.assertEqual([r["key"] for r in self.index.ask("Which Zorbo invoice was not paid?")], ["LOS8-4"])
        with mock.patch.object(gji, "FLOOR", 1.01):
            self.assertEqual(self.index.ask("Did we tidy the paperwork?"), [])  # a near miss is worse than none

    def test_only_changed_tickets_are_read_again_and_a_ticket_that_changed_no_word_is_not_measured_again(self):
        before = len(self.model.calls)
        self.index.refresh()
        self.assertIsNotNone(self.lister.asked[-2][0])  # the round read from the last change on, not everything
        self.assertEqual(len(self.model.calls), before)
        self.lister.issues.append(issue("LOS8-7", "Pay the invoice", updated="2026-12-28T09:00:00.000-0600"))
        self.index.refresh()
        self.assertEqual(len(self.model.calls), before + 1)
        self.assertIn("LOS8-7", self.kept())

    def test_a_ticket_that_is_gone_or_became_client_matter_is_dropped(self):
        self.lister.issues = [i for i in self.lister.issues if i["key"] != "LOS8-2"]
        self.index._listed = None  # the hourly round
        self.index.refresh()
        self.assertNotIn("LOS8-2", self.kept())
        changed = issue("LOS8-1", "File the TGP records", updated="2026-12-28T10:00:00.000-0600", text="x")
        self.lister.issues = [changed if i["key"] == "LOS8-1" else i for i in self.lister.issues]
        self.index.refresh()
        self.assertNotIn("LOS8-1", self.kept())
        self.assertEqual(self.index.ask("Did we tidy the paperwork?"), [])  # nothing of it is shown

    def test_when_jira_lists_no_ticket_at_all_none_is_shown_until_it_lists_them_again(self):
        issues, self.lister.issues = self.lister.issues, []
        self.index._listed = None  # the hourly round
        self.index.refresh()
        self.assertEqual(self.index.ask("Did we tidy the paperwork?"), [])
        self.lister.issues, self.index._listed = issues, None
        self.index.refresh()
        self.assertEqual(self.index.ask("Did we tidy the paperwork?")[0]["key"], "LOS8-1")

    def test_a_silent_model_leaves_the_words_to_answer_and_the_index_is_read_by_a_restart(self):
        again = gji.JiraIndex(self.canon, self.lister)
        self.assertEqual([r["key"] for r in again.ask("Did we tidy the paperwork?")][:1], ["LOS8-1"])

        def silent(*a, **k):
            raise OSError("down")

        self.canon._embed = silent
        self.assertEqual(self.index.ask("Did we tidy the paperwork?"), [])


class Asking(unittest.TestCase):
    def ask(self, question, meaning, words=None):
        graph, store = loaded()
        st = {
            **state(graph, store),
            "access": mcp_access.load(),
            "honcho": lambda _recall: {"items": []},
            "jira_text": words or (lambda w, n: []),
            "jira_read": lambda key: {"status": "Done", "summary": ""},
            "jira_meaning": meaning,
        }
        return gt.run("ask_sources", {"question": question, "_client": "mac-claude-code"}, st)

    def facts(self, out):
        return [f for f in out["facts"] if f["source"] == "jira"]

    def test_a_ticket_found_by_meaning_shows_with_key_status_due_and_last_change(self):
        row = {
            "key": "LOS8-1",
            "title": "File the records",
            "status": "In Progress",
            "due": "2026-12-30",
            "updated": "2026-12-20",
            "passage": "Sort the old forms into folders.",
            "score": 0.9,
        }
        out = self.ask("Did we tidy the paperwork?", lambda q: [row])
        (fact,) = self.facts(out)
        self.assertEqual(fact["subject"], "Jira LOS8-1")
        self.assertIn("In Progress, due 2026-12-30, last changed 2026-12-20", fact["value"])

    def test_the_meaning_never_holds_an_answer_back_and_a_failure_changes_nothing(self):
        release = threading.Event()
        self.addCleanup(release.set)
        with mock.patch.object(gt, "MEANING_WAIT", 0.2):
            began = time.monotonic()
            out = self.ask("When is the staging window?", lambda q: release.wait(10))
            self.assertLess(time.monotonic() - began, 3)
        self.assertEqual(self.facts(out), [])
        self.assertEqual(self.facts(self.ask("When is the staging window?", lambda q: 1 / 0)), [])

    def test_a_ticket_the_words_found_is_not_shown_twice_and_at_most_three_show(self):
        words = [
            {
                "key": "LOS8-9",
                "summary": "Pick the staging window",
                "status": "Done",
                "updated": "2026-12-19",
                "due": "2026-12-31",
                "text": "The staging window is Tuesday evening.",
            }
        ]
        rows = [
            {
                "key": f"LOS8-{n}",
                "title": "Staging",
                "status": "To Do",
                "due": "",
                "updated": "2026-12-20",
                "passage": "p",
                "score": 0.9,
            }
            for n in (9, 1, 2, 3)
        ]
        out = self.ask("When is the staging window?", lambda q: rows, lambda w, n: words)
        keys = [f["ref"] for f in self.facts(out)]
        self.assertEqual(keys, ["LOS8-9", "LOS8-1", "LOS8-2"])
        self.assertIn("due 2026-12-31", self.facts(out)[0]["value"])  # the words path shows the due day too

    def test_a_ticket_with_client_matter_in_what_the_index_returns_is_still_not_shown(self):
        row = {
            "key": "LOS8-1",
            "title": "TGP file",
            "status": "To Do",
            "due": "",
            "updated": "2026-12-20",
            "passage": "p",
            "score": 0.9,
        }
        self.assertEqual(self.facts(self.ask("Did we tidy the paperwork?", lambda q: [row])), [])

    def test_framing_words_are_not_asked_of_jira(self):
        asked, words = gt._jira_words("Did we ever try the Zorbo link, and how did that turn out?")
        text = " ".join(words).casefold()
        for framing in ("ever", "turn", "out"):
            self.assertNotIn(framing, text)
        self.assertIn("zorbo", text)


class Lists(unittest.TestCase):
    def test_the_list_reads_a_page_with_due_and_text_and_a_token_for_the_next(self):
        body = {
            "issues": [
                {
                    "key": "LOS8-1",
                    "fields": {
                        "summary": "Clear the shed",
                        "status": {"name": "To Do"},
                        "duedate": "2026-12-31",
                        "updated": "2026-12-20T10:15:00.000-0600",
                        "description": {
                            "type": "doc",
                            "content": [{"type": "paragraph", "content": [{"type": "text", "text": "Quill shed."}]}],
                        },
                    },
                },
                {"key": "OTHER-9", "fields": {"summary": "x"}},
            ],
            "nextPageToken": "t2",
        }
        seen = []

        class Reply:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self, n=-1):
                return json.dumps(body).encode()

        def opener(request, timeout=None):
            seen.append(request.full_url)
            return Reply()

        rows, token = jira_ticket.lister("https://jira.example", "user@example.com", "x", opener)(
            "2026-12-20 10:00", "p1"
        )
        self.assertEqual([r["key"] for r in rows], ["LOS8-1"])  # a key outside the three projects is never read
        self.assertEqual(
            (rows[0]["due"], rows[0]["updated"], "Quill shed" in rows[0]["text"], token),
            ("2026-12-31", "2026-12-20 10:15", True, "t2"),
        )
        self.assertIn("nextPageToken=p1", seen[0])
        self.assertIn("updated+%3E%3D", seen[0])


if __name__ == "__main__":
    unittest.main()
