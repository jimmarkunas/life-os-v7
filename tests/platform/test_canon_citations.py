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

    def test_a_citation_the_route_does_not_require_is_never_read_and_never_a_refusal(self):
        raw = json.dumps(
            [{"source": "REQ-83", "revision": REVISION}, {"source": "route:agent_directory", "revision": REVISION}]
        )
        citations = verify(raw, ({"stable_id": "REQ-83", "url": "req-83"},), self.read)
        self.assertEqual(citations, ({"source": "REQ-83", "revision": REVISION},))
        self.assertEqual(self.reads, ["REQ-83"])

    def test_a_refusal_names_the_failing_source_and_the_readers_word_never_a_revision(self):
        class Unreadable(Exception):
            reason = "canon_stale"

        def read(source, descriptor=None):
            raise Unreadable("Notion said: secret detail")

        raw = json.dumps([{"source": "REQ-83", "revision": REVISION}])
        with self.assertRaises(CitationError) as raised:
            verify(raw, ({"stable_id": "REQ-83", "url": "req-83"},), read)
        self.assertEqual(
            (raised.exception.reason, raised.exception.source, raised.exception.why),
            ("canon_source_unavailable", "REQ-83", "canon_stale"),
        )
        with self.assertRaises(CitationError) as raised:
            verify(raw, ({"stable_id": "REQ-83", "url": "req-83"},), lambda s, d=None: 1 / 0)
        self.assertEqual(raised.exception.why, "read_failed")  # a message that is not a fixed word is never passed on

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
