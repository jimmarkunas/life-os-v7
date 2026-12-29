"""What the loader leaves out of real rows, and that no row content reaches a printed line, a log or the repository."""

import contextlib
import io
import json
import logging
import os
import pathlib
import tempfile
import unittest
from datetime import datetime
from unittest import mock

from lifeos.platform.graph import graph_index as gi, graph_workspace as gw
from lifeos.platform.graph import graph_workspace_exclude as gwx, graph_workspace_sources as gws
from tools import graph_workspace as tool
from tests.platform.test_graph_workspace import FakeAura, DAY, FakeServed, documented


class FreeText(unittest.TestCase):
    """Words a person wrote are not stored; fixed-list names stay; contact data is no name (Dec 26 2026)."""

    TITLES = ("Knee MRIs", "Offer is 180k base", "Acme client deck", "Re: your question", "12 Maple Street")

    def made(self, rows, source):
        return gws.from_reader_output(
            *documented(rows, f"{source}-{DAY}"), workspace="Personal", source=source, source_version=DAY
        )

    def test_titles_are_stored_as_they_are(self):
        for title in self.TITLES[:3]:
            task = {"kind": "Task", "task": "6" * 16, "name": title, "status": "To Do", "due": "2026-12-30"}
            meet = {"kind": "Meeting", "meet": "7" * 16, "name": title, "next": "2027-01-04"}
            page = {"kind": "Page", "page": "8" * 16, "name": title}
            rows = self.made([task, meet, page], "jira:jfm")[0]
            self.assertEqual([r["name"] for r in rows], [title] * 3)
        self.assertFalse(hasattr(gw, "STORE_FREE_TEXT") or hasattr(gw, "neutral_name"))

    def test_email_text_subject_lines_and_secrets_are_left_out(self):
        for row in (
            {"kind": "Meeting", "meet": "1" * 16, "name": "Made-up sync", "subject": "Made-up"},
            {"kind": "Meeting", "meet": "2" * 16, "name": "Re: made-up thread"},
            {"kind": "Task", "task": "3" * 16, "name": "Subject: made-up", "status": "To Do"},
        ):
            self.assertEqual(self.made([row], "jira:jfm")[2][0]["reason"], "EMAIL_TEXT_LEFT_OUT")
        card = "4012 8888 " + "8888 1881"
        for text in (
            "my password is madeup",
            "api key madeup",
            f"card {card}",
            "4012888888881881",
            "Account number 000123456",
            "GB82" + "WEST12345698765432",
            "-----BEGIN " + "PRIVATE KEY-----",
            "tok_" + "aZ9" * 15,
        ):
            row = {"kind": "Task", "task": "4" * 16, "name": text, "status": "To Do"}
            self.assertEqual(self.made([row], "jira:jfm")[2][0]["reason"], "SECRET_LEFT_OUT", text)
        amex = "3782 822463 " + "10005"
        for text in (
            "pw: madeup",
            "PIN for the gate 48" + "21",
            "MADEUP_KEY=" + "value",
            "sk-" + "madeup123456",
            amex,
            card.replace(" ", "."),
            "acct 000" + "123456",
            "GB82 WEST 1234 5698 " + "7654 32",
        ):
            self.assertEqual(gwx.left_out({"name": text}), "SECRET_LEFT_OUT", text)
        for text in (
            "[List] Re: made-up",
            "AW: made-up",
            "Re[2]: made-up",
            "Fwd: made-up",
            "Reply: made-up",
            "[Re: made-up](https://example.com)",
        ):
            self.assertEqual(gwx.left_out({"name": text}), "EMAIL_TEXT_LEFT_OUT", text)
        for text in (
            "Pin the poster to the wall",
            "Key hires: made-up",
            "Account review Q1 2027",
            "Reach 10,000 users",
        ):
            self.assertIsNone(gwx.left_out({"name": text}), text)
        for text in ("T.G.P. sync", "TGPs", "TPG: made-up", "TPGs", "TGP2027", "myTGP", "ChatTGP", "chatTGP sync"):
            self.assertEqual(gwx.left_out({"name": text}), "TGP_LEFT_OUT", text)
        for text in ("ChatGPT", "chatgpt", "CHATGPT1 notes", "Ask ChatGPT, then sync"):  # a product, not a client
            self.assertIsNone(gwx.left_out({"name": text}), text)
        # Dates, ids and hashes are not secrets.
        for text in ("2026-12-25 2026-12-26", "ab12cd34ef56ab78", "notion:career-evidence", "a" * 32, "Plan 2026"):
            self.assertIsNone(gwx.left_out({"name": text}), text)

    def test_the_two_workspaces_never_mix_and_an_unclear_row_stays_out(self):
        task = {"kind": "Task", "task": "5" * 16, "name": "Made-up", "status": "To Do"}
        out, _, rejected = gws.from_reader_output(
            *documented([task], "jira:jfm", ws="Bytalos"), workspace="Bytalos", source="jira:jfm", source_version=DAY
        )
        self.assertEqual(([r["name"] for r in out], [r["reason"] for r in rejected]), ([], ["WORKSPACE_UNCLEAR"]))

    def test_a_name_that_is_contact_data_is_left_out_and_counted(self):
        names = ("jo@example.com", "(000) 000" + "-0000", "12 Maple Street", "P.O. Box 7", "Jo Example")
        rows = [{"kind": "Person", "person": f"{i}" * 16, "name": n} for i, n in enumerate(names)]
        rows.append({"kind": "Company", "co": "a" * 16, "name": "42 Main Ave"})
        out, _, rejected = self.made(rows, "contacts:people2")
        self.assertEqual([r["name"] for r in out], ["Jo Example"])
        self.assertEqual([r["reason"] for r in rejected], ["NAME_IS_CONTACT_DATA"] * 5)

    def test_a_phone_number_inside_a_name_is_refused_and_an_ordinary_number_stays(self):
        held = ("Omar Example +1 312 " + "555 0148", "call 312-" + "555-0147", "Jo 312." + "555.0146 Example")
        kept = ("Studio 54", "3M", "Area 51 Labs", "Example 2019-2024")
        rows = [{"kind": "Company", "co": f"{i:016d}", "name": n} for i, n in enumerate(held + kept)]
        out, _, rejected = self.made(rows, "contacts:people2")
        self.assertEqual(sorted(r["name"] for r in out), sorted(kept))
        self.assertEqual([r["reason"] for r in rejected], ["NAME_IS_CONTACT_DATA"] * len(held))

    def test_a_support_group_is_not_a_company(self):
        names = (
            "Xx-Anon",
            "Widgets Anonymous",
            "Example Support Group",
            "Canon Example",
            "Anona Example",
            "Example Software Support Group",
        )
        rows = [{"kind": "Company", "co": f"{i}" * 16, "name": n} for i, n in enumerate(names)]
        rows.append({"kind": "Person", "person": "a" * 16, "name": "Jo Anon"})
        out, _, rejected = self.made(rows, "contacts:people2")
        self.assertEqual(
            [r["name"] for r in out], ["Canon Example", "Anona Example", "Example Software Support Group", "Jo Anon"]
        )
        self.assertEqual([r["reason"] for r in rejected], ["SUPPORT_GROUP_LEFT_OUT"] * 3)

    def test_no_jira_issue_or_no_quarter_page_is_unavailable_not_empty(self):
        from tools import graph_index_sync as sync

        goal = {"kind": "Goal", "goal": "b" * 16, "name": "Made-up goal"}
        page = {"kind": "Page", "page": "c" * 16, "name": "Q1"}
        env, key = {"LIFEOS_NOTION_VISION_MASTER_PAGE_ID": "made-up-page"}, "goals, quarter pages and Jira tickets"
        for environ, found, want in (
            ({}, ([goal], []), "unavailable:SOURCE_NOT_CONFIGURED"),
            (env, ([page], []), "unavailable:SOURCE_NO_ISSUES"),
            (env, ([], []), "unavailable:SOURCE_NO_ISSUES"),
            (env, ([goal], []), "read"),
        ):
            readers = tool.personal_readers(environ, datetime(2026, 12, 25, 18))
            with mock.patch.object(sync, "jfm_records_live", return_value=found):
                self.assertEqual(tool.real_rows({key: readers[key]}, DAY)[-2], {key: want})


class NoLeak(unittest.TestCase):
    """Sensitive rows may sit in AuraDB and Honcho, never in the repository, a log, a printed line or an error (Dec 26 2026)."""

    MARK = "Zq9Sentinel"
    ROWS = (
        {"kind": "Task", "task": "d" * 16, "name": f"{MARK} colonoscopy $500", "status": "To Do"},
        {"kind": "Person", "person": "e" * 16, "name": f"{MARK} 12 Maple Street"},
        {"kind": "Meeting", "meet": "f" * 16, "name": f"{MARK} password hunter2"},
    )

    def readers(self, fail=None):
        def read():
            if fail:
                raise fail
            nodes, links = documented(list(self.ROWS), "jira:jfm")
            return nodes, links, {"goals, quarter pages and Jira tickets": "read"}

        return {"goals, quarter pages and Jira tickets": (read, "jira:jfm", "Personal")}

    def run_all(self, argv, readers, **kw):
        """Run the command with every output channel watched. -> (printed lines, everything else it wrote)."""
        lines, other = [], io.StringIO()
        handler = logging.StreamHandler(other)
        logging.getLogger().addHandler(handler)
        try:
            with contextlib.redirect_stdout(other), contextlib.redirect_stderr(other):
                code = tool.main(
                    argv,
                    lines.append,
                    gw.AuraArea(FakeAura()),
                    None,
                    readers,
                    FakeServed(),
                    {},
                    datetime(2026, 12, 25, 18),
                )
        finally:
            logging.getLogger().removeHandler(handler)
        return code, lines, other.getvalue()

    def test_a_dry_run_prints_counts_and_fixed_codes_only(self):
        code, lines, other = self.run_all(["--real"], self.readers())
        self.assertEqual(code, 0)
        printed = json.loads(lines[0])
        self.assertEqual(
            (printed["records"], printed["rejected_by_reason"]), (1, {"SECRET_LEFT_OUT": 1, "NAME_IS_CONTACT_DATA": 1})
        )
        for text in (*lines, other):
            self.assertNotIn(self.MARK, text)
            self.assertNotIn("hunter2", text)
            self.assertNotIn("Maple", text)
            self.assertNotIn("colonoscopy", text)

    def test_a_failing_reader_or_an_unexpected_fault_prints_no_row_content(self):
        for fail in (ValueError(self.MARK), KeyError(self.MARK), SystemExit(self.MARK)):
            code, lines, other = self.run_all(["--real"], self.readers(fail))
            self.assertEqual(code, 0)
            self.assertIn("unavailable:SOURCE_INCOMPLETE", lines[0])
            self.assertNotIn(self.MARK, "".join((*lines, other)))
        with mock.patch.object(gws, "combine", side_effect=KeyError(self.MARK)):
            code, lines, other = self.run_all(["--real"], self.readers())
        self.assertEqual((code, json.loads(lines[-1])), (1, {"failed": "UNEXPECTED:KeyError"}))
        self.assertNotIn(self.MARK, "".join((*lines, other)))

    def test_a_refusal_names_a_code_never_a_value(self):
        for row in (*self.ROWS, {"kind": "Task", "task": "1" * 16, "name": self.MARK, "color": self.MARK}):
            _, _, rejected = gws.from_reader_output(
                *documented([row], "jira:jfm"), workspace="Personal", source="jira:jfm", source_version=DAY
            )
            for found in rejected:
                self.assertNotIn(self.MARK, json.dumps(found))
        with self.assertRaises(gi.Refused) as caught:
            gw.validate_node({"kind": "Task", "ws": "Personal", "key": "a" * 16, "color": self.MARK})
        self.assertNotIn(self.MARK, str(caught.exception))

    def test_the_backup_never_lands_in_the_repository_and_is_the_owners_only(self):
        inside = os.path.join(os.path.dirname(tool.__file__), "backup-made-up.json")
        for path in (inside, "backup-made-up.json", os.path.join(os.path.dirname(tool.__file__), "..", "x.json")):
            code, lines, _ = self.run_all(["--real", "--apply", "--live", "--backup", path], self.readers())
            self.assertEqual((code, json.loads(lines[-1])), (2, {"refused": "BACKUP_NOT_DURABLE"}))
            self.assertFalse(os.path.exists(path))
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "backup.json")
            self.assertEqual(self.run_all(["--real", "--apply", "--live", "--backup", path], self.readers())[0], 0)
            self.assertEqual(oct(os.stat(path).st_mode & 0o777), "0o600")

    def test_only_connected_search_the_signals_the_questions_and_the_graph_view_read_the_real_area(self):
        """Connected search, the briefing signals, the graph questions and the graph view may read the real area; their tests use only made-up rows and retain the caller's workspace walls."""
        root = pathlib.Path(tool.__file__).resolve().parents[1]
        naming = {
            str(path.relative_to(root))
            for path in (*root.glob("lifeos/**/*.py"), *root.glob("tools/*.py"))
            if "NS_REAL" in path.read_text() or "gi4-real-v1" in path.read_text()
        }
        self.assertEqual(
            naming,
            {
                "lifeos/platform/graph/graph_connected.py",
                "lifeos/platform/graph/graph_proactive.py",
                "lifeos/platform/graph/graph_questions.py",
                "lifeos/platform/graph/graph_view.py",
                "lifeos/platform/graph/graph_workspace.py",
                "tools/graph_workspace.py",
            },
        )
        self.assertIn("gw.NS_REAL", pathlib.Path(root, "lifeos/platform/graph/graph_connected.py").read_text())
