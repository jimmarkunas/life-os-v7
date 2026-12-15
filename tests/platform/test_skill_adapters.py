import json
import tempfile
import unittest
from pathlib import Path

from lifeos.platform import skill_adapters, skill_manifest

ROOT = Path(__file__).resolve().parents[2]


class SkillAdapters(unittest.TestCase):
    def test_one_thin_adapter_per_shared_skill_and_the_manifest_is_unchanged(self):
        before = (ROOT / "lifeos/platform/skills.json").read_bytes()
        skills = skill_manifest.load()
        adapters = skill_adapters.render_all()
        self.assertEqual(set(adapters), {s["id"] for s in skills})
        self.assertEqual(len(adapters), 4)
        for skill in skills:
            text = adapters[skill["id"]]
            self.assertTrue(text.startswith(f"---\nname: {skill['id']}\ndescription: "))
            self.assertIn(skill["trigger"], text)
            self.assertIn("buzz_read", text)
            self.assertIn("MCP.lifeosBuzz.buzzRead", text)
            for field in ("guard", "source", "output", "input"):  # no logic copied from the skill
                self.assertNotIn(skill[field], text)
            self.assertLess(len(text), 1200)
        self.assertEqual((ROOT / "lifeos/platform/skills.json").read_bytes(), before)

    def test_the_hermes_adapters_name_the_hermes_tool_and_differ_from_openclaw_only_there(self):
        hermes = skill_adapters.render_all(target="hermes")
        openclaw = skill_adapters.render_all()
        self.assertEqual(set(hermes), set(openclaw))
        for name, text in hermes.items():
            self.assertIn("mcp__lifeos_buzz__buzz_read", text)
            self.assertNotIn("MCP.lifeosBuzz", text)
            self.assertEqual(
                text.replace("mcp__lifeos_buzz__buzz_read", "X"),
                openclaw[name].replace("buzz_read (in exec code: MCP.lifeosBuzz.buzzRead)", "X"),
            )
            self.assertLess(len(text), 1200)
        with self.assertRaises(skill_adapters.AdapterError):
            skill_adapters.render(skill_manifest.load()[0], target="nowhere")

    def test_every_call_is_a_real_gateway_operation(self):
        for name, (operation, arguments) in skill_adapters.CALLS.items():
            self.assertIn(operation, ("ask_sources", "send_to_jim"), name)
            json.loads(arguments.replace("<", "x").replace(">", "x"))

    def test_the_writer_makes_one_file_per_skill_and_is_repeatable(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(skill_adapters.main(["--out", tmp]), 0)
            first = {p.parent.name: p.read_text() for p in Path(tmp).glob("*/SKILL.md")}
            skill_adapters.main(["--out", tmp])
            self.assertEqual(first, {p.parent.name: p.read_text() for p in Path(tmp).glob("*/SKILL.md")})
            self.assertEqual(len(first), 4)

    def test_a_skill_without_a_listed_call_is_a_fixed_error(self):
        skill = dict(skill_manifest.load()[0], id="unlisted")
        with self.assertRaises(skill_adapters.AdapterError):
            skill_adapters.render(skill)


if __name__ == "__main__":
    unittest.main()
