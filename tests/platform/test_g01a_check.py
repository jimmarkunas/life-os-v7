"""G-01a counts each run from the gateway log: capabilities first, memory_recall after, and the exact Sources line."""

import json
import unittest
from datetime import datetime, timedelta

from lifeos.buzz.startup_rule import sources_line
from tools import g01a_check as G

T0 = datetime.fromisoformat("2026-12-18T10:00:00-06:00")
REVS = {"agent_bootstrap": "2026-12-17T23:41:00+00:00", "memory_md": "2026-12-17T23:22:10+00:00"}
LINE = sources_line(REVS["agent_bootstrap"], REVS["memory_md"])


def row(at, sub, run, tool, outcome="ok", revisions=None):
    data = {
        "sub": sub,
        "session": run,
        "tool": tool,
        "outcome": outcome,
        **({"startup_revisions": revisions} if revisions else {}),
    }
    return f"{(T0 + timedelta(seconds=at)).isoformat()} host service[1]: {json.dumps(data)}"


def record(target="hermes", answer=LINE):
    return {
        "target": target,
        "answer": "text\n" + answer,
        "begin": T0,
        "end": T0 + timedelta(seconds=60),
        "session": "s",
    }


class G01ACheck(unittest.TestCase):
    def verdict(self, lines, rec):
        return G.check(G.rows_of("\n".join(lines)), [rec])["hermes"][0]["result"]

    def good(self):
        return [
            row(1, "cred:hermes-main", "run1", "buzz_capabilities", revisions=REVS),
            row(2, "cred:hermes-main", "run1", "memory_recall"),
        ]

    def test_run_with_startup_and_exact_sources_line_passes(self):
        self.assertEqual(self.verdict(self.good(), record()), "PASS")

    def test_wrong_sources_line_fails(self):
        self.assertEqual(
            self.verdict(self.good(), record(answer=LINE.replace("2026-12-17T23:22", "2026-12-17T23:23"))), "FAIL"
        )

    def test_memory_recall_before_capabilities_fails(self):
        lines = [
            row(1, "cred:hermes-main", "run1", "memory_recall"),
            row(2, "cred:hermes-main", "run1", "buzz_capabilities", revisions=REVS),
        ]
        self.assertEqual(self.verdict(lines, record()), "FAIL")

    def test_no_run_id_is_not_gated_and_never_a_pass(self):
        self.assertEqual(self.verdict([row(1, "cred:hermes-main", None, "memory_recall")], record()), "not gated")


if __name__ == "__main__":
    unittest.main()
