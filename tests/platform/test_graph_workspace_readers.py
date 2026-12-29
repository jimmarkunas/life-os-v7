"""The readers of LOS8-44 over made-up sources: what each keeps out, and the three states."""

import contextlib
import json
import os
import tempfile
from unittest import mock
import re
from datetime import datetime
import unittest

from lifeos.platform.graph import graph_workspace_sources as gws
from lifeos.sources.interview import granola_clients as meetings
from lifeos.platform.graph import graph_workspace as gw
from lifeos.sources.pipeline import graph_workspace_readers as gwn
from tools import graph_workspace as tool

NOW = datetime(2026, 12, 26, 18)
OWN = [{"email": "made-up@" + meetings.OWN_DOMAIN, "name": "Made-up Colleague"}]


def rows(workspace, source):
    return gwn.Rows(workspace, source, "2026-12-26")


class Calendar:
    def calendar_events(self, account, low, high, include_attendees=False, **_):
        events = {
            "good-one": ("Made-up planning", OWN),
            "word-one": ("TGP made-up", OWN),
            "address-one": ("Made-up sync", [*OWN, {"email": "a@" + meetings.CLIENT_DOMAIN}]),
            "unclear-one": ("Made-up call", []),
            "other-one": ("Made-up intro", [*OWN, {"email": "a@example.com"}]),
        }
        if low.startswith("2026-12"):  # only the window ahead of today holds events
            results = [
                {"id": i, "summary": title, "start": "2026-12-27", "attendees": people}
                for i, (title, people) in events.items()
            ]
        else:
            results = []
        return {"results": results}


class Todo:
    def get(self, path, params=None):
        return {"results": [{"id": "1", "name": "Inbox"}]}

    def tasks(self, limit):
        content = (
            "Made-up errand",
            "Made-up Bytalos step",
            "Pay the made-up invoice",
            "Ask a@example.com",
            "Made-up TPG step",
            "Re: made-up subject at 12 Maple Street",
        )
        return [{"id": str(n), "project_id": "1", "content": text} for n, text in enumerate(content)]


class Store:
    def __init__(self, stamps=(), threads=()):
        self.sent, self.stamps, self.threads = [], list(stamps), list(threads)

    @contextlib.contextmanager
    def connect(self):
        yield self

    def cursor(self):
        return self

    def execute(self, text, args):
        self.sent.append(text)

    def fetchall(self):
        return self.stamps if "payload" in self.sent[-1] else self.threads


PLAN, NOTES, HIDDEN, LIVE, OLD, ARCHIVE = ("%d" % n * 32 for n in range(1, 7))  # made-up ids


def _page(ident, title, parent, **more):
    title = {"title": {"type": "title", "title": [{"plain_text": title}]}}
    return {"id": ident, "parent": parent, "last_edited_time": "2026-12-20T00:00:00Z", "properties": title, **more}


OBJECTS = {  # made-up answers of GET /pages/<id> and GET /data_sources/<id>; HIDDEN is a parent not shared on purpose
    f"/pages/{PLAN}": _page(PLAN, "Made-up plan", {"type": "page_id", "page_id": HIDDEN}),
    f"/pages/{NOTES}": _page(NOTES, "Made-up plan notes", {"type": "workspace", "workspace": True}),
    f"/data_sources/{LIVE}": {**_page(LIVE, "Made-up skills", {"type": "workspace", "workspace": True}), "title": []},
    f"/data_sources/{OLD}": {**_page(OLD, "Made-up skills", {"type": "page_id", "page_id": ARCHIVE}), "title": []},
    f"/pages/{ARCHIVE}": _page(ARCHIVE, "Made-up Archive", {"type": "workspace", "workspace": True}),
}
ROWS = {
    "results": [_page("r1", "Made-up skill", {"type": "data_source_id", "data_source_id": LIVE})],
    "has_more": False,
}


class Notion:
    """The client's `call` and query only; every path it is asked for is kept. A path it does not hold is not shared."""

    def __init__(self, objects=OBJECTS):
        self.objects, self.asked = objects, []

    def call(self, method, path, body=None):
        self.asked.append((method, path))
        if path not in self.objects:
            raise RuntimeError("not shared")
        return self.objects[path]

    def query_data_source(self, source_id, body):
        self.asked.append(("QUERY", source_id))
        return ROWS


def plan(client, *idents):
    idents = idents or (PLAN,)
    ids = gwn.known_ids({"LIFEOS_NOTION_IDS": json.dumps({"MADE_UP": ",".join(i for i in idents if i != "none")})})
    return gwn.pages(client, rows("Bytalos", "notion:business-plan"), tuple(gwn.page_mark(i) for i in idents), ids)


def reasons(left):
    return sorted(row["reason"] for row in left)


class Readers(unittest.TestCase):
    def test_the_public_code_names_the_approved_pages_only_by_a_mark(self):
        marks = [*gwn.MOVE_PAGES, *gwn.BUSINESS_PLAN, *gwn.BUYER_RESEARCH, *gwn.MARKET_RESEARCH]
        marks += [*gwn.SKILLS_AND_TOOLS, *gwn.TARGET_COMPANIES, gwn.SPONSOR_WORKBOOK]
        self.assertEqual(len(set(marks)), 10)
        self.assertTrue(all(re.fullmatch("[0-9a-f]{16}", mark) for mark in marks))

    def test_an_approved_page_is_read_by_its_id_even_under_a_parent_the_login_cannot_read(self):
        client = Notion()
        records, _, left = plan(client)
        self.assertEqual(([r["name"] for r in records], len(left)), (["Made-up plan"], 0))
        self.assertEqual(client.asked, [("GET", f"/pages/{PLAN}"), ("GET", f"/pages/{HIDDEN}")])  # never a search
        with self.assertRaises(gwn.Unavailable):
            plan(Notion(), PLAN, "9" * 32)  # one approved page of two is not shared: never read in part
        with self.assertRaises(gwn.Unavailable):
            plan(Notion({f"/pages/{PLAN}": {**OBJECTS[f"/pages/{PLAN}"], "in_trash": True}}))

    def test_a_page_whose_id_no_private_list_holds_is_unavailable(self):
        marks = (gwn.page_mark(PLAN),)
        with self.assertRaises(gwn.Unavailable):
            gwn.pages(Notion(), rows("Bytalos", "notion:business-plan"), marks, gwn.known_ids({}))

    def test_the_ids_come_from_the_private_notion_ids_and_the_scan_manifest(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "manifest.json")
            with open(path, "w", encoding="utf-8") as handle:
                json.dump({"pages": {NOTES: {"links": [OLD]}, HIDDEN: {}}, "data_sources": {LIVE: {}}}, handle)
            ids = gwn.known_ids({"LIFEOS_NOTION_IDS": json.dumps({"A": PLAN}), "NOTION_AUDIT_MANIFEST": path})
        self.assertEqual(ids, {gwn.page_mark(i): i for i in (PLAN, NOTES, HIDDEN, LIVE, OLD)})
        self.assertEqual(gwn.known_ids({"NOTION_AUDIT_MANIFEST": "/made-up/missing.json"}), {})

    def test_a_workbook_that_cannot_be_read_shows_so_and_leaves_the_company_rows_alone(self):
        ours, book = ("Personal", "target companies"), ("Personal", "target companies workbook")
        kept = rows("Personal", "notion:target-companies")
        kept.keep("Company", "a" * 16, "2026-12-01", ["Made-up employer"], name="Made-up employer")
        found = gwn.readers(
            {}, NOW, lambda names, optional=None: {"notion": "made-up"}
        )  # no Drive login, no gateway key
        with mock.patch.object(gwn, "database", return_value=kept.done()):
            records, links, _, _, status, own = tool.real_rows({}, "2026-12-26", {ours: found[ours], book: found[book]})
        items = tool.approved(records, status, own, links)
        self.assertEqual(items["Personal"][ours[1]], {"state": tool.READ, "records": 1, "links": 0})
        self.assertEqual(items["Personal"][book[1]]["state"], "unavailable:SOURCE_INCOMPLETE")
        only = {ws: {n: v for n, v in of.items() if (ws, n) in (ours, book)} for ws, of in items.items()}
        self.assertIsNone(tool.load_stop({}, {}, records, links, only))  # never loaded: left out, the rows load
        held = {"w": {"ws": "Personal", "source": "drive:target-companies"}}
        self.assertEqual(tool.load_stop(held, {}, records, links, only), "SOURCE_INCOMPLETE")  # loaded once: protected

    def test_a_research_page_is_found_only_straight_under_the_approved_plan(self):
        blocks = [{"id": NOTES, "type": "child_page"}, {"id": OLD, "type": "paragraph"}]
        path = f"/blocks/{PLAN}/children?page_size=100"
        client = Notion({path: {"results": blocks, "has_more": False}})
        known = {gwn.page_mark(PLAN): PLAN}
        with mock.patch.object(gwn, "BUSINESS_PLAN", (gwn.page_mark(PLAN),)):
            found = gwn.with_subpages(client, (gwn.page_mark(NOTES),), known)
            self.assertEqual(found, {**known, gwn.page_mark(NOTES): NOTES})
            self.assertEqual(gwn.with_subpages(client, (gwn.page_mark(NOTES),), found), found)
            self.assertEqual(gwn.with_subpages(client, (gwn.page_mark(NOTES),), {}), {})
        self.assertEqual(client.asked, [("GET", path)])  # asked once: not when the id is known, nor without the plan

    def test_only_the_live_data_source_counts_and_its_archived_copy_never_does(self):
        ids = gwn.known_ids({"LIFEOS_NOTION_IDS": json.dumps({"A": LIVE, "B": OLD})})
        records, _, _ = gwn.database(Notion(), rows("Personal", "x"), (gwn.page_mark(LIVE),), "Skill", "skill", ids)
        self.assertEqual([r["name"] for r in records], ["Made-up skill"])
        with self.assertRaises(gwn.Unavailable):
            gwn.database(Notion(), rows("Personal", "x"), (gwn.page_mark(OLD),), "Skill", "skill", ids)

    def test_a_target_company_keeps_its_route_tier_and_markets_but_not_its_notes(self):
        def choice(name):
            return {"type": "select", "select": {"name": name}}

        def text(value):
            return {"type": "rich_text", "rich_text": [{"plain_text": value}]}

        props = {
            "Name": {"type": "title", "title": [{"plain_text": "Made-up Co"}]},
            "Visa Route": choice("Made-up route"),
            "Search Tier": choice("Made-up tier"),
            "Markets": {"type": "multi_select", "multi_select": [{"name": "A"}, {"name": "B"}]},
            "Notes": text("made-up private note"),
        }
        page = {"id": "r1", "properties": props, "last_edited_time": "2026-12-20T00:00:00Z"}

        class Targets(Notion):
            def query_data_source(self, source_id, body):
                return {"results": [page], "has_more": False}

        ids = {gwn.page_mark(LIVE): LIVE}
        records, _, _ = gwn.database(
            Targets(),
            rows("Personal", "notion:target-companies"),
            (gwn.page_mark(LIVE),),
            "Company",
            "co",
            ids,
            gwn.TARGET_COLUMNS,
        )
        self.assertEqual(
            (records[0]["visa_route"], records[0]["search_tier"], records[0]["markets"]),
            ("Made-up route", "Made-up tier", "A, B"),
        )
        self.assertNotIn("note", str(records))
        made = gws.from_source_rows(records, [])[0]
        self.assertEqual(made[0]["search_tier"], "Made-up tier")
        # the same company from another source keeps what the target list said, whichever came first
        other = {k: v for k, v in made[0].items() if k not in gw.COMPANY_TARGET_FIELDS} | {
            "source": "notion:career-evidence"
        }
        merged = gws.combine([([other], [], []), (made, [], [])])[0][0]
        self.assertEqual(merged["visa_route"], "Made-up route")

    def test_words_in_links_formulas_and_column_names_are_read_too(self):
        props = {
            "TGP owner": {"type": "email", "email": None},
            "Site": {"type": "url", "url": "https://example.com/tgp/plan"},
            "Sum": {"type": "formula", "formula": {"type": "string", "string": "Bytalos"}},
        }
        found = " ".join(gwn._words(props))
        for word in ("TGP owner", "tgp", "Bytalos"):
            self.assertIn(word, found)

    def test_a_personal_row_that_names_bytalos_is_left_out_and_counted(self):
        mine = rows("Personal", "notion:skills-and-tools")
        self.assertIsNone(mine.keep("Skill", "a" * 16, "2026-12-01", ["Made-up", "Bytalos"], name="Made-up"))
        self.assertEqual(reasons(mine.left), ["WORKSPACE_UNCLEAR"])

    def test_the_calendar_keeps_only_a_meeting_with_clear_bytalos_people(self):
        records, links, left = gwn.work_calendar(Calendar(), rows("Bytalos", "calendar:work"), NOW)
        self.assertEqual(sorted(r["name"] for r in records), ["Made-up Colleague", "Made-up planning"])
        self.assertEqual([e["type"] for e in links], ["ATTENDED"])
        self.assertEqual(reasons(left), ["DOUBTFUL_LEFT_OUT"] * 2 + ["TGP_LEFT_OUT"] * 2)
        self.assertNotIn("@", str(records))
        made, made_links, rejected = gws.from_source_rows(records, links)
        self.assertEqual((len(made), len(made_links), rejected), (2, 1, []))

    def test_a_task_goes_to_one_workspace_and_only_tgp_email_and_secrets_stay_out(self):
        personal = gwn.tasks(Todo(), rows("Personal", "todoist:personal-tasks"))
        bytalos = gwn.tasks(Todo(), rows("Bytalos", "todoist:bytalos-tasks"))
        self.assertEqual(
            sorted(r["name"] for r in personal[0]),
            ["Made-up errand", "Pay the made-up invoice"],
        )
        self.assertEqual([r["name"] for r in bytalos[0]], ["Made-up Bytalos step"])
        self.assertEqual(
            reasons(personal[2]), ["DOUBTFUL_LEFT_OUT", "EMAIL_TEXT_LEFT_OUT", "TASK_OTHER_WORKSPACE", "TGP_LEFT_OUT"]
        )
        self.assertEqual(reasons(bytalos[2]).count("TASK_OTHER_WORKSPACE"), 5)  # a 0 now says how many it passed over

    def test_a_follow_up_uses_only_fresh_accounts_with_a_good_payload_state(self):
        thread = ("ab" * 32, "2027-01-02T00:00:00", "2026-12-20T00:00:00")
        fresh = ("personal|made-up", "2026-12-26T17:00:00+00:00", "PASS")

        def read(store, ws="Personal"):
            return gwn.followups(store.connect, rows(ws, "followup:" + ws.lower()), NOW)

        store = Store([fresh], [thread])
        record = read(store)[0][0]
        self.assertEqual((record["due"], record["source_version"]), ("2027-01-02", "2026-12-20"))
        self.assertNotIn("outcome", " ".join(store.sent))
        self.assertIn("t.account IN", store.sent[-1])
        self.assertEqual(read(Store([("personal|made-up", fresh[1], "DEGRADED")], [thread]))[0][0]["due"], "2027-01-02")
        with self.assertRaises(gwn.Unavailable) as stopped:  # nothing was ever stored: not the same as empty
            read(Store(), "Bytalos")
        self.assertEqual(str(stopped.exception), "FOLLOWUPS_NOT_COLLECTED")
        for bad in (
            Store(),
            Store([("personal|made-up", "2026-12-01T00:00:00+00:00", "PASS")], [thread]),
            Store([fresh, ("personal|other", "2026-12-01T00:00:00+00:00", "PASS")], [thread]),
            Store([("personal|made-up", fresh[1], "FAIL")], [thread]),
        ):
            with self.assertRaises(gwn.Unavailable):
                read(bad)

    def test_read_empty_and_unavailable_are_three_states(self):
        def missing():
            raise gwn.Unavailable("SOURCE_INCOMPLETE")

        more = {
            ("Personal", "tasks"): lambda: gwn.tasks(Todo(), rows("Personal", "todoist:personal-tasks")),
            ("Bytalos", "tasks"): lambda: ([], [], []),
            ("Bytalos", "follow-ups"): missing,
        }
        *_, status, own = tool.real_rows({}, "2026-12-26", more)
        self.assertEqual(list(own.values()), [tool.READ, tool.EMPTY, "unavailable:SOURCE_INCOMPLETE"])

    def test_every_item_without_a_present_reader_has_one(self):
        items = {(ws, item) for ws, found in tool.gw.G2_LIST.items() for item in found}
        made = gwn.readers({}, NOW, lambda *a, **k: {})
        self.assertEqual(items - set(made), {("Personal", item) for item in tool.PRESENT})
        self.assertEqual(tool.approved([], {}, {})["Bytalos"]["tasks"]["state"], "unavailable:SOURCE_INCOMPLETE")

    def test_followup_store_receives_the_people_jobs_loaded_settings(self):
        supplied = {
            "LIFEOS_ACQ_DB_NAME": "made-up-db",
            "LIFEOS_ACQ_DB_USER": "made-up-user",
            "LIFEOS_ACQ_DB_PASSWORD": "made-up-password",
            "LIFEOS_ACQ_SSH_HOST": "made-up-host",
            "LIFEOS_ACQ_SSH_PORT": "22",
            "LIFEOS_ACQ_SSH_USER": "made-up-user",
            "LIFEOS_ACQ_SSH_PRIVATE_KEY": "made-up-key",
            "LIFEOS_ACQ_SSH_KNOWN_HOSTS": "made-up-known-hosts",
        }
        loaded = {}
        connected = {}

        def load(names, optional=None):
            loaded.update(optional or {})
            return supplied

        def connect(settings):
            connected.update(settings)
            return Store().connect()

        with mock.patch.object(gwn.db, "connect", side_effect=connect):
            with self.assertRaises(gwn.Unavailable):
                gwn.readers({}, NOW, load)[("Personal", "follow-ups")]()
        self.assertIn("LIFEOS_ACQ_DB_NAME", loaded)
        self.assertEqual(connected["LIFEOS_ACQ_DB_NAME"], "made-up-db")

    def test_google_reader_reads_through_the_gateway_and_never_takes_events_without_titles(self):
        calls = []

        def read(operation, arguments):
            calls.append((operation, arguments))
            found = [{"id": "made-up", "attendees": []}] if arguments.get("limit") == 1 else []
            return {"ok": True, "data": {"results": found}}

        reader = gwn.GoogleReader(None, read)
        self.assertEqual(reader.drive_search("personal", "sponsor", limit=2)["results"], [])
        window = ("2026-12-01T00:00:00+00:00", "2026-12-02T00:00:00+00:00")
        with self.assertRaises(gwn.Unavailable):  # the gateway gives this client no Personal meeting titles
            reader.calendar_events("personal", *window)
        self.assertEqual(calls, [("drive_search", {"account": "personal", "query": "sponsor", "limit": 2})])
        self.assertEqual(reader.calendar_events("bytalos", *window)["results"], [])
        with self.assertRaises(gwn.Unavailable):  # an older gateway answers with people only
            reader.calendar_events("bytalos", *window, limit=1)

    def test_a_commitment_says_who_owes_whom_and_marks_every_guess_only_with_the_switch_on(self):
        stamps = [("personal|made-up", "2026-12-26T17:00:00+00:00", "PASS")]
        day, seen = "2027-01-02T00:00:00", "2026-12-20T00:00:00"
        to_jim = ("a" * 64, day, seen, "external", "Sam: the signed form", "source", None)
        by_jim = ("b" * 64, day, seen, "jim", "Send the deck to Alex", "suggested", None)
        source, named = "followup:personal", {}
        store = Store(stamps, [to_jim, by_jim])
        found = gwn.followups(store.connect, rows("Personal", source), NOW, named)[0]
        self.assertEqual([(r["owed"], r["due_basis"]) for r in found], [("to_jim", "source"), ("by_jim", "guess")])
        self.assertNotIn("Sam", str(found))  # the words are read, not kept
        person = {"kind": "Person", "source": "contacts", "source_version": "2026-12-01"}
        people = [
            {**person, "ws": "Personal", "key": "1" * 16, "name": "Sam Made-up"},
            {**person, "ws": "Bytalos", "key": "2" * 16, "name": "Alex Made-up"},  # the other workspace
        ]
        links = gwn.link_people(found + people, named)
        self.assertEqual(len(links), 1)  # Alex is only in Bytalos, so the Personal commitment gets no person
        link = links[0]
        self.assertEqual((link["src"], link["dst"]), (gw.record_id(people[0]), gw.record_id(found[0])))
        self.assertEqual((link["basis"], link["confidence"]), ("inferred", "low"))
        gw.validate_link(link, {gw.record_id(r) for r in found + people})
        two = people + [{**person, "ws": "Personal", "key": "3" * 16, "name": "Sam Other"}]
        self.assertEqual(gwn.link_people(found + two, named), [])  # two people called Sam: no pick
        off = gwn.followups(Store(stamps, [to_jim[:3]]).connect, rows("Personal", source), NOW)[0][0]
        self.assertNotIn("owed", off)

    def test_only_the_approved_workbook_counts_among_files_with_the_same_words(self):
        files = [
            {"id": ident, "name": f"Made-up sponsors {ident}.xlsx", "modified": "2026-08-11T00:00:00Z"}
            for ident in ("Made-Up1", "made-up1", "Made-Up2")
        ]
        drive = mock.Mock(drive_search=lambda *_: {"results": files})
        source = "drive:target-companies"
        records, _, _ = gwn.workbook(drive, rows("Personal", source), gwn.file_mark("Made-Up1"))
        self.assertEqual([r["key"] for r in records], [gwn.id_key("page", "Made-Up1")])
        with self.assertRaises(gwn.Unavailable):  # it is not listed: never one of the others
            gwn.workbook(drive, rows("Personal", source), gwn.file_mark("Made-Up3"))

    def test_team_meeting_source_id_comes_from_the_working_notion_setting(self):
        calls = []

        def team_meetings(_client, source_id, _rows):
            calls.append(source_id)
            return [], [], []

        environment = {"LIFEOS_NOTION_DATA_SOURCE": "synthetic-source-id"}
        with mock.patch.object(gwn, "team_meetings", side_effect=team_meetings):
            gwn.readers(environment, NOW, lambda *a, **k: {"notion": "made-up-token"})[
                ("Bytalos", "team meeting notes")
            ]()
        self.assertEqual(calls, ["synthetic-source-id"])


if __name__ == "__main__":
    unittest.main()
