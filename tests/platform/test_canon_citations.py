import json
import unittest

from lifeos.platform.canon_citations import CitationError, render, same_revision, verify


REVISION = "2026-12-15T08:29:53.826Z"


class _CanonCitations(unittest.TestCase):
    def setUp(self):
        self.reads = []

    def read(self, source, descriptor=None):
        self.reads.append(source)
        if source == "REQ-83":
            return {
                "stable_id": source,
                "revision": REVISION,
                "approved": True,
                "canonical": True,
                "completeness": True,
            }
        raise KeyError(source)

    def test_current_complete_citation_is_accepted_and_rendered_deterministically(self):
        citations = verify(
            json.dumps([{"source": "REQ-83", "revision": REVISION}]),
            ({"stable_id": "REQ-83", "url": "req-83"},),
            self.read,
        )
        self.assertEqual(citations, ({"source": "REQ-83", "revision": REVISION},))
        self.assertEqual(self.reads, ["REQ-83"])
        self.assertEqual(render(citations), f"Canon citations (validated by the gateway):\n- REQ-83 @ {REVISION}")

    def test_missing_and_incomplete_citations_are_refused(self):
        for raw, expected in ((None, "canon_citations_missing"), ("[]", "canon_citations_incomplete")):
            with self.subTest(raw=raw), self.assertRaises(CitationError) as raised:
                verify(raw, ({"stable_id": "REQ-83", "url": "req-83"},), self.read)
            self.assertEqual(raised.exception.reason, expected)

    def test_one_instant_written_two_ways_is_one_revision_and_another_instant_is_stale(self):
        self.assertTrue(same_revision("2026-12-15T22:53:00.000Z", "2026-12-15T22:53:00+00:00"))
        self.assertFalse(same_revision("2026-12-15T22:52:00.000Z", "2026-12-15T22:53:00+00:00"))
        self.assertFalse(same_revision("2026-12-15T22:53:00", "2026-12-15T22:53:00+00:00"))
        self.assertFalse(same_revision("a" * 40, "b" * 40))
        raw = json.dumps([{"source": "REQ-83", "revision": "2026-12-15T08:29:53.826+00:00"}])
        self.assertEqual(len(verify(raw, ({"stable_id": "REQ-83", "url": "req-83"},), self.read)), 1)

    def test_stale_revision_is_refused(self):
        raw = json.dumps([{"source": "REQ-83", "revision": "2026-12-14T08:29:53.826Z"}])
        with self.assertRaises(CitationError) as raised:
            verify(raw, ({"stable_id": "REQ-83", "url": "req-83"},), self.read)
        self.assertEqual(raised.exception.reason, "canon_revision_stale")

    def test_repo_source_digest_is_accepted_as_an_exact_live_revision(self):
        digest = "a" * 64
        raw = json.dumps([{"source": "repo:AGENTS.md", "revision": digest}])
        current = {
            "stable_id": "repo:AGENTS.md",
            "revision": digest,
            "approved": True,
            "canonical": True,
            "completeness": True,
        }
        found = verify(
            raw,
            ({"stable_id": "repo:AGENTS.md", "url": "repo:AGENTS.md"},),
            lambda source, descriptor: current,
        )
        self.assertEqual(found[0]["revision"], digest)

    def test_forged_source_is_refused_even_when_the_caller_supplies_a_revision(self):
        raw = json.dumps([{"source": "forged", "revision": REVISION}])
        with self.assertRaises(CitationError) as raised:
            verify(raw, ({"stable_id": "REQ-83", "url": "req-83"},), self.read)
        self.assertEqual(raised.exception.reason, "canon_citations_incomplete")

    def test_unapproved_or_noncanonical_source_is_refused(self):
        raw = json.dumps([{"source": "REQ-83", "revision": REVISION}])
        with self.assertRaises(CitationError) as raised:
            verify(
                raw,
                ({"stable_id": "REQ-83", "url": "req-83"},),
                lambda source, descriptor: {"revision": REVISION, "approved": True, "canonical": False},
            )
        self.assertEqual(raised.exception.reason, "canon_source_unverified")

    def test_unverified_identity_or_incomplete_live_source_is_refused(self):
        raw = json.dumps([{"source": "REQ-83", "revision": REVISION}])
        for live in (
            {"stable_id": "forged", "revision": REVISION, "approved": True, "canonical": True},
            {"stable_id": "REQ-83", "revision": REVISION, "approved": True, "canonical": True, "completeness": False},
        ):
            with self.subTest(live=live), self.assertRaises(CitationError) as raised:
                verify(
                    raw,
                    ({"stable_id": "REQ-83", "url": "req-83"},),
                    lambda source, descriptor, record=live: record,
                )
            self.assertEqual(raised.exception.reason, "canon_source_unverified")

    def test_an_unavailable_route_map_fails_closed(self):
        with self.assertRaises(CitationError) as raised:
            verify("[]", None, self.read)
        self.assertEqual(raised.exception.reason, "canon_routes_unavailable")


if __name__ == "__main__":
    unittest.main()
