"""(synthetic): dispatch no longer exposes or imports a canon citation gate."""

import importlib.util
import unittest

from lifeos.platform import orchestrator


class CanonCitationRemoval(unittest.TestCase):
    def test_dispatch_schema_and_implementation_have_no_citation_gate(self):
        self.assertNotIn("canon_citations", orchestrator.OPS["agent_dispatch"][1])
        self.assertFalse(hasattr(orchestrator, "_check_canon_citations"))
        self.assertIsNone(importlib.util.find_spec("lifeos.platform.canon_citations"))


if __name__ == "__main__":
    unittest.main()
