"""the Concord block in the per-tool instruction files is generated from docs/agent/concord.md plus each tool's own paragraph from
the generator's table, and cannot.
"""

import shutil
import tempfile
import unittest
from pathlib import Path

from lifeos.platform import agent_files as af

REAL = Path(__file__).resolve().parents[2]


def scratch():
    """A throwaway copy of the files the generator touches, so no test edits the real repo."""
    root = Path(tempfile.mkdtemp())
    for name in (af.SOURCE, *af.GENERATED, *af.VARIANTS):
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(REAL / name, target)
    return root


class GeneratedCopies(unittest.TestCase):
    def test_every_committed_copy_equals_the_block_in_the_reference(self):
        self.assertEqual(
            af.drifted(REAL),
            [],
            "a generated agent file differs from docs/agent/concord.md: run python -m lifeos.platform.agent_files",
        )

    def test_editing_the_source_changes_all_generated_files_and_keeps_their_other_content(self):
        root = scratch()
        text = (root / af.SOURCE).read_text()
        (root / af.SOURCE).write_text(
            text.replace(
                "Keep scopes small; resolve overlap warnings before editing.",
                "Keep scopes tight; resolve overlap warnings before editing.",
                1,
            )
        )
        self.assertEqual(sorted(af.drifted(root)), sorted(af.GENERATED))  # all of them are now behind
        self.assertEqual(sorted(af.sync(root)), sorted(af.GENERATED))  # and one run brings them all along
        self.assertEqual(af.drifted(root), [])
        cursor = (root / ".cursor/rules/concord.mdc").read_text()
        self.assertTrue(cursor.startswith("---"))  # the Cursor header outside the block is kept
        self.assertIn("Keep scopes tight; resolve overlap warnings before editing.", cursor)

    def test_the_source_holds_only_the_common_text_and_each_copy_gets_only_its_own_tools_paragraph(self):
        common = af.source(REAL)
        for tool, paragraph in af.PARAGRAPHS.items():
            self.assertNotIn(paragraph, common, tool)
        self.assertNotIn(af.PREAMBLE, common)
        for name, tool in af.GENERATED.items():
            text = (REAL / name).read_text()
            for other, paragraph in af.PARAGRAPHS.items():
                self.assertEqual(paragraph in text, other == tool, (name, other))

    def test_the_cursor_file_follows_a_change_to_its_own_paragraph_in_the_table(self):
        root = scratch()
        from unittest import mock

        with mock.patch.dict(af.PARAGRAPHS, {"cursor": af.PARAGRAPHS["cursor"] + "\nExtra Cursor line."}):
            self.assertEqual(af.drifted(root), [".cursor/rules/concord.mdc"])
            self.assertEqual(af.sync(root), [".cursor/rules/concord.mdc"])
        self.assertIn("Extra Cursor line.", (root / ".cursor/rules/concord.mdc").read_text())
        self.assertNotIn("Extra Cursor line.", (root / ".codex/concord.md").read_text())

    def test_a_hand_edit_of_a_generated_file_is_caught_and_named(self):
        root = scratch()
        path = root / ".codex/concord.md"
        path.write_text(
            path.read_text().replace(
                "Keep scopes small; resolve overlap warnings before editing.",
                "Keep scopes anything; resolve overlap warnings before editing.",
                1,
            )
        )
        self.assertEqual(af.drifted(root), [".codex/concord.md"])
        self.assertEqual(af.sync(root), [".codex/concord.md"])
        self.assertEqual(af.drifted(root), [])

    def test_a_missing_generated_file_or_missing_block_counts_as_drift_and_sync_refuses_a_file_without_markers(self):
        root = scratch()
        (root / ".github/copilot-instructions.md").unlink()
        self.assertEqual(af.drifted(root), [".github/copilot-instructions.md"])
        (root / ".codex/concord.md").write_text("no markers here\n")
        with self.assertRaises(FileNotFoundError):
            af.sync(root)
        shutil.copy(REAL / ".github/copilot-instructions.md", root / ".github/copilot-instructions.md")
        with self.assertRaises(ValueError):
            af.sync(root)

    def test_the_variant_file_is_listed_with_a_reason_and_is_not_compared(self):
        root = scratch()
        self.assertEqual(list(af.VARIANTS), [".agents/rules/concord.md"])
        self.assertNotEqual(
            af.block_of((root / ".agents/rules/concord.md").read_text()), af.source(root)
        )  # it really is a different block
        self.assertNotIn(".agents/rules/concord.md", af.drifted(root))
        self.assertTrue(all(len(reason.split()) > 5 for reason in af.VARIANTS.values()))

    def test_every_other_file_in_the_agent_folders_that_carries_a_concord_block_is_either_generated_or_a_listed_variant(
        self,
    ):
        known = set(af.GENERATED) | set(af.VARIANTS)
        found = set()
        for folder in (".agents", ".claude", ".codex", ".cursor", ".gemini", ".github"):
            for path in (REAL / folder).rglob("*"):
                if path.is_file() and path.suffix in (".md", ".mdc") and "concord:start" in path.read_text():
                    found.add(str(path.relative_to(REAL)))
        self.assertEqual(
            found - known,
            set(),
            "a new per-tool file repeats the Concord block: add it to GENERATED or to VARIANTS with a reason",
        )


if __name__ == "__main__":
    unittest.main()
