"""Fit scoring on synthetic profiles: the extra profile block, an employer's About block, the semantic shadow and the
v2 path (the real request builder, a canned model answer, the acceptance envelope and the stage's lane decision).
"""

import json
import math
import unittest
from datetime import date, timedelta

from lifeos.jobs.fit import extract, judge, semantic, stage
from lifeos.jobs.fit.profile import Profile, ProfileError, load
from lifeos.jobs.fit.score import evaluate
from tests.lean import example, rows

TODAY = date(2026, 10, 1)
PROFILE = Profile(example("fit_examples", "profile"))
CASES = example("fit_judge_cases")
# lane -> (location, route evidence, the lane the job lands in)
LANES = {"Newsletter": ("Remote - US", None, "US Remote"), "Scale-Up": ("London, UK", "Scale-up:POSITIVE", "Scale-Up")}


def judged(name, lane, title=None):
    """-> (static score_rows tuple, v2 score_rows tuple, the Judgment, what the model was sent or None)."""
    case, (place, route, _) = CASES[name], LANES[lane]
    title = title or case["title"]
    row = (1, title, case["company"], case["text"], "fp", lane, place, None, TODAY - timedelta(days=1), TODAY, route)
    static = stage.score_rows([row], PROFILE, TODAY)[0]
    sent = judge.request(title, case["text"], {"years": 15}, place)
    model = json.dumps({"score": case["answer"], "rationale": "Aligned on delivery ownership.", "confidence": "medium"})
    judgment = judge.accept(model if sent is not None else None, static[2], title, sent)
    return static, stage.score_rows([row], PROFILE, TODAY, fit={1: judgment.score})[0], judgment, sent


class JudgeEndToEnd(unittest.TestCase):
    def test_every_representative_case_in_the_newsletter_and_scale_up_lanes(self):
        def check(label, lane, name):
            static, v2, judgment, sent = judged(name, lane)
            self.assertEqual(static[3].status, CASES[name]["static"])  # the unmodified static path is unchanged
            self.assertEqual(v2[3].status, CASES[name]["v2"])
            self.assertEqual((static[4], v2[4]), (LANES[lane][2],) * 2)  # the lane the job lands in does not move
            self.assertEqual(sent is None, name == "F title only")  # the model is asked once, never for a bare title

        rows(self, [(f"{lane}: {name}", lane, name) for lane in LANES for name in CASES], check)

    def test_an_ambiguous_title_sends_nothing_and_the_posting_is_unscorable(self):
        static, v2, judgment, sent = judged("B paraphrased delivery lead", "Newsletter", title="Remote - Chicago")
        self.assertEqual((sent, judgment.decision, judgment.score), (None, "Unscorable", None))
        self.assertEqual(v2[3].reason, "Fit unscorable")


class Profiles(unittest.TestCase):
    def test_an_invalid_extra_block_is_an_error_not_silently_ignored(self):
        base = json.dumps(example("fit_examples", "sync")["base"])

        def check(label, extra):
            with self.assertRaises(ProfileError):
                load({"FIT_PROFILE_JSON": base, "FIT_PROFILE_EXTRA_JSON": extra})

        bogus = '{"capabilities": [{"id": "x", "class": "bogus", "terms": ["x"]}]}'
        rows(self, [("not json", "{not json"), ("unknown class", bogus)], check)

    def test_the_employers_products_are_not_platform_evidence(self):
        about = example("fit_examples", "employer_about")
        with_about = about["role"] + about["about"] + about["filler"]
        self.assertEqual(extract.platform_hits(extract.parse(with_about)), [])
        bare = evaluate("Technical Program Manager", "Acme", about["role"] + about["filler"], PROFILE, TODAY)
        scored = evaluate("Technical Program Manager", "Acme", with_about, PROFILE, TODAY)
        self.assertEqual(scored.score, bare.score)
        strengths = scored.line.split("Strengths:")[1].split("|")[0]
        for product in ("ERP integrations", "payments"):
            self.assertNotIn(product, strengths)


class SemanticShadow(unittest.TestCase):
    def test_the_shadow_ranks_but_never_changes_the_real_score(self):
        example_ = example("fit_examples", "semantic")
        profile, line = Profile(example_["profile"]), example_["line"]
        text = "Requirements\n• " + line + "\n• Experience with stakeholder reporting\n" + "padding words here " * 40

        def embed_at(cos):
            """The profile's phrases on the first axis, the posting's line at `cos` to them, anything else apart."""
            vectors = {line: [cos, math.sqrt(1 - cos * cos), 0.0], "risk management": [1.0, 0.0, 0.0]}
            return lambda texts: [
                vectors.get(t, [1.0, 0.0, 0.0] if t == "risk mgmt" else [0.0, 0.0, 1.0]) for t in texts
            ]

        base = evaluate("Program Manager", "B", text, profile, TODAY)

        def check(label, cos, changes, sims):
            shadow = evaluate("Program Manager", "B", text, profile, TODAY, semantic.Matcher(profile, embed_at(cos)))
            self.assertEqual((shadow.score, shadow.line), (base.score, base.line))
            self.assertEqual((shadow.shadow_changes, shadow.shadow_sims), (changes, sims))
            if changes:
                self.assertGreater(shadow.shadow_score, base.score)
            else:
                self.assertEqual((shadow.shadow_score, shadow.shadow_flip), (shadow.score, False))

        rows(self, [("a match", 0.85, 1, [0.85]), ("no match", 0.5, 0, [])], check)
