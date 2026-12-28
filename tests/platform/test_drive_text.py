"""The tabs of a workbook as text, the private lines left out of it, and the part that answers. Made-up data only."""

import io
import time
import unittest
import zipfile
from unittest import mock

from lifeos.platform import drive_text as D

NS = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
REL = 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'


def xlsx(tabs, over=()):
    """`tabs`: {name: [[cell, ...], ...]}; a number is stored as Excel does, ("date", 46376.5) with a date style."""

    def cell(value):
        if isinstance(value, tuple):
            return f'<c s="1"><v>{value[1]}</v></c>'
        if isinstance(value, (int, float)):
            return f"<c><v>{value}</v></c>"
        return f'<c t="inlineStr"><is><t>{value}</t></is></c>'

    names = list(tabs)
    parts = {
        "xl/workbook.xml": f"<workbook {NS} {REL}><sheets>"
        + "".join(f'<sheet name="{t}" sheetId="{n}" r:id="r{n}"/>' for n, t in enumerate(names))
        + "</sheets></workbook>",
        "xl/_rels/workbook.xml.rels": "<Relationships>"
        + "".join(f'<Relationship Id="r{n}" Target="worksheets/s{n}.xml"/>' for n in range(len(names)))
        + "</Relationships>",
        "xl/styles.xml": f'<styleSheet {NS}><cellXfs><xf numFmtId="0"/><xf numFmtId="22"/></cellXfs></styleSheet>',
    }
    for n, name in enumerate(names):
        rows = "".join(f"<row>{''.join(map(cell, row))}</row>" for row in tabs[name])
        parts[f"xl/worksheets/s{n}.xml"] = f"<worksheet {NS}><sheetData>{rows}</sheetData></worksheet>"
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as made:
        for name, text in {**parts, **dict(over)}.items():
            made.writestr(name, text)
    return out.getvalue()


class DriveText(unittest.TestCase):
    def test_every_tab_is_read_and_each_row_names_its_tab(self):
        text, hidden, unread = D.workbook(
            xlsx({"Plan": [["Id", "When"], ["S-1", ("date", 46376.5)]], "Old": [["Id", "Note"], ["S-9", 12]]})
        )
        self.assertEqual((hidden, unread), (0, []))
        self.assertEqual(
            text.split("\n"),
            ["[Plan, header] Id | When", "[Plan, row 2] S-1 | 2026-12-20 12:00 PM", "[Old, header] Id | Note"]
            + ["[Old, row 2] S-9 | 12"],
        )

    def test_a_file_that_unpacks_too_large_or_defines_entities_is_not_read(self):
        big = xlsx({"Plan": [["Id", "Note"], ["S-1", "x" * 50_000]], "Small": [["Id", "Note"], ["S-2", "kept"]]})
        self.assertLess(len(big), 5_000)
        with mock.patch.object(D, "UNPACKED_MAX", 20_000):
            text, _, unread = D.workbook(big)
        self.assertEqual((unread, "kept" in text, "xxx" in text), (["Plan"], True, False))
        with self.assertRaises(ValueError):
            D.workbook(
                xlsx({"Plan": [["a", "b"]]}, {"xl/workbook.xml": '<!DOCTYPE x [<!ENTITY a "b">]><x>&a;</x>'}.items())
            )

    def test_a_line_with_a_password_key_or_id_number_is_left_out_and_ordinary_work_text_is_not(self):
        private = (
            "password: made-up-1",
            "Wifi pw sample99",
            "pass = sample",
            "Password | made-up",
            "login a, passcode is 4471",
            "API key - abcd1234",
            "Passport number X1234567",
            "passport 123456789",
            "SSN 000-12-3456",
            "card 3782 822463 10005",
            "Password for the made-up site: sample",
            "login: pat / sample",
            "card 3782\u00a0822463\u00a010005",
            "card 3782\u2013822463\u201310005",
            "The password to the made-up portal is Sample-Word",
            "Wifi: samplehome",
            "Gate code 4471 = side door",
            "Locker combination: 12-34-56",
            "Security answer: sampletown",
            "Passwort: beispiel",
            "wifi_password is plainword",
            "The password is abc",
            "card 3782  822463  10005",
            "card 3782 - 822463 - 10005",
            "card 3782\t822463\t10005",
            "pwd: a1",
            "PIN 4471",
            "pass: 12ab",
            "Pass: 12 of 14x",
            "pass: 4829/1377",
            "pass: 48291377 fail",
            "IBAN GB82 WEST 1234 5698 7654 32",
            "GB82WEST12345698765432",
            "gb82west12345698765432",
            "gb82 west 1234 5698 7654 32",
            "GB82-WEST-1234-5698-7654-32",
            "GB82  WEST  1234  5698  7654  32",
            "card 3782/822463/10005",
            "4471 is my PIN",
            "X1234567 is my passport number",
            "000-12-3456",
            "Contraseña: ejemplo",
            "pat{}sample.example / plainword".format("@"),
            "db://pat:plainword{}sample.example/x".format("@"),
            "Authorization: Bearer sampletoken",
            "EIN: 00-1234567",
            "DL# D1234567",
            "Password\tplainword",
            "P<XXXSAMPLE<<PAT<<<<<<<<<<<<<<",
            "aB3dE5gH7jK9mN1pQ3sT5vW7yZ9bC1dF",
        )
        for line in private:
            self.assertEqual(D.without_private(f"before\n{line}\nafter"), (f"before\n{D.LEFT_OUT}\nafter", 1), line)
        for block in (
            "Password\nhunter-2x",
            "Passport\nPat Sample\n123456789",
            "Site\nPassword\nMail\npat\nab12!cd",
            "Site\nPassword\nA made-up note in one long cell that says nothing about it, only words\nhunter-2x",
            "Site\nPassword\nMail\npat\nhunter-2x",
        ):
            shown = D.without_private(block)[0]
            self.assertFalse(any(x in shown for x in ("hunter-2x", "123456789", "ab12!cd")), block)
        words = D.without_private("Seed phrase\n1. apple\n2. river\n3. stone\nThe kites are painted blue in May.")[0]
        self.assertEqual(words.split("\n")[1:], [D.LEFT_OUT] * 3 + ["The kites are painted blue in May."])
        key = "-----BEGIN {0}-----\nab/cd+ef\n-----END {0}-----\nafter".format("PRIVATE" + " KEY")
        self.assertEqual(D.without_private(key)[0].split("\n")[1:], [D.LEFT_OUT, D.LEFT_OUT, "after"])
        for line in (
            "Production, credentials and permissions need a yes",
            "The secret-scan check passed on Dec 20 2026",
            "Reset the password page design",
            "https://drive.example/document/d/1aB3dE5gH7jK9mN1pQ3sT5vW7yZ9bC1dF/edit",
            "docs/platform/made-up-long-path-2026/another-long-part.md",
            "Two passports were renewed",
            "LIFE-12 is the password page",
            "Commit ab12cdef3456ab78 of 12/20/2026 on 10/10",
            "Pass: 12 of 14",
            "Tests pass: 12/14.",
            "Pass: 12, fail: 2",
            "Tests pass: 36",
            "Secretary: Jo",
        ):
            self.assertEqual(D.without_private(line), (line, 0))

    def test_a_table_row_is_left_out_by_the_title_of_its_column(self):
        text, hidden, _ = D.workbook(
            xlsx({"Logins": [["Site", "Password", "Note"], ["Mail", "plainword", "x"], ["Shop", "", "none"]]})
        )
        self.assertNotIn("plainword", text)
        self.assertIn("[Logins, row 3] Shop |  | none", text)
        self.assertIn(D.LEFT_OUT, text)
        for title in ("Pass", "Code", "Login Password / Notes"):
            self.assertNotIn("plainword", D.workbook(xlsx({"A": [["Site", title], ["Mail", "plainword"]]}))[0], title)
        self.assertNotIn("plainword", D.workbook(xlsx({"A": [["Password", "", "plainword"]]}))[0])
        results = [["Check", "Pass", "Fail"], ["Kites", "12", "2"]]
        self.assertEqual(D.workbook(xlsx({"A": results}))[1], 0)
        text, _, _ = D.workbook(xlsx({"Cards": [["Name", "Card number"], ["Pat", 4111111111111111]]}))
        self.assertNotIn("4111", text)

    def test_a_task_that_names_a_secret_hides_at_most_its_own_row(self):
        tasks = ("Passport renewal", "Order door codes", "Add SSH keys", "Pass")
        for task in tasks:
            for at in (1, 2, 7):
                for column in (0, 1):
                    rows = [["Task", "Area", "State"]] + [[f"Paint kite {n}", "Shed", "open"] for n in range(30)]
                    if task == "Pass" and (column or at < 5):
                        continue  # that may be the title of a table: when unsure, the column is private
                    rows[at][column] = task
                    self.assertLessEqual(D.workbook(xlsx({"A": rows}))[1], 1, (task, at, column))
        for title in ("Password", "Login password"):  # a second table, or a line above the header
            for top in ([["Updated", "May"]], [["Task", "State"], ["Paint", "open"], ["Cut", "done"]]):
                text = D.workbook(xlsx({"A": [*top, ["Site", title], ["Mail", "plainword"]]}))[0]
                self.assertNotIn("plainword", text)
        banners = ([["Made-up logins", "updated Friday"]], [["Owner:", "Sam"]], [["Made-up", "x"], ["Updated", "2026"]])
        titles = (
            "Pass",
            "Code",
            "Login password / notes",
            "Password (old)",
            "Website password",
            "Password for the portal",
        )
        for top in banners:
            for title in titles:
                for names, row in (
                    (["Kite portal", title], ["Mail", "plainword"]),
                    (["Site", title], ["Mail", "plainword"]),
                    ([title, "Site"], ["plainword", "Mail"]),
                ):
                    text = D.workbook(xlsx({"A": [*top, names, row, row]}))[0]
                    self.assertNotIn("plainword", text, (top, names))
        for title in ("Pass", "Code", "Password"):  # first column, and nothing beside it that says it is a header
            text = D.workbook(xlsx({"A": [["Made-up", "x"], [title, "Room 2"], ["plainword", "y"]]}))[0]
            self.assertNotIn("plainword", text)
        for value in ("Pass", "Order door codes"):  # a value among results and tasks, not a title
            rows = [["Check", "Result"], ["Kites", value]] + [
                [f"Kite {n}", "Pass" if n % 2 else "open"] for n in range(28)
            ]
            self.assertLessEqual(D.workbook(xlsx({"A": rows}))[1], 1, value)
        long = "The password that is used for the made-up portal"
        self.assertNotIn("plainword", D.workbook(xlsx({"A": [["Site", long], ["Mail", "plainword"]]}))[0])

    def test_a_cell_that_says_password_makes_its_column_private_on_any_row(self):
        for title in ("New password", "Set password", "Change PIN", "Passwort", "The login code of the shed"):
            for at in (0, 3, 9):
                rows = [["Kites", "plainword", "x"] for _ in range(12)]
                rows[at] = ["Made-up", title, "plainword"]  # above it, below it, and beside it
                self.assertNotIn("plainword", D.workbook(xlsx({"A": rows}))[0], (title, at))
        for title in (
            "wifi_password",
            "DB_PASSWORD",
            "Password_old",
            "login_password",
            "PINCode",
            "Pass-word",
            "userPin",
        ):
            text = D.workbook(xlsx({"A": [["Site", "Note"], ["Mail", "plainword"], ["x", title]]}))[0]
            self.assertNotIn("plainword", text, title)
        for value in ("Password@123", "my-password-99", "Passcode!7", "my-password", "PIN 4471"):
            for rows in (
                [["Site", "Password"], ["Mail", value]],
                [["Password", value]],
                [["x", "y"], ["Password", value]],
            ):
                if rows[0][1] == "my-password":
                    continue  # in a first row this can only be read as a title
                self.assertNotIn(value, D.workbook(xlsx({"A": rows}))[0], (value, rows))
        for ordinary in ("Pinned", "Opinion", "PING", "Shopping", "How we share a new password with the whole team"):
            self.assertEqual(D.workbook(xlsx({"A": [["Task", "State"], [ordinary, "open"], ["Cut", "x"]]}))[1], 0)

    def test_the_work_stops_at_its_limit_and_reads_the_asked_rows_first(self):
        rows = [["Id", "Note"]] + [[f"S-{n}", f"made-up filler {n}"] for n in range(400)]
        rows[390][1] = "waiting for the blue paint"
        limit = D.Limit()
        limit.rows = 50
        text = D.workbook(xlsx({"A": rows}), limit, D.wanted("Which row waits for blue paint?"))[0]
        # only the first rows and the rows that hold an asked word are looked at; filler rows cannot answer and are not "unread"
        self.assertEqual((len(text.split("\n")), limit.unread, "[A, row 391] S-389" in text), (6, 0, True))
        limit = D.Limit()
        limit.rows = 3
        text = D.workbook(xlsx({"A": rows}), limit, D.wanted("Which row waits for blue paint?"))[0]
        self.assertEqual((len(text.split("\n")), limit.unread), (3, 3))
        with mock.patch.object(D, "SECONDS_MAX", 0.2):
            limit, began = D.Limit(), time.monotonic()
            text = D.workbook(xlsx({"A": [["code; " * 5000, "x"] for _ in range(100)]}), limit)[0]
            self.assertLess(time.monotonic() - began, 2)
        self.assertEqual(limit.unread, 100 - len(text.split("\n")) + (not text))

    def test_with_asked_words_a_line_is_shown_only_after_every_check_with_the_label_above_it(self):
        filler = ["A made-up line about nothing in particular."] * 300
        text = "\n".join(
            [
                *filler,
                "Passwords",  # a label: it is checked even though it holds no asked word
                "irrigation made-up-9z",  # an asked word, short, below the label: the value of a secret
                *filler,
                "The irrigation timer password: made-up-pw-1",  # an asked word and a private value
                "The irrigation timer runs at six.",  # an asked word and nothing private
                "A line that holds none of the words but a password: made-up-pw-2",
            ]
        )
        out, hidden = D.without_private(text, None, {"irrigation", "timer"})
        self.assertEqual(hidden, 2)
        self.assertNotIn("made-up-9z", out)
        self.assertNotIn("made-up-pw", out)
        self.assertIn("The irrigation timer runs at six.", out)
        self.assertNotIn("A line that holds none", out)  # not asked about: never shown, so never checked

    def test_the_part_that_answers_is_the_header_and_the_best_row_or_the_best_passage(self):
        rows = [["Id", "Owner", "State"]] + [[f"S-{n}", "Pat", f"made-up filler {n}"] for n in range(200)]
        rows[150][2] = "waiting for the blue paint"
        text = D.workbook(xlsx({"First": [["a", "b"]], "Plan": rows}))[0]
        said = D.passage(text, "Which row waits for blue paint?")
        self.assertEqual(
            said.split("\n")[:2],
            ["[Plan, header] Id | Owner | State", "[Plan, row 151] S-149 | Pat | waiting for the blue paint"],
        )
        page = (
            "Opening words.\n" * 100
            + "Kite paint\nThe made-up kites are painted blue in May.\n"
            + "Closing words.\n" * 100
        )
        said = D.passage(page, "When are the kites painted?")
        self.assertIn("painted blue in May", said)
        self.assertLessEqual(len(said), 600)
        self.assertEqual(D.passage(page, "Who repairs bicycles?"), "")

    def test_words_that_only_phrase_a_question_are_not_asked_of_a_record(self):
        self.assertIn("current", " ".join(D.asked_words("What is the kite status currently?")))
        self.assertNotIn("accord", D.asked_words("According to the ledger, who packs the kites?"))
        self.assertNotIn("com", D.asked_words("What came of the kite trial?"))
        self.assertIn("end", D.asked_words("When does the kite season end?"))

    def test_an_opening_that_is_the_whole_subject_stays_in_the_second_search(self):
        self.assertIn("kite", D.retry_question("According to my kite ledger, what do I end up with?"))
        self.assertNotIn("ledger", D.retry_question("According to my ledger, when are the kites painted?"))


if __name__ == "__main__":
    unittest.main()
