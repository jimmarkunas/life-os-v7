"""LOS8-39: the credential list carries names and dates only, and a date that is near gives one alert."""

import datetime as dt
import json
import pathlib
import tempfile
import unittest

from lifeos.jobs import alerts as job_alerts
from lifeos.platform import alert_registry, alerts, credential_rows, credentials, doppler_compare

PLANTED = "planted-value-91f3"


class Notion:
    """The list with one hand-written row; records every request body."""

    def __init__(self):
        self.sent = []
        blank = {"rich_text": []}
        self.page = {
            "id": "p1",
            "properties": {
                "Credential": {"title": [{"plain_text": "My own note on JIRA_EMAIL"}]},
                "Used for": {"rich_text": [{"plain_text": "typed by hand"}]},
                "Where it is read": blank,
            },
        }

    def call(self, method, path, body=None):
        self.sent.append(body)
        if path == "/search":
            return {"results": [{"id": "s1", "title": [{"plain_text": "Token Expiry"}]}]}
        return {"properties": {}}

    def query_data_source(self, source, body):
        return {"results": [self.page]}

    def call_once(self, method, path, body):
        self.sent.append(body)

    def update_page_properties(self, page_id, properties):
        self.sent.append({"updated": page_id, **properties})


class RowTests(unittest.TestCase):
    def test_a_planted_value_never_appears_in_any_output_and_typed_text_stays(self):
        client, printed = Notion(), []
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        environ = {"DOPPLER_NAMES_FILE": str(pathlib.Path(folder.name, "names"))}
        doppler = {
            "DOPPLER_TOKEN": PLANTED,
            "DOPPLER_PROJECT": "p",
            "DOPPLER_CONFIG": "c",
            "COMPARE_NAMES": "JIRA_EMAIL",
        }
        fetcher = lambda *_: ("ok", {"NEW_NAME": PLANTED, "JIRA_EMAIL": PLANTED})
        doppler_compare.main({**doppler, **environ}, fetcher, out=lambda line: None)
        self.assertNotIn(PLANTED, pathlib.Path(environ["DOPPLER_NAMES_FILE"]).read_text())
        self.assertEqual(credential_rows.main(environ, client, "2026-12-25", printed.append), 0)
        self.assertFalse(pathlib.Path(environ["DOPPLER_NAMES_FILE"]).exists())
        everything = json.dumps([client.sent, printed])
        self.assertNotIn(PLANTED, everything)
        self.assertIn("NEW_NAME", everything)
        (update,) = [body for body in client.sent if body and body.get("updated") == "p1"]
        self.assertNotIn("Used for", update)
        self.assertNotIn("Credential", update)
        client.call = lambda *_: (_ for _ in ()).throw(RuntimeError(PLANTED))
        printed.clear()
        self.assertEqual(credential_rows.main(environ, client, "2026-12-25", printed.append), 1)
        self.assertNotIn(PLANTED, "".join(printed))

    def test_a_hand_written_row_is_used_and_an_unsearched_entry_is_not_called_missing(self):
        def page(title):
            return {"properties": {"Credential": {"title": [{"plain_text": title}]}}}

        entries = {e["label"]: e for e in credentials.load()}
        labels = ["Alert settings Bitwarden token", next(n for n in entries if "GCAL_SERVICE" in n)]
        rows = credential_rows.merge({"Doppler": set(), "Elsewhere": None}, [entries[n] for n in labels], "2026-12-25")
        pages = [page("Alert settings variables token"), page("Calendar key GCAL_SERVICE_ACCOUNT_JSON")]
        self.assertEqual([credential_rows.match(r, pages) for r in rows[:2]], pages)
        self.assertEqual(rows[0]["gap"], "not readable (searched Doppler)")

    def test_a_name_outside_the_inventory_gets_what_the_code_proves_and_a_reason_for_its_empty_expiry(self):
        rows = credential_rows.merge(
            {"Doppler": {"ALERTS_ENABLED", "NO_SUCH_NAME"}, "Elsewhere": None}, [], "2026-12-27"
        )
        got = {r["name"]: r for r in rows}
        self.assertEqual(got["ALERTS_ENABLED"]["reader"], "lifeos/platform")
        self.assertIn("alert", got["ALERTS_ENABLED"]["purpose"].lower())
        self.assertEqual(
            (got["NO_SUCH_NAME"]["purpose"], got["NO_SUCH_NAME"]["source"]), ("unknown", "No expiry exposed")
        )
        self.assertEqual(got["Elsewhere"]["source"], "No expiry exposed")
        old = {"properties": {"Used for": {"rich_text": [{"plain_text": "unknown"}]}}}
        self.assertTrue(credential_rows.empty(old, "Used for"))
        mine = {"properties": {"Used for": {"rich_text": [{"plain_text": "typed by hand"}]}}}
        self.assertFalse(credential_rows.empty(mine, "Used for"))

    def test_a_reader_is_a_folder_that_exists_and_no_expiry_exposed_never_sits_beside_a_date(self):
        self.assertEqual(
            credential_rows.proven({"kind": "input", "owner": "platform", "purpose": "p"})["reader"], "lifeos/platform"
        )
        self.assertEqual(
            credential_rows.proven({"kind": "input", "owner": "no_such_folder", "purpose": "p"})["reader"], ""
        )
        row = credential_rows.merge({"Doppler": {"NO_SUCH_NAME"}}, [], "2026-12-27")[0]
        dated = {"properties": {"Expiry date": {"date": {"start": "2027-01-05"}}}}
        self.assertEqual(credential_rows.properties(row)["Expiry source"], {"select": {"name": "No expiry exposed"}})
        self.assertNotIn("Expiry source", credential_rows.properties(row, dated))
        self.assertNotIn("Expiry source", credential_rows.properties({**row, "expiry": "2027-01-05"}))

    def test_bytalos_gmail_variable_is_claimed_by_one_inventory_row(self):
        name = "FOLLOWUP_GMAIL_BYTALOS_READONLY_REFRESH"
        rows = credential_rows.merge({"Bitwarden": {name}}, credentials.load(), "2026-12-31")
        matches = [row for row in rows if name in row["names"]]
        self.assertEqual(len(rows), len(credentials.load()))
        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0]["name"], "Followup Gmail (Bytalos) read-only refresh token")

    def test_a_renamed_item_has_one_row_and_a_partly_read_vault_says_so(self):
        found = {"Bitwarden": {"ORACLE_EDGE_HOST"}, "Doppler": {"ORACLE_EDGE_HOST", "IMESSAGE_ALERTS_HOST"}}
        host, vault = credential_rows.merge(found, [], "2026-12-31", incomplete=("Bitwarden",))
        self.assertEqual((host["name"], host["place"]), ("ORACLE_EDGE_HOST", "Bitwarden, Doppler"))
        self.assertIn("IMESSAGE_ALERTS_HOST", host["gap"])
        self.assertEqual((vault["name"], vault["gap"]), ("Bitwarden", "partial list"))

    def test_a_planted_expiry_gives_one_row_and_one_alert(self):
        entry = {**credentials.load()[0], "key": "planted", "label": "Planted token", "expires": "2027-01-05"}
        rows = credential_rows.merge({"Doppler": {"PLANTED"}, "Elsewhere": None}, [entry], "2026-12-25")
        self.assertEqual([(r["name"], r["gap"]) for r in rows], [("Planted token", ""), ("Elsewhere", "not readable")])
        counts = {"published": 1, "failing_sources": 0, "apply_today": 1, "failed": 0}
        found = job_alerts.detect(counts, dt.datetime(2026, 12, 25, 12), credentials.expiries([entry]))
        self.assertEqual([a.key for a in found if a.key.startswith("expiry_")], ["expiry_soon_planted"])
        self.assertEqual(alert_registry.severity("expiry_soon_planted"), alerts.INFO)
        later = dt.datetime(2026, 12, 29, 12)
        self.assertEqual(
            [(a.key, a.severity) for a in job_alerts.detect(counts, later, credentials.expiries([entry]))],
            [("expiry_planted", alerts.PAGE)],
        )
        state = {"expiry_soon_planted": {"severity": alerts.INFO, "last_notified": dt.datetime(2026, 12, 25)}}
        self.assertEqual(alerts.reconcile(found, state, later).notify, [])


if __name__ == "__main__":
    unittest.main()
