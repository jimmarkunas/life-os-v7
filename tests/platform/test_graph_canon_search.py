"""The rule pages: which are read, how they are cut, and what a question gets. Every text and id is made up."""

import hashlib
import threading
import time
import unittest
from datetime import datetime, timezone
from unittest import mock

from lifeos.platform import canon_pages, source_lookup
from lifeos.platform.graph import graph_canon_search as canon, graph_index
from lifeos.platform.notion.notion_adapter import NotionError

BOOT, HOME, RULES, TABLE_ROW, OTHER = ("a" * 32, "b" * 32, "c" * 32, "d" * 32, "e" * 32)
MARKS = frozenset(hashlib.sha256(i.encode()).hexdigest()[:16] for i in (BOOT, RULES, TABLE_ROW))

READER = source_lookup.notion_fetch  # the real one; the tests put a made-up one in its place


def block(kind, *lines):
    return {"type": kind, "lines": list(lines)}


class Notion:
    """A small made-up workspace: Bootstrap, the page above it, one rule page beside it and one in a table."""

    def __init__(self):
        self.times = {i: "2026-12-01T10:00:00Z" for i in (BOOT, HOME, RULES, TABLE_ROW, OTHER)}
        self.blocks = {
            BOOT: [block("paragraph", "Start here for every kite.")],
            HOME: [block("child_page", f"[child_page {RULES} Kites]"), block("child_page", f"[child_page {OTHER} X]")],
            RULES: [block("heading_2", "Launch"), block("paragraph", "A kite needs two people on windy days.")],
            TABLE_ROW: [block("heading_2", "Colors"), block("table", "Tail | blue", "Frame | green")],
            OTHER: [block("paragraph", "Not on the list: two people fly a kite.")],
        }
        self.read, self.down = [], False

    def get_page(self, ident):
        if self.down:
            raise NotionError("NOTION_HTTP_503")
        if ident not in self.times:
            raise NotionError("NOTION_HTTP_404")
        parent = {BOOT: {"page_id": HOME}, RULES: {"data_source_id": "t"}}.get(ident, {})
        return {"id": ident, "last_edited_time": self.times[ident], "parent": parent}

    def query_data_source(self, _source, _body):
        return {"results": [{"id": TABLE_ROW}, {"id": OTHER}]}

    def fetch(self, ident):
        self.read.append(ident)
        when = datetime.fromisoformat(self.times[ident].replace("Z", "+00:00"))
        text = "\n".join(x for b in self.blocks[ident] for x in b["lines"])
        return {"title": f"Page {ident[0]}", "modified": when, "text": text, "top": self.blocks[ident]}


def meaning(text, _query=False):
    """A made-up measure: each subject has its own direction."""
    subjects = (("kite", "launch", "people", "string"), ("tail", "blue", "shade"), ("frame", "green"))
    found = [float(any(w in text.lower() for w in s)) for s in subjects]
    return [*found, 0.0 if any(found) else 1.0]


class RulePages(unittest.TestCase):
    def setUp(self):
        self.notion = Notion()
        index = lambda _env: (self.notion, None, {}, {"page_id": BOOT})
        for patch in (
            mock.patch.object(canon, "PAGES", MARKS),
            mock.patch.object(canon_pages, "_current_index", index),
            mock.patch.object(source_lookup, "notion_fetch", lambda notion: notion.fetch),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def search(self, embed=meaning):
        search = canon.CanonSearch({}, embed)
        self.settle(search)
        return search

    def settle(self, search):
        search.start()
        for _ in range(500):
            if not search._busy.locked():
                return
            time.sleep(0.01)
        self.fail("the load did not end")

    def said(self, search, question):
        note = {}
        return [f["value"] for f in search.ask(question, note)["facts"]], note

    def test_only_listed_pages_are_searched(self):
        search = self.search()
        self.assertEqual(set(search._pages), {BOOT, RULES, TABLE_ROW})
        self.assertNotIn(OTHER, self.notion.read)
        self.assertEqual(search._missing, 0)

    def test_by_meaning_at_most_two_and_none_when_unrelated(self):
        search = self.search()
        self.assertEqual(self.said(search, "which shade?"), (["Tail | blue"], {}))
        self.assertLessEqual(len(self.said(search, "kite string")[0]), 2)
        self.assertEqual(self.said(search, "what did the dentist say"), ([], {}))

    def test_a_silent_model_gives_uncertain_words_and_is_tried_again(self):
        up = []

        def embed(text, query=False):
            if not up:
                raise graph_index.Unserved("EMBEDDING_UNREACHABLE")
            return meaning(text, query)

        search = self.search(embed)
        fact = search.ask("how many people on windy days", {})["facts"][0]
        self.assertIn("two people", fact["value"])
        self.assertIn("uncertain", fact)
        self.assertEqual(self.said(search, "windy dentist chair")[0], [])
        self.notion.times[RULES] = "2026-12-02T10:00:00Z"  # an edit while it is silent
        self.assertTrue(self.said(search, "how many people on windy days")[0])
        up.append(1)
        self.settle(search)
        self.assertNotIn("uncertain", search.ask("kite people", {})["facts"][0])

    def test_a_page_is_read_again_only_when_edited(self):
        search = self.search()
        self.notion.read.clear()
        self.settle(search)
        self.said(search, "kite people")
        self.assertEqual(self.notion.read, [])
        self.notion.times[RULES] = "2026-12-02T10:00:00Z"
        self.notion.blocks[RULES] = [block("paragraph", "A kite needs three people.")]
        self.assertIn("A kite needs three people.", self.said(search, "how many people for a kite")[0])
        self.assertEqual(self.notion.read, [RULES])

    def test_a_page_that_is_gone_or_cannot_be_checked_is_not_given(self):
        search = self.search()
        del self.notion.times[TABLE_ROW]
        self.assertEqual(self.said(search, "which shade?")[0], [])
        self.notion.down = True
        self.assertEqual(self.said(search, "kite people"), ([], {"canon": "could_not_be_read"}))

    def test_it_says_loading_until_the_pages_are_read_then_answers(self):
        go, fetch = threading.Event(), self.notion.fetch
        self.notion.fetch = lambda ident: go.wait(5) and fetch(ident)
        search = canon.CanonSearch({}, meaning)
        search.start()
        self.assertEqual(self.said(search, "kite people"), ([], {"canon": "loading"}))
        go.set()
        self.settle(search)
        self.assertTrue(self.said(search, "kite people")[0])

    def test_it_answers_by_words_while_the_passages_are_measured(self):
        go = threading.Event()
        embed = lambda text, query=False: (query or go.wait(5)) and meaning(text)
        search = canon.CanonSearch({}, embed)
        search.start()
        while not search._loaded:
            time.sleep(0.01)
        self.assertIn("uncertain", search.ask("how many people on windy days", {})["facts"][0])
        self.assertEqual(self.said(search, "which shade?"), ([], {"canon": "loading"}))
        go.set()
        self.settle(search)
        self.assertEqual(self.said(search, "which shade?"), (["Tail | blue"], {}))

    def test_a_refresh_during_a_question_does_not_let_the_old_text_out(self):
        search, read = self.search(), canon.CanonSearch._read
        self.notion.times[RULES] = "2026-12-02T10:00:00Z"
        self.notion.blocks[RULES] = [block("paragraph", "A kite needs three people.")]
        with mock.patch.object(search, "_read", lambda ident: read(search, ident) and False):  # the refresh was first
            self.assertNotIn("two people", " ".join(self.said(search, "how many people for a kite")[0]))

    def test_what_is_picked_after_an_edit_is_checked_too(self):
        search = self.search()
        self.notion.blocks[TABLE_ROW] = [block("paragraph", "Nothing here now.")]
        self.notion.times[TABLE_ROW] = "2026-12-02T10:00:00Z"
        search._pages[RULES][1][0].vector = search._pages[TABLE_ROW][1][0].vector  # the second best for this question
        with mock.patch.object(canon, "BEST", 1):
            del self.notion.times[RULES]
            self.assertEqual(self.said(search, "which shade?")[0], [])

    def test_a_second_edit_in_the_same_minute_is_read(self):
        edited = datetime(2026, 12, 2, 10, tzinfo=timezone.utc)
        self.notion.times[RULES] = edited.isoformat()
        with mock.patch.object(canon.time, "time", return_value=edited.timestamp() + 20) as now:
            search = self.search()
            self.notion.blocks[RULES] = [block("paragraph", "A kite needs three people.")]
            self.assertIn("A kite needs three people.", self.said(search, "how many people for a kite")[0])
            now.return_value += 300
            self.said(search, "how many people for a kite")
            self.notion.read.clear()
            self.said(search, "how many people for a kite")
            self.assertEqual(self.notion.read, [])

    def cut(self, *blocks):
        page = {"title": "Kites", "modified": datetime(2026, 12, 1, tzinfo=timezone.utc), "top": list(blocks)}
        return "\n".join(f"{p.heading}\n{p.text}" for p in canon.passages(RULES, page))

    def test_a_value_under_a_private_title_of_a_table_is_left_out(self):
        for title in ("Password", "Door code"):
            rows = (f"Shed | {title} | Color", "North | tulip\nfour | red", "South |  | blue")
            for text in (self.cut(block("table", *rows)), self.cut(block("column_list", "Sheds", *rows, "The end"))):
                self.assertNotRegex(text, "tulip|four")
                self.assertIn("South |  | blue", text)

    def test_two_nested_tables_are_judged_apart(self):
        table = lambda ident, *rows: (
            {"id": ident, "type": "table", "table": {}, "has_children": True},
            [{"type": "table_row", "table_row": {"cells": [[{"plain_text": c}] for c in row]}} for row in rows],
        )
        first, rows = table("1", ("Kite", "Color"), *[(f"Kite {n}", "red") for n in range(6)], ("Call history", "blue"))
        for title in ("Garage door code", "Alarm code (front)", "Password"):
            second, more = table("2", ("Shed", title), ("North", "tulip"))
            for order in ([first, second], [second, first]):
                kids = {
                    RULES: [
                        {
                            "id": "0",
                            "type": "toggle",
                            "toggle": {"rich_text": [{"plain_text": "Sheds"}]},
                            "has_children": True,
                        }
                    ],
                    "0": order,
                    "1": rows,
                    "2": more,
                }
                client = mock.Mock(get_page=self.notion.get_page)
                client.call = lambda _verb, path, kids=kids: {"results": kids[path.split("/")[2]]}
                page = READER(client)(RULES)
                text = "\n".join(p.text for p in canon.passages(RULES, page))
                self.assertIn("Kite 5 | red", text)
                self.assertIn("Call history | blue", text)
                self.assertNotIn("tulip", text, title)

    def test_every_title_that_says_old_leaves_its_section_out(self):
        gone, stays = block("paragraph", "Tails are red."), block("paragraph", "Tails are blue.")
        for title in (
            "Archived rules",
            "Previous rules",
            "Replaced",
            "1. Old rules",
            "Tails (old)",
            "Archive",
            "Change log",
            "Old rules | 2025",
            "What we replaced",
        ):
            self.assertNotIn("red", self.cut(block("heading_2", title), gone), title)
            self.assertNotIn("red", self.cut(block("toggle", title, "Tails are red.")), title)
            self.assertNotIn("red", self.cut(block("column_list", "Tails", title, "Tails are red.")), title)
        for title in ("How old may a copy be", "Archive a page", "When an old kite returns", "When a kite is replaced"):
            self.assertIn("blue", self.cut(block("heading_2", title), stays), title)
            self.assertIn("blue", self.cut(block("toggle", title, "Tails are blue.")), title)

    def test_pieces_are_short_keep_their_heading_and_leave_out_old_and_private_lines(self):
        page = {
            "title": "Kites",
            "modified": datetime(2026, 12, 1, tzinfo=timezone.utc),
            "top": [
                block("heading_2", "Launch"),
                block("paragraph", "word " * 400),
                block("paragraph", "The shed password is tulip-4471-x"),
                block("code", "```json\n{}\n```"),
                block("heading_2", "Old rules"),
                block("heading_3", "Tails"),
                block("paragraph", "Tails are red."),
                block("heading_2", "Tails"),
                block("paragraph", "Tails are blue."),
            ],
        }
        found = canon.passages(RULES, page)
        self.assertTrue(all(len(p.heading) + len(p.text) <= 600 for p in found))
        self.assertEqual({p.heading for p in found}, {"Launch", "Tails"})
        text = "\n".join(p.text for p in found)
        self.assertNotRegex(text, "red|tulip|json")
        self.assertIn("Tails are blue.", text)

    def test_a_conflict_needs_the_same_thing_with_another_value(self):
        fact = lambda source, value: {"source": source, "value": value}
        page = fact("notion", "Tail color | blue")
        self.assertEqual(canon.conflicts([page, fact("honcho", "The tail color is red.")])[0]["subject"], "tail color")
        for same in ("The tail color is blue.", "The tail is long.", "Kites have a blue tail color, or red"):
            self.assertEqual(canon.conflicts([page, fact("honcho", same)]), [])
        for label in ("Owner", "Next step", "This rule"):
            self.assertEqual(canon.conflicts([fact("notion", f"{label}: Ann"), fact("honcho", f"{label}: Bo")]), [])

    def test_without_a_login_there_is_no_search(self):
        self.assertIsNone(canon.wire({}))


if __name__ == "__main__":
    unittest.main()
