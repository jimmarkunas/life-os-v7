"""Many questions at once: they wait their turn, none is lost. And the day in a file's name counts."""

import threading
import time
import unittest
from unittest import mock

from lifeos.platform.graph import graph_tools as tools


class Load(unittest.TestCase):
    def test_ten_questions_at_once_are_all_answered_three_at_a_time(self):
        now, most, lock, out = [0], [0], threading.Lock(), []

        def one(op, args, state):
            with lock:
                now[0] += 1
                most[0] = max(most[0], now[0])
            time.sleep(0.02)
            with lock:
                now[0] -= 1
            return {"status": "OK"}

        with mock.patch.object(tools, "_run", one):
            each = [threading.Thread(target=lambda: out.append(tools.run("ask_sources", {}, {}))) for _ in range(10)]
            [t.start() for t in each]
            [t.join() for t in each]
        self.assertEqual((len(out), {o["status"] for o in out}, most[0]), (10, {"OK"}, 3))

    def test_a_failed_question_gives_its_place_back(self):
        with mock.patch.object(tools, "_run", side_effect=ValueError):
            for _ in range(4):
                self.assertRaises(ValueError, tools.run, "ask_sources", {}, {})

    def test_a_late_question_keeps_its_place_until_its_work_ends(self):
        end = threading.Event()
        with (
            mock.patch.object(tools, "_run", lambda *_a: end.wait(5)),
            mock.patch.multiple(tools, READ_BUDGET=0.02, QUEUE_SECONDS=0.02),
        ):
            late = [tools.run("ask_sources", {}, {})["skipped"] for _ in range(4)]
            self.assertEqual(late, [{"ask_sources": "timeout"}] * 3 + [{"ask_sources": "busy"}])
            end.set()
        with mock.patch.object(tools, "_run", return_value={"status": "OK"}):
            self.assertEqual(tools.run("ask_sources", {}, {})["status"], "OK")

    def test_a_field_word_goes_only_when_that_asks_no_more_of_a_ticket(self):
        need = lambda q: tools.jira_ticket.needed(len(tools._jira_words(q)[0]))  # noqa: E731
        self.assertEqual(
            need("What is the due date for the kite tail in Springfield?"), 3
        )  # three of five, not four of four
        self.assertNotIn("finish", " ".join(tools._jira_words("Is the kite tail list finished?")[1]))

    def test_the_file_of_the_day_asked_comes_first(self):
        rows = [{"name": n} for n in ("Kite Weekly Sync \u2014 December 16", "Kite notes", "Kite Sync 12/9/26")]
        names = [r["name"] for r in tools._by_name(rows, "In the Kite Sync 12/9/26 document, what does a tail cost?")]
        self.assertEqual(names, ["Kite Sync 12/9/26", "Kite notes", "Kite Weekly Sync \u2014 December 16"])


if __name__ == "__main__":
    unittest.main()
