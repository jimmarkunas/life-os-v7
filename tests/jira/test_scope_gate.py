"""(synthetic, no network) an approved requirement is never silently narrowed, and research, design or synthetic proof never closes it"""

import io
import unittest

from lifeos.jira import closeout, release, scope_gate

COMPLETE = "## Requirements covered\n\nQ08, REQ-85 BM-06.\n\nDelivers: complete\n\n## Done when\n\nGiven a thing, then it works.\n"
SLICE = "## Requirements covered\n\nREQ-85.\n\nDelivers: slice\nRemaining: LIFE-1150 builds the rest.\n\n## Done when\n\n- works\n"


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
        text = "## Requirements covered\n\nQ08.\n\nDelivers: slice\nOwner disposition: Jim deferred the rest on Nov 29 (quote in LIFE-848).\n"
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
        code = closeout.main(["LIFE-1", "--pr", "9", "--sha", "a" * 40, "--run", "5", "--live"], jira=jira, out=out)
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


if __name__ == "__main__":
    unittest.main()
