"""LIFE-997: a sign-in row's Status cell links to its open renewal reminder; nothing else in the table changes."""

import unittest
from datetime import datetime, timezone

from lifeos.oraclecloud import card, system_table as st
from lifeos.oraclecloud.linked import Linked
from lifeos.sources.cards import signin_reminder
from tests.oraclecloud.support import SystemPage, default_rows

NOW = datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc)
URL = "https://www.notion.so/reminder-1"


def row(label, reason="EXPIRES Sat Dec 5, 1:15 PM"):
    return st.Row(label, reading="2 days left", resets="Sat Dec 5, 1:15 PM", reason=reason, as_of=NOW)


class Text(unittest.TestCase):
    def test_a_link_is_part_of_what_a_cell_is_compared_with(self):
        plain, linked = "renew", Linked("renew", URL)
        self.assertNotEqual(plain, linked)
        self.assertNotEqual(linked, plain)
        self.assertEqual(linked, Linked("renew", URL))
        self.assertEqual([(linked, None)], [(Linked("renew", URL), None)])
        self.assertNotEqual([(linked, None)], [("renew", None)])


class Finish(unittest.TestCase):
    def table(self, links):
        rows = [
            row(st.LABELS[14]),
            st.Row(st.LABELS[15], reading="9 days left", resets="Sun Dec 6, 1:16 PM", as_of=NOW),
        ]
        return st.finish(rows, {}, None, NOW, links)

    def test_only_the_linked_rows_status_changes_and_it_ends_with_renew(self):
        plain = self.table(None)
        linked = self.table({st.LABELS[14]: URL})
        status = linked[1][4]
        self.assertEqual(
            ("".join(t for t, _ in status), status[0][0].url, status[0][1]),
            ("EXPIRES Sat Dec 5, 1:15 PM → renew", URL, "red"),
        )
        self.assertEqual(linked[1][:4], plain[1][:4])
        self.assertEqual(linked[2], plain[2])  # the other row, the order and the header are untouched

    def test_no_open_reminder_is_the_plain_text_it_was(self):
        self.assertEqual(self.table({st.LABELS[14]: None}), self.table(None))


class Written(unittest.TestCase):
    def test_the_link_is_written_read_back_and_a_second_run_writes_nothing(self):
        page = SystemPage()
        heading, _, rows = card.locate(page, "jira")
        table = [list(r) for r in default_rows_table()]
        table[15][4] = [(Linked("EXPIRES Sat Dec 5, 1:15 PM → renew", URL), "red")]
        result = card.write(page, heading, rows, table, "System", True)
        self.assertEqual(result["rows_written"], 1)
        link = page.blocks["sys-r15"]["table_row"]["cells"][4][0]["text"]["link"]
        self.assertEqual(link, {"url": URL})
        _, _, again = card.locate(page, "jira")
        self.assertEqual(card.write(page, heading, again, table, "System", True)["rows_written"], 0)
        plain = [list(r) for r in table]
        plain[15][4] = [("EXPIRES Sat Dec 5, 1:15 PM", "red")]
        self.assertEqual(card.write(page, heading, again, plain, "System", True)["rows_written"], 1)
        self.assertIsNone(page.blocks["sys-r15"]["table_row"]["cells"][4][0]["text"]["link"])


def default_rows_table():
    rows = default_rows()
    return [[[(t, c) for t, c in cell] for cell in r] for r in rows]


class Fake:
    def __init__(self, results):
        self.results, self.bodies = results, []

    def call(self, method, path, body=None):
        if path.startswith("/search"):
            return {"results": [{"object": "data_source", "id": "src", "title": [{"plain_text": "Agent Inbox"}]}]}
        raise AssertionError(path)

    def query_data_source(self, source, body):
        self.bodies.append(body)
        key = body["filter"]["and"][0]["rich_text"]["starts_with"]
        return {"results": self.results.get(key, [])}


def item(status, url):
    return {"url": url, "properties": {"Status": {"type": "select", "select": {"name": status}}}}


class OpenLinks(unittest.TestCase):
    def test_the_newest_open_item_per_profile_is_linked_and_closed_ones_are_not(self):
        fake = Fake(
            {
                "signin-meter-": [item("Done", "u-done"), item("Snoozed", "u-new"), item("New", "u-old")],
                "signin-fit-": [item("Dismissed", "u-x")],
            }
        )
        from unittest import mock

        with mock.patch.object(signin_reminder.agent_inbox, "locate", lambda c: "src"):
            self.assertEqual(signin_reminder.open_links(fake), {"meter": "u-new"})
        self.assertEqual(fake.bodies[0]["sorts"], [{"timestamp": "created_time", "direction": "descending"}])

    def test_an_unreadable_inbox_changes_nothing(self):
        self.assertEqual(signin_reminder.open_links(object()), {})
