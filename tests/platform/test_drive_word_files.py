"""A question's Drive search asks only for files that can be opened, and a Word file is read. Every text is made up."""

import io
import time
import unittest
import urllib.parse
import zipfile

from lifeos.platform import drive_text, google_read

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def word(body):
    held = io.BytesIO()
    with zipfile.ZipFile(held, "w") as made:
        made.writestr("word/document.xml", f'<w:document xmlns:w="{W}"><w:body>{body}</w:body></w:document>')
    return held.getvalue()


def line(text):
    return f"<w:p><w:r><w:t>{text}</w:t></w:r></w:p>"


def rows(*cells):
    made = "".join("<w:tr>" + "".join(f"<w:tc>{line(c)}</w:tc>" for c in row) + "</w:tr>" for row in cells)
    return f"<w:tbl>{made}</w:tbl>"


class Word(unittest.TestCase):
    def google(self, answer):
        google = google_read.Google({})
        self.asked = []
        google._get = lambda account, service, url, **more: self.asked.append(url) or answer
        return google

    def test_paragraphs_and_table_rows_are_lines_and_a_secret_column_stays_out(self):
        text = drive_text.document(word(line("The kite has a blue tail.") + rows(["Part", "Color"], ["Tail", "blue"])))
        self.assertIn("The kite has a blue tail.", text.split("\n"))
        self.assertTrue(any("Tail | blue" in x for x in text.split("\n")), text)
        self.assertNotIn("tulip", drive_text.document(word(rows(["Shed", "Password"], ["North", "tulip"]))))
        with self.assertRaises(ValueError):
            drive_text.document(word("<!DOCTYPE x>"))

    def test_a_big_word_file_ends_at_the_limit_and_takes_no_long_time(self):
        began = time.monotonic()
        text = drive_text.document(word(line("The kite has a tail. " * 20) * 9_000))
        self.assertTrue(1_900_000 < len(text) < 2_100_000, len(text))
        self.assertLess(time.monotonic() - began, 1.5)
        with self.assertRaisesRegex(ValueError, "too_large"):
            drive_text.document(word(line("The kite has a tail. " * 20) * 20_000))

    def test_a_word_file_is_opened_and_a_broken_one_says_so(self):
        hit = {"id": "ID123456", "name": "Kite", "mimeType": drive_text.DOCX, "modifiedTime": "x", "webViewLink": "y"}
        google = self.google(word(line("The kite has a blue tail.")))
        google._get = lambda a, s, url, **more: hit if "fields=" in url else word(line("The kite has a blue tail."))
        self.assertIn("blue tail", google.drive_read("personal", "ID123456")["text"])
        google._get = lambda a, s, url, **more: hit if "fields=" in url else b"no zip"
        self.assertEqual(google.drive_read("personal", "ID123456")["text_note"], "not_a_readable_document")

    def test_only_a_questions_search_leaves_out_what_cannot_be_opened(self):
        google = self.google({"files": []})
        google.drive_search("personal", "kite", readable=True)
        google.drive_search("personal", "kite")
        first, second = (urllib.parse.unquote_plus(url) for url in self.asked)
        self.assertIn(drive_text.DOCX, first)
        self.assertNotIn("application/pdf", first)
        self.assertNotIn("mimeType =", second)


if __name__ == "__main__":
    unittest.main()
