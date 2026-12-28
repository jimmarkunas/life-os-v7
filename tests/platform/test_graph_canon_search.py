"""The pages the search holds: which are read, how they are cut, and what a question gets. Every text and id is made up."""

import contextlib
import os
import shutil
import sqlite3
import tempfile
import unittest
from datetime import datetime, timezone
from unittest import mock

from lifeos.platform import source_lookup
from lifeos.platform.graph import graph_canon_search as canon, graph_index
from lifeos.platform.notion.notion_adapter import NotionError

ROOT, RULES, TABLE, ROW, OLD, UNDER_OLD, CLIENT, OUTSIDE = (c * 32 for c in "abcdef12")
MARCH = 1_800_000_000.0  # long after every edit below

READER = source_lookup.notion_fetch  # the real one; the tests put a made-up one in its place


def block(kind, *lines):
    return {"type": kind, "lines": list(lines)}


class Notion:
    """A small made-up workspace: a root with a rule page, a table with one row, an old section and a client page below it,
    and a page outside it."""

    def __init__(self):
        self.nodes = {
            ROOT: ["Kites", None],
            RULES: ["Launching", ("page_id", ROOT)],
            TABLE: ["Colors", ("page_id", ROOT)],
            ROW: ["Tail", ("data_source_id", TABLE)],
            OLD: ["Archive", ("page_id", ROOT)],
            UNDER_OLD: ["Launching", ("page_id", OLD)],
            CLIENT: ["TGP kites", ("page_id", ROOT)],
            OUTSIDE: ["Launching", None],
        }
        self.times = dict.fromkeys(self.nodes, "2026-12-01T10:00:00.000Z")
        self.blocks = dict.fromkeys(self.nodes, [block("paragraph", "Two people fly a kite, says a page left out.")])
        self.blocks[ROOT] = [block("paragraph", "Start here for every kite.")]
        self.blocks[RULES] = [
            block("heading_2", "Launch"),
            block("paragraph", "A kite needs two people on windy days."),
        ]
        self.blocks[ROW] = [block("table", "Tail | blue", "Frame | green")]
        self.read, self.hidden = [], set()

    def item(self, ident):
        title, above = self.nodes[ident]
        parent = {"type": above[0], above[0]: above[1]} if above else {"type": "workspace", "workspace": True}
        found = {"id": ident, "last_edited_time": self.times[ident], "url": f"https://made.up/{ident[0]}"}
        if ident == TABLE:
            return {**found, "database_parent": parent, "title": [{"plain_text": title}]}
        return {**found, "parent": parent, "properties": {"Name": {"type": "title", "title": [{"plain_text": title}]}}}

    def call(self, verb, path, body=None):
        if verb == "GET":
            ident = path.split("/")[-1]
            if ident not in self.nodes:
                raise NotionError("NOTION_HTTP_404")
            return self.item(ident)
        tables = body["filter"]["value"] == "data_source"
        some = [i for i in self.nodes if (i == TABLE) == tables and i not in self.hidden]
        some.sort(key=lambda i: self.times[i], reverse=True)
        return {"results": [self.item(i) for i in some], "has_more": False}

    def query_data_source(self, ident, body):
        rows = [i for i, (_, above) in self.nodes.items() if above == ("data_source_id", ident)]
        return {"results": [self.item(i) for i in rows], "has_more": False}

    def fetch(self, ident):
        self.read.append(ident)
        if ident not in self.nodes:
            raise source_lookup.LookupError_("unknown_source")
        when = datetime.fromisoformat(self.times[ident].replace("Z", "+00:00"))
        text = "\n".join(x for b in self.blocks[ident] for x in b["lines"])
        return {"title": self.nodes[ident][0], "modified": when, "text": text, "top": self.blocks[ident]}

    def edit(self, ident, *blocks, at="2026-12-02T10:00:00.000Z"):
        self.times[ident], self.blocks[ident] = at, list(blocks)


class Measure:
    """A made-up measure: each subject has its own direction."""

    version = "made-up"

    def __init__(self):
        self.pages, self.down = [], False

    def __call__(self, text, query=False):
        if self.down:
            raise graph_index.Unserved("EMBEDDING_UNREACHABLE")
        if not query:
            self.pages.append(text)
        subjects = (("kite", "launch", "people", "string"), ("tail", "blue", "shade"), ("frame", "green"))
        found = [float(any(w in text.lower() for w in s)) for s in subjects]
        return [*found, 0.0 if any(found) else 1.0]


class Pages(unittest.TestCase):
    def setUp(self):
        self.notion, self.embed = Notion(), Measure()
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder)
        self.path = os.path.join(folder, "pages.db")
        for patch in (
            mock.patch.object(canon, "ROOTS", (canon.mark(ROOT),)),
            mock.patch.object(source_lookup, "notion_fetch", lambda notion: notion.fetch),
            mock.patch.object(canon.time, "time", lambda: MARCH),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def search(self):
        search = canon.CanonSearch(self.notion, self.path, self.embed)
        search.refresh()
        return search

    def every(self, search):
        """The next round lists every page, as it does once an hour."""
        search._listed = None
        search.refresh()

    def said(self, search, question):
        note = {}
        return [f["value"] for f in search.ask(question, note)["facts"]], note

    def test_everything_below_a_root_is_read_and_what_is_old_a_clients_or_outside_is_not(self):
        search = self.search()
        self.assertEqual(set(self.notion.read), {ROOT, RULES, ROW})
        self.assertNotIn("left out", " ".join(self.said(search, "how many people fly a kite")[0]))
        self.assertEqual((search.counts()["pages"], search.counts()["unmeasured"]), (3, 0))

    def test_a_damaged_file_is_set_up_again(self):
        self.search()
        with open(self.path, "rb") as held:
            whole = held.read()
        for left in (b"not a database" * 500, whole[: len(whole) // 2]):
            for end in ("-wal", "-shm"):
                if os.path.exists(self.path + end):
                    os.remove(self.path + end)
            with open(self.path, "wb") as damaged:
                damaged.write(left)
            self.assertIn("A kite needs two people on windy days.", self.said(self.search(), "how many people")[0])

    def test_a_page_in_a_block_that_moves_out_goes_and_one_in_an_archive_toggle_never_comes(self):
        toggle, inside = "7" * 32, "8" * 32
        self.notion.nodes[inside] = ["Strings", ("block_id", toggle)]
        self.notion.edit(inside, block("paragraph", "The string is forty meters."))
        above = {"parent": {"type": "page_id", "page_id": ROOT}, "type": "toggle", "toggle": {"rich_text": []}}
        call = self.notion.call
        self.notion.call = lambda verb, path, body=None: (
            {"id": toggle, **above} if path == f"/blocks/{toggle}" else call(verb, path, body)
        )
        search = self.search()
        self.assertIn("The string is forty meters.", self.said(search, "how long is the string")[0])
        above["toggle"] = {"rich_text": [{"plain_text": "Archive"}]}
        self.every(search)
        self.assertNotIn("The string is forty meters.", self.said(search, "how long is the string")[0])
        above["toggle"] = {"rich_text": []}
        self.every(search)
        self.assertIn("The string is forty meters.", self.said(search, "how long is the string")[0])
        above["parent"] = {"type": "page_id", "page_id": OUTSIDE}
        self.every(search)
        self.assertNotIn("The string is forty meters.", self.said(search, "how long is the string")[0])

    def test_an_old_section_by_these_titles_is_left_out_and_a_question_about_the_archive_stays(self):
        for title in ("Archive 2025", "V8 old pages", "V8 archive", "Job search archive 2025", "V8 archive (2025)"):
            for kind in ("heading_2", "toggle"):
                blocks = [block(kind, title, "Three people."), block("paragraph", "Three people.")]
                cut = canon.passages({"top": blocks if kind == "heading_2" else blocks[:1]})
                self.assertNotIn("Three people", str(cut), (kind, title))
        blocks = [block("heading_2", "Where is the archive"), block("paragraph", "On the shelf.")]
        self.assertIn("On the shelf.", str(canon.passages({"top": blocks})))

    def test_a_file_with_broken_text_is_set_up_again_and_new_rules_keep_the_measures(self):
        self.search()
        with sqlite3.connect(self.path) as db:
            db.execute("UPDATE passage SET page = CAST(x'ff' AS TEXT)")
        db.close()
        self.assertIn("A kite needs two people on windy days.", self.said(self.search(), "how many people")[0])
        measured = len(self.embed.pages)
        with mock.patch.object(canon, "RULES", "next"):
            held = canon.CanonSearch(self.notion, self.path, self.embed)
            self.assertEqual(self.said(held, "how many people")[0], [])
            held.refresh()
        self.assertIn("A kite needs two people on windy days.", self.said(held, "how many people")[0])
        self.assertEqual(len(self.embed.pages), measured)

    def test_old_titles_and_nothing_kept_of_what_is_outside(self):
        for title in (
            "Archive 2025",
            "Archive (Dec 2025)",
            "Archive of job search",
            "Archives \u2014 2024",
            "V8 old pages",
            "V8 archive",
        ):
            self.notion.nodes[RULES][0] = title
            search = self.search()
            self.every(search)
            self.assertNotIn("A kite needs two people on windy days.", self.said(search, "how many people")[0], title)
        self.assertFalse(canon._OLD_PAGE.search("Archive policy") or canon._OLD_PAGE.search("How old may a copy be"))
        self.notion.nodes[OUTSIDE][0] = "Quokka ledger"
        self.every(search)
        with open(self.path, "rb") as held:
            self.assertNotIn(b"Quokka", held.read())

    def test_a_new_page_comes_in_and_one_that_is_gone_moved_or_named_old_goes(self):
        search, new = self.search(), "9" * 32
        self.notion.nodes[new] = ["Strings", ("page_id", RULES)]
        self.notion.edit(new, block("paragraph", "The string is forty meters."))
        search.refresh()
        self.assertIn("The string is forty meters.", self.said(search, "how long is the string")[0])
        for change in (
            lambda: self.notion.nodes.pop(new),
            lambda: self.notion.nodes.__setitem__(RULES, ["Launching", None]),
            lambda: self.notion.nodes.__setitem__(ROW, ["Tail (old)", ("data_source_id", TABLE)]),
        ):
            before = search.counts()["pages"]
            change()
            self.every(search)
            self.assertEqual(search.counts()["pages"], before - 1)

    def test_a_page_the_listing_misses_stays(self):
        search = self.search()
        self.notion.hidden.add(RULES)
        self.every(search)
        self.assertEqual(search.counts()["pages"], 3)

    def test_a_table_can_be_a_root_and_neither_what_is_beside_it_nor_a_test_with_its_answers_comes_in(self):
        self.notion.nodes[TABLE][1] = ("page_id", OUTSIDE)
        self.notion.nodes["8" * 32] = ["Colors, questions", ("data_source_id", TABLE)]
        self.notion.edit("8" * 32, block("table", "# | Question | Right answer", "1 | Which tail? | A blue one"))
        self.notion.nodes["9" * 32] = ["Pay Stubs, blue tail", ("data_source_id", TABLE)]
        self.notion.edit("9" * 32, block("paragraph", "A blue tail was paid."))
        with mock.patch.object(canon, "ROOTS", (canon.mark(TABLE),)):
            search = self.search()
            self.assertEqual({f["title"] for f in search.ask("a blue tail, launching", {})["facts"]}, {"Tail"})
            with search._open() as db:  # a file from before this rule
                db.execute("UPDATE words SET text = 'Question | Expected answer | a blue tail'")
            self.assertEqual(self.search().ask("a blue tail", {})["facts"], [])

    def test_a_row_the_listing_never_shows_comes_in_and_a_broken_chain_is_counted_and_asked_for_again(self):
        block_above = "7" * 32
        self.notion.hidden.add(ROW)
        self.notion.nodes[RULES][1] = ("block_id", block_above)
        search = self.search()
        self.assertEqual((search.counts()["pages"], search.counts()["left_out"]["broken"]), (2, 1))
        self.notion.nodes[block_above] = ["", ("page_id", ROOT)]
        self.notion.edit(block_above)
        self.notion.hidden.add(block_above)
        search.refresh()
        self.assertEqual((search.counts()["pages"], search.counts()["left_out"].get("broken", 0)), (3, 0))
        child, call = "6" * 32, self.notion.call  # a page in a page: the listing misses it and its first try fails
        self.notion.nodes[child] = ["Strings", ("page_id", ROOT)]
        self.notion.edit(child, block("paragraph", "The string is forty meters."))
        self.notion.hidden.add(child)
        self.notion.blocks[ROOT].append(block("child_page", f"[child_page {child} Strings]"))
        with search._open() as db:  # a file from before what is below a page was written down
            db.execute("DELETE FROM about WHERE name = 'below'")
        self.notion.call = mock.Mock(
            side_effect=lambda verb, path, body=None: call(verb, path, body) if child not in path else call("GET", None)
        )
        search = self.search()
        self.assertEqual((search.counts()["pages"], search.failed), (3, 1))
        self.notion.call = call
        search.refresh()
        self.assertEqual((search.counts()["pages"], search.failed), (4, 0))
        with mock.patch.object(canon, "ADVERTS", (canon.mark(TABLE),)):
            self.notion.nodes["8" * 32] = ["Kite wanted", ("data_source_id", TABLE)]
            self.notion.edit("8" * 32, block("paragraph", "Buy a kite."))
            self.notion.hidden.add("8" * 32)
            self.every(search)
        self.assertEqual((search.counts()["pages"], search.counts()["left_out"]["adverts"]), (4, 1))

    def test_only_an_edited_page_is_read_and_only_its_changed_passage_measured(self):
        search = self.search()
        self.notion.read.clear(), self.embed.pages.clear()
        self.every(search)
        self.assertEqual((self.notion.read, self.embed.pages), ([], []))
        self.notion.edit(
            RULES, *self.notion.blocks[RULES], block("heading_2", "Kite"), block("paragraph", "Three people.")
        )
        search.refresh()
        self.assertEqual((self.notion.read, len(self.embed.pages)), ([RULES], 1))
        self.assertIn("Three people.", self.said(search, "how many people")[0])

    def test_a_restart_reads_and_measures_nothing_again(self):
        self.search()
        self.notion.read.clear(), self.embed.pages.clear()
        search = canon.CanonSearch(self.notion, self.path, self.embed)
        found, note = self.said(search, "which shade?")  # before it asked Notion anything
        self.assertTrue(found and note == {})
        search.refresh()
        self.assertEqual((self.notion.read, self.embed.pages), ([], []))
        self.assertEqual(os.stat(self.path).st_mode & 0o777, 0o600)

    def test_a_page_edited_in_the_last_two_minutes_is_read_again(self):
        edited = datetime(2026, 12, 1, 10, tzinfo=timezone.utc).timestamp()
        with mock.patch.object(canon.time, "time", lambda: edited + 20):
            search = self.search()
        self.notion.read.clear()
        self.notion.blocks[RULES] = [block("paragraph", "A kite needs three people.")]  # the same minute
        with mock.patch.object(canon.time, "time", lambda: edited + 20):
            search.refresh()
            self.assertIn("A kite needs three people.", self.said(search, "how many people for a kite")[0])
        self.notion.read.clear()
        search.refresh()
        self.assertIn("A kite needs three people.", self.said(search, "how many people for a kite")[0])
        self.notion.read.clear()
        search.refresh()
        self.assertEqual(self.notion.read, [])

    def test_one_page_that_cannot_be_read_hides_no_other_and_is_tried_again(self):
        fetch, broken = self.notion.fetch, [True]

        def some(ident):
            if ident == RULES and broken:
                raise source_lookup.LookupError_("source_unavailable")
            return fetch(ident)

        self.notion.fetch = some
        search = self.search()
        self.assertEqual((search.counts()["pages"], search.counts()["failed"]), (2, 1))
        self.assertEqual(self.said(search, "which shade?")[1], {"canon": "could_not_be_read"})
        broken.clear()
        self.every(search)
        self.assertEqual((search.counts()["failed"], self.said(search, "which shade?")[1]), (0, {}))

    def test_words_and_meaning_together_at_most_three_of_one_page_and_ten_in_all(self):
        self.notion.edit(RULES, *(block("table", f"Kite {n} | people {n}") for n in range(8)))
        for n in range(6):
            self.notion.nodes[str(n + 3) * 32] = [f"Kite {n}", ("page_id", ROOT)]
            self.notion.edit(str(n + 3) * 32, *(block("table", f"Kite {n} | string {m}") for m in range(4)))
        facts = self.search().ask("kite people", {})["facts"]
        self.assertEqual(len(facts), 10)
        self.assertLessEqual(max(sum(f["link"] == g["link"] for f in facts) for g in facts), 3)
        self.assertEqual((facts[0]["title"], facts[0]["edited"]), ("Launching", "2026-12-02"))
        self.assertTrue(facts[0]["link"].startswith("https://www.notion.so/"))

    def test_nothing_is_thrown_away_but_a_poor_fit_is_said(self):
        found, note = self.said(self.search(), "what did the dentist say")
        self.assertTrue(found and note["weak"])
        self.assertFalse(self.said(self.search(), "how many people fly a kite")[1].get("weak", False))

    def test_a_review_comes_with_the_decision_of_its_page(self):
        rows = [block("table", f"Kite {n} | people for launch {n} | Recommended: two") for n in range(4)]
        self.notion.edit(RULES, block("paragraph", "Approved by Jim: all rows, as written."), *rows)
        note = {}
        facts = self.search().ask("Is kite launch with two people allowed?", note)["facts"]
        self.assertIn("Recommended", facts[0]["value"])
        self.assertIn("Approved by Jim", facts[1]["value"])
        self.assertFalse(any("stands" in f for f in facts) or "undecided" in note)  # words cannot prove a decision

    def test_the_first_page_brings_its_closest_other_passages(self):
        self.notion.edit(RULES, *(block("table", f"Kite launch {n} | people") for n in range(5)))
        for n in range(4):
            self.notion.nodes[str(n + 3) * 32] = [f"Tail {n}", ("page_id", ROOT)]
            self.notion.edit(str(n + 3) * 32, *(block("table", f"Launch tail {m} | blue") for m in range(3)))
        search = self.search()
        read = search._rows
        changed = [False]
        snapshot = {}
        question = "kite launch people"
        asked = canon._known(canon.small(self.embed(question, True)))

        def during_question(db, where, values):
            rows = read(db, where, values)
            if where == "id" and not changed[0]:
                changed[0] = True
                snapshot.update(
                    db.execute("SELECT p.id, p.vector FROM passage p WHERE p.page = ?", (RULES,)).fetchall()
                )
                self.notion.edit(RULES, block("table", "Frame green | new version"))
                search._read(RULES)
            return rows

        complete = search._complete

        def same_snapshot(db, text, shown, rows, near, measure):
            for ident, row in rows.items():
                if row[0] == RULES and ident in snapshot:
                    expected = canon._close(asked, canon._known(snapshot[ident]))
                    self.assertAlmostEqual(measure(ident), expected)
            return complete(db, text, shown, rows, near, measure)

        search._rows = during_question
        search._complete = same_snapshot
        facts = search.ask(question, {})["facts"]
        self.assertEqual((len(facts), sum(f["title"] == "Launching" for f in facts)), (10, 5))
        self.assertTrue(
            all("Kite launch " in f["value"] for f in facts if f["title"] == "Launching")
        )  # one SQLite snapshot pairs old text with old vectors
        self.assertTrue(any("Kite launch 0 | people" in fact["value"] for fact in facts))
        self.assertFalse(any("Frame green | new version" in fact["value"] for fact in facts))

        excluded = self.search()
        old_rows = excluded._rows
        removed = [False]

        def remove_page_during_question(db, where, values):
            rows = old_rows(db, where, values)
            if where == "id" and not removed[0]:
                removed[0] = True
                self.notion.edit(RULES, block("table", "Questions | Right answers"))
                excluded._read(RULES)
            return rows

        excluded._rows = remove_page_during_question
        facts = excluded.ask(question, {})["facts"]
        self.assertFalse(any(f["title"] == "Launching" for f in facts))

        other = "9" * 32
        self.notion.nodes[OUTSIDE] = ["Other root", None]
        self.notion.nodes[other] = ["Outcome", ("page_id", OUTSIDE)]
        self.notion.edit(other, block("paragraph", "Approved by Jim: Kite launch people are allowed."))
        with mock.patch.object(canon, "ROOTS", (canon.mark(ROOT), canon.mark(OUTSIDE))):
            search._rows = read
            search.refresh()
            with search._open() as db:
                rows = search._rows(db, "page", [RULES, other])
                near = [ident for ident, row in rows.items() if row[0] == RULES]
                search._get = self.fail  # a question asks Notion nothing
                self.assertEqual(
                    search._elsewhere(db, "Kite launch people decision", "Launching", near, lambda _i: 0.9), {}
                )

    def test_a_replaced_passage_is_marked_and_comes_after_what_replaces_it(self):
        old = "Dec 1, 2026 | A kite launch needs three people"
        new = 'Dec 2, 2026 | A kite needs two. This replaces "needs three people"'
        self.notion.edit(RULES, block("table", old), block("table", new))
        facts = self.search().ask("kite launch three people", {})["facts"]
        found = [(f["value"], f.get("stands")) for f in facts if f["title"] == "Launching"]
        self.assertEqual((found[0][0], found[-1]), (new, (old, "replaced")))
        note = 'History: "needs three people" below lost to the decision of Dec 2: two are enough.'
        self.assertTrue(canon._replaces(note, old))
        self.assertEqual(
            (
                canon._replaces('Replace the old line with: "needs three people".', old),
                canon._replaces('Do not replace "needs three people".', old),
                canon._replaces(
                    "Dec 2, 2026 | This replaces the 1:50 PM placement.", "Dec 2, 2026 | The 11:50 PM placement"
                ),
            ),
            (False, False, False),
        )
        self.assertFalse(canon._replaces(note, 'The rule "needs three people" is quoted here.'))

    def test_three_texts_that_cannot_be_measured_do_not_stop_the_others(self):
        measure = self.embed

        def some(text, query=False):
            if "bad" in text:
                raise graph_index.Unserved("EMBEDDING_BAD_REPLY")
            return measure(text, query)

        self.notion.edit(ROOT, *(block("table", f"bad | {n}") for n in range(4)))  # the first that are measured
        search = canon.CanonSearch(self.notion, self.path, some)
        search.refresh()
        self.assertEqual((search.counts()["unmeasured"], search.whole), (4, True))

    def test_a_measure_is_not_kept_for_a_text_that_changed_meanwhile(self):
        search = self.search()
        with search._open() as db:
            page, last = db.execute("SELECT page, max(id) FROM passage").fetchone()
            db.execute("UPDATE passage SET vector = NULL WHERE id = ?", (last,))
        page_edited = {"title": "New", "modified": datetime(2026, 12, 5, tzinfo=timezone.utc)}

        def meanwhile(text, _query):  # the new passages take the numbers of the old ones
            search._keep(page, page_edited, [("", f"The dentist, part {n}.") for n in range(3)], True)
            return self.embed(text)

        meanwhile.version = self.embed.version
        search._embed_page = meanwhile
        search._measure()
        with search._open() as db:
            held = db.execute("SELECT id, vector FROM passage WHERE page = ?", (page,)).fetchall()
        self.assertIn((last, None), held)
        self.assertNotIn(last, search._vectors)

    def test_lazy_vector_reads_keep_made_up_answers_and_order(self):
        search = self.search()

        class Reference(canon.CanonSearch):
            def _by_meaning(self, db, question):
                asked = canon._known(canon.small(self._embed(question, True)))
                held = {
                    ident: (page, canon._known(vector), canon._known(vector[: canon.SHORT]))
                    for ident, page, vector in db.execute(
                        "SELECT id, page, vector FROM passage WHERE vector IS NOT NULL ORDER BY id"
                    )
                }
                quick = canon._known(asked[0][: canon.SHORT])
                first = canon.heapq.nlargest(
                    2 * canon.CANDIDATES,
                    ((canon._close(quick, vector[2]), ident) for ident, vector in held.items()),
                )
                near = sorted(
                    ((canon._close(asked, held[ident][1]), ident) for _, ident in first if ident in held),
                    reverse=True,
                )
                return (
                    [ident for _, ident in near[: canon.CANDIDATES]],
                    near[0][0] if near else 0.0,
                    asked,
                    {ident: vector[1] for ident, vector in held.items()},
                )

        reference = Reference(self.notion, self.path, self.embed)
        questions = (
            "how many people fly a kite",
            "what color is the tail",
            "what color is the frame",
        )
        for question in questions:
            expected_note, actual_note = {}, {}
            expected = reference.ask(question, expected_note)
            actual = search.ask(question, actual_note)
            self.assertEqual(actual, expected)
            self.assertEqual(actual_note, expected_note)

    def test_the_file_is_free_while_notion_is_asked_where_a_page_hangs(self):
        call, asked = self.notion.call, []
        above = {"7" * 32: ("block_id", "8" * 32), "8" * 32: ("page_id", ROOT)}
        self.notion.nodes["9" * 32] = ["Strings", ("block_id", "7" * 32)]
        self.notion.edit("9" * 32, block("paragraph", "The string is long."))

        def slow(verb, path, body=None):
            ident = path.split("/")[-1]
            if ident not in above:
                return call(verb, path, body)
            asked.append(ident)
            with contextlib.closing(sqlite3.connect(self.path, timeout=1)) as other, other:  # what measuring does
                other.execute("UPDATE passage SET vector = vector")
            kind, parent = above[ident]
            return {"id": ident, "type": "toggle", "toggle": {"rich_text": []}, "parent": {"type": kind, kind: parent}}

        self.notion.call = slow
        search = self.search()
        self.assertEqual((len(asked), search.failed, search.counts()["pages"]), (2, 0, 4))

    def test_a_new_page_does_not_bring_back_loading_until_the_next_full_round(self):
        search = self.search()
        self.notion.nodes["9" * 32] = ["Strings", ("page_id", ROOT)]
        self.notion.edit("9" * 32, block("paragraph", "The string is long."))
        search.refresh()  # not a full round
        self.assertEqual(self.said(search, "how long is the string")[1], {})

    def test_one_page_that_cannot_be_read_makes_the_answer_say_the_pages_could_not_be_read(self):
        for n in range(100):
            self.notion.nodes[f"{n:032d}"] = ["Strings", ("page_id", ROOT)]
            self.notion.edit(f"{n:032d}", block("paragraph", "The string is long."))
        fetch = self.notion.fetch
        self.notion.fetch = lambda ident: fetch(ident) if ident != RULES else {}
        search = self.search()
        self.assertEqual(
            (search.failed, self.said(search, "how long is the string")[1]), (1, {"canon": "could_not_be_read"})
        )

    def test_a_silent_model_leaves_the_words_marked_uncertain_and_the_measuring_for_later(self):
        self.embed.down = True
        search = canon.CanonSearch(self.notion, self.path, self.embed)
        with self.assertRaises(graph_index.Unserved):
            search.refresh()
        fact = search.ask("how many people on windy days", {})["facts"][0]
        self.assertIn("two people", fact["value"])
        self.assertIn("uncertain", fact)
        self.assertNotIn("weak", self.said(search, "how many people fly a kite")[1])
        self.embed.down = False
        self.every(search)
        self.assertEqual(search.counts()["unmeasured"], 0)
        self.assertNotIn("uncertain", search.ask("kite people", {})["facts"][0])

    def test_before_the_first_round_it_says_loading(self):
        search = canon.CanonSearch(self.notion, self.path, self.embed)
        self.assertEqual(self.said(search, "kite people"), ([], {"canon": "loading"}))

    def cut(self, *blocks):
        page = {"title": "Kites", "modified": datetime(2026, 12, 1, tzinfo=timezone.utc), "top": list(blocks)}
        return "\n".join(f"{top}\n{text}" for top, text in canon.passages(page))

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
                client = mock.Mock(
                    get_page=lambda ident: {"id": ident, "last_edited_time": "2026-12-01T10:00:00Z", "parent": {}}
                )
                client.call = lambda _verb, path, kids=kids: {"results": kids[path.split("/")[2]]}
                page = READER(client)(RULES)
                text = "\n".join(text for _, text in canon.passages(page))
                self.assertIn("Kite: Kite 5 | Color: red", text)  # each value keeps its column heading
                self.assertIn("Kite: Call history | Color: blue", text)
                self.assertNotIn("tulip", text, title)

    def test_a_row_carries_its_column_headings_also_when_it_stops_early_or_a_heading_is_missing(self):
        text = self.cut(
            block("heading_2", "Plan"),
            block("table", "Item | Owner | Notes", "Launch window | Pat |", "Tail | Sam | blue"),
            block("table", "Item |  | Notes", "Net | red | long"),
        )
        for row in (
            "Item: Launch window | Owner: Pat",
            "Item: Tail | Owner: Sam | Notes: blue",
            "Item: Net | red | Notes: long",
        ):
            self.assertIn(row, text)

    def test_a_long_row_is_cut_between_its_cells_and_each_piece_names_the_row(self):
        cells = [f"Cell{n}: " + "x" * 80 for n in range(30)]
        head = [f"Cell{n}" for n in range(30)]
        text = self.cut(block("table", " | ".join(head), " | ".join(["Row A", *(c[8:] for c in cells[1:])])))
        pieces = [x for x in text.split("\n\n") if "Row A" in x]
        self.assertGreater(len(pieces), 2)
        for piece in pieces:
            self.assertLessEqual(len(piece), canon.SIZE + 10)
            self.assertTrue(piece.split("\n")[-1].startswith("Cell0: Row A"), piece[:40])
            self.assertTrue(all(x.startswith("Cell") for x in piece.split("\n")[-1].split(" | ")))

    def add(self, ident, title, above, *blocks, at="2026-12-01T10:00:00.000Z"):
        self.notion.nodes[ident] = [title, above]
        self.notion.times[ident], self.notion.blocks[ident] = at, list(blocks)

    def test_a_question_split_between_a_heading_and_a_cell_finds_the_row_with_transcripts_that_repeat_its_words(self):
        for n in range(4):
            talk = f"Standup {n}: " + "the launch window, the launch window again, launch, window. " * (n + 3)
            self.add(str(n) * 32, f"Standup {n}", ("data_source_id", TABLE), block("paragraph", talk))
        self.notion.edit(RULES, block("heading_2", "Plan"), block("table", "Item | Owner", "Launch window | Pat"))
        search = self.search()
        self.embed.down = True  # the words alone
        found, _ = self.said(search, "which owner has the launch window")
        self.assertIn("Item: Launch window | Owner: Pat", " ".join(found[:3]))

    def held_without_headings(self, *blocks):
        """The file as the earlier rules made it: rows without headings, the pages final."""
        self.notion.edit(RULES, *blocks)
        with mock.patch.object(canon, "_headed", lambda text: [x.partition("] ")[2] for x in text.split("\n") if x]):
            self.search()
        with contextlib.closing(sqlite3.connect(self.path)) as db, db:
            db.execute("DELETE FROM about WHERE name IN ('headings', 'headed')")

    def texts(self):
        with contextlib.closing(sqlite3.connect(self.path)) as db:
            return [t for (t,) in db.execute("SELECT text FROM words ORDER BY rowid")]

    def test_held_rows_are_not_changed_at_start_and_their_pages_are_read_again_with_the_right_headings(self):
        self.held_without_headings(
            block("heading_2", "Plan"),
            block("table", "Rule | Status", "Pay rent | Done"),
            block("table", "Task | Owner | Due", "Renew lease | Pat"),  # two tables under one heading
            block("table", "Shed | Password | Color", "North | tulip | red"),
        )
        held = self.texts()
        self.assertIn("Renew lease | Pat", held)
        self.embed.pages.clear()
        search = canon.CanonSearch(self.notion, self.path, self.embed)
        self.assertEqual(self.texts(), held)  # not changed from the file
        self.assertEqual(self.said(search, "renew lease pat")[0] != [], True)  # still answering
        self.assertGreater(search.counts()["reread"], 0)
        search.refresh()  # the normal read
        text = " ".join(self.texts())
        self.assertIn("Task: Renew lease | Owner: Pat", text)
        self.assertIn("Rule: Pay rent | Status: Done", text)
        self.assertNotIn("Rule: Renew lease", text)
        self.assertNotIn("tulip", text)
        self.assertEqual(len(self.embed.pages), 3)  # only the rows that changed: two here, one on the table page
        canon.CanonSearch(self.notion, self.path, self.embed)  # once only: nothing is marked again
        with contextlib.closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM page WHERE NOT final").fetchone()[0], 0)

    def test_a_long_row_held_in_pieces_never_makes_the_next_row_a_header_or_loses_it(self):
        note = " ".join(["note"] * 150)
        self.held_without_headings(
            block("table", "Vendor | Owner | Notes | Status", f"Acme | Pat | {note}", "Birch | Lee | short | fine")
        )
        held = self.texts()
        self.assertIn("Birch | Lee | short | fine", held)
        search = canon.CanonSearch(self.notion, self.path, self.embed)
        self.assertEqual(self.texts(), held)
        search.refresh()
        text = " ".join(self.texts())
        self.assertIn("Vendor: Birch | Owner: Lee | Notes: short | Status: fine", text)
        self.assertNotIn("Birch: ", text)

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
        found = canon.passages(page)
        self.assertTrue(all(len(top) + len(text) <= 600 for top, text in found))
        self.assertEqual({top for top, _ in found}, {"Launch", "Tails"})
        text = "\n".join(text for _, text in found)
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

    def test_without_a_login_or_a_state_folder_there_is_no_search(self):
        self.assertIsNone(canon.wire({}))
        self.assertIsNone(canon.wire({"NOTION_READONLY_TOKEN": "made-up"}))


if __name__ == "__main__":
    unittest.main()
