"""The readers of LOS8-44 over made-up sources: what each keeps out, and the three states."""

import contextlib
from datetime import datetime
import unittest

from lifeos.platform.graph import graph_workspace_sources as gws
from lifeos.sources.interview import granola_clients as meetings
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
        content = ("Made-up errand", "Made-up Bytalos step", "Pay the made-up invoice", "Ask a@example.com")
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
        return [(stamp,) for stamp in self.stamps] if "payload" in self.sent[-1] else self.threads


def reasons(left):
    return sorted(row["reason"] for row in left)


class Readers(unittest.TestCase):
    def test_the_calendar_keeps_only_a_meeting_with_clear_bytalos_people(self):
        records, links, left = gwn.work_calendar(Calendar(), rows("Bytalos", "calendar:work"), NOW)
        self.assertEqual(sorted(r["name"] for r in records), ["Made-up Colleague", "Made-up planning"])
        self.assertEqual([e["type"] for e in links], ["ATTENDED"])
        self.assertEqual(reasons(left), ["DOUBTFUL_LEFT_OUT"] * 2 + ["TGP_LEFT_OUT"] * 2)
        self.assertNotIn("@", str(records))
        made, made_links, rejected = gws.from_source_rows(records, links)
        self.assertEqual((len(made), len(made_links), rejected), (2, 1, []))

    def test_a_task_goes_to_one_workspace_and_money_and_addresses_stay_out(self):
        personal = gwn.tasks(Todo(), rows("Personal", "todoist:personal-tasks"))
        bytalos = gwn.tasks(Todo(), rows("Bytalos", "todoist:bytalos-tasks"))
        self.assertEqual([r["name"] for r in personal[0]], ["Made-up errand"])
        self.assertEqual([r["name"] for r in bytalos[0]], ["Made-up Bytalos step"])
        self.assertEqual(reasons(personal[2]), ["DOUBTFUL_LEFT_OUT", "MONEY_LEFT_OUT"])

    def test_a_follow_up_is_a_date_and_a_reference_and_an_old_run_is_not_served(self):
        thread = ("ab" * 32, "2027-01-02T00:00:00", "2026-12-20T00:00:00")

        def read(store, ws):
            return gwn.followups(store.connect, rows(ws, "followup:" + ws.lower()), NOW)

        store = Store(["2026-12-26T17:00:00+00:00"], [thread])
        record = read(store, "Personal")[0][0]
        self.assertEqual((record["due"], record["source_version"]), ("2027-01-02", "2026-12-20"))
        self.assertNotIn("outcome", " ".join(store.sent))
        self.assertEqual(read(Store(), "Bytalos"), ([], [], []))  # nothing was ever stored: read and empty
        for store in (Store(), Store(["2026-12-01T00:00:00+00:00"], [thread])):
            with self.assertRaises(gwn.Unavailable):
                read(store, "Personal")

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


if __name__ == "__main__":
    unittest.main()
