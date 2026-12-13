"""commitment proposals, both directions, proposal only."""

import unittest

from lifeos.inbox import followup_classify as C

ITEM = {
    "source": "todoist",
    "id": "1",
    "link": "https://example.invalid/t/1",
    "observed_at": "2026-12-11T10:00:00Z",
    "title": "Waiting on Acme contract",
    "due": "2026-12-10",
}


class ProposeTests(unittest.TestCase):
    def test_owed_to_jim_overdue(self):
        p = C.propose(ITEM, "2026-12-11")
        self.assertEqual((p["direction"], p["status"], p["due"]), ("owed_to_jim", "overdue", "2026-12-10"))
        self.assertTrue(p["proposal_only"])
        self.assertEqual(p["evidence"], ITEM["link"])

    def test_owed_by_jim_without_due(self):
        p = C.propose({**ITEM, "title": "I owe Sam the deck", "due": None}, "2026-12-11")
        self.assertEqual((p["direction"], p["status"], p["due"]), ("owed_by_jim", "open", None))

    def test_a_todoist_label_decides_the_direction_and_a_title_marker_is_the_fallback(self):
        plain = {**ITEM, "title": "Send the deck", "due": None}
        self.assertEqual(C.propose({**plain, "labels": ["owed-to-jim"]})["direction"], "owed_to_jim")
        self.assertEqual(C.propose({**plain, "labels": ["x", "owed-by-jim"]})["direction"], "owed_by_jim")
        self.assertEqual(C.propose({**ITEM, "labels": ["owed-by-jim"]})["direction"], "owed_by_jim")  # label beats marker
        self.assertEqual(C.propose({**ITEM, "labels": ["other"]})["direction"], "owed_to_jim")  # marker fallback
        self.assertIsNone(C.propose({**plain, "labels": ["other"]}))

    def test_same_input_same_id(self):
        self.assertEqual(C.propose(ITEM)["id"], C.propose(dict(ITEM))["id"])

    def test_unmarked_or_observation_only_is_none(self):
        self.assertIsNone(C.propose({**ITEM, "title": "Buy milk"}))
        self.assertIsNone(C.propose({**ITEM, "source": "gmail"}))


class WiredWithClassify(unittest.TestCase):
    def test_the_production_classifier_carries_the_proposal_beside_the_classification(self):
        from lifeos.inbox import followup_wiring as W

        found = W.classify_and_propose(ITEM)
        self.assertEqual(found["proposal"], C.propose(ITEM))
        self.assertTrue(found["proposal"]["proposal_only"])
        self.assertIsNone(W.classify_and_propose({**ITEM, "title": "Buy milk"}))


if __name__ == "__main__":
    unittest.main()
