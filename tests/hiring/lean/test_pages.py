"""The opportunity page the Interview writer draws: Jim's own next action and hold, a recorded completion, and the
materials he sent.
"""

import re
import unittest
from dataclasses import replace

from lifeos.hiring import models as M
from lifeos.interview import template, view
from tests.lean import make

SET_AT, OP, DAY = "2026-10-05T19:00:00-05:00", "0123456789abcdef", "2026-10-24"
NEXT = M.next_line("Send the work sample to Pat", "2026-11-02", SET_AT, OP)
LEAD_KEY = template.action_key("Reply to the recruiter's message, or close this lead.")


def opp(**over):
    return view.Opportunity(**make("hiring_interview_opportunity", **over))


def texts(blocks):
    out = []
    for block in blocks:
        body = block[block["type"]]
        out.append("".join(r["text"]["content"] for r in body.get("rich_text", [])))
        out += texts(body.get("children", []))
    return out


def shown(page):
    return texts(template.opportunity_page(page, DAY))


def stage_line(page):
    return next(t for t in shown(page) if t.startswith("Stage: "))


def links(page):
    return re.findall(r"'url': '([^']+)'", str(template.opportunity_page(page, DAY)))


class HandSet(unittest.TestCase):
    def test_jims_action_replaces_the_derived_one_with_its_own_label_and_complete_link(self):
        page = opp(close_base="https://edge.example.test", page_id="0" * 32, hand=(NEXT,))
        got = shown(page)
        self.assertIn("SET BY JIM · your next action", got)
        self.assertIn("Send the work sample to Pat", got)
        self.assertNotIn("PRIMARY ACTION · derived from the linked recruiter message", got)
        self.assertFalse([t for t in got if t.startswith("New since you set this")])
        self.assertTrue(any(t.startswith("Due: 2026-11-02 · Owner: Jim · set on the Manage screen") for t in got))
        self.assertIn(f"v7-action:1;key={OP};text=Send the work sample to Pat", got)  # completable by its own key
        self.assertIn(NEXT, got)  # carried forward as written
        self.assertIn(f"https://edge.example.test/complete?o={'0' * 32}&a={OP}", links(page))
        degraded = shown(replace(page, request_url=None, stable_job_key="exampleco-stpm"))
        self.assertFalse([t for t in degraded if t.startswith("DEGRADED · NO VERIFIED ACTION")])
        self.assertIn("SET BY JIM · your next action", degraded)

    def test_the_stage_line_shows_the_hold_and_why_new_evidence_cleared_it(self):
        held = opp(hand=(M.hold_line(M.WAITING, SET_AT, "f" * 16),))
        self.assertIn(
            "Current opportunity status: Waiting on employer · set by Jim Oct 5 · off the to-do list until new "
            "evidence arrives",
            stage_line(held),
        )
        newer = view.Round("round-2", 2, "2026-11-04", None, "accepted", created="2026-10-07T15:00:00.000Z")
        self.assertIn(
            "Current opportunity status: Waiting on employer cleared by new evidence (Interview 2 page added Oct 7)",
            stage_line(replace(held, rounds=(newer,))),
        )
        active = replace(held, hand=held.hand + (M.hold_line(M.ACTIVE, "2026-10-06T09:00:00-05:00", "e" * 16),))
        self.assertIsNone(view.hold(active))
        self.assertIn("Current opportunity status: Not verified (outcome sources not connected)", stage_line(active))


class Completion(unittest.TestCase):
    def test_a_recorded_completion_shows_done_and_its_line_is_carried(self):
        page = opp(close_base="https://edge.example.test", page_id="0" * 32, done=((LEAD_KEY, DAY),))
        self.assertIn(template.done_line(LEAD_KEY, DAY), shown(page))
        self.assertTrue(any(t.startswith("✅ Done Oct 24") for t in shown(page)), shown(page))
        self.assertFalse([u for u in links(page) if "/complete?" in u])


class MaterialsSent(unittest.TestCase):
    def test_recorded_material_and_jims_own_emails_are_listed_after_the_resume(self):
        form = M.sent_line(M.FORM, "Workday application answers", "https://example.test/apply/1", SET_AT, OP)
        mail = (("2026-10-07T01:30:00+00:00", "Thank you — ExampleCo"),)
        page = opp(hand=(form,), sent_mail=mail, sent_mail_state="read")
        got = shown(page)
        start = got.index("Materials Sent") + 1
        got = got[start : start + next(i for i, t in enumerate(got[start:]) if t.startswith("Forms, portal answers"))]
        self.assertTrue(got[0].startswith("Submitted résumé"))
        self.assertIn("Application form — Workday application answers · recorded Oct 5", got)
        self.assertIn("Email you sent — Thank you — ExampleCo · Oct 6", got)
        self.assertIn("https://example.test/apply/1", links(page))


if __name__ == "__main__":
    unittest.main()
