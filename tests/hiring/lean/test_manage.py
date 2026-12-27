"""Manage on the private Close service: the hub, Reopen, hand-set next actions, sent material and Mark Complete, all
through signed review and confirm screens against one Notion holding the Job Ledger and the Hiring Pipeline pages.
"""

import re
import unittest
from unittest import mock

from lifeos.hiring import decision as D, models as M
from lifeos.interview import template
from lifeos.platform import gdrive
from tests.hiring.lean.ledger import (
    COMPANY,
    GDRIVE,
    NOW,
    ROLE,
    SIBLING,
    STAGED,
    TARGET,
    Ledger,
    Screen,
    fields,
    fold,
    forms,
    pipeline,
)
from tests.lean import Http, example, props, rows

LEAD = "Reply to the recruiter's message, or close this lead."
DERIVED = "Prepare for Interview 1 on 2026-10-28."
DRIVE = example("hiring_drive_file")
FILE_URL = f"https://docs.google.com/document/d/{DRIVE['id']}/edit"


class World:
    """One pursuit: its Ledger row(s), its opportunity page (with the Interview writer's fold) and the screens."""

    def __init__(self, *ledger_rows, action=DERIVED, drive=None, hand_set=True):
        self.notion = Ledger(hand_set=hand_set)
        for page_id, over in ledger_rows:
            self.notion.row(page_id, **over)
        self.root, (self.page,) = pipeline(self.notion, f"{COMPANY} — {ROLE}")
        fold(self.notion, self.page, template.action_line(action))
        self.drive = Http({"oauth2": {"access_token": "at"}, **(drive or {})})
        self.screen = Screen(self.notion, self.root, **({"gdrive": GDRIVE} if drive is not None else {}))

    def __call__(self, method, path, query=None, form=None, **kw):
        real = gdrive.Drive
        with mock.patch.object(gdrive, "Drive", lambda raw: real(raw, self.drive.urlopen)):
            return self.screen(method, path, query, form, **kw)

    def hub(self, page=None):
        return self("GET", "/manage", {"o": D._page_id(page or self.page)})

    def review(self, act, **values):
        form = next(f for f in forms(self.hub()[1]) if f.get("act") == act)
        return self("POST", "/manage", form={**form, **values})

    def hand(self, act, step="confirm", **values):
        status, body = self.review(act, **values)
        assert status == 200, body
        return self("POST", "/manage", form={**fields(body), "step": step})

    def lines(self, page_id=TARGET):
        return self.notion.text(page_id).splitlines()


def pursuit(**kw):
    return World((TARGET, {}), **kw)


class Hub(unittest.TestCase):
    def test_no_link_or_a_page_outside_the_pipeline_is_refused(self):
        w = World()
        self.assertEqual(w("GET", "/manage")[0], 400)
        self.assertEqual(w.hub("f" * 32)[0], 404)

    def test_an_interview_pursuit_row_opens_manage_from_its_own_row_and_from_its_page(self):
        w = World((STAGED, {"applied": False, "stage": "Interviewing"}))
        for page in (STAGED, w.page):
            status, body = w.hub(page)
            self.assertEqual(status, 200, body)
            self.assertIn(f'href="/?o={STAGED}"', body)


class Reopen(unittest.TestCase):
    def test_a_hired_outcome_needs_its_own_tick(self):
        w = pursuit()
        request = {"action": D.ACTION, "confirmed": True, "id": TARGET, "company": COMPANY, "role": ROLE}
        D.confirm_rejected(
            w.notion, {**request, "reason": "Hired", "outcome": "Hired", "op": "test-hired-1"}, True, NOW
        )
        self.assertIn("If it was recorded as Hired: reopen it anyway", w.hub()[1])

        def reopen(**extra):
            review = w("POST", "/manage", form={**fields(w.hub()[1]), **extra, "step": "review"})[1]
            return w("POST", "/manage", form={**fields(review), "step": "confirm"})

        status, body = reopen()
        self.assertEqual((status, w.notion.decision()), (409, "Hired"))
        self.assertIn("recorded as Hired", body)
        status, body = reopen(h="1")
        self.assertEqual((status, w.notion.decision()), (200, None), body)


class HandSet(unittest.TestCase):
    def test_a_next_action_and_due_date_are_stored_as_typed_and_an_invalid_one_is_refused(self):
        w = pursuit()

        def refused(case, values):
            status, body = w.review("next", **values)
            self.assertEqual(status, 400)
            self.assertIn("Nothing was changed", body)

        rows(
            self,
            [
                ("no such day", {"nx": "Call Pat", "due": "2026-02-30"}),
                ("words", {"nx": "Call Pat", "due": "tomorrow"}),
                ("no dashes", {"nx": "Call Pat", "due": "20261102"}),
                ("nothing typed", {"nx": "", "due": ""}),
                ("too long", {"nx": "x" * 201}),
            ],
            refused,
        )
        self.assertEqual(w.notion.writes(), [])
        self.assertEqual(w.hand("next", nx="Send the  work sample to Pat", due="2026-11-02")[0], 200)
        got = M.next_of(w.lines())
        self.assertEqual((got["text"], got["due"]), ("Send the work sample to Pat", "2026-11-02"))
        w.hand("next", nx="Wait for the panel")
        self.assertIsNone(M.next_of(w.lines())["due"])  # no date typed: none is invented
        self.assertEqual(w.screen.after, [])  # the page shows it after the hourly run

    def test_cancel_writes_nothing_and_a_replayed_confirm_is_already_recorded(self):
        w = pursuit()
        review = fields(w.review("hold", v="paused")[1])
        self.assertIn("Nothing changed", w("POST", "/manage", form={**review, "step": "cancel"})[1])
        self.assertEqual(w.notion.writes(), [])
        self.assertEqual(w("POST", "/manage", form={**review, "step": "confirm"})[0], 200)
        self.assertIn("already recorded", w("POST", "/manage", form={**review, "step": "confirm"})[1])
        self.assertEqual(len(w.notion.writes()), 1)

    def test_a_pursuit_closed_after_manage_opened_is_a_409_with_nothing_written(self):
        w = pursuit()
        review = fields(w.review("hold", v="paused")[1])
        w.notion.pages[TARGET]["properties"] |= props(**{D.DECISION: ("select", "Rejected")})
        status, body = w("POST", "/manage", form={**review, "step": "confirm"})
        self.assertEqual(status, 409)
        self.assertIn("This opportunity was closed after Manage opened", body)
        self.assertFalse([f for f in forms(body) if f.get("act")])  # nothing to carry over
        self.assertEqual(w.notion.writes(), [])

    def test_an_entry_whose_pursuit_moved_to_another_row_is_kept_and_offered_there(self):
        w = pursuit()
        review = fields(w.review("next", nx="Follow up via email", due="2026-11-02")[1])
        w.notion.pages[TARGET]["properties"]["Applied"] = {"type": "checkbox", "checkbox": False}
        w.notion.row(SIBLING)
        status, body = w("POST", "/manage", form={**review, "step": "confirm"})
        self.assertEqual(status, 409, body)
        self.assertIn(
            f'This opportunity now lives on <a href="https://www.notion.so/{SIBLING}" target="_blank" '
            'rel="noopener">another Job Ledger row ↗</a>',
            body,
        )
        self.assertIn("/manage?o=" + D._page_id(w.page), body)  # Manage again, from the opportunity page
        self.assertEqual(w.notion.writes(), [])
        moved = next(f for f in forms(body) if f.get("act") == "next")
        self.assertEqual(
            (moved["k"], moved["o"], moved["nx"], moved["due"], moved["step"]),
            ("ledger", SIBLING, "Follow up via email", "2026-11-02", "review"),
        )
        for patch in ({"k": "notes"}, {"o": TARGET}, {"t": "0" * 64}):  # signed for that row only
            self.assertEqual(w("POST", "/manage", form={**moved, **patch})[0], 403, patch)
        status, body = w("POST", "/manage", form=moved)
        self.assertEqual(status, 200, body)
        self.assertEqual(w("POST", "/manage", form={**fields(body), "step": "confirm"})[0], 200)
        self.assertEqual(M.next_of(w.lines(SIBLING))["text"], "Follow up via email")

    def test_errors_and_logs_carry_no_text_jim_typed(self):
        w = pursuit()
        review = fields(w.review("next", nx="Secret plan for Pat")[1])
        w.notion.fail = {"/pages/": "NOTION_HTTP_502"}
        status, body = w("POST", "/manage", form={**review, "step": "confirm"})
        self.assertEqual(status, 500)
        detail = re.search(r'<div class="notice danger">(.*?)</div>', body).group(1)
        self.assertEqual(detail, "Status: DEGRADED · DECISION_WRITE_FAILED")


class SentMaterial(unittest.TestCase):
    def test_a_form_needs_what_it_was_and_a_link_is_optional_but_must_be_https(self):
        w = pursuit()
        rows(
            self,
            [
                ("nothing said", {"sk": "form", "sx": ""}),
                ("not https", {"sk": "form", "sx": "Portal answers", "su": "javascript:alert(1)"}),
                ("not form or file", {"sk": "letter", "sx": "Cover letter"}),
            ],
            lambda case, values: self.assertEqual(w.review("sent", **values)[0], 400),
        )
        self.assertEqual(w.hand("sent", sk="form", sx="Portal answers")[0], 200)
        self.assertIsNone(M.sent_of(w.lines())[0]["url"])

    def test_a_drive_file_must_exist_and_not_be_trashed_and_is_named_from_drive(self):
        file_route = f"/files/{DRIVE['id']}"
        self.assertEqual(pursuit(drive={}).review("sent", sk="file", su="https://example.test/not-drive")[0], 400)
        self.assertEqual(pursuit().review("sent", sk="file", su=FILE_URL)[0], 409)  # Drive not connected
        status, body = pursuit(drive={file_route: {**DRIVE, "trashed": True}}).review("sent", sk="file", su=FILE_URL)
        self.assertEqual(status, 409)
        self.assertIn("in the trash", body)
        w = pursuit(drive={file_route: DRIVE})
        self.assertEqual(w.hand("sent", sk="file", su=FILE_URL)[0], 200)
        self.assertEqual(len([u for u in w.drive.asked if file_route in u]), 2)  # read at review and at confirm
        self.assertEqual(
            [(s["kind"], s["text"], s["url"]) for s in M.sent_of(w.lines())],
            [(M.FILE, DRIVE["name"], DRIVE["webViewLink"])],
        )

    def test_the_removal_is_appended_after_the_items_line(self):
        w = pursuit()
        self.assertEqual(w.hand("sent", sk="form", sx="Test")[0], 200)
        remove = next(f for f in forms(w.hub()[1]) if f.get("act") == "unsent")
        review = w("POST", "/manage", form=remove)[1]
        self.assertEqual(w("POST", "/manage", form={**fields(review), "step": "confirm"})[0], 200)
        self.assertEqual(M.sent_of(w.lines()), [])
        self.assertTrue(M.UNSENT_LINE.fullmatch(w.lines()[-1]))

    def test_no_match_a_long_query_no_credential_or_a_forged_search_shows_nothing_and_writes_nothing(self):
        def search(w, q, **patch):
            form = next(f for f in forms(w.hub()[1]) if f.get("act") == "drive")
            return w("POST", "/manage", form={**form, "q": q, **patch})

        w = pursuit(drive={"files?q=": {"files": []}})
        status, body = search(w, "nothing")
        self.assertEqual(status, 200)
        self.assertIn("No Drive file matches", body)
        self.assertEqual(search(w, "x" * 101)[0], 400)
        self.assertEqual(search(pursuit(), "plan")[0], 409)  # no Drive credential
        w = pursuit(drive={"files?q=": {"files": [DRIVE]}})
        for patch in ({"t": "0" * 64}, {"act": "drive", "o": "e" * 32}, {"exp": "1"}):
            self.assertEqual(search(w, "plan", **patch)[0], 403, patch)
        self.assertEqual([u for u in w.drive.asked if "files?q=" in u], [])
        self.assertEqual(w.notion.writes(), [])


class MarkComplete(unittest.TestCase):
    def test_a_replayed_confirm_is_already_recorded_and_writes_nothing(self):
        w = World(action=LEAD)
        opened = w("GET", "/complete", {"o": w.page, "a": template.action_key(LEAD)})[1]
        form = {**fields(opened), "step": "confirm"}
        self.assertIn("Marked complete", w("POST", "/complete", form=form)[1])
        self.assertIn("Already recorded", w("POST", "/complete", form=form)[1])
        self.assertEqual(len(w.notion.writes()), 1)


if __name__ == "__main__":
    unittest.main()
