"""(synthetic, no network) an approved requirement is never silently narrowed, and research, design or synthetic proof never closes it"""

import io
import unittest

from lifeos.jira import closeout, release, scope_gate

VERIFIED = lambda pr, run_id: {"merged_sha": "a" * 40, "pr_head": "b" * 40, "ci": "success", "ci_head": "a" * 40}  # noqa: E731

LIVE_PROOF = (
    "--release",
    "releases/8a789edd3a5a",
    "--proved-at",
    "Dec 15 2026, 8:02 PM CT",
    "--event",
    "hourly-49697607923",
)
NA = "Feasibility: not applicable - a rule change with no external target to reach.\n"
COMPLETE = (
    "## Requirements covered\n\nQ08, REQ-85 BM-06.\n\nDelivers: complete\n\n"
    + NA
    + "\n## Done when\n\nGiven a thing, then it works.\n"
)
SLICE = (
    "## Requirements covered\n\nREQ-85.\n\nDelivers: slice\nRemaining: LIFE-1150 builds the rest.\n\n"
    + NA
    + "\n## Done when\n\n- works\n"
)


def fields(description, labels=("ready",)):
    return {"description": description, "labels": list(labels)}


class Scoping(unittest.TestCase):
    def test_a_complete_ticket_and_a_named_slice_pass_and_an_old_ticket_without_the_section_is_untouched(self):
        self.assertIsNone(scope_gate.scope_reason(fields(COMPLETE)))
        self.assertIsNone(scope_gate.scope_reason(fields(SLICE)))
        self.assertIsNone(scope_gate.scope_reason(fields("## Outcome\n\nDo it.\n")))

    def test_a_ticket_the_owner_already_released_is_not_refused_again_at_start_of_work(self):
        text = "## Requirements covered\n\nQ08.\n"
        for name in ("Agent Go", "In Progress"):
            self.assertIsNone(scope_gate.scope_reason({"description": text, "status": {"name": name}}))
        self.assertEqual(
            scope_gate.scope_reason({"description": text, "status": {"name": "To Do"}}), "delivery_scope_unstated"
        )

    def test_each_silent_narrowing_is_refused_with_its_own_code(self):
        for text, code in (
            ("## Requirements covered\n\nnothing named\n\nDelivers: complete\n", "requirements_unmapped"),
            ("## Requirements covered\n\nQ08.\n\n## Done when\n\nx\n", "delivery_scope_unstated"),
            ("## Requirements covered\n\nQ08.\n\nDelivers: slice\n", "narrowed_without_disposition"),
        ):
            self.assertEqual(scope_gate.scope_reason(fields(text)), code, text)

    def test_a_slice_with_an_owner_disposition_passes(self):
        text = (
            "## Requirements covered\n\nQ08.\n\nDelivers: slice\nOwner disposition: Jim deferred the rest on Nov 29 (quote in LIFE-848).\n"
            + NA
        )
        self.assertIsNone(scope_gate.scope_reason(fields(text)))

    def test_the_release_gate_refuses_a_narrowed_ticket_so_promote_and_readiness_do_too(self):
        narrowed = fields("## Requirements covered\n\nQ08.\n\nDelivers: slice\n")
        self.assertEqual(release.gate(narrowed), "narrowed_without_disposition")
        self.assertIsNone(release.gate(fields(COMPLETE)))

    def test_adf_descriptions_are_read_too(self):
        adf = {
            "type": "doc",
            "content": [
                {"type": "heading", "content": [{"type": "text", "text": "Requirements covered"}]},
                {"type": "paragraph", "content": [{"type": "text", "text": "Q08"}]},
            ],
        }
        self.assertEqual(scope_gate.scope_reason({"description": adf}), "delivery_scope_unstated")


class Closure(unittest.TestCase):
    def test_done_needs_live_proof_not_the_default_nor_a_synthetic_one(self):
        f = fields(COMPLETE)
        self.assertEqual(scope_gate.closure_reason(f, None), "no_live_proof")
        self.assertEqual(scope_gate.closure_reason(f, scope_gate.DEFAULT_PROOF), "no_live_proof")
        self.assertEqual(scope_gate.closure_reason(f, "synthetic fixture passed"), "synthetic_proof_only")
        self.assertIsNone(scope_gate.closure_reason(f, "first-live receipt on the Claude app, Nov 30 4:10 AM CT"))

    def test_a_proof_that_says_it_is_not_live_is_not_live_proof_but_a_real_live_line_still_is(self):
        f = fields(COMPLETE)
        for text in (
            "Code merged; NOT live, 12 tests pass",
            "not in production yet, 3 runs pending",
            "Never live: 24 synthetic runs",
            "not yet live, 5 checks green",
        ):
            self.assertEqual(scope_gate.closure_reason(f, text), "synthetic_proof_only", text)
        for text in (
            "first live run Dec 4 6:00 AM CT, 12 of 12 stages OK",
            "Live since Dec 4: 24 runs, 0 failures",
            "Not live on the old path, but live on the new one: 3 of 3 runs OK",
            "no failures in production, 24 runs",
        ):
            self.assertIsNone(scope_gate.closure_reason(f, text), text)

    def test_research_and_old_tickets_close_as_before(self):
        self.assertIsNone(scope_gate.closure_reason(fields(COMPLETE, ("research",)), None))
        self.assertIsNone(scope_gate.closure_reason(fields("## Outcome\n\nx\n"), None))

    def test_closeout_refuses_a_requirement_ticket_on_default_proof_and_writes_nothing(self):
        class Jira:
            writes = []

            def get(self, path, params=None):
                return {"fields": {"description": COMPLETE, "labels": ["ready"], "status": {"name": "In Progress"}}}

            def post(self, *a, **k):
                self.writes.append(a)
                return {}

        jira, out = Jira(), io.StringIO()
        code = closeout.main(
            ["LIFE-1", "--pr", "9", "--sha", "a" * 40, "--run", "5", *LIVE_PROOF, "--live"], jira=jira, out=out
        )
        self.assertEqual((code, jira.writes), (1, []))
        self.assertIn("LIFE-1 refused: no_live_proof", out.getvalue())


class EpicGaps(unittest.TestCase):
    def child(self, key, status, proof="", text=COMPLETE, labels=("ready",)):
        return {"key": key, "status": status, "labels": list(labels), "description": text, "proof": proof}

    def test_every_gap_is_named_and_a_fully_delivered_epic_has_none(self):
        done = self.child("LIFE-1", "Done", "live receipt, first-live Nov 30")
        self.assertEqual(scope_gate.epic_gaps(["Q08"], [done]), [])
        gaps = scope_gate.epic_gaps(
            ["Q08", "Q99"],
            [done, self.child("LIFE-2", "To Do"), self.child("LIFE-3", "Done", "synthetic only")],
        )
        self.assertEqual(gaps, ["LIFE-2: not_done", "LIFE-3: synthetic_proof_only", "Q99: requirement_unmapped"])

    def test_an_owner_disposition_clears_a_child_but_research_never_counts_as_delivery(self):
        disposed = self.child("LIFE-4", "To Do", text=SLICE + "Owner disposition: Jim dropped it Nov 29 (LIFE-848).\n")
        self.assertEqual(scope_gate.epic_gaps(["REQ-85"], [disposed]), [])
        research = self.child("LIFE-5", "Done", labels=("research",))
        self.assertEqual(scope_gate.epic_gaps([], [research]), [])
        self.assertEqual(scope_gate.epic_gaps(["Q08"], [research]), [])

    def test_the_command_prints_the_gaps_and_exits_nonzero(self):
        class Jira:
            def get(self, path, params=None):
                if path.endswith("/comment"):
                    return {"comments": []}
                return {
                    "issues": [
                        {
                            "key": "LIFE-2",
                            "fields": {"status": {"name": "To Do"}, "labels": ["ready"], "description": COMPLETE},
                        }
                    ],
                    "isLast": True,
                }

        out = io.StringIO()
        self.assertEqual(scope_gate.main(["epic", "LIFE-848", "--require", "Q08"], jira=Jira(), out=out), 1)
        self.assertIn("LIFE-2: not_done", out.getvalue())


class EpicCloseout(unittest.TestCase):
    """Gate 4 for an Epic: `closeout` itself reads the children and the Epic's own requirement ids, so nobody has to remember to run the epic command."""

    LIVE_RECEIPT = "[receipt] Dec 5 2026, 1:00 AM CT: live run, first-live 4 of 4"

    def fake(self, child_status="Done", receipt=LIVE_RECEIPT, child_text=COMPLETE, epic_labels=("ready",)):
        test = self

        class Jira:
            writes = []

            def get(self, path, params=None):
                if path == "/rest/api/3/search/jql":
                    fields = {"status": {"name": child_status}, "labels": ["ready"], "description": child_text}
                    return {"issues": [{"key": "LIFE-11", "fields": fields}], "isLast": True}
                if path.endswith("/comment"):
                    return {"comments": [{"body": receipt}] if receipt and "LIFE-11" in path else []}
                return {
                    "fields": {
                        "description": COMPLETE,
                        "labels": list(epic_labels),
                        "status": {"name": "In Progress"},
                        "issuetype": {"name": "Epic"},
                    }
                }

            def post(self, *a, **k):
                self.writes.append(a)
                return {}

        test.assertEqual(Jira.writes, [])
        return Jira()

    def close(self, jira):
        out = io.StringIO()
        proof = "LIFE-10=live run, first-live Dec 5 2026, 4 of 4"
        code = closeout.main(
            ["LIFE-10", "--pr", "9", "--sha", "a" * 40, "--run", "5", "--proof", proof, *LIVE_PROOF],
            jira=jira,
            out=out,
            facts=VERIFIED,
        )
        return code, out.getvalue()

    def test_an_epic_with_a_child_not_done_is_refused_and_nothing_is_written(self):
        jira = self.fake(child_status="To Do")
        code, out = self.close(jira)
        self.assertEqual((code, jira.writes), (1, []))
        self.assertIn("LIFE-10 refused: epic_open: LIFE-11: not_done", out)

    def test_a_child_done_on_a_synthetic_receipt_does_not_count_as_delivery(self):
        jira = self.fake(receipt="[receipt] Dec 5 2026: ran the suite, all green")
        code, out = self.close(jira)
        self.assertEqual(code, 1)
        self.assertIn("LIFE-11: synthetic_proof_only", out)

    def test_a_child_with_no_receipt_at_all_does_not_count_as_delivery(self):
        code, out = self.close(self.fake(receipt=""))
        self.assertEqual(code, 1)
        self.assertIn("LIFE-11: no_live_proof", out)

    def test_a_requirement_no_child_names_keeps_the_epic_open(self):
        code, out = self.close(self.fake(child_text=SLICE))
        self.assertEqual(code, 1)
        self.assertIn("BM-06: requirement_unmapped", out)
        self.assertIn("Q08: requirement_unmapped", out)

    def test_every_requirement_delivered_on_live_proof_lets_the_epic_close(self):
        jira = self.fake()
        code, out = self.close(jira)
        self.assertEqual((code, jira.writes), (0, []))
        self.assertIn("LIFE-10 dry_run", out)

    def test_a_research_epic_closes_as_before(self):
        code, out = self.close(self.fake(child_status="To Do", epic_labels=("research",)))
        self.assertEqual(code, 0)
        self.assertNotIn("refused", out)


LIFE_1161 = (  # the ticket as written: no requirements section, a dry run that proved only that the API answered
    "## Why\n\nCredential audit.\n\n## Exact targets\n\nScan all reachable pages.\n\n## Dry run\n\nNo page content was read during dry run. "
    "The API metadata endpoint is reachable.\n\n## Done when\n\nSynthetic validation is green.\n"
)
TARGET = (
    "## Requirements covered\n\nREQ-85.\n\nDelivers: complete\n\nBaseline: pages = 1360\nBaseline: blocks = 41200\n"
)
LIVE_RUN = "live run, Nov 30 4:10 AM CT\n"


class Operational(unittest.TestCase):
    """The delivery regression: a responsive API, a missing section, a keyword or green CI is not delivery."""

    def test_the_ticket_as_written_for_life_1161_is_refused_before_release_and_before_closure(self):
        f = fields(LIFE_1161)
        self.assertEqual(scope_gate.scope_reason(f, "LIFE-1161"), "requirements_section_missing")
        self.assertEqual(
            scope_gate.closure_reason(f, LIVE_RUN + "Measured: pages = 2", "LIFE-1161"), "requirements_section_missing"
        )
        self.assertIsNone(scope_gate.scope_reason(f, "LIFE-900"))  # an older ticket is untouched
        for label in ("research", "verdict", "uat"):
            self.assertIsNone(scope_gate.scope_reason(fields(LIFE_1161, (label,)), "LIFE-1161"), label)

    def test_a_dry_run_that_reached_two_of_1360_pages_does_not_release_and_one_that_reached_them_all_does(self):
        short = fields(TARGET + "Reached: pages = 2\nReached: blocks = 0\n")
        self.assertEqual(scope_gate.scope_reason(short, "LIFE-1161"), "feasibility_not_reached:pages_2_of_1360")
        self.assertEqual(
            scope_gate.scope_reason(fields(TARGET), "LIFE-1161"),
            "feasibility_not_reached:unmeasured_pages".replace("feasibility_not_reached:", "feasibility_not_reached:"),
        )
        self.assertEqual(
            scope_gate.scope_reason(fields("## Requirements covered\n\nREQ-85.\n\nDelivers: complete\n"), "LIFE-1161"),
            "feasibility_baseline_missing",
        )
        full = fields(TARGET + "Reached: pages = 1,360\nReached: blocks = 41,200\n")
        self.assertIsNone(scope_gate.scope_reason(full, "LIFE-1161"))
        self.assertEqual(release.gate(short, "LIFE-1161"), "feasibility_not_reached:pages_2_of_1360")
        self.assertIsNone(release.gate(full, "LIFE-1161"))

    def test_two_pages_and_zero_blocks_against_the_known_baseline_fail_operational_acceptance_and_the_full_run_passes(
        self,
    ):
        f = fields(TARGET + "Reached: pages = 1360\nReached: blocks = 41200\n")
        failed = (
            LIVE_RUN + "Measured: pages = 2\nMeasured: blocks = 0\nCI green, PR merged, synthetic validation green."
        )
        self.assertEqual(
            scope_gate.closure_reason(f, failed, "LIFE-1161"), "operational_outcome_failed:pages_2_of_1360"
        )
        passed = LIVE_RUN + "Measured: pages = 1360\nMeasured: blocks = 41200\n"
        self.assertIsNone(scope_gate.closure_reason(f, passed, "LIFE-1161"))
        self.assertEqual(
            scope_gate.closure_reason(f, LIVE_RUN + "Measured: pages = 1360", "LIFE-1161"), "outcome_unmeasured:blocks"
        )

    def test_a_keyword_green_ci_or_a_merged_pr_is_never_the_proof(self):
        f = fields(COMPLETE)
        for text in ("live", "production live, merged, CI green", "it is live in production"):
            self.assertEqual(scope_gate.closure_reason(f, text, "LIFE-1200"), "keyword_only_proof", text)
        self.assertEqual(scope_gate.closure_reason(f, "CI green, PR merged", "LIFE-1200"), "synthetic_proof_only")

    def test_closeout_refuses_the_failed_outcome_and_writes_nothing(self):
        class Fake:
            def __init__(self):
                self.posts = []

            def get(self, path, params=None):
                if path.endswith("/comment"):
                    return {"comments": []}
                return {
                    "fields": {
                        "labels": ["ready"],
                        "description": TARGET + "Reached: pages = 1360\nReached: blocks = 41200\n",
                        "status": {"name": "Agent Go"},
                    }
                }

            def post(self, path, body):
                self.posts.append(path)

        jira, out = Fake(), io.StringIO()
        code = closeout.main(
            [
                "LIFE-1161",
                *LIVE_PROOF,
                "--pr",
                "1",
                "--sha",
                "a" * 40,
                "--run",
                "2",
                "--proof",
                "LIFE-1161=" + LIVE_RUN + "Measured: pages = 2",
                "--live",
            ],
            jira=jira,
            out=out,
            facts=VERIFIED,
        )
        self.assertEqual((code, jira.posts), (1, []))
        self.assertIn("operational_outcome_failed:pages_2_of_1360", out.getvalue())

    def test_a_human_uat_ticket_whose_outcome_failed_is_withheld_from_acceptance_and_a_good_one_is_shown(self):
        from lifeos.jira import waiting_on_jim

        def issue(key, measured):
            return {
                "key": key,
                "fields": {"summary": "x", "status": {"name": "Human UAT"}, "labels": [], "description": TARGET},
                "measured": measured,
            }

        class Fake:
            def get(self, path, params=None):
                key = path.split("/")[-2]
                text = {
                    "LIFE-1161": "Measured: pages = 2",
                    "LIFE-1162": "Measured: pages = 1360\nMeasured: blocks = 41200",
                }[key]
                body = {"type": "doc", "content": [{"type": "paragraph", "content": [{"type": "text", "text": text}]}]}
                return {"comments": [{"body": body}]}

        shown, withheld = waiting_on_jim.withhold_failed(Fake(), [issue("LIFE-1161", 2), issue("LIFE-1162", 1360)])
        self.assertEqual([i["key"] for i in shown], ["LIFE-1162"])
        self.assertEqual(withheld, {"LIFE-1161": "operational_outcome_failed:pages_2_of_1360"})


if __name__ == "__main__":
    unittest.main()
