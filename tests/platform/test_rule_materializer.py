import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from lifeos.platform import rule_materializer as rules


CANON = "3. <b>Changing:</b> a decision is written only on its canon page; copies carry the source revision and drift goes to the Agent Inbox."
CANON_PLAIN = "3. Changing: a decision is written only on the canon page; copies carry the source revision and drift goes to the Agent Inbox."


class RuleMaterializerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        for rel, text in (
            ("AGENTS.md", "# agent rules\n"),
            ("lifeos/platform/assistant_rules.md", "gateway rules\n"),
            ("docs/agent/assistant-rules.md", "full rules\n"),
            ("hermes/roles/main/SOUL.md", "main role\n"),
            ("hermes/roles/librarian/SOUL.md", "librarian role\n"),
        ):
            target = self.root / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8")
        saturn = self.root / "docs/platform/saturn-foundation.json"
        saturn.parent.mkdir(parents=True, exist_ok=True)
        saturn.write_text(json.dumps({"schema": "saturn-foundation/1", "doctrine": {"name": "saturn"}}) + "\n")

    def tearDown(self):
        self.temp.cleanup()

    def test_two_generations_are_byte_identical_and_stamp_every_copy(self):
        first = rules.materialize(self.root, "2026-12-15T19:20:29Z", CANON)
        second = rules.materialize(self.root, "2026-12-15T19:20:29Z", CANON)
        self.assertTrue(first)
        self.assertEqual(second, [])
        short_revision = rules._short_revision("2026-12-15T19:20:29Z")
        self.assertIn(f"Canon revision: {short_revision}", (self.root / "AGENTS.md").read_text())
        self.assertNotIn(CANON_PLAIN.split(": ", 1)[1], (self.root / "AGENTS.md").read_text())
        metadata = json.loads((self.root / rules.MANIFEST).read_text())
        self.assertEqual(metadata["canon_revision"], "2026-12-15T19:20:29Z")
        self.assertEqual(len(metadata["rule_sha256"]), 64)
        self.assertEqual(rules.inspect(self.root, "2026-12-15T19:20:29Z", CANON), [])
        saturn = json.loads((self.root / "docs/platform/saturn-foundation.json").read_text())
        self.assertEqual(saturn["doctrine"]["canon_revision"], short_revision)
        self.assertEqual(saturn["doctrine"]["generated_from"], "REQ-83")

    def test_drift_check_flags_stale_revision_and_hand_edited_copy(self):
        rules.materialize(self.root, "r1", CANON)
        target = self.root / "AGENTS.md"
        target.write_text(target.read_text() + "hand edit\n")
        drift = rules.inspect(self.root, "r2", CANON.replace("the Agent Inbox", "the Agent Inbox at once"))
        self.assertIn("stale-revision", drift)
        self.assertIn("AGENTS.md", drift)

    def test_source_rule_must_be_present_and_complete(self):
        with self.assertRaisesRegex(rules.RuleMaterializationError, "canon_rule_missing"):
            rules.render(self.root, "r1", "No lock here")
        self.assertIn("source revision", rules._plain_canon_rule(CANON_PLAIN))

    def test_live_tick_reports_all_drift_as_one_inbox_item(self):
        rules.materialize(self.root, "r0", CANON)
        (self.root / "AGENTS.md").write_text((self.root / "AGENTS.md").read_text() + "hand edit\n")
        (self.root / "hermes/roles/main/SOUL.md").write_text(
            (self.root / "hermes/roles/main/SOUL.md").read_text() + "hand edit\n"
        )
        with (
            mock.patch.object(rules, "_live_canon", return_value=("r1", CANON)),
            mock.patch.object(rules, "_notify") as notify,
        ):
            rules.check_live(self.root)
        notify.assert_called_once()
        self.assertGreater(len(notify.call_args.args[0]), 1)


if __name__ == "__main__":
    unittest.main()
