"""The local meaning model: a waiting question is measured before the texts that queue behind it."""

import json
import threading
import unittest
from unittest import mock

from lifeos.platform.graph import graph_connected as gc, graph_index as gi


class QuestionsGoFirst(unittest.TestCase):
    def test_a_waiting_question_is_measured_before_the_texts_that_queue_behind_it(self):
        order, held, asking = [], threading.Event(), threading.Event()

        def opener(request, timeout=0):
            said = json.loads(request.data)["input"]
            order.append(said)
            if "tulip" in said:
                asking.set()
                held.wait(5)
            reply = mock.MagicMock()
            vector = {"data": [{"embedding": [1.0] * gc.DIMENSIONS}]}
            reply.__enter__.return_value.read.return_value = json.dumps(vector).encode()
            return reply

        model = gc.Embedder(opener, timeout=5)
        question = threading.Thread(target=model, args=("tulip?", True))
        question.start()
        self.assertTrue(asking.wait(5))
        texts = [threading.Thread(target=model, args=(f"text {n}",)) for n in range(3)]
        for thread in texts:
            thread.start()
        texts[0].join(0.2)
        self.assertEqual(order, ["search_query: tulip?"])  # none of them went to the model meanwhile
        held.set()
        for thread in (question, *texts):
            thread.join(5)
        self.assertEqual(len(order), 4)

    def test_a_question_that_fails_does_not_hold_the_texts(self):
        def down(request, timeout=0):
            raise OSError

        model = gc.Embedder(down, timeout=5)
        with self.assertRaises(gi.Unserved):
            model("tulip?", True)
        self.assertEqual(gc._QUESTIONS, [0])


if __name__ == "__main__":
    unittest.main()
