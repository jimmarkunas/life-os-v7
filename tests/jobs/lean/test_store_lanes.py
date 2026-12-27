"""The lane policies: Skilled Worker's gates, a hard exclusion beating the keep list, a contradicted remote place;
and a tick whose early step waits for a step that never comes is still joined at the end."""

import contextlib
import io
import unittest
from datetime import date, timedelta

from lifeos.jobs import lanes, tick
from lifeos.jobs.lanes import ADMIT, EXCLUDE, NEGATIVE, POLICIES, POSITIVE, REVIEW, UNRESOLVED, Facts, qualify
from lifeos.jobs.tick import Step
from tests.lean import no_sleep, rows

TODAY = date(2026, 10, 1)
SW = {"Skilled Worker": POSITIVE}


def uk(**over):
    base = {
        "fit": 80,
        "market": "UK",
        "work_mode": "onsite",
        "posted": TODAY - timedelta(days=2),
        "route": {"Scale-up": POSITIVE},
        "geography": POSITIVE,
    }
    return Facts(**{**base, **over})


class Lanes(unittest.TestCase):
    def test_the_skilled_worker_policy(self):
        self.assertTrue(POLICIES["Skilled Worker"].enabled)
        cases = (
            ("a sponsor in the UK", {"route": SW}, ADMIT),
            ("pay below the floor", {"route": SW, "pay_min": 50_000, "pay_currency": "£"}, EXCLUDE),
            ("sponsor unresolved", {"route": {}}, REVIEW),
            ("no posting date", {"route": SW, "posted": None}, REVIEW),
            ("market unknown: never assumed UK", {"route": SW, "market": None}, REVIEW),
            ("UK-remote or unplaced", {"route": SW, "geography": UNRESOLVED}, REVIEW),
            ("outside the UK", {"route": SW, "geography": NEGATIVE}, EXCLUDE),
            ("employer not on the register", {"route": {"Skilled Worker": NEGATIVE}}, EXCLUDE),
            ("20 days old: 14 is the limit", {"route": SW, "posted": TODAY - timedelta(days=20)}, EXCLUDE),
        )
        rows(
            self,
            cases,
            lambda name, over, status: self.assertEqual(
                qualify(POLICIES["Skilled Worker"], uk(**over), TODAY).status, status
            ),
        )

    def test_a_hard_exclusion_still_wins_over_the_keep_list(self):
        today = date(2026, 10, 4)
        facts = lanes.facts_for(
            80,
            "Product Designer (Platform)",
            "London · office · United Kingdom",
            "x",
            None,
            None,
            today,
            route="Scale-up:POSITIVE",
            first_party=True,
            kept=True,
        )
        self.assertEqual(lanes.decide("Scale-Up", facts, today, exclusion="clinical")[0].status, EXCLUDE)

    def test_a_contradicted_remote_place_is_excluded_by_the_lane_with_the_employers_words(self):
        mode, words = lanes.work_mode_evidence(
            "Remote - US", "Technical Program Manager", "You must work onsite at our Chicago office."
        )
        facts = Facts(fit=80, market="US", work_mode=mode, work_evidence=words, posted=TODAY - timedelta(days=1))
        decision = qualify(POLICIES["US Remote"], facts, TODAY)
        self.assertEqual(
            (decision.status, decision.reason), (EXCLUDE, 'not remote: onsite required ("must work onsite")')
        )
        self.assertEqual(lanes.detect_work_mode("Remote - US", "", "Great team. #LI-Hybrid"), "hybrid")


class Tick(unittest.TestCase):
    def test_an_until_step_that_is_never_reached_is_still_joined_at_the_end_of_the_run(self):
        plan = (Step("slow", 20, group="A", early=True, until="gone"), Step("quick", 20, group="A"), Step("last", 20))
        stages = {name: (lambda limit, live: 0) for name in ("slow", "quick", "last")}
        concurrency = {"caps": {"linkedin": 1, "tinyfish": 1, "ats": 8}, "parallel": 4}
        with no_sleep(tick), contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            result = tick.tick(False, plan=plan, stages=stages, concurrency=concurrency)
        self.assertEqual(result, {"slow": "ok", "quick": "ok", "last": "ok"})
