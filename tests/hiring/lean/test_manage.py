"""Manage on the private Close service: hub, Reopen, hand-set actions, sent material and Mark Complete, signed screens."""

import re
import unittest

from lifeos.hiring import decision as D, models as M
from lifeos.interview import template
from tests.hiring.lean.ledger import COMPANY, GDRIVE, NOW, ROLE, SIBLING, STAGED, TARGET, Screen, fields, fold, forms
from tests.hiring.lean.ledger import ledger, pipeline, read
from tests.lean import Http, example, props, rows

LEAD, DRIVE = "Reply to the recruiter's message, or close this lead.", example("hiring_drive_file")
FILE_URL, FILE = f"https://docs.google.com/document/d/{DRIVE['id']}/edit", f"/files/{DRIVE['id']}"


class Manage(Screen):  # one pursuit: its Ledger row(s), its opportunity page with the writer's fold, and Manage
    def __init__(self, *rows, action="Prepare for Interview 1 on 2026-10-28.", drive=None):
        notion = ledger(*(rows or [(TARGET, {})]))
        root, (self.page,) = pipeline(notion, f"{COMPANY} — {ROLE}")
        fold(notion, self.page, template.action_line(action))
        web = Http({"oauth2": {"access_token": "at"}, **(drive or {})})
        super().__init__(notion, root, web, **({"gdrive": GDRIVE} if drive is not None else {}))

    def hub(self, page=None):
        return self("GET", "/manage", {"o": page or self.page})

    def post(self, form, **values):
        return self("POST", "/manage", form={**form, **values})

    def review(self, act, /, **values):
        return self.post(next(f for f in forms(self.hub()[1]) if f.get("act") == act), **values)

    def hand(self, act, /, **values):
        return self.post(fields(self.review(act, **values)[1]), step="confirm")

    def lines(self, page_id=TARGET):
        return read(self.notion, D.HAND_SET, page_id).splitlines()


class ManageScreen(unittest.TestCase):
    def test_an_interview_pursuit_opens_manage_from_its_row_and_its_page_and_anything_else_is_refused(self):
        m = Manage((STAGED, {"applied": False, "stage": "Interviewing"}))
        self.assertEqual((m("GET", "/manage")[0], m.hub("f" * 32)[0]), (400, 404))
        for status, body in (m.hub(STAGED), m.hub()):
            self.assertEqual((status, f'href="/?o={STAGED}"' in body), (200, True), body)

    def test_a_hired_outcome_needs_its_own_tick(self):
        m, close = Manage(), {"action": D.ACTION, "confirmed": True, "id": TARGET, "company": COMPANY, "role": ROLE}
        D.confirm_rejected(m.notion, {**close, "reason": "Hired", "outcome": "Hired", "op": "test-hired-1"}, True, NOW)
        self.assertIn("If it was recorded as Hired: reopen it anyway", m.hub()[1])

        def reopen(case, tick, status, decision):
            got, body = m.post(fields(m.post(fields(m.hub()[1]), **tick, step="review")[1]), step="confirm")
            hired = "recorded as Hired" in body
            self.assertEqual((got, read(m.notion, D.DECISION), hired), (status, decision, not tick))

        rows(self, [("no tick", {}, 409, "Hired"), ("ticked", {"h": "1"}, 200, None)], reopen)

    def test_a_next_action_and_due_date_are_stored_as_typed_and_an_invalid_one_is_refused(self):
        m = Manage()

        def refused(case, values):
            status, body = m.review("next", **{"nx": "Call Pat", "due": "", **values})
            self.assertEqual((status, "Nothing was changed" in body), (400, True))

        bad = [("no day", {"due": "2026-02-30"}), ("words", {"due": "soon"}), ("dash", {"due": "20261102"})]
        rows(self, bad + [("nothing typed", {"nx": ""}), ("too long", {"nx": "x" * 201})], refused)
        self.assertEqual(m.notion.writes(), [])
        self.assertEqual(m.hand("next", nx="Send the  work sample to Pat", due="2026-11-02")[0], 200)
        got = M.next_of(m.lines())
        self.assertEqual((got["text"], got["due"]), ("Send the work sample to Pat", "2026-11-02"))
        m.hand("next", nx="Wait for the panel")
        self.assertEqual((M.next_of(m.lines())["due"], m.after), (None, []))  # no date invented; shown after the hour

    def test_a_confirm_writes_once_only_while_the_row_still_holds_the_pursuit_and_errors_carry_no_typed_text(self):
        m = Manage()
        review = fields(m.review("hold", v="paused")[1])
        cancel, writes = m.post(review, step="cancel")[1], m.notion.writes()
        first, again = m.post(review, step="confirm")[0], m.post(review, step="confirm")[1]
        got = ("Nothing changed" in cancel, writes, first, "already recorded" in again, len(m.notion.writes()))
        self.assertEqual(got, (True, [], 200, True, 1))
        m = Manage()
        review = fields(m.review("hold", v="paused")[1])
        m.notion.pages[TARGET]["properties"] |= props(**{D.DECISION: ("select", "Rejected")})
        status, body = m.post(review, step="confirm")
        self.assertEqual((status, m.notion.writes(), [f for f in forms(body) if f.get("act")]), (409, [], []))
        self.assertIn("This opportunity was closed after Manage opened", body)  # and nothing to carry over
        m = Manage()
        review, m.notion.fail = fields(m.review("next", nx="Secret plan for Pat")[1]), {"/pages/": "NOTION_HTTP_502"}
        status, body = m.post(review, step="confirm")
        notice = re.search(r'<div class="notice danger">(.*?)</div>', body).group(1)
        self.assertEqual((status, notice), (500, "Status: DEGRADED · DECISION_WRITE_FAILED"))

    def test_an_entry_whose_pursuit_moved_to_another_row_is_kept_and_offered_there(self):
        m = Manage()
        review = fields(m.review("next", nx="Follow up via email", due="2026-11-02")[1])
        m.notion.pages[TARGET]["properties"] |= props(Applied=False)
        ledger((SIBLING, {}), notion=m.notion)
        status, body = m.post(review, step="confirm")
        self.assertEqual((status, m.notion.writes()), (409, []), body)
        link = f'<a href="https://www.notion.so/{SIBLING}" target="_blank" rel="noopener">another Job Ledger row'
        self.assertTrue(f"This opportunity now lives on {link} ↗</a>" in body and f"/manage?o={m.page}" in body)
        moved = next(f for f in forms(body) if f.get("act") == "next")
        want = ("ledger", SIBLING, "Follow up via email", "2026-11-02", "review")
        self.assertEqual(tuple(moved[k] for k in ("k", "o", "nx", "due", "step")), want)
        for patch in ({"k": "notes"}, {"o": TARGET}, {"t": "0" * 64}):  # signed for that row only
            self.assertEqual(m.post(moved, **patch)[0], 403, patch)
        status, body = m.post(moved)
        self.assertEqual((status, m.post(fields(body), step="confirm")[0]), (200, 200), body)
        self.assertEqual(M.next_of(m.lines(SIBLING))["text"], "Follow up via email")

    def test_a_form_needs_what_it_was_a_link_is_optional_but_https_and_a_removal_is_appended(self):
        m, form = Manage(), {"sk": "form", "sx": "Portal answers"}
        bad = [("nothing said", {**form, "sx": ""}), ("not https", {**form, "su": "javascript:alert(1)"})]
        bad += [("not form or file", {"sk": "letter", "sx": "Cover letter"})]
        rows(self, bad, lambda case, values: self.assertEqual(m.review("sent", **values)[0], 400))
        self.assertEqual((m.hand("sent", **form)[0], M.sent_of(m.lines())[0]["url"]), (200, None))
        self.assertEqual((m.hand("unsent")[0], M.sent_of(m.lines())), (200, []))
        self.assertTrue(M.UNSENT_LINE.fullmatch(m.lines()[-1]))

    def test_a_drive_file_must_exist_and_not_be_trashed_and_is_named_from_drive(self):
        def check(case, drive, url, status, text):
            got = Manage(drive=drive).review("sent", sk="file", su=url)
            self.assertEqual((got[0], text in got[1]), (status, True))

        trashed = {FILE: {**DRIVE, "trashed": True}}
        bad = [("not drive", {}, "https://example.test/not-drive", 400, ""), ("not connected", None, FILE_URL, 409, "")]
        rows(self, bad + [("trashed", trashed, FILE_URL, 409, "in the trash")], check)
        m = Manage(drive={FILE: DRIVE})
        self.assertEqual(m.hand("sent", sk="file", su=FILE_URL)[0], 200)
        sent = [(s["kind"], s["text"], s["url"]) for s in M.sent_of(m.lines())]
        reads = len([u for u in m.web.asked if FILE in u])  # at review and at confirm
        self.assertEqual((reads, sent), (2, [(M.FILE, DRIVE["name"], DRIVE["webViewLink"])]))

    def test_no_match_a_long_query_no_credential_or_a_forged_search_shows_nothing_and_writes_nothing(self):
        m = Manage(drive={"files?q=": {"files": []}})
        status, body = m.review("drive", q="nothing")
        self.assertEqual((status, "No Drive file matches" in body), (200, True))
        self.assertEqual((m.review("drive", q="x" * 101)[0], Manage().review("drive", q="plan")[0]), (400, 409))
        m = Manage(drive={"files?q=": {"files": [DRIVE]}})
        for patch in ({"t": "0" * 64}, {"act": "drive", "o": "e" * 32}, {"exp": "1"}):
            self.assertEqual(m.review("drive", q="plan", **patch)[0], 403, patch)
        self.assertEqual(([u for u in m.web.asked if "files?q=" in u], m.notion.writes()), ([], []))

    def test_a_replayed_confirm_is_already_recorded_and_writes_nothing(self):
        m = Manage(action=LEAD)
        form = {**fields(m("GET", "/complete", {"o": m.page, "a": template.action_key(LEAD)})[1]), "step": "confirm"}
        done, again = (m("POST", "/complete", form=form)[1] for _ in range(2))
        got = ("Marked complete" in done, "Already recorded" in again, len(m.notion.writes()))
        self.assertEqual(got, (True, True, 1))
