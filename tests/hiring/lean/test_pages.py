"""The opportunity page the Interview writer draws: Jim's own next action and hold, a completion, the material sent."""

import re
import unittest
from dataclasses import replace

from lifeos.hiring import close_screen, models as M
from lifeos.interview import template, view
from tests.lean import make

SET_AT, OP, DAY, PID, BASE = "2026-10-05T19:00:00-05:00", "0123456789abcdef", "2026-10-24", "0" * 32, "https://e.test"
NEXT, ME = M.next_line("Send the work sample to Pat", "2026-11-02", SET_AT, OP), "SET BY JIM · your next action"
LEAD_KEY = template.action_key("Reply to the recruiter's message, or close this lead.")


def opp(**over):
    return view.Opportunity(**make("hiring_interview_opportunity", **over))


def drawn(page):  # the page's lines (one per block, children after their parent) and its link targets
    blocks = template.opportunity_page(page, DAY)

    def texts(blocks):
        parts = [(b[b["type"]].get("rich_text", []), b[b["type"]].get("children", [])) for b in blocks]
        return [t for rich, kids in parts for t in ["".join(r["text"]["content"] for r in rich), *texts(kids)]]

    return texts(blocks), re.findall(r"'url': '([^']+)'", str(blocks))


def starts(lines, prefix):
    return [t for t in lines if t.startswith(prefix)]


class OpportunityPage(unittest.TestCase):
    def test_jims_action_replaces_the_derived_one_with_its_own_label_and_complete_link(self):
        got, urls = drawn(page := opp(close_base=BASE, page_id=PID, hand=(NEXT,)))
        key = f"v7-action:1;key={OP};text=Send the work sample to Pat"  # completable by its own key
        self.assertTrue({ME, "Send the work sample to Pat", NEXT, key} <= set(got))  # NEXT: carried as written
        self.assertNotIn("PRIMARY ACTION · derived from the linked recruiter message", got)
        self.assertEqual((starts(got, "New since you set this"), f"{BASE}/complete?o={PID}&a={OP}" in urls), ([], True))
        self.assertTrue(starts(got, "Due: 2026-11-02 · Owner: Jim · set on the Manage screen"))
        degraded, _ = drawn(replace(page, request_url=None, stable_job_key="exampleco-stpm"))
        self.assertEqual((starts(degraded, "DEGRADED · NO VERIFIED ACTION"), ME in degraded), ([], True))

    def test_the_stage_line_shows_the_hold_and_why_new_evidence_cleared_it(self):
        held = opp(hand=(M.hold_line(M.WAITING, SET_AT, "f" * 16),))
        newer = view.Round("round-2", 2, "2026-11-04", None, "accepted", created="2026-10-07T15:00:00.000Z")
        active = replace(held, hand=held.hand + (M.hold_line(M.ACTIVE, "2026-10-06T09:00:00-05:00", "e" * 16),))
        waiting = "Current opportunity status: Waiting on employer"
        for page, line in (
            (held, f"{waiting} · set by Jim Oct 5 · off the to-do list until new evidence arrives"),
            (replace(held, rounds=(newer,)), f"{waiting} cleared by new evidence (Interview 2 page added Oct 7)"),
            (active, "Current opportunity status: Not verified (outcome sources not connected)"),
        ):
            self.assertIn(line, starts(drawn(page)[0], "Stage: ")[0])
        self.assertIsNone(view.hold(active))

    def test_a_recorded_completion_shows_done_and_its_line_is_carried(self):
        got, urls = drawn(opp(close_base=BASE, page_id=PID, done=((LEAD_KEY, DAY),)))
        self.assertIn(template.done_line(LEAD_KEY, DAY), got)
        self.assertEqual((bool(starts(got, "✅ Done Oct 24")), [u for u in urls if "/complete?" in u]), (True, []))

    def test_recorded_material_and_jims_own_emails_are_listed_after_the_resume(self):
        form = M.sent_line(M.FORM, "Workday application answers", "https://example.test/apply/1", SET_AT, OP)
        mail = (("2026-10-07T01:30:00+00:00", "Thank you — ExampleCo"),)
        got, urls = drawn(opp(hand=(form,), sent_mail=mail, sent_mail_state="read"))
        got = got[got.index("Materials Sent") + 1 : got.index(starts(got, "Forms, portal answers")[0])]
        self.assertTrue(got[0].startswith("Submitted résumé") and "https://example.test/apply/1" in urls)
        self.assertIn("Application form — Workday application answers · recorded Oct 5", got)
        self.assertIn("Email you sent — Thank you — ExampleCo · Oct 6", got)

    def test_the_close_form_keeps_the_picked_reason_and_the_review_says_when_no_note_was_given(self):
        job, reason = {"company": "Acme", "role": "PM"}, M.OUTCOMES[0]
        form = close_screen.form(job, {}, picked=reason).decode()
        self.assertEqual(re.findall('value="([^"]+)" required checked', form), [reason])
        for note, shown in (("", "None supplied"), ("They called", "They called")):
            self.assertIn(f"<dt>Note</dt><dd>{shown}</dd>", close_screen.review(job, {}, reason, note).decode())
