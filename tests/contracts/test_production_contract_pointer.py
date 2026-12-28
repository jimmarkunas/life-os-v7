import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
V8 = "https://github.com/jimmarkunas/life-os-v8/blob/main/docs/production-contract.md"


class ProductionContractPointerTests(unittest.TestCase):
    def test_v7_compatibility_paths_name_v8_one_and_fail_closed(self):
        paths = [ROOT / "docs/life-os-production-contract.md"]
        paths.extend((ROOT / "docs/production-contract").glob("0*.md"))
        self.assertEqual(len(paths), 8)
        for path in paths:
            text = path.read_text()
            self.assertIn(V8, text)
            self.assertIn("V8 1.0 replaces V7 v2.15.30", text)
            self.assertIn("PRODUCTION_CONTRACT_UNAVAILABLE", text)
            self.assertIn("make no change", text)
