"""Fit scoring on synthetic profiles: the v2 path, the extra block, an employer's About, the shadow and profile sync."""

import json
import math
import unittest
from datetime import date, timedelta
from unittest import mock

from lifeos.jobs.fit import extract, judge, semantic, stage
from lifeos.jobs.fit import profile_sync as ps
from lifeos.jobs.fit.profile import Profile, ProfileError, load
from lifeos.jobs.fit.score import evaluate
from tests.lean import Notion, Rows, example, rows

TODAY, EX, JUDGE = date(2026, 10, 1), example("fit_examples"), example("fit_judge_cases")
PROFILE, CAP = Profile(EX["profile"]), EX["sync"]["capability"]
LANES = {"Newsletter": ("Remote - US", None, "US Remote"), "Scale-Up": ("London, UK", "Scale-up:POSITIVE", "Scale-Up")}
BLOCK, ENVIRON = {"capabilities": [CAP], "functions": []}, {"FIT_PROFILE_JSON": json.dumps(EX["sync"]["base"])}


class Judge(unittest.TestCase):
    def test_every_representative_case_in_both_lanes_and_an_ambiguous_title(self):
        def check(label, lane, name, title=None, wants=None):
            case_title, company, text, answer, *case_wants = JUDGE["cases"][name]
            static_want, v2_want = wants or case_wants
            text = EX["posting"] if text is None else text and text + JUDGE["pad"]
            title, (place, route, landed) = title or case_title, LANES[lane]
            row = (1, title, company, text, "fp", lane, place, None, TODAY - timedelta(days=1), TODAY, route)
            static = stage.score_rows([row], PROFILE, TODAY)[0]
            sent = judge.request(title, text, {"years": 15}, place)
            said = json.dumps({"score": answer, "rationale": "Aligned on delivery ownership.", "confidence": "medium"})
            got = judge.accept(said if sent else None, static[2], title, sent)
            v2 = stage.score_rows([row], PROFILE, TODAY, fit={1: got.score})[0]  # the accepted Fit decides
            self.assertEqual((static[3].status, v2[3].status, static[4], v2[4]), (static_want, v2_want, landed, landed))
            if sent is None:  # nothing to send: never a percentage, never a model call
                self.assertEqual((got.decision, got.score, v2[3].reason), ("Unscorable", None, "Fit unscorable"))
            self.assertEqual(sent is None, name == "F title only" or wants is not None)

        table = [(f"{lane}: {name}", lane, name) for lane in LANES for name in JUDGE["cases"]]
        amb = ("ambiguous", "Newsletter", "B paraphrased delivery lead", "Remote - Chicago", ("EXCLUDE", "REVIEW"))
        rows(self, table + [amb], check)

    def test_only_a_safe_and_substantive_request_is_sent(self):
        def check(case, sent, summary=150, required=150, title="Delivery Lead", clause="", head="Requirements"):
            text = f"{'s' * summary}\n{head}\n{'r' * required}\n{clause}"
            got = judge.request(title, text, {}, "Chicago, IL")
            want = {"title": title, "description": f"{'s' * summary}\n{'r' * required}", "profile": {}}
            self.assertEqual(got, want if sent else None)

        table = [
            ("300 characters, half of them role evidence", True),
            ("299", False, 149),
            ("less than half", False, 151, 149),
        ]
        table += [("no heading", False, 150, 150, "Delivery Lead", "", "Reqs"), ("no title", False, 150, 150, "")]
        for clause in ("Pay is a salary of note", "Travel to Chicago often", "Email us at the desk"):
            table += [(f"left out: {clause}", True, 150, 150, "Delivery Lead", clause)]
        table += [(f"title {t}", False, 150, 150, t) for t in ("Remote", "Lead, call me", "Lead London")]
        rows(self, table, check)  # fmt: skip

    def test_an_answer_off_the_contract_is_unusable_and_the_caps_and_the_bar_are_ours(self):
        def check(case, over, want, title="Delivery Lead", capped=False, gate=None):
            said = {"score": 80, "rationale": "ok", "confidence": "low", **over}
            base = evaluate(title, "", "", Profile({**EX["profile"], "hard_family": ["ox"] if capped else []}), TODAY)
            base.exclusion = gate
            got = judge.accept(said, base, title, {})
            self.assertEqual(got and (got.score, got.decision), want)

        table = [("an extra key", {"note": "x"}, None), ("a score in words", {"score": "80"}, None)]
        table += [
            (f"score {n}", {"score": n}, want)
            for n, want in (
                (-1, None),
                (0, (0, "No-Go")),
                (71, (71, "No-Go")),
                (72, (72, "Go")),
                (100, (100, "Go")),
                (101, None),
            )
        ]
        table += [("no text", {"rationale": 5}, None), ("another confidence", {"confidence": "sure"}, None)]
        table += [
            ("analyst", {}, (55, "No-Go"), "Data Analyst"),
            ("associate director", {}, (80, "Go"), "Associate Director"),
        ]
        table += [
            ("hard family", {}, (40, "No-Go"), "Ox Lead", True),
            ("gated", {}, (80, "No-Go"), "Lead", False, "acme"),
        ]
        rows(self, table, check)  # fmt: skip


class Profiles(unittest.TestCase):
    def test_each_posting_gets_the_score_the_reason_and_the_requirements_of_the_fit_model(self):
        def check(case, post, want):
            text = ("\n".join(post["lines"]) + "\nAbout us\n").ljust(post.get("len", 400), "x")
            profile = Profile({**EX["profile"], **post.get("profile", {})})
            r = evaluate(post.get("title", "Program Manager"), post.get("company", "Acme"), text, profile, TODAY)
            items = ["|".join(map(str, item)) for item in r.items]
            got = [r.score, r.decision, r.confidence, r.capped, r.exclusion, r.why, r.line, r.soft, items]
            self.assertEqual(got, want)

        rows(self, EX["postings"], check)

    def test_an_invalid_extra_block_is_an_error_not_silently_ignored(self):
        def check(label, extra):
            self.assertRaises(ProfileError, load, {**ENVIRON, "FIT_PROFILE_EXTRA_JSON": extra})

        bogus = '{"capabilities": [{"id": "x", "class": "bogus", "terms": ["x"]}]}'
        table = [("not json", "{not json"), ("unknown class", bogus), ("not an object", "[]")]
        for name, row in (("capabilities", {"class": "direct"}), ("functions", {"class": "direct"}), ("exclusions", {"id": "x"}),
                          ("functions", {"class": "bogus", "terms": ["x"]})):  # fmt: skip
            table.append((f"{name} {row}", json.dumps({name: [row]})))
        rows(self, table, check)
        for years in (0, 5, 7):  # the longer of the two counts
            got = load({**ENVIRON, "FIT_PROFILE_EXTRA_JSON": json.dumps({"years": years, "scope": {}})}).years
            self.assertEqual(got, max(5, years))

    def test_the_employers_products_are_not_platform_evidence(self):
        about, role, filler = EX["employer_about"].values()
        self.assertEqual(extract.platform_hits(extract.parse(role + about + filler)), [])
        bare = evaluate("Technical Program Manager", "Acme", role + filler, PROFILE, TODAY)
        scored = evaluate("Technical Program Manager", "Acme", role + about + filler, PROFILE, TODAY)
        kept = scored.line.split("Strengths:")[1].split("|")[0]
        self.assertEqual((scored.score, "ERP integrations" in kept, "payments" in kept), (bare.score, False, False))

    def test_the_semantic_shadow_ranks_but_never_changes_the_real_score(self):
        profile, line = Profile(EX["semantic"]["profile"]), EX["semantic"]["line"]
        text = "Requirements\n• " + line + "\n• Experience with stakeholder reporting\n" + "padding words here " * 40
        base = evaluate("Program Manager", "B", text, profile, TODAY)

        def check(label, cos, changes, sims):
            near = {line: [cos, math.sqrt(1 - cos * cos), 0.0], "risk management": [1, 0, 0], "risk mgmt": [1, 0, 0]}
            matcher = semantic.Matcher(profile, lambda texts: [near.get(t, [0, 0, 1.0]) for t in texts])
            s = evaluate("Program Manager", "B", text, profile, TODAY, matcher)
            self.assertEqual((s.score, s.line, s.shadow_changes, s.shadow_sims), (base.score, base.line, changes, sims))
            self.assertTrue(s.shadow_score > base.score if changes else s.shadow_score == s.score and not s.shadow_flip)

        rows(self, [("a match", 0.85, 1, [0.85]), ("no match", 0.5, 0, [])], check)
        self.enterContext(mock.patch.multiple(semantic, HIGH=0.75, LOW=0.5))  # exact in binary, so an edge is an edge

        def band(cos, cls):  # a term of three letters is no phrase to match
            rows_ = [{"class": "direct", "terms": ["abc"], "label": "abcd"}]
            matcher = semantic.Matcher(
                mock.Mock(capabilities=rows_, functions=[]),
                lambda texts: [[cos] if t == "line" else [1.0] for t in texts],
            )
            self.assertEqual((matcher.phrases, matcher.best_many(["line"])[0][2]), (["abcd"], cls))

        rows(self, [(0.75, "direct"), (0.7, "adjacent"), (0.5, "adjacent"), (0.4, "unsupported")], band)  # fmt: skip
        empty = semantic.Matcher(mock.Mock(capabilities=[], functions=[]), None)
        self.assertEqual(empty.best_many(["line"]), [(None, 0.0, "unsupported")])


def vault(row, broken=False):
    """The sync's one stored row (content hash, block); `broken` drops writes silently."""
    v = mock.Mock(row=row, read=lambda: v.row)
    v.write.side_effect = lambda b: broken or setattr(v, "row", (ps.content_hash(b), json.loads(json.dumps(b))))
    return v


class ProfileSync(unittest.TestCase):
    def test_only_the_approved_block_is_stored_and_anything_else_is_a_fixed_code(self):
        def check(label, block, approved, stored, code, writes, broken=False, language="json", more=False, env=True):
            notion, store = Notion(), vault(stored, broken)
            page = notion.page()
            notion.block(page, "code", text=block if isinstance(block, str) else json.dumps(block), language=language)
            notion.block(page, "paragraph", text=f"APPROVED HASH: {approved}")
            if more:  # more blocks than one read returns
                notion.call = lambda *a, call=notion.call, **k: {**call(*a, **k), "has_more": True}
            out = ps.run(10, True, environ={"NOTION_FIT_SYNC_PAGE_ID": page} if env else {}, notion=notion, vault=store)
            want = (ps.content_hash(BLOCK), BLOCK) if code == "SYNC_WRITTEN" else stored
            self.assertEqual((out["code"], store.write.call_count, store.row), (code, writes, want))

        many = lambda n: [{**CAP, "id": f"nsync_{i}"} for i in range(n)]  # noqa: E731
        sized = lambda n: json.dumps(BLOCK) + " " * (n - len(json.dumps(BLOCK)))  # noqa: E731
        ok, keep, other = ps.content_hash(ps.parse(json.dumps(BLOCK))), ("keep", {"capabilities": []}), "0" * 16
        table = [
            ("approved", BLOCK, ok, keep, "SYNC_WRITTEN", 1),
            ("unchanged", BLOCK, ok, (ok, BLOCK), "SYNC_UNCHANGED", 0),
            ("read back wrong", BLOCK, ok, keep, "SYNC_READBACK_MISMATCH", 1, True),
            ("not json", "not json", other, keep, "SYNC_BLOCK_NOT_JSON", 0),
            ("adds exclusions", {"capabilities": [CAP], "exclusions": []}, other, keep, "SYNC_BLOCK_KEYS", 0),
            ("claims another id", {"capabilities": [{**CAP, "id": "other"}]}, other, keep, "SYNC_CAPABILITY_ID", 0),
            ("invalid", {"capabilities": [{**CAP, "class": "nope", "committed": False}]}, other, keep, "SYNC_BLOCK_INVALID", 0),
            ("empty", {"capabilities": []}, other, keep, "SYNC_BLOCK_SIZE", 0),
            ("too large", {"capabilities": [{**CAP, "terms": ["x" * 30000]}]}, other, keep, "SYNC_BLOCK_TOO_LARGE", 0),
            ("at the size limit", sized(24000), ps.content_hash(ps.parse(sized(24000))), keep, "SYNC_READBACK_MISMATCH", 1, True),
            ("a byte over", sized(24001), other, keep, "SYNC_BLOCK_TOO_LARGE", 0),
            ("80 entries", {"capabilities": many(80)}, other, keep, "SYNC_NOT_APPROVED", 0),
            ("81 entries", {"capabilities": many(81)}, other, keep, "SYNC_BLOCK_SIZE", 0),
            ("an entry that is a word", {"functions": ["x"]}, other, keep, "SYNC_BLOCK_SIZE", 0),
            ("page too large", BLOCK, ok, keep, "SYNC_PAGE_TOO_LARGE", 0, False, "json", True),
            ("no json block", BLOCK, ok, keep, "SYNC_NO_BLOCK", 0, False, "plain text"),
            ("no page", BLOCK, ok, keep, "SYNC_PAGE_UNCONFIGURED", 0, False, "json", False, False),
        ]  # fmt: skip
        rows(self, table, check)

    def test_the_loader_adds_the_stored_block_and_an_unreadable_store_makes_the_profile_unavailable(self):
        block = ps.parse(json.dumps(BLOCK))
        merged = load(ENVIRON, ps.stored_block(ENVIRON, vault((ps.content_hash(block), block))))
        self.assertEqual([c["id"] for c in merged.capabilities], ["kept", "nsync_example"])
        self.assertNotEqual(merged.hash, load(ENVIRON).hash)  # a changed profile hash re-scores every job
        with mock.patch.object(ps.store, "connect", lambda: Rows(fail="v7_fit_profile_sync")):
            self.assertRaises(ProfileError, ps.stored_block, {"LIFEOS_ACQ_DB_NAME": "x"})
