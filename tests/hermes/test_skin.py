"""(synthetic) The LIFE OS Hermes skin (Jim, Nov 30 2026): valid YAML, customCSS under the 32 KiB cap and scoped to the assistant message, and an
installer that keeps a rollback copy and touches nothing else."""

import os
import pathlib
import subprocess
import tempfile
import unittest

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[2]
SKIN = ROOT / "hermes" / "skins" / "lifeos.yaml"
TOOL = ROOT / "tools" / "install_hermes_skin.sh"


class Skin(unittest.TestCase):
    def test_the_skin_is_valid_and_its_css_is_small_and_scoped(self):
        doc = yaml.safe_load(SKIN.read_text())
        self.assertEqual(doc["name"], "lifeos")
        self.assertTrue(
            doc["colors"]["ui_text"]
        )  # no colors block = Hermes never registers the skin or injects its CSS
        css = doc["customCSS"]
        self.assertLessEqual(len(css.encode()), 32768)
        rules = [
            line for line in css.splitlines() if line.rstrip().endswith("{") and not line.lstrip().startswith("/*")
        ]
        self.assertTrue(rules)
        for line in rules:
            self.assertTrue(
                '[data-slot="aui_assistant-message-content"]' in line or '[data-slot="aui_response-group"]' in line,
                line,
            )  # only the answer and its tool rows; never restyles the rest of the app
        self.assertNotIn("@import", css)
        self.assertNotIn("url(", css)  # no outside fetches

    def test_install_keeps_a_rollback_and_rollback_restores_it(self):
        skins = pathlib.Path(tempfile.mkdtemp())
        (skins / "lifeos.yaml").write_text("old\n")
        (skins / "other.yaml").write_text("untouched\n")
        env = {**os.environ, "LIFEOS_HERMES_SKINS": str(skins)}
        done = subprocess.run(["sh", str(TOOL)], capture_output=True, text=True, env=env, timeout=30)
        self.assertIn("installed lifeos skin", done.stdout, done.stderr)
        self.assertEqual((skins / "lifeos.yaml").read_text(), SKIN.read_text())
        self.assertEqual((skins / "lifeos.yaml.rollback").read_text(), "old\n")
        self.assertEqual((skins / "other.yaml").read_text(), "untouched\n")
        subprocess.run(["sh", str(TOOL), "--rollback"], capture_output=True, text=True, env=env, timeout=30)
        self.assertEqual((skins / "lifeos.yaml").read_text(), "old\n")


if __name__ == "__main__":
    unittest.main()
